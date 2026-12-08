from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .models import ExceptionOpened, LabelCreated, Milestone, Observation, Rules
from .timeline import RANK, ROUTE, Timeline

HOUR = timedelta(hours=1)
PHYSICAL_SCANS = {
    Milestone.PICKUP, Milestone.FLIGHT_DEPARTED, Milestone.US_ARRIVAL,
    Milestone.CARRIER_HANDOVER, Milestone.LAST_MILE_TRANSIT, Milestone.OUT_FOR_DELIVERY,
    Milestone.DELIVERED,
}


@dataclass(frozen=True)
class Evidence:
    event_refs: tuple[str, ...] = ()
    rule_keys: tuple[str, ...] = ()
    as_of: datetime | None = None
    snapshot_id: str | None = None
    metadata: str | None = None


@dataclass(frozen=True)
class Diagnosis:
    timeline: Timeline
    bottleneck: str
    next_stage: Milestone | None
    elapsed_hours: float | None
    overdue_hours: float | None
    stale: bool | None
    promise_status: str
    promise_rule_keys: tuple[str, ...]
    exception: Observation | None
    carrier_reference: Observation | None
    label: Observation | None

    @property
    def shipment(self):
        return self.timeline.snapshot.shipment

    @property
    def as_of(self) -> datetime:
        return self.timeline.snapshot.as_of

    def evidence(self, *rows: Observation, rules: tuple[str, ...] = (), absence: bool = False,
                 metadata: str | None = None) -> Evidence:
        return Evidence(
            tuple(dict.fromkeys(row.ref for row in rows)), rules,
            self.as_of if rules or absence else None,
            self.shipment.shipment_id if absence else None, metadata,
        )


def diagnose(timeline: Timeline, rules: Rules) -> Diagnosis:
    snapshot = timeline.snapshot
    anchor = timeline.stage_anchor
    latest = timeline.latest_scan
    stage = anchor.event.milestone if anchor else None
    active = stage is not None and stage != Milestone.DELIVERED
    next_stage = ROUTE[RANK[stage] + 1] if active else None
    elapsed = (snapshot.as_of - anchor.event.event_at) / HOUR if active else None
    overdue = max(0, elapsed - rules.expected_hours[stage]) if active else None
    stale = (snapshot.as_of - latest.event.event_at) / HOUR >= rules.stale_after_hours[stage] if active else None
    exceptions = timeline.open_exceptions
    exception = exceptions[-1] if exceptions and len({row.event.reason for row in exceptions}) == 1 else None
    label = next((row for row in reversed(timeline.reliable) if isinstance(row.event, LabelCreated)), None)
    carrier_reference = next((
        row for row in reversed(timeline.reliable) if row.event.carrier_reference
        and row.event.carrier_reference.carrier == snapshot.shipment.last_mile_carrier
    ), None)
    bottleneck = classify(timeline, stage, exception, overdue, stale, label)
    promise, promise_rules = assess_promise(timeline, rules, stage, elapsed)
    return Diagnosis(timeline, bottleneck, next_stage, elapsed, overdue, stale, promise, promise_rules,
                     exception, carrier_reference, label)


def classify(timeline, stage, exception, overdue, stale, label) -> str:
    if timeline.current_conflict:
        return "conflicting_reports"
    if stage == Milestone.DELIVERED:
        return "delivered"
    if exception:
        return exception.event.reason
    if timeline.open_exceptions:
        return "unclear_exception"
    if label and (stage is None or RANK[stage] < RANK[Milestone.CARRIER_HANDOVER]):
        return "handover_unconfirmed"
    if stage is None:
        return "unknown"
    if overdue or stale:
        return "scan_gap"
    return "on_track"


def assess_promise(timeline, rules, stage, elapsed) -> tuple[str, tuple[str, ...]]:
    snapshot = timeline.snapshot
    deadline = datetime.combine(
        snapshot.shipment.promised_delivery_date + timedelta(days=1), time.min,
        ZoneInfo(snapshot.shipment.destination.timezone),
    )
    if stage == Milestone.DELIVERED and not timeline.current_conflict:
        delivered_at = timeline.stage_anchor.event.event_at
        return ("delivered_on_time" if delivered_at < deadline else "delivered_late"), ()
    if snapshot.as_of >= deadline:
        return "promise_passed_unconfirmed", ()
    if timeline.current_conflict:
        return "unknown", ()
    if timeline.open_exceptions:
        return "at_risk", ()
    if stage is None or elapsed is None:
        return "unknown", ()
    later = ROUTE[RANK[stage] + 1:-1]
    remaining = max(0, rules.expected_hours[stage] - elapsed) + sum(rules.expected_hours[item] for item in later)
    keys = tuple(f"expected_hours.{item}" for item in (stage, *later))
    return ("at_risk" if snapshot.as_of + remaining * HOUR >= deadline else "within_expected_time"), keys
