from collections import Counter
from dataclasses import dataclass

from .models import EventLink, ExceptionOpened, Milestone, Observation, RevisedDelivery, Scan, Snapshot

ROUTE = tuple(Milestone)
RANK = {stage: rank for rank, stage in enumerate(ROUTE)}


@dataclass(frozen=True)
class Timeline:
    snapshot: Snapshot
    observations: tuple[Observation, ...]
    reliable: tuple[Observation, ...]
    stage_anchor: Observation | None
    latest_scan: Observation | None
    gaps: tuple[Milestone, ...]
    open_exceptions: tuple[Observation, ...]
    current_conflict: tuple[Observation, ...]
    revised_delivery: Observation | None


def build_timeline(snapshot: Snapshot) -> Timeline:
    ordered = tuple(sorted(
        (row for row in snapshot.observations if row.available_at <= snapshot.as_of),
        key=lambda row: (row.event.event_at, row.ref),
    ))
    counts = Counter(row.event.key for row in ordered)
    collisions = {row.ref for row in ordered if counts[row.event.key] > 1}
    delivery_refs = {row.ref for row in ordered if isinstance(row.event, Scan) and row.event.milestone == Milestone.DELIVERED}
    disputes = {
        row.ref: row.event.target for row in ordered
        if isinstance(row.event, EventLink) and row.event.kind == "delivery_disputed"
        and row.event.target in delivery_refs and row.ref not in collisions
    }
    unreliable = collisions | set(disputes.values())
    reliable = tuple(row for row in ordered if row.ref not in unreliable)
    anchor, latest, gaps = route_progress(reliable)
    open_exceptions = active_exceptions(reliable, anchor)
    current_conflict = find_current_conflict(ordered, unreliable, disputes, anchor)
    revisions = [row for row in reliable if isinstance(row.event, RevisedDelivery)]
    revision = current_revision(revisions, ordered, collisions)
    return Timeline(snapshot, ordered, reliable, anchor, latest, gaps, open_exceptions, current_conflict, revision)


def route_progress(
    rows: tuple[Observation, ...],
) -> tuple[Observation | None, Observation | None, tuple[Milestone, ...]]:
    anchor = latest = None
    seen = set()
    for row in rows:
        if not isinstance(row.event, Scan):
            continue
        stage = row.event.milestone
        seen.add(stage)
        if anchor is None or RANK[stage] > RANK[anchor.event.milestone]:
            anchor = latest = row
        elif stage == anchor.event.milestone:
            latest = row
    gaps = tuple(stage for stage in ROUTE[:RANK[anchor.event.milestone]] if stage not in seen) if anchor else ()
    return anchor, latest, gaps


def active_exceptions(rows: tuple[Observation, ...], anchor: Observation | None) -> tuple[Observation, ...]:
    if not anchor:
        return ()
    resolved = {row.event.target for row in rows if isinstance(row.event, EventLink) and row.event.kind == "exception_resolved"}
    return tuple(
        row for row in rows if isinstance(row.event, ExceptionOpened)
        and row.event.stage == anchor.event.milestone and row.ref not in resolved
    )


def find_current_conflict(
    rows: tuple[Observation, ...], unreliable: set[str], disputes: dict[str, str], anchor: Observation | None,
) -> tuple[Observation, ...]:
    current_rank = RANK[anchor.event.milestone] if anchor else -1
    affected = {
        row.ref for row in rows if row.ref in unreliable and (
            isinstance(row.event, Scan) and RANK[row.event.milestone] >= current_rank
            or isinstance(row.event, ExceptionOpened) and RANK[row.event.stage] == current_rank
        )
    }
    affected.update(ref for ref, target in disputes.items() if target in affected)
    keys = {row.event.key for row in rows if row.ref in affected}
    return tuple(row for row in rows if row.event.key in keys)


def current_revision(
    revisions: list[Observation], ordered: tuple[Observation, ...], collisions: set[str],
) -> Observation | None:
    if not revisions:
        return None
    newest = revisions[-1]
    if any(
        row.event.event_at >= newest.event.event_at and isinstance(row.event, RevisedDelivery)
        and (row.ref in collisions or row.event.delivery_date != newest.event.delivery_date)
        for row in ordered
    ):
        return None
    return newest
