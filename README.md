# Xindus shipment tracking

A local WhatsApp-style demo for India-to-US shipments. It shows the last confirmed update, the supported reason for a delay, and a useful next action for the consumer, seller, or carrier partner.

## Run locally

Use Python 3.12 and run the setup commands once from the project folder.

### macOS

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### Start the demo

For live replies, copy `.env.example` to `.env` and fill in `OPENAI_API_KEY` with your [OpenAI API key](https://platform.openai.com/api-keys). An empty or missing key uses template replies. The app reads `.env` at startup, so restart after editing it.

From the project folder with the virtual environment active, run:

```sh
uvicorn shipment_agent.api:app
```

Open the [chat](http://127.0.0.1:8000/) or [Swagger](http://127.0.0.1:8000/docs). The startup warning for `XND-0019` is expected because the fixture intentionally includes a malformed event. The default demo cutoff is **Dec 1, 2026, 12:00 UTC**. Use **As of (UTC)** to replay another point in the shipment history.

Try **“Why is XND-0005 held?”** followed by **“What should I do next?”**. The second question uses the same shipment. Mention a different valid shipment ID to switch. Reloading the same tab restores the transcript and its evidence. **New chat** clears that conversation and gives you a fresh tool budget. After a server restart, use **New chat** to start a fresh session.

## HTTP API

See [Swagger UI](http://127.0.0.1:8000/docs) or the [OpenAPI schema](http://127.0.0.1:8000/openapi.json) while the server is running.

### `POST /chat`

| JSON field | Type | Meaning |
| --- | --- | --- |
| `message` | string, required | Include one Xindus shipment ID to select a shipment. Follow-ups can omit it. |
| `audience` | string | `consumer` (default), `seller`, or `partner`. |
| `as_of` | string, optional | ISO 8601 timestamp with a UTC offset, e.g. `2026-12-01T12:30:00Z`. Omit it for the fixture cutoff. Accepted in demo clock mode. |
| `session_id` | string, optional | Omit it on the first request. Copy the ID from a successful response into follow-up requests to retain the selected shipment and tool budget. |

**macOS**

```sh
curl -sS http://127.0.0.1:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"Why has XND-0007 stopped moving?","audience":"consumer"}'
```

**Windows PowerShell**

```powershell
'{"message":"Why has XND-0007 stopped moving?","audience":"consumer"}' |
  curl.exe -sS http://127.0.0.1:8000/chat -H 'Content-Type: application/json' --data-binary '@-'
```

A successful response includes the request and session IDs, `outcome`, `as_of`, `bottleneck`, `agent_outcome`, `fallback_reason`, and `remaining_tool_calls`. The `draft` has `text` and a `claims` array. Each claim has `kind`, `text`, and `evidence` with event references, rule keys, and any applicable cutoff, snapshot ID, or metadata field.

Example offline response excerpt:

```json
{
  "session_id": "51ff42398b2d4143a0ad80754a126d8d",
  "outcome": "answered",
  "as_of": "2026-12-01T12:00:00+00:00",
  "bottleneck": "scan_gap",
  "agent_outcome": "fallback",
  "fallback_reason": "model_unconfigured",
  "remaining_tool_calls": 9
}
```

In Swagger, use the **Start a new chat using the demo cutoff** example. The ID shown above is illustrative. A fabricated ID or one from before a server restart returns HTTP 404 with `unknown_session`. Clear the field and execute again, or click **New chat** in the UI. HTTP 429 means the session's tool-call budget is exhausted. HTTP 422 means the request is invalid. HTTP 503 means tracking is unavailable.

### `POST /events`

The JSON body requires `source`, `shipment_id`, `event_id`, `event_at` with a UTC offset, and `kind`. A `milestone` event also requires the `milestone` field. Other event variants are listed in [Swagger](http://127.0.0.1:8000/docs). Use an event time at or before the active server cutoff. `?demo_race=true` is for the paired walkthrough requests when the demo flag is enabled.

**macOS**

```sh
curl -sS http://127.0.0.1:8000/events \
  -H 'Content-Type: application/json' \
  -d '{"source":"ups","shipment_id":"XND-0020","event_id":"manual-demo-1","event_at":"2026-12-01T11:56:00Z","kind":"milestone","milestone":"carrier_handover"}'
```

**Windows PowerShell**

```powershell
'{"source":"ups","shipment_id":"XND-0020","event_id":"manual-demo-1","event_at":"2026-12-01T11:56:00Z","kind":"milestone","milestone":"carrier_handover"}' |
  curl.exe -sS http://127.0.0.1:8000/events -H 'Content-Type: application/json' --data-binary '@-'
```

The response includes `request_id`, `outcome` (`accepted`, `duplicate`, or `conflict`), `event_ref`, `received_at`, `available_at`, `worker_id`, and numeric `lock_wait_ms`. Example first submission:

```json
{
  "request_id": "ed3c60c40a4b44c5be72c7b5c094a8e2",
  "outcome": "accepted",
  "event_ref": "ups:XND-0020:manual-demo-1:v1",
  "received_at": "2026-12-01T12:00:00+00:00",
  "available_at": "2026-12-01T12:00:00+00:00",
  "worker_id": 28448,
  "lock_wait_ms": 0.0
}
```

Submit the exact same body again to see `duplicate` with the original event reference and timestamps.

## Walkthrough

| Time | Try | What to look for |
| --- | --- | --- |
| 5 min | Ask about healthy `XND-0001`. | A confirmed scan, an expected next milestone, and inspectable evidence. |
| 10 min | Ask why `XND-0005` is held as each audience. Then ask whether disputed `XND-0008` arrived. | Three useful drafts about the same customs hold. Delivery remains unconfirmed when the sources disagree. |
| 5 min | Ask about `XND-0009` at **12:29 UTC** and again at **12:30 UTC** on Dec 1. | The later answer includes a delayed transit scan, positioned at the time it actually happened. |
| 5 min | Run the duplicate walkthrough with `XND-0020`. | One accepted request, one duplicate, one shared event reference, and observable lock wait. |
| 5 min | Read the pytest JSON report and discuss next steps. | Each case records the reply, evidence, agent outcome, and score. |

Set `XINDUS_DUPLICATE_DEMO=1` in `.env`, then restart the app. Run the duplicate walkthrough from a second terminal with the virtual environment active:

```sh
python -m shipment_agent.demo duplicate
```

The walkthrough sends two concurrent requests with the same event key. Look for one accepted event and one duplicate with the same receipt time and event reference. The new handover becomes visible in the chat for `XND-0020`.

Run `python -m pytest -q` for the offline checks. With a valid API key in `.env`, run `python -m shipment_agent.demo live-smoke` for an unscored live check.

## Optional settings

Add these to `.env` when needed.

| Setting | Effect |
| --- | --- |
| `XINDUS_OFFLINE=1` | Use template replies even when a key is configured. |
| `XINDUS_LIVE_CLOCK=1` | Use the server's current UTC time. The default is the fixture cutoff with an optional per-chat override. |
| `XINDUS_DUPLICATE_DEMO=1` | Enable the two-worker replay. |
| `XINDUS_TOOL_LIMIT` | Tool calls per chat. Defaults to `10`. |
| `XINDUS_MODEL` | Live agent model. Defaults to `gpt-6.2-sol`. |
| `XINDUS_SMOKE_MODEL` | Live smoke-check model. Defaults to `gpt-6-luna`. |
| `XINDUS_DEBUG_OPENAI=1` | Enable the `openai_http` trace with the endpoint and request IDs. |

If a live request falls back to a template, check `agent_outcome` and `fallback_reason` in the response, then find the matching `agent_error` in the server log. Enable the trace when the provider response lacks an error code or request ID.

## How the pieces fit

1. **Fixtures and store** record each observation's event, receipt, and availability time. A chat captures the committed view before the agent runs.
2. **Timeline and diagnosis** reconcile out-of-order evidence, retain conflicts, and apply the timing rules. A carrier label leaves custody unconfirmed. An overdue update leaves the parcel's current physical location unknown.
3. **LangChain and templates** divide the work. The agent calls one read-only tool and chooses what to emphasize. Python renders the facts and attaches evidence for that audience.
4. **Pytest** drives the real tool and renderer with a scripted model. It checks the reply against expected facts and event references. The 15 scored cases write [a JSON report](artifacts/eval-results.json) locally.

The demo uses one process and in-memory state. Restarting the app resets ingested additions and active chat sessions. A production version would first add durable event storage and authenticated shipment access, then use lane and carrier history to calibrate timing.
