"""Technician booking dispatch - the BL-DCMS half of Android -> BL-DCMS -> Operations Dashboard.

An Android technician records defects while filling a TB/TA checksheet; those rows are held on the
device (STAGED) and dispatched only once the checksheet itself has been submitted. This module is
what they are dispatched to. Its job is to validate everything BL-DCMS is authoritative about,
derive everything it must not let the client assert, and then hand a clean, already-checked
request to Operations Dashboard over the existing server-to-server channel
(app/services/operations_dashboard_client.py, which attaches the internal API key from this
process's own environment).

============================ WHAT THIS MODULE IS AUTHORITATIVE ABOUT ============================

  * the checksheet exists, and belongs to the calling technician
  * the checksheet's STATUS permits dispatch (see _assert_dispatchable_status)
  * the checksheet's TYPE permits bookings at all (TEST_BEFORE / TEST_AFTER only)
  * the shed visit context (taken from the checksheet's own stored shed_visit_id)
  * the booking source (derived from the checksheet's own workflow_stage_type)
  * the technician's identity (from the JWT)

============================ WHAT THIS MODULE MUST NEVER DO =====================================

  * decide which section a booking routes to. Equipment -> section routing is Operations
    Dashboard's, via Loco Master's mapping data, and is not reimplemented, approximated or
    second-guessed anywhere in this codebase.
  * trust a client-supplied employee identity, shed_visit_id, or booking source over its own
    stored state.
  * hand the Android app an internal API key, or any other service credential, under any
    circumstance.

============================ THE BOOKING TARGET ===================================================

A booking's target is a Loco Master `equipment_nodes.id`, chosen by the technician on the Android
booking form from the authoritative Loco Master hierarchy - the same hierarchy and the same
identifier the Operations Dashboard's Log Book booking form uses (browsed through
GET /booking-equipment/*, which proxies Operations Dashboard's internal equipment routes).

It is NEVER derived from the checksheet's BL-DCMS `equipment` row or from a Minor Inspection
equipment: those describe checksheet applicability, a different identifier space with no
deterministic mapping to Loco Master (re-verified earlier: no shared code column, ambiguous names).
BL-DCMS relays the chosen node unchanged; Operations Dashboard validates that it exists and decides
the section routing.

============================ BOOKING ORIGIN ======================================================

This is the ONLY channel that creates TEST_BEFORE / TEST_AFTER bookings: the source is derived from
the submitted checksheet's own workflow stage, never chosen by the client. Minor Inspection
(SCHEDULE_INSPECTION) checksheets never raise bookings. LOG_BOOK bookings are created on the
Operations Dashboard only, and Operations Dashboard enforces the same rules on its side.
"""

from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.core.logging import get_logger
from app.models.checksheet_header import ChecksheetHeader
from app.models.user import User
from app.schemas.booking import (
    BookingCreateRequest,
    BookingCreateResponse,
    BookingDefectTypeResponse,
)
from app.schemas.checksheet_header import ChecksheetStatus
from app.services import operations_dashboard_client
from app.services.operations_dashboard_client import (
    OperationsDashboardIntegrationError,
    OperationsDashboardRejectedError,
)

logger = get_logger("app.booking")

# A checksheet may be dispatched from once it has left the technician's hands, and stays
# dispatchable as it moves on through review. This covers BOTH the immediate post-submit dispatch
# AND a later retry of a failed row, by which time the checksheet may well have advanced to
# UNDER_REVIEW or APPROVED. DRAFT and REJECTED are refused: a DRAFT checksheet has not been
# submitted at all (the local rows are still the technician's to edit), and a REJECTED one is back
# in the technician's hands for correction.
#
# This gate is enforced HERE, server-side, from the stored status - never inferred from the order
# in which the Android app happens to make its calls. A client that dispatches before submitting,
# by bug or otherwise, is rejected.
DISPATCHABLE_CHECKSHEET_STATUSES = (
    ChecksheetStatus.SUBMITTED.value,
    ChecksheetStatus.UNDER_REVIEW.value,
    ChecksheetStatus.APPROVED.value,
)

