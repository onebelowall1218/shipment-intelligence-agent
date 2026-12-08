import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from shipment_agent.agent import build_agent
from shipment_agent.api import create_app
from shipment_agent.fixtures import load_fixtures
from shipment_agent.store import EventStore
from tests.scripted_model import ScriptedModel

CASES = json.loads(Path(__file__).with_name("eval_cases.json").read_text(encoding="utf-8"))
METRICS = ("required_facts", "evidence_coverage", "hallucination_rate", "bottleneck_accuracy", "uncertainty")


@pytest.fixture(scope="module")
def eval_run():
    rows = []
    dataset = load_fixtures()
    with TestClient(create_app(agent=build_agent(ScriptedModel()))) as client:
        yield client, EventStore(dataset), rows
    report = {"model_mode": "scripted", "rows": rows, "totals": {
        "passed": sum(row["passed"] for row in rows),
        "executed": len(rows),
        "metrics": {name: ratio(
            sum(row["metrics"][name]["numerator"] for row in rows),
            sum(row["metrics"][name]["denominator"] for row in rows),
        ) for name in METRICS},
    }}
    path = Path("artifacts/eval-results.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def ratio(numerator, denominator):
    return {"numerator": numerator, "denominator": denominator,
            "score": numerator / denominator if denominator else None}


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_chat_eval(case, eval_run):
    client, store, rows = eval_run
    row = {
        "case_id": case["id"], "input": case["input"], "expected_bottleneck": case["bottleneck"],
        "model_mode": "scripted", "passed": False, "metrics": {name: ratio(0, 0) for name in METRICS},
    }
    try:
        response = client.post("/chat", json=case["input"])
        assert response.status_code == 200, response.text
        data = response.json()
        row.update(reply=data["draft"]["text"], as_of=data["as_of"], actual_bottleneck=data["bottleneck"],
                   agent_outcome=data["agent_outcome"], evidence=data["draft"]["claims"])
        evaluate(case, data, store, row)
    except Exception as error:
        row.setdefault("failures", [str(error)])
        raise
    finally:
        rows.append(row)


def evaluate(case, result, store, row):
    claims = result["draft"]["claims"]
    text = result["draft"]["text"]
    as_of = datetime.fromisoformat(result["as_of"])
    snapshot = store.snapshot(case["shipment_id"], lambda: as_of)
    eligible = {item.ref for item in snapshot.observations if item.available_at <= as_of}
    failures = []
    unsupported = set()
    facts_passed = 0
    for fact in case["required"]:
        matches = [i for i, claim in enumerate(claims) if claim["kind"] == fact["kind"]
                   and fact["contains"].casefold() in claim["text"].casefold()]
        supported = [i for i in matches if set(fact.get("refs", [])) <= set(claims[i]["evidence"]["event_refs"])
                     and claims[i]["text"] in text]
        facts_passed += bool(supported)
        if not supported:
            failures.append(f"Missing or misattributed fact: {fact['contains']}")
            unsupported.update(matches)
    for i, claim in enumerate(claims):
        evidence = claim["evidence"]
        refs = set(evidence["event_refs"])
        if claim["text"] not in text or not refs <= eligible or not (
            refs or evidence["snapshot_id"] == snapshot.shipment.shipment_id or evidence["metadata"] == "promised_delivery_date"
        ):
            unsupported.add(i)
    coverage = len(claims) - len(unsupported)
    for phrase in case.get("forbidden", []):
        if phrase.casefold() in text.casefold():
            failures.append(f"Forbidden claim: {phrase}")
            unsupported.update(i for i, claim in enumerate(claims) if phrase.casefold() in claim["text"].casefold())
    uncertainty = case.get("uncertainty", [])
    uncertainty_passed = sum(phrase.casefold() in text.casefold() for phrase in uncertainty)
    bottleneck_matches = result["bottleneck"] == case["bottleneck"]
    row["metrics"] = {
        "required_facts": ratio(facts_passed, len(case["required"])),
        "evidence_coverage": ratio(coverage, len(claims)),
        "hallucination_rate": ratio(len(unsupported), len(claims)),
        "bottleneck_accuracy": ratio(int(bottleneck_matches), 1),
        "uncertainty": ratio(uncertainty_passed, len(uncertainty)),
    }
    if unsupported:
        failures.append("Unsupported claims: " + ", ".join(claims[i]["kind"] for i in sorted(unsupported)))
    if uncertainty_passed != len(uncertainty):
        failures.append("Missing expected uncertainty")
    if not bottleneck_matches:
        failures.append("Wrong bottleneck")
    if result["agent_outcome"] != "tool_used" or result["remaining_tool_calls"] != 9:
        failures.append("Expected exactly one successful diagnosis tool call")
    row["failures"] = failures
    row["passed"] = not failures
    assert not failures, "; ".join(failures)
