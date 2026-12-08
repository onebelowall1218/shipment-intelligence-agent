from datetime import datetime, timedelta

from shipment_agent.diagnosis import diagnose
from shipment_agent.fixtures import load_fixtures
from shipment_agent.models import Milestone
from shipment_agent.replies import render_reply
from shipment_agent.store import EventStore
from shipment_agent.timeline import build_timeline


def get_diagnosis(shipment_id, cutoff=None):
    data = load_fixtures()
    snapshot = EventStore(data).snapshot(shipment_id, lambda: cutoff or data.rules.demo_as_of)
    return diagnose(build_timeline(snapshot), data.rules)


def test_older_late_scan_fills_gap_without_regressing_progress():
    diagnosis = get_diagnosis("XND-0015")
    assert diagnosis.timeline.stage_anchor.event.milestone == Milestone.OUT_FOR_DELIVERY
    assert Milestone.LAST_MILE_TRANSIT not in diagnosis.timeline.gaps


def test_same_key_conflict_is_as_of_and_both_versions_are_cited():
    cutoff = datetime.fromisoformat("2026-12-01T08:00:00+00:00")
    before = get_diagnosis("XND-0016", cutoff - timedelta(seconds=1))
    at = get_diagnosis("XND-0016", cutoff)
    assert before.timeline.stage_anchor.event.milestone == Milestone.LAST_MILE_TRANSIT
    assert at.timeline.stage_anchor.event.milestone == Milestone.CARRIER_HANDOVER
    assert at.bottleneck == "conflicting_reports"
    delay = next(claim for claim in render_reply(at, "consumer").claims if claim.kind == "delay")
    assert delay.evidence.event_refs == (
        "ups:XND-0016:last_mile_transit:v1", "ups:XND-0016:last_mile_transit:v2",
    )


def test_later_confirmed_progress_closes_missed_connection():
    diagnosis = get_diagnosis("XND-0018")
    assert diagnosis.bottleneck == "on_track"
    assert not diagnosis.timeline.open_exceptions


def test_promise_at_exact_destination_midnight():
    midnight = datetime.fromisoformat("2026-12-01T08:00:00+00:00")
    before = get_diagnosis("XND-0011", midnight - timedelta(seconds=1))
    at = get_diagnosis("XND-0011", midnight)
    assert before.promise_status != "promise_passed_unconfirmed"
    assert at.promise_status == "promise_passed_unconfirmed"


def test_invalid_fixture_row_does_not_create_a_confirmed_milestone():
    diagnosis = get_diagnosis("XND-0019")
    assert diagnosis.timeline.stage_anchor is None
    assert "Some tracking reports could not be verified" in render_reply(diagnosis, "consumer").text