# Which checksheet types may raise a booking, and the Operations Dashboard booking_source each
# implies. The technician never chooses this and the client never supplies it.
#
# SCHEDULE_INSPECTION is deliberately ABSENT. It is the Minor workflow's own inspection stage and
# is NOT a Trip Inspection; the two merely read alike. Treating SI as bookable would put defect
# entry on exactly the IA/IB/IC inspection checksheets that must not have it, and matches the
# Android app's own BOOKING_ELIGIBLE_CHECKSHEET_TYPES
# (Android/app/src/main/java/com/checksheet/android/domain/workflow/MinorScheduleWorkflow.kt).
#
# TRIP_INSPECTION / GENERAL_CHECKING are absent for a different reason: Operations Dashboard now
# ACCEPTS them as booking_source values (its migration 005), but BL-DCMS has no TI or GC checksheet
# type to raise one from - checksheet_header.workflow_stage_type is CHECK-constrained to
# TEST_BEFORE/SCHEDULE_INSPECTION/TEST_AFTER. Building that vocabulary is explicitly out of scope
# for this phase, so no entry here fabricates one.
BOOKING_SOURCE_BY_STAGE_TYPE = {
    "TEST_BEFORE": "TEST_BEFORE",
    "TEST_AFTER": "TEST_AFTER",
}


def _error(status_code: int, code: str, message: str, **extra) -> HTTPException:
    """Structured, stable error identifiers. `message` is always safe to show a technician
    verbatim: no stack trace, no upstream internals, no credential, no SQL."""
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message, **extra}
    )


def _get_checksheet_or_404(db: Session, checksheet_id: int) -> ChecksheetHeader:
    checksheet = (
        db.query(ChecksheetHeader).filter(ChecksheetHeader.id == checksheet_id).first()
    )
    if checksheet is None:
        raise _error(
            status.HTTP_404_NOT_FOUND,
            "CHECKSHEET_NOT_FOUND",
            "The checksheet this booking refers to could not be found.",
        )
    return checksheet


def _assert_owned_by(checksheet: ChecksheetHeader, current_user: User) -> None:
    """A technician may dispatch bookings only from a checksheet that is their own.

    Ownership is the checksheet's technician_mobile (how this system identifies the technician who
    filled it - see ChecksheetHeader.technician, which is a mobile-number join, not a user FK), or
    submitted_by for the case where a checksheet was submitted on someone's behalf. Nothing about
    the caller's claimed identity is taken from the request body; it comes from the JWT."""
    owns_by_mobile = (
        checksheet.technician_mobile is not None
        and current_user.mobile is not None
        and checksheet.technician_mobile == current_user.mobile
    )
    owns_by_submission = (
        checksheet.submitted_by is not None and checksheet.submitted_by == current_user.id
    )
    if not (owns_by_mobile or owns_by_submission):
        raise _error(
            status.HTTP_403_FORBIDDEN,
            "CHECKSHEET_NOT_OWNED",
            "This checksheet was not filled by you, so a booking cannot be raised from it.",
        )


def _assert_dispatchable_status(checksheet: ChecksheetHeader) -> None:
    if checksheet.status not in DISPATCHABLE_CHECKSHEET_STATUSES:
        raise _error(
            status.HTTP_409_CONFLICT,
            "CHECKSHEET_NOT_SUBMITTED",
            "This checksheet has not been submitted, so its bookings cannot be sent yet. "
            "They remain saved on your device.",
            checksheet_status=checksheet.status,
        )


def _resolve_shed_visit_id(checksheet: ChecksheetHeader, claimed: Optional[int]) -> int:
    """The shed visit is the checksheet's own stored shed_visit_id, always. A client-supplied
    value is only ever used to detect disagreement."""
    stored = checksheet.shed_visit_id
    if stored is None:
        raise _error(
            status.HTTP_409_CONFLICT,
            "CHECKSHEET_NOT_INTEGRATED",
            "This checksheet is not linked to a shed visit, so a booking cannot be routed for it.",
        )
    if claimed is not None and claimed != stored:
        raise _error(
            status.HTTP_409_CONFLICT,
            "CHECKSHEET_CONTEXT_MISMATCH",
            "The shed visit sent with this booking does not match the checksheet it was raised from.",
        )
    return stored


