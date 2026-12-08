import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from threading import Event, Lock, get_ident
from time import monotonic, sleep
from typing import Callable, Literal

from .fixtures import Dataset
from .models import Clock, Observation, PartnerEvent, Snapshot, utc

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class IngestResult:
    outcome: Literal["accepted", "duplicate", "conflict"]
    observation: Observation
    lock_wait_ms: float


class ReplayGate:
    """Hold just the walkthrough event until a competing worker reaches its lock."""

    def __init__(self) -> None:
        self.contender = Event()

    def pause_before_publish(self) -> None:
        if not self.contender.wait(timeout=5):
            raise TimeoutError("duplicate demo needs a second submission")
        sleep(0.15)


class EventStore:
    def __init__(self, dataset: Dataset) -> None:
        self._shipments = dict(dataset.shipments)
        self._issues = dataset.issues
        self._rows = defaultdict(list)
        self._key_locks = {}
        self._guard = Lock()
        for row in dataset.rows:
            self._publish(row.event, row.received_at, row.available_at)

    def _publish(self, event: PartnerEvent, received: datetime, available: datetime) -> tuple[str, Observation]:
        versions = self._rows[event.key]
        for row in versions:
            if row.event == event:
                return "duplicate", row
        outcome = "conflict" if versions else "accepted"
        row = Observation(event, received, available, len(versions) + 1)
        versions.append(row)
        return outcome, row

    def snapshot(self, shipment_id: str, clock: Clock) -> Snapshot | None:
        with self._guard:
            shipment = self._shipments.get(shipment_id)
            if shipment is None:
                return None
            as_of = utc(clock())
            rows = tuple(row for key, versions in self._rows.items() if key[1] == shipment_id for row in versions)
        issues = tuple(issue for issue in self._issues if issue.shipment_id == shipment_id)
        return Snapshot(shipment, rows, issues, as_of)

    def ingest(
        self, event: PartnerEvent, clock: Clock, request_id: str, *,
        gate: ReplayGate | None = None, before_publish: Callable[[], None] | None = None,
    ) -> IngestResult:
        received = utc(clock())
        if event.shipment_id not in self._shipments:
            raise KeyError(event.shipment_id)
        if event.event_at > received:
            raise ValueError("event time is later than receipt time")
        with self._guard:
            key_lock = self._key_locks.setdefault(event.key, Lock())
        worker = get_ident()
        LOGGER.info("ingest_attempt request_id=%s event_key=%s worker_id=%s", request_id, event.key, worker)
        started = monotonic()
        if not key_lock.acquire(blocking=False):
            if gate:
                gate.contender.set()
            key_lock.acquire()
        waited = (monotonic() - started) * 1000
        try:
            result = self._ingest_locked(event, received, clock, waited, gate, before_publish)
        finally:
            key_lock.release()
        LOGGER.info(
            "ingest_result request_id=%s event_key=%s worker_id=%s outcome=%s lock_wait_ms=%.1f",
            request_id, event.key, worker, result.outcome, result.lock_wait_ms,
        )
        return result

    def _ingest_locked(
        self, event: PartnerEvent, received: datetime, clock: Clock, waited: float,
        gate: ReplayGate | None, before_publish: Callable[[], None] | None,
    ) -> IngestResult:
        with self._guard:
            duplicate = next((row for row in self._rows.get(event.key, ()) if row.event == event), None)
        if duplicate:
            return IngestResult("duplicate", duplicate, waited)
        if gate:
            gate.pause_before_publish()
        if before_publish:
            before_publish()
        with self._guard:
            outcome, row = self._publish(event, received, max(received, utc(clock())))
        return IngestResult(outcome, row, waited)
