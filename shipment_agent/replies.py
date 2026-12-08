from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from .diagnosis import PHYSICAL_SCANS, Diagnosis, Evidence
from .models import Audience, Milestone

Focus = Literal["status", "delay", "next_action"]
STAGE_TEXT = {
    Milestone.PICKUP: "pickup in India",
    Milestone.EXPORT_FILED: "India export customs filing",
    Milestone.EXPORT_CLEARED: "India export customs clearance",
    Milestone.FLIGHT_DEPARTED: "flight departure",
    Milestone.US_ARRIVAL: "flight arrival in the US",
    Milestone.IMPORT_CLEARED: "US customs clearance",
    Milestone.CARRIER_HANDOVER: "handover to the last-mile carrier",
    Milestone.LAST_MILE_TRANSIT: "last-mile transit",
    Milestone.OUT_FOR_DELIVERY: "out for delivery",
    Milestone.DELIVERED: "delivery",
}
REASON_TEXT = {
    "export_hold": "Tracking shows a reported hold at India customs.",
    "missed_connection": "Tracking shows a reported missed flight connection.",
    "duty_due": "Tracking shows a reported US customs hold pending duty payment.",
    "missing_documents": "Tracking shows a reported US customs hold for missing documents.",
}


@dataclass(frozen=True)
class Claim:
    kind: str
    text: str
    evidence: Evidence


@dataclass(frozen=True)
class Draft:
    text: str
    claims: tuple[Claim, ...]


def render_reply(diagnosis: Diagnosis, audience: Audience, focus: Focus = "status") -> Draft:
    sections = {
        "status": [status_claim(diagnosis)],
        "delay": [delay_claim(diagnosis)],
        "next_action": action_claims(diagnosis, audience),
    }
    order = (focus, *(name for name in sections if name != focus))
    claims = [claim for name in order for claim in sections[name] if claim]
    claims.extend(promise_claims(diagnosis))
    if any(issue.available_at <= diagnosis.as_of for issue in diagnosis.timeline.snapshot.issues):
        claims.append(Claim("data_quality", "Some tracking reports could not be verified.", diagnosis.evidence(absence=True)))
    return Draft(" ".join(claim.text for claim in claims), tuple(claims))


def status_claim(d: Diagnosis) -> Claim:
    latest = d.timeline.latest_scan
    if not latest:
        return Claim("status", "I don't have a confirmed tracking milestone yet.", d.evidence(absence=True))
    event = latest.event
    location = f" in {event.location}" if event.location and event.milestone in PHYSICAL_SCANS else ""
    text = f"Last confirmed update: {STAGE_TEXT[event.milestone]}{location} on {stamp(event.event_at)}."
    return Claim("status", text, d.evidence(latest))


