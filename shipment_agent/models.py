from dataclasses import dataclass
from datetime import date, datetime, timezone
from enum import StrEnum
from typing import Annotated, Callable, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

Clock = Callable[[], datetime]
Identifier = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_.-]+$")]
ShipmentId = Annotated[str, StringConstraints(pattern=r"^XND-[0-9]{4}$")]
Audience = Literal["consumer", "seller", "partner"]
Owner = Literal["consumer", "seller", "partner"]


class Milestone(StrEnum):
    PICKUP = "pickup"
    EXPORT_FILED = "export_filed"
    EXPORT_CLEARED = "export_cleared"
    FLIGHT_DEPARTED = "flight_departed"
    US_ARRIVAL = "us_arrival"
    IMPORT_CLEARED = "import_cleared"
    CARRIER_HANDOVER = "carrier_handover"
    LAST_MILE_TRANSIT = "last_mile_transit"
    OUT_FOR_DELIVERY = "out_for_delivery"
    DELIVERED = "delivered"


def utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp requires an explicit UTC offset")
    return value.astimezone(timezone.utc)


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Destination(Record):
    city: str
    timezone: str

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except KeyError as error:
            raise ValueError("unknown IANA time zone") from error
        return value


class Shipment(Record):
    shipment_id: ShipmentId
    seller: str
    customer: str
    destination: Destination
    last_mile_carrier: str
    promised_delivery_date: date


class CarrierReference(Record):
    carrier: str
    tracking_number: str


class Event(Record):
    source: Identifier
    shipment_id: ShipmentId
    event_id: Identifier
    event_at: datetime
    location: str | None = None
    carrier_reference: CarrierReference | None = None

    _utc = field_validator("event_at")(utc)

    @property
    def key(self) -> tuple[str, str, str]:
        return self.source, self.shipment_id, self.event_id


class Scan(Event):
    kind: Literal["milestone"]
    milestone: Milestone


class LabelCreated(Event):
    kind: Literal["label_created"]


class ExceptionOpened(Event):
    kind: Literal["exception_opened"]
    stage: Milestone
    reason: Literal["export_hold", "missed_connection", "duty_due", "missing_documents"]
    action: str | None = None
    owner: Owner | None = None
    channel: str | None = None


class EventLink(Event):
    kind: Literal["exception_resolved", "delivery_disputed"]
    target: str = Field(pattern=r"^[a-zA-Z0-9_.-]+:XND-[0-9]{4}:[a-zA-Z0-9_.-]+:v[1-9][0-9]*$")


class RevisedDelivery(Event):
    kind: Literal["delivery_revised"]
    delivery_date: date


PartnerEvent = Annotated[
    Scan | LabelCreated | ExceptionOpened | EventLink | RevisedDelivery,
    Field(discriminator="kind"),
]


@dataclass(frozen=True)
class Observation:
    event: PartnerEvent
    received_at: datetime
    available_at: datetime
    version: int

    @property
    def ref(self) -> str:
        return ":".join((*self.event.key, f"v{self.version}"))


@dataclass(frozen=True)
class DataIssue:
    shipment_id: str
    available_at: datetime


@dataclass(frozen=True)
class Snapshot:
    shipment: Shipment
    observations: tuple[Observation, ...]
    issues: tuple[DataIssue, ...]
    as_of: datetime


class Rules(Record):
    demo_as_of: datetime
    expected_hours: dict[Milestone, float]
    stale_after_hours: dict[Milestone, float]

    _utc = field_validator("demo_as_of")(utc)

    @field_validator("expected_hours", "stale_after_hours")
    @classmethod
    def check_hours(cls, value: dict[Milestone, float]) -> dict[Milestone, float]:
        if set(value) != set(Milestone) - {Milestone.DELIVERED}:
            raise ValueError("rules must cover every active milestone")
        if any(not 0 < hours < float("inf") for hours in value.values()):
            raise ValueError("rule hours must be positive and finite")
        return value