def _resolve_booking_source(checksheet: ChecksheetHeader, claimed: Optional[str]) -> str:
    stage_type = checksheet.workflow_stage_type
    source = BOOKING_SOURCE_BY_STAGE_TYPE.get(stage_type) if stage_type else None
    if source is None:
        raise _error(
            status.HTTP_409_CONFLICT,
            "CHECKSHEET_NOT_BOOKABLE",
            "Bookings cannot be raised from this type of checksheet.",
            workflow_stage_type=stage_type,
        )
    if claimed is not None and claimed != source:
        raise _error(
            422,
            "INVALID_BOOKING_SOURCE",
            "The booking source sent with this booking does not match the checksheet it was "
            "raised from.",
        )
    return source


def _assert_equipment_context(checksheet: ChecksheetHeader, claimed: Optional[int]) -> None:
    """A client-supplied BL-DCMS equipment id is only accepted if it matches the checksheet's own.
    It is never used to identify equipment to Operations Dashboard - it is a different identifier
    space entirely (see the module docstring)."""
    if claimed is not None and claimed != checksheet.equipment_id:
        raise _error(
            status.HTTP_409_CONFLICT,
            "CHECKSHEET_CONTEXT_MISMATCH",
            "The equipment sent with this booking does not match the checksheet it was raised from.",
        )


def _resolve_equipment_node_id(payload: BookingCreateRequest) -> int:
    """The Loco Master node the technician selected - see the module docstring's BOOKING TARGET
    section. Relayed unchanged; never replaced by, or compared with, BL-DCMS's own equipment id."""
    return payload.equipment_node_id


def _translate_dashboard_rejection(exc: OperationsDashboardRejectedError) -> HTTPException:
    """Turns Operations Dashboard's own structured refusal into a BL-DCMS error a technician can
    read. Dashboard's error CODE is preserved where it is meaningful to the technician, so the
    Android app can react to a stable identifier; Dashboard's raw message, field names and any
    other internals are NOT relayed."""
    known_messages = {
        "NO_SECTION_MAPPING": (
            "This equipment is not mapped to any section, so the booking cannot be routed. "
            "Please report this to your supervisor.",
            status.HTTP_409_CONFLICT,
        ),
        "IDEMPOTENCY_CONFLICT": (
            "This booking was already sent with different details. It has not been changed.",
            status.HTTP_409_CONFLICT,
        ),
        "VISIT_CLOSED": (
            "This locomotive has already left the shed, so no further bookings can be added.",
            status.HTTP_409_CONFLICT,
        ),
        "EQUIPMENT_NOT_FOUND": (
            "The equipment for this booking could not be found.",
            422,
        ),
        "UNKNOWN_DEFECT_TYPE": (
            "The selected defect type is no longer available. Please choose another.",
            422,
        ),
        "BOOKING_ORIGIN_NOT_ALLOWED": (
            "Bookings cannot be raised from this type of checksheet.",
            409,
        ),
        "CHECKSHEET_LINK_REQUIRED": (
            "This booking is not linked to its checksheet, so it cannot be sent.",
            409,
        ),
        "EQUIPMENT_FAMILY_MISMATCH": (
            "That equipment does not belong to this locomotive's equipment family. "
            "Please choose the equipment again.",
            422,
        ),
        "STAGE_NOT_ON_VISIT": (
            "This shed visit has no matching Test Before / Test After stage for this booking.",
            409,
        ),
    }
    code = exc.code
    if code in known_messages:
        message, http_status = known_messages[code]
        return _error(http_status, code, message)

    # An unrecognised refusal is reported as a refusal, not as an outage - it is not retryable and
    # must not be presented as though it were. No upstream detail is echoed.
    return _error(
        status.HTTP_502_BAD_GATEWAY,
        "OPERATIONS_DASHBOARD_REJECTED",
        "The Operations Dashboard did not accept this booking. It is still saved on your device.",
    )