def delay_claim(d: Diagnosis) -> Claim | None:
    anchor = d.timeline.stage_anchor
    latest = d.timeline.latest_scan
    if d.bottleneck == "conflicting_reports":
        disputed_delivery = any(row.event.kind == "delivery_disputed" for row in d.timeline.current_conflict)
        text = "Partner reports disagree about delivery, so I can't confirm it." if disputed_delivery else (
            "Partner reports conflict, so I can't confirm the current status."
        )
        return Claim("delay", text, d.evidence(*d.timeline.current_conflict, absence=True))
    if d.bottleneck in REASON_TEXT:
        return Claim("delay", REASON_TEXT[d.bottleneck], d.evidence(d.exception))
    if d.bottleneck == "unclear_exception":
        return Claim("delay", "The reports give different reasons for this delay.",
                     d.evidence(*d.timeline.open_exceptions, absence=True))
    if d.bottleneck == "handover_unconfirmed":
        return Claim("delay", "A carrier label was created. Physical acceptance is still unconfirmed.",
                     d.evidence(d.label, absence=True))
    if d.bottleneck == "scan_gap":
        stage = anchor.event.milestone
        hours = int((d.as_of - latest.event.event_at).total_seconds() // 3600)
        age = f"{hours // 24} days" if hours >= 48 else ("1 day" if hours >= 24 else f"{hours} hours")
        text = f"There has been no newer confirmed scan for {age}. I can't confirm the parcel's current location or the cause."
        rule_keys = (f"expected_hours.{stage}", f"stale_after_hours.{stage}")
        return Claim("delay", text, d.evidence(anchor, latest, rules=rule_keys, absence=True))
    if d.bottleneck == "unknown":
        return Claim("delay", "The available tracking can't establish the parcel's location or why it hasn't moved.",
                     d.evidence(absence=True))
    return None


def action_claims(d: Diagnosis, audience: Audience) -> list[Claim]:
    anchor = d.timeline.stage_anchor
    if d.bottleneck in {"scan_gap", "handover_unconfirmed", "conflicting_reports"} and audience != "consumer":
        if d.bottleneck == "handover_unconfirmed":
            check = "confirm physical acceptance and share the first parcel scan"
        elif d.bottleneck == "conflicting_reports":
            check = "verify the conflicting reports and share the last physical scan"
        else:
            check = "share the latest physical scan"
        suffix = f" after the confirmed update at {stamp(anchor.event.event_at)}" if anchor else ""
        text = f"Please {check}{suffix}." if audience == "partner" else f"Ask the carrier to {check}{suffix}."
        rows = (anchor,) if anchor else ()
        claims = [Claim("action", text, d.evidence(*rows, absence=True))]
        if audience == "partner" and d.carrier_reference:
            ref = d.carrier_reference.event.carrier_reference
            claims.append(Claim("carrier_reference", f"{ref.carrier} tracking reference: {ref.tracking_number}.",
                                d.evidence(d.carrier_reference)))
        return claims
    if d.exception and d.bottleneck in REASON_TEXT:
        event = d.exception.event
        if event.action and event.owner == audience:
            channel = f" through {event.channel}" if event.channel else ""
            return [Claim("action", f"Requested action: {event.action}{channel}.", d.evidence(d.exception))]
        if audience == "partner":
            check = "confirm receipt of the requested item or clarify what is still needed" if event.action else (
                "confirm what is needed to clear this hold and who should act"
            )
            return [Claim("action", f"Please {check}.", d.evidence(d.exception))]
        if audience == "seller":
            owner = f"The report lists the {event.owner} as responsible." if event.owner else (
                "The report doesn't say who needs to act."
            )
            return [Claim("action", owner, d.evidence(d.exception, absence=not event.owner))]
    if d.next_stage and d.bottleneck != "conflicting_reports":
        text = f"The next expected tracking milestone is {STAGE_TEXT[d.next_stage]}."
        return [Claim("next_stage", text, d.evidence(anchor, rules=(f"route.{anchor.event.milestone}",)))]
    return []


def promise_claims(d: Diagnosis) -> list[Claim]:
    claims = []
    if d.promise_status == "promise_passed_unconfirmed":
        text = f"The original delivery promise of {d.shipment.promised_delivery_date:%b %d, %Y} has passed without confirmed delivery."
        claims.append(Claim("promise", text, d.evidence(
            *d.timeline.current_conflict, absence=True, metadata="promised_delivery_date",
        )))
    elif d.promise_status == "at_risk":
        support = tuple(row for row in (d.timeline.stage_anchor, *d.timeline.open_exceptions) if row)
        claims.append(Claim("promise", "The original delivery promise is at risk.",
                            d.evidence(*support, rules=d.promise_rule_keys, metadata="promised_delivery_date")))
    elif d.promise_status in {"delivered_on_time", "delivered_late"}:
        status = "met" if d.promise_status == "delivered_on_time" else "missed"
        claims.append(Claim("promise", f"The confirmed delivery {status} the original delivery promise.",
                            d.evidence(d.timeline.stage_anchor, metadata="promised_delivery_date")))
    if d.timeline.revised_delivery and d.promise_status not in {"delivered_on_time", "delivered_late"}:
        row = d.timeline.revised_delivery
        claims.append(Claim("revised_date", f"A partner reported a revised delivery date of {row.event.delivery_date:%b %d, %Y}.",
                            d.evidence(row)))
    return claims


def stamp(value: datetime) -> str:
    return f"{value:%b %d, %Y at %H:%M} UTC"
