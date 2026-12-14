"""Technician-authenticated booking dispatch and defect-type read.

The human-facing counterpart of Operations Dashboard's internal booking routes, and the mirror of
app/api/shed_visit.py's existing pattern: the Android app authenticates here with its ordinary
technician JWT (get_current_active_user - the same dependency GET /shed-visits/active uses), and
BL-DCMS relays the request onward to Operations Dashboard over the server-to-server channel,
attaching the internal API key from its OWN environment
(app/services/operations_dashboard_client.py).

The Android app never holds, sends or receives an internal API key or any other service
credential. An X-Internal-API-Key header on a request to these routes is simply ignored: these
routes are gated on the JWT and nothing else, so a caller presenting an internal key instead of a
valid token is rejected exactly like any other unauthenticated caller.

Section routing is deliberately absent from this module and from everything it calls. Which
section a booking goes to is Operations Dashboard's decision alone, made from Loco Master's
equipment mapping; BL-DCMS neither computes it nor overrides it, and only reports the outcome.
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.schemas.booking import (
    BookingCreateRequest,
    BookingCreateResponse,
    BookingDefectTypeResponse,
)
from app.security.dependencies import get_current_active_user
from app.services import booking_equipment_service, booking_service
from app.services.operations_dashboard_client import (
    OperationsDashboardIntegrationError,
    OperationsDashboardRequestRejected,
)

router = APIRouter(tags=["Bookings"])


@router.post("/bookings", response_model=BookingCreateResponse)
def create_booking(
    payload: BookingCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Sends one booking the technician staged while filling a Test Before / Test After checksheet.

    Independently verifies, from BL-DCMS's own stored state and never from the request body: that
    the checksheet exists and is the caller's own; that its status is SUBMITTED, UNDER_REVIEW or
    APPROVED (DRAFT and REJECTED are refused - the backend does not trust the client's ordering);
    that its type may raise bookings at all (Test Before / Test After only - never a Minor
    Inspection checksheet); and that any shed-visit/source/equipment context the client echoed
    agrees with what is stored. The booking target is the Loco Master node the technician chose."""
    return booking_service.create_booking(db, payload, current_user)


@router.get("/booking-defect-types", response_model=list[BookingDefectTypeResponse])
def list_booking_defect_types(
    current_user: User = Depends(get_current_active_user),
):
    """The authoritative active defect types a technician may choose from, fetched live from
    Operations Dashboard server-side. Returns id/code/name only.

    Raises 502 if Dashboard cannot be reached - never an empty list, and never a hardcoded
    fallback. An empty list means Dashboard answered and has no active defect types."""
    try:
        return booking_service.list_booking_defect_types()
    except OperationsDashboardIntegrationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "code": "OPERATIONS_DASHBOARD_UNAVAILABLE",
                "message": "Defect types could not be loaded right now. Please try again.",
            },
        ) from exc


def _cross_family_rejected(exc: OperationsDashboardRequestRejected) -> HTTPException:
    """Loco Master refused the request - in practice a parent_id from another technology's family."""
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={
            "code": "EQUIPMENT_FAMILY_MISMATCH",
            "message": "That equipment does not belong to this locomotive's equipment family.",
        },
    )


def _equipment_unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={
            "code": "OPERATIONS_DASHBOARD_UNAVAILABLE",
            "message": "Equipment could not be loaded right now. Please try again.",
        },
    )


# Booking target selection: the authoritative Loco Master equipment hierarchy, read live through
# Operations Dashboard's internal equipment routes. Technician JWT only; the internal key stays on
# the server. Never BL-DCMS / Minor Inspection equipment.


@router.get("/booking-equipment/families")
def list_booking_equipment_families(current_user: User = Depends(get_current_active_user)):
    """Diagnostic/capability read of every Loco Master family. The booking form never calls this: a
    technician does not choose a technology, it is derived from the locomotive (see below)."""
    try:
        return booking_service.browse_booking_equipment("families", {})
    except OperationsDashboardRequestRejected as exc:
        # Nothing here is family-scoped, so a 4xx can only be a configuration fault; reported as
        # unavailable rather than as something the user did wrong.
        raise _equipment_unavailable(exc) from exc
    except OperationsDashboardIntegrationError as exc:
        raise _equipment_unavailable(exc) from exc


@router.get("/booking-equipment/nodes")
def list_booking_equipment_nodes(
    locomotive_id: int = Query(..., gt=0, description="The checksheet's locomotive; decides the family."),
    parent_id: int | None = Query(default=None, description="Children of this node; roots when omitted."),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """One level of the Loco Master hierarchy for the cascading equipment dropdowns.

    The family comes from the locomotive's own technology, never from the client, and it is applied at
    EVERY level: Loco Master itself refuses a parent_id belonging to another family, so a deeper
    request cannot escape into the wrong technology either."""
    family = booking_equipment_service.family_code_for_locomotive(db, locomotive_id)
    try:
        return booking_service.browse_booking_equipment(
            "nodes", {"family": family, "parent_id": parent_id}
        )
    except OperationsDashboardRequestRejected as exc:
        raise _cross_family_rejected(exc) from exc
    except OperationsDashboardIntegrationError as exc:
        raise _equipment_unavailable(exc) from exc


@router.get("/booking-equipment/nodes/search")
def search_booking_equipment_nodes(
    q: str = Query(..., min_length=2),
    locomotive_id: int = Query(..., gt=0),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Kept as a backend capability (see the phase report): restricted to the locomotive's own family,
    so a search can never surface another technology's equipment."""
    family = booking_equipment_service.family_code_for_locomotive(db, locomotive_id)
    try:
        return booking_service.browse_booking_equipment("search", {"q": q, "family": family})
    except OperationsDashboardRequestRejected as exc:
        raise _cross_family_rejected(exc) from exc
    except OperationsDashboardIntegrationError as exc:
        raise _equipment_unavailable(exc) from exc
