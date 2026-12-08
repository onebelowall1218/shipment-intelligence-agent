import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock, get_ident
from uuid import uuid4

from fastapi import Body, FastAPI, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import StringConstraints, field_validator
from typing import Annotated

from .agent import configured_agent
from .chat import handle_chat
from .fixtures import DATA_DIR, load_fixtures
from .models import Audience, PartnerEvent, Record, utc
from .sessions import BudgetExhausted, SessionBudgets
from .store import EventStore, ReplayGate

LOGGER = logging.getLogger(__name__)
STATIC = Path(__file__).with_name("static") / "index.html"


class ChatRequest(Record):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    audience: Audience = "consumer"
    as_of: datetime | None = None
    session_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")] | None = None

    @field_validator("as_of")
    @classmethod
    def normalize_cutoff(cls, value: datetime | None) -> datetime | None:
        return utc(value) if value else None


def create_app(
    *, fixture_dir: Path = DATA_DIR, agent=None, use_configured_agent: bool = False,
    tool_limit: int = 10, live_clock: bool = False, duplicate_demo: bool = False,
) -> FastAPI:
    app = FastAPI(title="Xindus shipment tracking")
    try:
        dataset = load_fixtures(fixture_dir)
        store = EventStore(dataset)
    except (OSError, ValueError, TypeError, KeyError) as error:
        LOGGER.error("fixture_load_failed error_type=%s", type(error).__name__)
        dataset = store = None
    budgets = SessionBudgets(tool_limit)
    if use_configured_agent:
        agent = configured_agent()
    replay_gates = {}
    replay_guard = Lock()

    def default_clock() -> datetime:
        return datetime.now(timezone.utc) if live_clock else dataset.rules.demo_as_of

    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        request.state.request_id = uuid4().hex
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, error: RequestValidationError):
        fields = [".".join(map(str, item["loc"])) for item in error.errors()]
        return JSONResponse(
            {"request_id": request.state.request_id, "outcome": "invalid_request", "fields": fields},
            status_code=422,
        )

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(STATIC, media_type="text/html")

    @app.post(
        "/chat",
        responses={
            404: {"description": "Unknown session. Omit session_id to start a new chat."},
            429: {"description": "This chat has reached its tool-call limit."},
            503: {"description": "Tracking is temporarily unavailable."},
        },
    )
    def chat(
        payload: Annotated[ChatRequest, Body(openapi_examples={
            "new_chat": {
                "summary": "Start a new chat using the demo cutoff",
                "value": {"message": "Why hasn't XND-0007 moved?", "audience": "consumer"},
            },
        })],
        request: Request,
    ):
        request_id = request.state.request_id
        if store is None:
            return unavailable(request_id)
        if live_clock and payload.as_of:
            return JSONResponse({"request_id": request_id, "outcome": "demo_cutoff_disabled"}, status_code=422)
        session_id = payload.session_id or budgets.create()
        base = {"request_id": request_id, "session_id": session_id}
        try:
            remaining = budgets.remaining(session_id)
        except KeyError:
            return JSONResponse({**base, "outcome": "unknown_session", "remaining_tool_calls": None,
                                 "message": "Start a new chat to continue."}, status_code=404)
        clock = default_clock if payload.as_of is None else lambda: payload.as_of
        try:
            if remaining == 0:
                raise BudgetExhausted
            result = handle_chat(
                payload.message, payload.audience, clock, request_id, store=store,
                rules=dataset.rules, agent=agent, budgets=budgets, session_id=session_id,
            )
        except BudgetExhausted:
            return JSONResponse({
                **base, "outcome": "tool_budget_exhausted", "remaining_tool_calls": 0,
                "message": "This chat has reached its tool-call limit. Start a new chat to continue.",
            }, status_code=429)
        except Exception as error:
            LOGGER.error("chat_failed request_id=%s error_type=%s", request_id, type(error).__name__)
            return unavailable(request_id, session_id=session_id, remaining_tool_calls=budgets.remaining(session_id))
        return {
            **base, **jsonable_encoder(result),
            "remaining_tool_calls": budgets.remaining(session_id),
        }

    @app.post("/events")
    def ingest(event: PartnerEvent, request: Request, demo_race: bool = Query(False)):
        request_id = request.state.request_id
        if store is None:
            return unavailable(request_id)
        gate = None
        if demo_race:
            if not duplicate_demo:
                return JSONResponse({"request_id": request_id, "outcome": "duplicate_demo_disabled"}, status_code=422)
            with replay_guard:
                gate = replay_gates.setdefault(event.key, ReplayGate())
        try:
            result = store.ingest(event, default_clock, request_id, gate=gate)
        except KeyError:
            return JSONResponse({"request_id": request_id, "outcome": "unknown_shipment"}, status_code=404)
        except ValueError:
            return JSONResponse({"request_id": request_id, "outcome": "invalid_event_time"}, status_code=422)
        except TimeoutError:
            return JSONResponse({"request_id": request_id, "outcome": "duplicate_demo_timed_out"}, status_code=409)
        finally:
            if gate:
                with replay_guard:
                    # A timed-out first request must not leave a stale contender signal behind.
                    if replay_gates.get(event.key) is gate:
                        replay_gates.pop(event.key)
        return {
            "request_id": request_id, "outcome": result.outcome, "event_ref": result.observation.ref,
            "received_at": result.observation.received_at, "available_at": result.observation.available_at,
            "worker_id": get_ident(), "lock_wait_ms": round(result.lock_wait_ms, 2),
        }

    return app


def unavailable(request_id: str, **context) -> JSONResponse:
    return JSONResponse({
        "request_id": request_id, "outcome": "tracking_unavailable",
        "message": "Tracking is temporarily unavailable.", **context,
    }, status_code=503)


app = create_app(
    use_configured_agent=os.getenv("XINDUS_OFFLINE") != "1",
    tool_limit=int(os.getenv("XINDUS_TOOL_LIMIT", "10")),
    live_clock=os.getenv("XINDUS_LIVE_CLOCK") == "1",
    duplicate_demo=os.getenv("XINDUS_DUPLICATE_DEMO") == "1",
)
