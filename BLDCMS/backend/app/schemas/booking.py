"""Technician-facing booking contract - POST /bookings and GET /booking-defect-types
(app/api/booking.py).

This is what the Android app sends and receives. It carries NO internal API key and no service
credential of any kind: the Android app authenticates with its ordinary technician JWT and nothing
else, and BL-DCMS attaches the Operations Dashboard internal key server-side, from its own
environment, where the client can never see it (app/services/operations_dashboard_client.py).

What the request deliberately does NOT carry, because BL-DCMS derives it from its own
authoritative stored state rather than trusting the client:

  * the technician's identity              - derived from the JWT (get_current_active_user)
  * shed_visit_id                          - derived from checksheet_header.shed_visit_id
  * booking_source                         - derived from checksheet_header.workflow_stage_type
  * the section(s) the booking routes to   - never decided here at all; Operations Dashboard owns
                                             equipment -> section routing exclusively

A client MAY echo shed_visit_id and booking_source back for its own sanity; when it does, they are
compared against the stored values and a mismatch is REJECTED (CHECKSHEET_CONTEXT_MISMATCH /
INVALID_BOOKING_SOURCE) rather than quietly overridden - a client that disagrees with the server
about which visit a checksheet belongs to has a bug worth surfacing.
"""

from pydantic import BaseModel, Field, field_validator


class BookingCreateRequest(BaseModel):
    # The client's own stable row id, used verbatim as the end-to-end idempotency key (Android's
    # StagedBooking.localBookingId). BL-DCMS never generates or substitutes one: a replacement key
    # would defeat the entire mechanism, since the client's retry would arrive under a new key and
    # create a duplicate booking. Capped at 64 to match the bookings.client_booking_id column
    # Operations Dashboard stores it in, so an over-long value fails here with a clear 422 instead
    # of deep inside another system.
    client_booking_id: str = Field(..., min_length=1, max_length=64)

    # The checksheet this defect was raised while filling. The anchor for every derived and
    # validated field below.
    checksheet_id: int

    # What the technician typed. Becomes the booking's description.
    remarks: str = Field(..., min_length=1)

    defect_type_id: int

    # Optional client echoes, validated against the stored checksheet, never trusted in its place.
    shed_visit_id: int | None = None
    booking_source: str | None = None

    # The booking target: a Loco Master equipment_nodes.id the technician chose from the Loco Master
    # hierarchy (GET /booking-equipment/*) - the same target the Dashboard's Log Book form captures.
    # Operations Dashboard validates that it exists and routes by it.
    equipment_node_id: int = Field(..., gt=0)

    # BL-DCMS's own equipment.id, as it appears on the checksheet. NOT a Loco Master
    # equipment_nodes.id and never usable as one. Accepted for validation against the checksheet's
    # own stored equipment_id only.
    bldcms_equipment_id: int | None = None

    @field_validator("client_booking_id", "remarks")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("must not be blank")
        return stripped

    @field_validator("booking_source")
    @classmethod
    def _blank_source_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class BookingCreateResponse(BaseModel):
    """Deliberately minimal. Everything here is either the client's own key echoed back or a
    non-sensitive fact about the booking that was created. Nothing about Operations Dashboard's
    internals, no section-routing rationale, no upstream error payloads."""

    client_booking_id: str
    booking_id: int
    status: str
    booking_source: str
    section_codes: list[str]

    # False when this request matched a booking an earlier attempt had already created under the
    # same client_booking_id. The client must treat that as SUCCESS - the earlier attempt did
    # reach the Dashboard, whatever the device observed at the time.
    created: bool


class BookingDefectTypeResponse(BaseModel):
    """Exactly what a technician needs to choose a defect type, and nothing else: no is_active
    flag, no sort_order, no created_at, no internal identifiers beyond the id the booking contract
    itself requires."""

    id: int
    code: str
    name: str
