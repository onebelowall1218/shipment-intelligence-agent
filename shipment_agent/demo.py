import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.request import Request, urlopen
from uuid import uuid4

from .agent import build_agent, openai_model
from .chat import handle_chat
from .config import settings
from .fixtures import load_fixtures
from .sessions import ChatSessions
from .store import EventStore


def duplicate_demo(base_url: str) -> None:
    cutoff = load_fixtures().rules.demo_as_of
    payload = json.dumps({
        "shipment_id": "XND-0020", "source": "ups", "event_id": f"demo-{uuid4().hex[:10]}",
        "event_at": (cutoff - timedelta(minutes=4)).isoformat(),
        "kind": "milestone", "milestone": "carrier_handover", "location": "Louisville, KY",
    }).encode()

    def submit():
        request = Request(
            base_url.rstrip("/") + "/events?demo_race=true", data=payload,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urlopen(request, timeout=10) as response:
            return json.load(response)

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = [job.result() for job in (workers.submit(submit), workers.submit(submit))]
    print(json.dumps(results, indent=2))
    if sorted(item["outcome"] for item in results) != ["accepted", "duplicate"]:
        raise SystemExit("Expected one accepted request and one duplicate.")
    if len({item["event_ref"] for item in results}) != 1 or max(item["lock_wait_ms"] for item in results) < 50:
        raise SystemExit("The demo did not show both workers contending for one event.")


def live_smoke() -> None:
    if settings.openai_api_key is None:
        raise SystemExit("Set OPENAI_API_KEY in .env to run the live smoke check.")
    model_id = settings.smoke_model
    model = openai_model(model_id, api_key=settings.openai_api_key, debug=settings.debug_openai)
    dataset = load_fixtures()
    sessions = ChatSessions(settings.tool_limit)
    result = handle_chat(
        "Why is XND-0005 held?", "consumer", lambda: dataset.rules.demo_as_of, uuid4().hex,
        store=EventStore(dataset), rules=dataset.rules, agent=build_agent(model),
        sessions=sessions, session_id=sessions.create(),
    )
    print(json.dumps({
        "model": model_id, "agent_outcome": result.agent_outcome, "fallback_reason": result.fallback_reason,
        "bottleneck": result.bottleneck, "reply": result.draft.text,
    }, indent=2))
    if result.agent_outcome != "tool_used" or result.bottleneck != "missing_documents":
        raise SystemExit("Live agent did not complete the expected diagnosis tool call.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Xindus walkthrough checks.")
    parser.add_argument("check", choices=["duplicate", "live-smoke"])
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    args = parser.parse_args()
    if args.check == "duplicate":
        duplicate_demo(args.url)
    else:
        live_smoke()


if __name__ == "__main__":
    main()
