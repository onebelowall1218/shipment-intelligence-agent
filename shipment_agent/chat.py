import logging
import re
from dataclasses import dataclass
from datetime import datetime

from .agent import run_agent
from .models import Audience, Clock, Rules
from .replies import Draft, render_reply
from .sessions import BudgetExhausted, ChatSessions
from .store import EventStore
from .tools import RequestContext

LOGGER = logging.getLogger(__name__)
SHIPMENT_ID = re.compile(r"(?<![\w-])XND-[0-9]{4}(?![\w-])", re.IGNORECASE)


@dataclass(frozen=True)
class ChatResult:
    outcome: str
    as_of: datetime
    draft: Draft
    bottleneck: str | None = None
    agent_outcome: str | None = None
    fallback_reason: str | None = None


def handle_chat(
    message: str, audience: Audience, clock: Clock, request_id: str, *,
    store: EventStore, rules: Rules, agent, sessions: ChatSessions, session_id: str,
) -> ChatResult:
    ids = {match.upper() for match in SHIPMENT_ID.findall(message)}
    if len(ids) > 1:
        return ChatResult("multiple_ids", clock(), Draft("Please send one shipment ID at a time.", ()))
    explicit_id = next(iter(ids), None)
    shipment_id = explicit_id or sessions.active_shipment(session_id)
    if shipment_id is None:
        return ChatResult("missing_id", clock(), Draft("Please include your Xindus shipment ID, such as XND-0001.", ()))
    snapshot = store.snapshot(shipment_id, clock)
    LOGGER.info("shipment_lookup request_id=%s shipment_id=%s found=%s", request_id, shipment_id, bool(snapshot))
    if snapshot is None:
        return ChatResult("unknown_shipment", clock(), Draft(f"I couldn't find {shipment_id}. Please check the shipment ID.", ()))
    if sessions.remaining(session_id) == 0:
        raise BudgetExhausted
    context = RequestContext(snapshot, rules, audience, sessions, session_id)
    result = run_agent(agent, message, context, request_id)
    diagnosis = context.lookup()
    draft = render_reply(diagnosis, audience, result.focus)
    if explicit_id is not None:
        sessions.select_shipment(session_id, explicit_id)
    LOGGER.info(
        "chat_result request_id=%s shipment_id=%s observations=%s bottleneck=%s agent_outcome=%s fallback_reason=%s",
        request_id, shipment_id, len(diagnosis.timeline.observations), diagnosis.bottleneck,
        result.outcome, result.reason,
    )
    return ChatResult("answered", snapshot.as_of, draft, diagnosis.bottleneck, result.outcome, result.reason)
