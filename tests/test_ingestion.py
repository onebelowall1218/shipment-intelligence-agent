from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from fastapi.testclient import TestClient

from shipment_agent.api import create_app
from shipment_agent.fixtures import EVENT_ADAPTER, load_fixtures
from shipment_agent.store import EventStore


@pytest.fixture
def shipment_event():
    cutoff = load_fixtures().rules.demo_as_of
    return EVENT_ADAPTER.validate_python({
        "shipment_id": "XND-0020", "source": "ups", "event_id": "walkthrough",
        "kind": "milestone", "milestone": "carrier_handover",
        "event_at": cutoff - timedelta(minutes=5),
    })


def test_ordinary_submission_and_later_retry_preserve_original_receipt(shipment_event):
    data = load_fixtures()
    store = EventStore(data)
    cutoff = data.rules.demo_as_of
    first = store.ingest(shipment_event, lambda: cutoff, "first")
    second = store.ingest(shipment_event, lambda: cutoff + timedelta(days=5), "retry")
    assert first.outcome == "accepted"
    assert second.outcome == "duplicate"
    assert first.observation == second.observation
    assert second.observation.received_at == cutoff
    snapshot = store.snapshot(shipment_event.shipment_id, lambda: cutoff)
    assert sum(item.event.key == shipment_event.key for item in snapshot.observations) == 1


def test_two_workers_publish_once_via_http(shipment_event):
    with TestClient(create_app(duplicate_demo=True)) as client, ThreadPoolExecutor(max_workers=2) as pool:
        body = shipment_event.model_dump(mode="json")
        requests = [pool.submit(client.post, "/events?demo_race=true", json=body) for _ in range(2)]
        responses = [job.result(timeout=8) for job in requests]
        rows = [response.json() for response in responses]
        assert all(response.status_code == 200 for response in responses), rows
        assert sorted(row["outcome"] for row in rows) == ["accepted", "duplicate"]
        assert len({row["event_ref"] for row in rows}) == 1
        assert max(row["lock_wait_ms"] for row in rows) >= 100
        retry = client.post("/events", json=body).json()
        assert retry["outcome"] == "duplicate"
        assert retry["received_at"] == rows[0]["received_at"]
        draft = client.post("/chat", json={"message": "Where is XND-0020?"}).json()["draft"]
        assert rows[0]["event_ref"] in draft["claims"][0]["evidence"]["event_refs"]


def test_snapshot_cannot_see_a_write_before_publication(shipment_event):
    data = load_fixtures()
    store = EventStore(data)
    cutoff = lambda: data.rules.demo_as_of
    ready = Event()
    proceed = Event()

    def pause():
        ready.set()
        assert proceed.wait(5)

    with ThreadPoolExecutor(max_workers=1) as pool:
        write = pool.submit(store.ingest, shipment_event, cutoff, "paused", before_publish=pause)
        try:
            assert ready.wait(5)
            before = store.snapshot(shipment_event.shipment_id, cutoff)
            assert all(row.event.key != shipment_event.key for row in before.observations)
        finally:
            proceed.set()
        assert write.result(timeout=5).outcome == "accepted"
    after = store.snapshot(shipment_event.shipment_id, cutoff)
    assert len(after.observations) == len(before.observations) + 1


def test_failed_publication_can_retry_and_changed_payload_is_a_conflict(shipment_event):
    data = load_fixtures()
    store = EventStore(data)
    clock = lambda: data.rules.demo_as_of

    def fail():
        raise RuntimeError("simulated failure")

    with pytest.raises(RuntimeError, match="simulated failure"):
        store.ingest(shipment_event, clock, "failed", before_publish=fail)
    assert store.ingest(shipment_event, clock, "retry").outcome == "accepted"
    changed = shipment_event.model_copy(update={"location": "Newark, NJ"})
    conflict = store.ingest(changed, clock, "changed")
    assert conflict.outcome == "conflict"
    assert conflict.observation.version == 2
    assert store.ingest(changed, clock, "replay").outcome == "duplicate"
