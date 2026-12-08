# Xindus shipment tracking

A local WhatsApp-style demo for India-to-US shipments. It shows the last confirmed update, the supported reason for a delay, and a useful next action for the consumer, seller, or carrier partner.

## Run locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from the project folder. `uv sync` creates the project's Python 3.12 environment.

With an active Python 3.12 virtual environment, you can also install with `python -m pip install -r requirements.txt`. Use `python -m uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000` to start the server.

### macOS

```sh
uv sync --locked --python 3.12
export XINDUS_OFFLINE=1 XINDUS_DUPLICATE_DEMO=1
uv run --locked uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000
```

### Windows PowerShell

```powershell
$env:UV_CACHE_DIR = Join-Path $PWD '.uv-cache'
uv sync --locked --python 3.12
$env:XINDUS_OFFLINE = '1'
$env:XINDUS_DUPLICATE_DEMO = '1'
uv run --locked uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000
```

Start Uvicorn once. To try the API directly, open [Swagger](http://127.0.0.1:8000/docs) or send a curl request. The optional [chat page](http://127.0.0.1:8000/) is served by the same process and calls `POST /chat`. Try **Why hasn't XND-0007 moved?** Opening `index.html` directly makes the browser resolve `/chat` as a local file, such as `file:///D:/chat`. Use the localhost URL so requests reach FastAPI.

The startup warning `fixture_event_invalid shipment_id=XND-0019` comes from an intentionally malformed mock event. `Application startup complete` confirms the server started. The demo cutoff is **Dec 1, 2026, 12:00 UTC**. Use **As of (UTC)** to replay another point in the shipment history.

### Live OpenAI agent

A valid **OpenAI API key is required for live model calls**. The offline mode above and deterministic pytest suite run without credentials. Create a key in [OpenAI API keys](https://platform.openai.com/api-keys), then set it in the terminal where you will start Uvicorn. [OpenAI API quickstart](https://developers.openai.com/api/docs/quickstart)

**macOS**

```sh
printf 'OpenAI API key: '
read -r -s OPENAI_API_KEY
printf '\n'
export OPENAI_API_KEY XINDUS_OFFLINE=0
uv run --locked uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000
```

**Windows PowerShell**

```powershell
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'OpenAI API key' -AsSecureString)).Password
$env:XINDUS_OFFLINE = '0'
uv run --locked uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000
```

If you already have a `.env` file, stop the running server before restarting. Use one of the commands below to load the file without older shell overrides. An exported value takes precedence over `--env-file`. Updating the file also leaves an already-running server's configuration in place until restart.

```sh
env -u OPENAI_API_KEY -u XINDUS_OFFLINE -u XINDUS_MODEL -u OPENAI_BASE_URL -u OPENAI_API_BASE \
  uv run --locked --env-file .env uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000
```

```powershell
Remove-Item Env:OPENAI_API_KEY,Env:XINDUS_OFFLINE,Env:XINDUS_MODEL,Env:OPENAI_BASE_URL,Env:OPENAI_API_BASE -ErrorAction SilentlyContinue
uv run --locked --env-file .env uvicorn shipment_agent.api:app --host 127.0.0.1 --port 8000
```

Stop the previous Uvicorn process with **Ctrl+C** before starting it in another mode. The chat shows **Template reply** in offline mode or when the agent falls back. A live smoke check failing with HTTP 401 means the API rejected the configured credential.

An OpenAI HTTP 400 can still produce a successful `/chat` response through the template fallback. Check the `agent_error` log for `provider_detail`, `provider_code`, and `provider_param`. The `diagnosis_tool_called` field tells you whether the failure happened before or after the tool ran.

If those fields are empty, restart with `XINDUS_DEBUG_OPENAI=1` and send one chat message. The `openai_http` line shows the destination host and path, status, response headers selected for diagnosis, and a client request ID. It leaves credentials and message contents out of the trace. The client request ID lets OpenAI support check whether the request reached their API. [OpenAI request debugging](https://developers.openai.com/api/reference/overview#debugging-requests)

### Run settings

| Setting | Effect |
| --- | --- |
| `XINDUS_OFFLINE=1` | Use local template replies. Set `0` with a valid `OPENAI_API_KEY` for the live agent. |
| `XINDUS_LIVE_CLOCK=1` | Use the server's current UTC time. The default is the fixed fixture cutoff, with optional per-chat `as_of`. Clock mode is independent of model mode. |
| `XINDUS_DUPLICATE_DEMO=1` | Enable the explicit two-worker replay. Ordinary event requests use the regular ingestion path. |
| `XINDUS_TOOL_LIMIT` | Tool budget per chat session. Defaults to `10`. **New chat** starts a fresh session and budget. |
| `XINDUS_MODEL` | Live agent model ID. Defaults to `gpt-6.2-sol`. |
| `XINDUS_SMOKE_MODEL` | Model ID for the independent live smoke check. Defaults to `gpt-6-luna`. |

`--host 127.0.0.1` binds the demo locally. `--port 8000` selects the port. If you change it, use that port in the browser, curl commands, and the duplicate demo's `--url` option.

## HTTP API

See [Swagger UI](http://127.0.0.1:8000/docs) or the [OpenAPI schema](http://127.0.0.1:8000/openapi.json) while the server is running.

### `POST /chat`

| JSON field | Type | Meaning |
| --- | --- | --- |
| `message` | string, required | Chat message with one Xindus shipment ID, such as `XND-0007`. |
| `audience` | string | `consumer` (default), `seller`, or `partner`. |
| `as_of` | string, optional | ISO 8601 timestamp with a UTC offset, e.g. `2026-12-01T12:30:00Z`. Omit it for the fixture cutoff. Accepted in demo clock mode. |
| `session_id` | string, optional | Omit it on the first request. Copy the ID from a successful response into follow-up requests to share the tool budget. |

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

Run the duplicate walkthrough from a second terminal while the app is listening:

```powershell
$env:UV_CACHE_DIR = Join-Path $PWD '.uv-cache'
uv run --locked python -m shipment_agent.demo duplicate
```

Ordinary `POST /events` requests submit once. The walkthrough sends two simultaneous requests with the same event key and enables a brief pause under that key's lock. Both responses report the same receipt time and event reference. The new handover becomes visible in the chat for `XND-0020`.

Run `uv run --locked pytest -q` for the offline checks. With a valid API key set, run `uv run --locked python -m shipment_agent.demo live-smoke` for one unscored GPT‑6 Luna check.

## How the pieces fit

1. **Fixtures and store** record each observation's event, receipt, and availability time. A chat captures the committed view before the agent runs.
2. **Timeline and diagnosis** reconcile out-of-order evidence, retain conflicts, and apply the timing rules. A carrier label leaves custody unconfirmed. An overdue update leaves the parcel's current physical location unknown.
3. **LangChain and templates** divide the work. The agent calls one read-only tool and chooses what to emphasize. Python renders the facts and attaches evidence for that audience.
4. **Pytest** drives the real tool and renderer with a scripted model. It checks the reply against expected facts and event references. The 15 scored cases write [a JSON report](artifacts/eval-results.json) locally.

The demo uses one process and in-memory state. Restarting the app resets ingested additions and active chat sessions. A production version would first add durable event storage and authenticated shipment access, then use lane and carrier history to calibrate timing.
