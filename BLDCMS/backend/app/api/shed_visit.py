"""Human-authenticated read of Operations Dashboard's active shed visits - BL-DCMS Integration
Phase 5B.4C. This is the human-facing counterpart of app/api/integration.py (which is
service-authenticated, X-Internal-API-Key, for Operations Dashboard calling INTO BL-DCMS): here
BL-DCMS is the caller, relaying a synchronous human request through to Dashboard's own internal
GET /api/internal/shed-visits/active (see app/services/operations_dashboard_client.py) and
enriching the result with BL-DCMS's own locomotive lookup (see app/services/shed_visit_service.py).

Any authenticated, active user may call this - "active shed locomotives" is common operational
context, not section-scoped data (no existing evidence elsewhere in this codebase that shed-visit
data is technician-section-scoped; contrast app/services/locomotive_service.py's
supervisor_section_id scoping, which applies to a locomotive's *checksheet history*, not to shed
presence).
"""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.schemas.checksheet_work import ChecksheetWorkResponse
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.security.dependencies import get_current_active_user
from app.services.checksheet_work_service import (
    ShedVisitNotFoundError,
    TechnicianNotSectionedError,
    get_checksheet_work,
)
from app.services.major_checksheet_work_service import (
    FROZEN_MAJOR_PACKAGE_INCONSISTENT,
    FrozenMajorPackageInconsistentError,
)
from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
from app.services.shed_visit_service import list_active_shed_visits

router = APIRouter(
    prefix="/shed-visits",
    tags=["Shed Visits"],
)


@router.get("/active", response_model=list[ActiveShedVisitResponse])
def get_active_shed_visits(
    schedule_family: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Returns Operations Dashboard's currently active shed visits, enriched with BL-DCMS's own
    locomotive_type/technology where a matching local Locomotive record exists. If Operations
    Dashboard is unreachable, times out, or returns an error/malformed response, this raises a
    502 - it never falls back to an empty list, "all locomotives", or an inference from local
    checksheet data (an empty list is reserved for the legitimate "Dashboard reached
    successfully, zero visits active" outcome)."""
    try:
        return list_active_shed_visits(db, schedule_family=schedule_family)
    except OperationsDashboardIntegrationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not retrieve active shed visits from Operations Dashboard.",
        ) from exc


@router.get("/{shed_visit_id}/checksheet-work", response_model=ChecksheetWorkResponse)
def get_checksheet_work_for_visit(
    shed_visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """The technician work-queue for one active shed visit: what the CALLING technician (derived
    from their JWT, never a client-supplied user/section parameter) is authorized and expected to
    fill, server-derived per the PERFORMA/EQUIPMENT ownership rules and the Test-After unlock rule
    - see app/services/checksheet_work_service.py. Android renders this; it never re-derives
    ownership or Test-After eligibility itself."""
    try:
        return get_checksheet_work(db, shed_visit_id, current_user)
    except OperationsDashboardIntegrationError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not retrieve active shed visits from Operations Dashboard.",
        ) from exc
    except FrozenMajorPackageInconsistentError as exc:
        # M4-HR split: a frozen Major package BL cannot honour is reported, never replaced by live work.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": FROZEN_MAJOR_PACKAGE_INCONSISTENT, "message": str(exc)},
        ) from exc
    except ShedVisitNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except TechnicianNotSectionedError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
