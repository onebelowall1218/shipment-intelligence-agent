from _thread import LockType
from dataclasses import dataclass, field
from threading import Lock

from langchain.tools import ToolRuntime, tool

from .diagnosis import Diagnosis, diagnose
from .models import Audience, Rules, Snapshot
from .sessions import SessionBudgets
from .timeline import build_timeline


@dataclass
class RequestContext:
    snapshot: Snapshot
    rules: Rules
    audience: Audience
    budgets: SessionBudgets
    session_id: str
    diagnosis: Diagnosis | None = field(default=None, init=False)
    tool_called: bool = field(default=False, init=False)
    _failure: Exception | None = field(default=None, init=False, repr=False)
    _lock: LockType = field(default_factory=Lock, init=False, repr=False)

    def lookup(self) -> Diagnosis:
        with self._lock:
            if self._failure:
                raise self._failure
            if self.diagnosis is None:
                self.budgets.reserve(self.session_id)
                try:
                    self.diagnosis = diagnose(build_timeline(self.snapshot), self.rules)
                except Exception as error:
                    self._failure = error
                    raise
            return self.diagnosis


@tool
def get_diagnosis(runtime: ToolRuntime[RequestContext]) -> dict:
    """Read the confirmed parcel status, bottleneck, and available actions for this chat."""
    context = runtime.context
    diagnosis = context.lookup()
    context.tool_called = True
    anchor = diagnosis.timeline.stage_anchor
    return {
        "status": anchor.event.milestone if anchor else "unknown",
        "bottleneck": diagnosis.bottleneck,
        "next_milestone": diagnosis.next_stage,
        "promise_status": diagnosis.promise_status,
        "documented_action_available": bool(
            diagnosis.exception and diagnosis.exception.event.action
            and diagnosis.exception.event.owner == context.audience
        ),
        "evidence_refs": [row.ref for row in (
            anchor, diagnosis.exception, *diagnosis.timeline.current_conflict,
        ) if row],
    }
