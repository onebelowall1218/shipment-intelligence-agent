import json

from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Response
from pydantic import SecretStr

from shipment_agent import agent
from shipment_agent.api import create_app
from shipment_agent.config import Settings


def test_openai_adapter_completes_a_real_responses_tool_round_trip(monkeypatch, caplog):
    payloads = []
    client_request_ids = []
    model_id = Settings().model

    def respond(request):
        assert request.url.host == "api.openai.com"
        assert request.url.path == "/v1/responses"
        assert request.headers["authorization"] == "Bearer test-only"
        client_request_ids.append(request.headers["x-client-request-id"])
        payload = json.loads(request.content)
        payloads.append(payload)
        first_call = len(payloads) == 1
        return Response(200, json={
            "id": f"resp_test{len(payloads)}", "object": "response",
            "created_at": 1764585600, "status": "completed", "model": model_id,
            "output": [{
                "type": "function_call", "id": f"fc_test{len(payloads)}",
                "call_id": "call_diagnosis" if first_call else "call_plan",
                "name": "get_diagnosis" if first_call else "ResponsePlan",
                "arguments": "{}" if first_call else '{"focus":"status"}',
                "status": "completed",
            }],
        })

    monkeypatch.setenv("OPENAI_BASE_URL", "https://wrong.example/v1")
    monkeypatch.setenv("OPENAI_API_BASE", "https://also-wrong.example/v1")
    with Client(transport=MockTransport(respond)) as transport:
        def traced_client(*, event_hooks):
            transport.event_hooks = event_hooks
            return transport

        monkeypatch.setattr(agent, "DefaultHttpx2Client", traced_client)
        model = agent.openai_model(model_id, api_key=SecretStr("test-only"), debug=True)
        with TestClient(create_app(agent=agent.build_agent(model))) as client:
            reply = client.post("/chat", json={"message": "Where is XND-0001?"}).json()

    assert reply["agent_outcome"] == "tool_used"
    assert reply["bottleneck"] == "on_track"
    assert len(payloads) == 2
    assert len(set(client_request_ids)) == 2
    assert "openai_http client_request_id=" in caplog.text
    assert "test-only" not in caplog.text
    assert "Where is XND-0001?" not in caplog.text
    assert {item["name"] for item in payloads[0]["tools"]} == {"ResponsePlan", "get_diagnosis"}
    assert any(
        item["type"] == "function_call_output" and item["call_id"] == "call_diagnosis"
        for item in payloads[1]["input"]
    )