def create_booking(
    db: Session, payload: BookingCreateRequest, current_user: User
) -> BookingCreateResponse:
    checksheet = _get_checksheet_or_404(db, payload.checksheet_id)
    _assert_owned_by(checksheet, current_user)
    _assert_dispatchable_status(checksheet)

    shed_visit_id = _resolve_shed_visit_id(checksheet, payload.shed_visit_id)
    booking_source = _resolve_booking_source(checksheet, payload.booking_source)
    _assert_equipment_context(checksheet, payload.bldcms_equipment_id)

    equipment_node_id = _resolve_equipment_node_id(payload)

    request_body = {
        "client_booking_id": payload.client_booking_id,
        "shed_visit_id": shed_visit_id,
        "equipment_node_id": equipment_node_id,
        "booking_source": booking_source,
        "defect_type_id": payload.defect_type_id,
        "description": payload.remarks,
        "checksheet_id": checksheet.id,
        # Identity taken from the authenticated user, never from the request body.
        "technician_employee_id": current_user.employee_id,
    }

    try:
        result = operations_dashboard_client.create_booking(request_body)
    except OperationsDashboardRejectedError as exc:
        raise _translate_dashboard_rejection(exc) from exc
    except OperationsDashboardIntegrationError as exc:
        raise _error(
            status.HTTP_502_BAD_GATEWAY,
            "OPERATIONS_DASHBOARD_UNAVAILABLE",
            "The Operations Dashboard could not be reached. This booking is still saved on your "
            "device and can be sent again.",
        ) from exc

    try:
        return BookingCreateResponse(
            client_booking_id=payload.client_booking_id,
            booking_id=result["booking_id"],
            status=result["status"],
            booking_source=result["booking_source"],
            section_codes=list(result.get("section_codes") or []),
            created=bool(result.get("created", True)),
        )
    except (KeyError, TypeError) as exc:
        raise _error(
            status.HTTP_502_BAD_GATEWAY,
            "OPERATIONS_DASHBOARD_UNAVAILABLE",
            "The Operations Dashboard returned an unexpected response. This booking is still "
            "saved on your device and can be sent again.",
        ) from exc


def list_booking_defect_types() -> list[BookingDefectTypeResponse]:
    """Technician-safe read proxy over Operations Dashboard's authoritative active defect types.

    Operations Dashboard's own human-facing GET /api/booking-defect-types requires Dashboard
    access, which technicians do not have and must not be given; and BL-DCMS holds no local copy
    of that vocabulary. So this fetches it server-side over the internal channel and returns only
    id/code/name. Never falls back to a cached or hardcoded list - an unreachable Dashboard is
    reported as such, so a technician is never shown a stale set of choices as if it were current."""
    raw = operations_dashboard_client.fetch_booking_defect_types()
    results: list[BookingDefectTypeResponse] = []
    for item in raw:
        try:
            results.append(
                BookingDefectTypeResponse(id=item["id"], code=item["code"], name=item["name"])
            )
        except (KeyError, TypeError) as exc:
            raise OperationsDashboardIntegrationError(
                "Operations Dashboard returned an unexpected booking defect type shape."
            ) from exc
    return results


def browse_booking_equipment(kind: str, params: dict) -> list[dict]:
    """Technician-safe read of the Loco Master equipment hierarchy for choosing a booking target:
    `families`, `nodes` (children of a parent within a family) or `search`. Live, never cached or
    hardcoded; an unreachable Dashboard raises rather than returning an empty tree."""
    path = {
        "families": "/api/internal/equipment/families",
        "nodes": "/api/internal/equipment/nodes",
        "search": "/api/internal/equipment/nodes/search",
    }[kind]
    return operations_dashboard_client.fetch_internal_list(path, params, action=f"DASHBOARD_EQUIPMENT_{kind.upper()}")
