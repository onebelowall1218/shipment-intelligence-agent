import json
import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .models import DataIssue, PartnerEvent, Rules, Shipment, utc

LOGGER = logging.getLogger(__name__)
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
EVENT_ADAPTER = TypeAdapter(PartnerEvent)
TIMESTAMP_ADAPTER = TypeAdapter(datetime)


@dataclass(frozen=True)
class FixtureRow:
    event: PartnerEvent
    received_at: datetime
    available_at: datetime


@dataclass(frozen=True)
class Dataset:
    shipments: dict[str, Shipment]
    rows: tuple[FixtureRow, ...]
    issues: tuple[DataIssue, ...]
    rules: Rules


def load_fixtures(directory: Path = DATA_DIR) -> Dataset:
    rules = Rules.model_validate_json((directory / "rules.json").read_text(encoding="utf-8"))
    payload = json.loads((directory / "shipments.json").read_text(encoding="utf-8"))
    shipments = {}
    rows = []
    issues = []
    for entry in payload:
        shipment = Shipment.model_validate(entry["shipment"])
        if shipment.shipment_id in shipments:
            raise ValueError(f"duplicate fixture shipment {shipment.shipment_id}")
        shipments[shipment.shipment_id] = shipment
        for raw in entry["events"]:
            try:
                rows.append(parse_row(raw, shipment.shipment_id))
            except (KeyError, TypeError, ValueError):
                issues.append(DataIssue(shipment.shipment_id, issue_time(raw, rules.demo_as_of)))
                LOGGER.warning("fixture_event_invalid shipment_id=%s", shipment.shipment_id)
    return Dataset(shipments, tuple(sorted(rows, key=lambda row: row.available_at)), tuple(issues), rules)


def parse_row(raw: dict, shipment_id: str) -> FixtureRow:
    event_data = dict(raw)
    received = utc(TIMESTAMP_ADAPTER.validate_python(event_data.pop("received_at")))
    available = utc(TIMESTAMP_ADAPTER.validate_python(event_data.pop("available_at", received)))
    event = EVENT_ADAPTER.validate_python(event_data)
    if event.shipment_id != shipment_id or not event.event_at <= received <= available:
        raise ValueError("inconsistent fixture envelope")
    return FixtureRow(event, received, available)


def issue_time(raw: object, default: datetime) -> datetime:
    if isinstance(raw, dict):
        try:
            return utc(TIMESTAMP_ADAPTER.validate_python(raw.get("available_at", raw.get("received_at"))))
        except (ValidationError, ValueError):
            pass
    return default
