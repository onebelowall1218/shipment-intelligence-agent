from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from httpx import Request, Response
from fastapi.testclient import TestClient
from openai import BadRequestError

from shipment_agent.agent import build_agent, provider_detail
from shipment_agent.api import create_app
from tests.scripted_model import ScriptedModel

QUESTION = {"message": "Why is XND-0005 held?"}


def test_follow_up_uses_active_shipment_and_a_fresh_cutoff():
    with TestClient(create_app(agent=build_agent(ScriptedModel()))) as client:
        prompt = client.post("/chat", json={"message": "Where is it?"}).json()
        assert prompt["outcome"] == "missing_id"
        assert prompt["remaining_tool_calls"] == 10
        session = {"session_id": prompt["session_id"]}

        first = client.post("/chat", json=session | {"message": "Where is XND-0009?"}).json()
        assert "Louisville" in first["draft"]["text"]
        follow_up = client.post("/chat", json=session | {
            "message": "Has it moved?", "as_of": "2026-12-01T12:30:00Z",
        }).json()
        assert follow_up["agent_outcome"] == "tool_used"
        assert follow_up["remaining_tool_calls"] == 8
        assert "Denver" in follow_up["draft"]["text"]


def test_only_successful_explicit_lookup_switches_the_shipment_in_its_session():
    with TestClient(create_app()) as client:
        first = client.post("/chat", json=QUESTION).json()
        assert first["agent_outcome"] == "fallback"
        assert first["bottleneck"] == "missing_documents"
        session = {"session_id": first["session_id"]}

        switched = client.post("/chat", json=session | {"message": "Where is XND-0001?"}).json()
        assert switched["bottleneck"] == "on_track"
        for message, outcome in [
            ("Where is XND-9999?", "unknown_shipment"),
            ("Compare XND-0005 and XND-0009", "multiple_ids"),
        ]:
            rejected = client.post("/chat", json=session | {"message": message}).json()
            assert rejected["outcome"] == outcome
            assert rejected["remaining_tool_calls"] == 8

        follow_up = client.post("/chat", json=session | {"message": "Has it moved?"}).json()
        assert follow_up["bottleneck"] == "on_track"
        fresh = client.post("/chat", json={"message": "Has it moved?"}).json()
        assert fresh["session_id"] != session["session_id"]
        assert fresh["outcome"] == "missing_id"


def test_session_budget_across_turns_and_new_chat():
    with TestClient(create_app(agent=build_agent(ScriptedModel()), tool_limit=2)) as client:
        first = client.post("/chat", json=QUESTION).json()
        assert first["agent_outcome"] == "tool_used"
        assert first["remaining_tool_calls"] == 1
        session = {"session_id": first["session_id"]}
        second = client.post("/chat", json=QUESTION | session).json()
        assert second["remaining_tool_calls"] == 0
        blocked = client.post("/chat", json=QUESTION | session)
        assert blocked.status_code == 429
        assert blocked.json()["outcome"] == "tool_budget_exhausted"
        new = client.post("/chat", json=QUESTION).json()
        assert new["session_id"] != first["session_id"]
        assert new["remaining_tool_calls"] == 1


def test_two_requests_competing_for_final_call_cannot_both_use_it():
    with TestClient(create_app(agent=build_agent(ScriptedModel()), tool_limit=1)) as client:
        session_id = client.post("/chat", json={"message": "Where is it?"}).json()["session_id"]
        barrier = Barrier(2)

        def send():
            barrier.wait(timeout=5)
            return client.post("/chat", json=QUESTION | {"session_id": session_id})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = [job.result(timeout=8) for job in (pool.submit(send), pool.submit(send))]
        assert sorted(response.status_code for response in responses) == [200, 429]
        success = next(response.json() for response in responses if response.status_code == 200)
        assert success["agent_outcome"] == "tool_used"


def test_fallback_charges_at_most_once_when_tool_is_skipped_or_plan_invalid():
    for mode, reason in [("skip", "diagnosis_tool_skipped"), ("invalid", "agent_error")]:
        with TestClient(create_app(agent=build_agent(ScriptedModel(mode=mode)), tool_limit=1)) as client:
            result = client.post("/chat", json=QUESTION).json()
            assert result["agent_outcome"] == "fallback"
            assert result["fallback_reason"] == reason
            assert result["remaining_tool_calls"] == 0
            assert result["bottleneck"] == "missing_documents"


def test_chat_validation_and_helpful_outcomes():
    with TestClient(create_app()) as client:
        assert client.get("/").status_code == 200
        examples = [("Where is it?", "missing_id"),
                    ("Tell me about XND-0001 and XND-0002", "multiple_ids"),
                    ("Where is XND-9999?", "unknown_shipment")]
        for message, outcome in examples:
            response = client.post("/chat", json={"message": message})
            assert response.status_code == 200
            assert response.json()["outcome"] == outcome
            assert response.json()["remaining_tool_calls"] == 10
            assert response.headers["X-Request-ID"] == response.json()["request_id"]
        naive_cutoff = client.post("/chat", json=QUESTION | {"as_of": "2026-12-01T12:00:00"})
        assert naive_cutoff.status_code == 422


def test_swagger_first_chat_example_starts_a_session():
    with TestClient(create_app()) as client:
        chat = client.get("/openapi.json").json()["paths"]["/chat"]["post"]
        examples = chat["requestBody"]["content"]["application/json"]["examples"]
        response = client.post("/chat", json=examples["new_chat"]["value"])
        assert response.status_code == 200
        assert response.json()["remaining_tool_calls"] == 9
        assert "404" in chat["responses"]
        stale = client.post("/chat", json=QUESTION | {"session_id": "a" * 32})
        assert stale.status_code == 404
        assert stale.json()["outcome"] == "unknown_session"


def test_fixture_error_includes_request_id(tmp_path):
    with TestClient(create_app(fixture_dir=tmp_path)) as client:
        response = client.post("/chat", json=QUESTION)
    assert response.status_code == 503
    assert response.headers["X-Request-ID"] == response.json()["request_id"]


def test_provider_bad_request_logs_diagnostics_and_keeps_tracking_reply(caplog):
    class RejectingAgent:
        def invoke(self, *args, **kwargs):
            response = Response(400, request=Request("POST", "https://api.openai.com/v1/responses"),
                                headers={"x-request-id": "req_example"})
            raise BadRequestError(
                "provider message with request details", response=response,
                body={"code": "unsupported_parameter", "param": "example_parameter"},
            )

    with TestClient(create_app(agent=RejectingAgent())) as client:
        response = client.post("/chat", json=QUESTION)
    assert response.status_code == 200
    assert response.json()["agent_outcome"] == "fallback"
    assert "provider_code=unsupported_parameter" in caplog.text
    assert "provider_param=example_parameter" in caplog.text
    assert "provider_request_id=req_example" in caplog.text
    assert "diagnosis_tool_called=False" in caplog.text
    assert "provider message with request details" not in caplog.text


def test_provider_detail_handles_nonstandard_error_bodies_without_logging_secrets():
    message = "Where is XND-0001?"
    body = {"error": {"message": f"Bad input: {message} Authorization: Bearer sk-test-private"}}
    detail = provider_detail(body, message)
    assert detail == "Bad input: [redacted message] Authorization: [redacted credential]"
    assert provider_detail("Bad Request", message) == "Bad Request"
    assert provider_detail("<html>Bad Request</html>", message) == "Provider returned HTML instead of a JSON error."
