"""Shed Visit History for the BL-DCMS Dashboard - one archive, two owners, no copied data.

Operations Dashboard owns shed visits, their timings, bookings and events; BL-DCMS owns checksheets,
signed documents and locomotive models. This module:
  * authenticates the BL-DCMS user and decides their scope HERE (Admin: every section; Supervisor:
    their own section) - the browser never chooses it, and a section filter cannot widen it;
  * relays the visit list and a visit's timings/bookings/events from Operations Dashboard's internal
    history routes, passing that scope;
  * composes the visit's checksheets from BL-DCMS's own tables (no BL-DCMS -> Dashboard -> BL-DCMS
    round trip), in exactly the shape Operations Dashboard's own history page uses, annotated with
    the work package's requirement flags Operations Dashboard supplies.

Signed documents are served by the existing GET /checksheet/{id}/signed-document, which applies
authorize_checksheet_access - the same section rule as everything here.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.models.user import User
from app.security.dependencies import require_supervisor
from app.domain.checksheet_tabs import planning_reader
from app.services import integration_service, operations_dashboard_client, signed_document_service
from app.services.operations_dashboard_client import (
    OperationsDashboardIntegrationError,
    OperationsDashboardRequestRejected,
)

router = APIRouter(prefix="/admin/shed-visit-history", tags=["Shed Visit History"])


def _scope(user: User, section_id: int | None = None) -> int | None:
    # Admin, and (PPIO centralized planning, 2026-11-26) a planning reader - a PPIO Supervisor or
    # Technician - read every section's visit history. A section filter is then a plain filter.
    if user.role == "Admin" or planning_reader(user):
        return None
    if user.section_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your account has no section assigned, so visit history cannot be scoped.",
        )
    if section_id is not None and section_id != user.section_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Supervisors can only filter visit history by their own section.",
        )
    return user.section_id


def _relay(call):
    try:
        return call()
    except OperationsDashboardRequestRejected as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail or str(exc))
    except OperationsDashboardIntegrationError as exc:
        # 502, never an empty 200: an archive that renders a transport failure as "no visits"
        # would tell the shed its history is gone.
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"code": "OPERATIONS_DASHBOARD_UNAVAILABLE",
                    "message": f"Shed visit history could not be loaded: {exc}"},
        )


@router.get("")
def list_shed_visit_history(
    loco_number: str | None = Query(default=None, max_length=20),
    loco_model: str | None = Query(default=None, max_length=40),
    schedule_family: str | None = Query(default=None, max_length=20),
    schedule_variant: str | None = Query(default=None, max_length=30),
    visit_status: str | None = Query(default=None, alias="status", pattern="^(IN_SHED|READY|CLOSED)$"),
    active: bool | None = Query(default=None),
    visit_id: int | None = Query(default=None, gt=0),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    arrived_from: date | None = Query(default=None),
    arrived_to: date | None = Query(default=None),
    departed_from: date | None = Query(default=None),
    departed_to: date | None = Query(default=None),
    departure_source: str | None = Query(default=None, max_length=20),
    section_id: int | None = Query(default=None, gt=0),
    booking_status: str | None = Query(default=None, max_length=20),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    current_user: User = Depends(require_supervisor),
):
    """Every shed visit - active, Ready, closed, administratively reset - newest first, filtered and
    paged by Operations Dashboard."""
    scope = _scope(current_user, section_id)
    params = {
        "loco_number": loco_number, "loco_model": loco_model, "schedule_family": schedule_family,
        "schedule_variant": schedule_variant, "status": visit_status,
        "active": None if active is None else ("true" if active else "false"),
        "visit_id": visit_id, "date_from": date_from, "date_to": date_to,
        "arrived_from": arrived_from, "arrived_to": arrived_to,
        "departed_from": departed_from, "departed_to": departed_to,
        "departure_source": departure_source, "section_id": section_id,
        "booking_status": booking_status, "page": page, "page_size": page_size,
        "scope_section_id": scope,
    }
    params = {k: (v.isoformat() if isinstance(v, date) else v) for k, v in params.items()}
    return _relay(lambda: operations_dashboard_client.fetch_shed_visit_history(params))


@router.get("/loco-models", response_model=list[str])
def list_loco_models(db: Session = Depends(get_db), current_user: User = Depends(require_supervisor)):
    """BL-DCMS owns locomotive models - answered locally."""
    return integration_service.list_locomotive_models(db)


# --------------------------------------------------------------------------- the detail --

def workflow_group(family: str | None, stage: str | None) -> str:
    """Mirror of Operations Dashboard's visit_history_service.workflow_group, so both dashboards
    group identically: Minor by stage, Major as one group, any other family (TI, GC) by name."""
    if family == "MINOR" and stage:
        return stage
    if family == "MAJOR":
        return "MAJOR"
    return family or "UNCLASSIFIED"


def _identity(template_id, stage, section_id, equipment_id, maintenance_type, minor_equipment_id) -> tuple:
    """Mirror of Operations Dashboard's requirement identity (checksheet_requirement_completion_service
    ._identity): a Minor Inspection directory equipment is one requirement whichever performa is
    used; everything else keys on its full template-based identity."""
    if minor_equipment_id is not None:
        return ("MINOR_INSPECTION_EQUIPMENT", stage or None, minor_equipment_id)
    return (template_id, stage or None, section_id, equipment_id, maintenance_type or None, None)


def _checksheets(db: Session, visit_id: int, scope: int | None, flag_entries: list[dict]) -> list[dict]:
    flags = {
        _identity(f.get("template_id"), f.get("workflow_stage_type"), f.get("section_id"),
                  f.get("equipment_id"), f.get("maintenance_type"), f.get("minor_inspection_equipment_id")):
        {"is_required": f.get("is_required"), "is_active": f.get("is_active")}
        for f in flag_entries
    }
    out = []
    for item in integration_service.get_checksheets_for_visit(db, visit_id):
        if scope is not None and item.section_id != scope:
            continue
        signature = item.digital_signature
        out.append({
            "checksheet_id": item.checksheet_id,
            "template_id": item.template_id,
            "template_name": item.template_name,
            "schedule_family": item.schedule_family,
            "workflow_stage_type": item.workflow_stage_type,
            "workflow_group": workflow_group(item.schedule_family, item.workflow_stage_type),
            "section_id": item.section_id,
            "section_name": item.section_name,
            "equipment_label": item.minor_inspection_equipment_label or item.equipment_name,
            "maintenance_type": item.maintenance_type,
            "status": item.status,
            "created_at": item.created_at,
            "created_by_name": item.created_by_name,
            "submitted_at": item.submitted_at,
            "submitted_by_name": item.submitted_by_name,
            "approved_at": item.approved_at,
            "approved_by_name": item.approved_by_name,
            "rejected_at": item.rejected_at,
            "rejected_by_name": item.rejected_by_name,
            "rejection_reason": item.rejection_reason,
            "signed": bool(signature and signature.signed),
            "signed_at": signature.signing_timestamp if signature else None,
            "signed_by_name": item.signed_by_name,
            "signature_verification": signature.verification_status if signature else None,
            "signed_document_available": item.signed_document_available,
            # The authenticated BL-DCMS route - never a file path.
            "signed_document_url": (
                signed_document_service.SIGNED_DOCUMENT_API_PATH.format(checksheet_id=item.checksheet_id)
                if item.signed_document_available else None
            ),
            "requirement": flags.get(_identity(
                item.template_id, item.workflow_stage_type, item.section_id, item.equipment_id,
                item.maintenance_type, item.minor_inspection_equipment_id,
            )),
        })
    return out


@router.get("/{visit_id}")
def get_shed_visit_history(
    visit_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_supervisor),
):
    """One visit opened: timings, section-grouped bookings and events from Operations Dashboard,
    checksheets from BL-DCMS. Raw event payloads are requested for an Admin only."""
    scope = _scope(current_user)
    detail = _relay(lambda: operations_dashboard_client.fetch_shed_visit_history_detail(
        visit_id, scope, include_raw=current_user.role == "Admin",
    ))
    # Every section's requirement identities - used for annotation, never sent to the browser.
    flag_entries = detail.pop("requirement_flags", None) or []
    items = _checksheets(db, visit_id, scope, flag_entries)
    detail["checksheets"] = {"available": True, "message": None, "items": items}
    if isinstance(detail.get("visit"), dict):
        detail["visit"]["checksheet_count"] = len(items)
    return detail
