"""Service layer for GET /shed-visits/active (app/api/shed_visit.py) - BL-DCMS Integration Phase
5B.4C. Fetches active shed visits from Operations Dashboard (via
app/services/operations_dashboard_client.fetch_active_shed_visits, which raises
OperationsDashboardIntegrationError rather than returning an empty/falsy result on failure - see
that module) and enriches each with BL-DCMS's own authoritative locomotive lookup.
"""

from typing import Optional

from sqlalchemy.orm import Session

from app.models.locomotive import Locomotive
from app.schemas.shed_visit import ActiveShedVisitResponse
from app.services import operations_dashboard_client


def list_active_shed_visits(
    db: Session, schedule_family: Optional[str] = None
) -> list[ActiveShedVisitResponse]:
    """Raises OperationsDashboardIntegrationError (propagated straight from the client, not
    caught here) when Dashboard is unreachable/erroring/malformed - the API layer is responsible
    for turning that into a 502/503, never into an empty list (an empty list is a legitimate,
    distinct outcome: "Dashboard reached successfully, zero visits currently active")."""
    raw_visits = operations_dashboard_client.fetch_active_shed_visits(schedule_family=schedule_family)

    # Dashboard's own /api/internal/shed-visits/active already accepts schedule_family and
    # filters server-side (see that endpoint's docstring), so the client above already passed it
    # through. This local filter is kept as a defensive backstop only - harmless/no-op against a
    # Dashboard response that already honored the filter, but keeps this endpoint's contract
    # ("schedule_family, if given, is honored") true even against a hypothetical Dashboard
    # deployment/version that ignored the query param and returned everything.
    if schedule_family:
        raw_visits = [v for v in raw_visits if v.get("schedule_family") == schedule_family]

    loco_numbers = {v.get("loco_number") for v in raw_visits if v.get("loco_number")}
    locomotives_by_number: dict[str, Locomotive] = {}
    if loco_numbers:
        rows = (
            db.query(Locomotive)
            .filter(Locomotive.loco_number.in_(loco_numbers))
            .all()
        )
        locomotives_by_number = {loco.loco_number: loco for loco in rows}

    results: list[ActiveShedVisitResponse] = []
    for visit in raw_visits:
        loco = locomotives_by_number.get(visit.get("loco_number"))
        results.append(
            ActiveShedVisitResponse(
                shed_visit_id=visit["shed_visit_id"],
                loco_number=visit["loco_number"],
                schedule_family=visit.get("schedule_family"),
                schedule_variant=visit.get("schedule_variant"),
                status=visit["status"],
                arrival_at=visit["arrival_at"],
                test_before_status=visit.get("test_before_status"),
                test_before_skipped=visit.get("test_before_skipped"),
                test_before_legacy_waived=visit.get("test_before_legacy_waived"),
                inspection_completed=visit.get("inspection_completed"),
                inspection_completed_at=visit.get("inspection_completed_at"),
                locomotive_type=loco.loco_model if loco else None,
                technology=loco.technology if loco else None,
            )
        )
    return results
