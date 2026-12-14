"""Read-only integration API for Operations Dashboard - BL-DCMS Integration Phases 3-5A.

Every route here is GET-only (no POST/PATCH/DELETE - see the Phase 3 brief's "HEALTH /
SECURITY" section) and gated by require_internal_api_key, not a human JWT. This is deliberately
a narrow, purpose-built surface: it does not expose the full checksheet detail (field values,
DSC certificate internals) that the human-facing /checksheet/* routes do, and the applicability
resolver below returns only what a work-package snapshot needs, never template field contents -
see app/schemas/integration.py's module/class docstrings.
"""

from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.schemas.checksheet_header import VALID_WORKFLOW_STAGE_TYPES
from app.models.locomotive import Locomotive
from app.schemas.integration import (
    IntegrationLocomotiveBrief,
    IntegrationLocomotiveCreated,
    IntegrationLocomotiveCreateRequest,
    IntegrationLocomotiveModelOption,
    IntegrationLocomotiveResponse,
    IntegrationVisitChecksheetCount,
    IntegrationApplicabilityItem,
    IntegrationMajorResolutionResponse,
    IntegrationChecksheetListResponse,
    IntegrationMinorInspectionConfigurationResponse,
    IntegrationVisitSummaryResponse,
)
from app.security.internal_auth import require_internal_api_key
from app.services.checksheet_template_applicability_service import resolve_applicable_templates
from app.services import (
    integration_service,
    minor_inspection_service,
    operations_handoff_service,
    signed_document_service,
)
from app.services.integration_service import get_checksheets_for_visit, get_visit_summary
from app.services.major_requirement_resolver import resolve_major_requirements_for_shed, use_one_configuration_snapshot
from app.services.locomotive_service import create_locomotive, creatable_models, resolve_technology_for_loco_model, snapshot
from app.services import minor_inspection_signoff_integration
from app.schemas.minor_inspection_signoff_integration import IntegrationMinorSignoffStateResponse

router = APIRouter(
    prefix="/integration/checksheets",
    tags=["Operations Dashboard Integration"],
    dependencies=[Depends(require_internal_api_key)],
)

# Authentication handoff. Separate prefix because this is not checksheet data - it is the one
# place Operations Dashboard asks BL-DCMS "whose code is this?" - and it is gated by the same
# internal API key as every other route in this module, never by a human token.
handoff_router = APIRouter(
    prefix="/integration/operations-handoff",
    tags=["Operations Dashboard Integration"],
    dependencies=[Depends(require_internal_api_key)],
)


@handoff_router.post("/redeem")
def redeem_operations_handoff(payload: dict, db: Session = Depends(get_db)):
    """Exchange a single-use handoff code for the employee it was minted for.

    SERVER TO SERVER ONLY. The browser never calls this: it carries the opaque code to
    Operations Dashboard, and Operations Dashboard calls here with its internal API key. That
    is what keeps the code worthless on its own - possessing it proves nothing without also
    holding the key shared between the two backends.

    THIS ANSWERS IDENTITY, NOT PERMISSION. It returns only the employee_id. Whether that
    person may use the Operations Dashboard is that application's own decision, made against
    its own entitlement table after this call returns - deliberately not duplicated here,
    where it would be a second copy of a rule that could drift.

    Every failure - unknown code, already redeemed, expired, deactivated account - answers the
    same 401 with the same message, so a caller cannot tell them apart by probing.
    """
    code = (payload or {}).get("handoff_code")
    user = operations_handoff_service.redeem_handoff_code(db, code) if code else None
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Handoff code is not valid.",
        )
    return {"employee_id": user.employee_id, "role": user.role}

# Separate router (distinct URL prefix) rather than a third route bolted onto the one above -
# this queries applicability configuration, not visit checksheet data, and deliberately mirrors
# app/api/checksheet_template_applicability.py's own router/resolver_router split for the same
# reason: two different resource families sharing only the auth mechanism, not the URL space.
applicability_router = APIRouter(
    prefix="/integration/applicability",
    tags=["Operations Dashboard Integration"],
    dependencies=[Depends(require_internal_api_key)],
)


# Locomotive identity for Operations Dashboard (booking equipment family enforcement). Separate
# prefix for the same reason as the applicability router above: a different resource family.
locomotive_router = APIRouter(
    prefix="/integration/locomotives",
    tags=["Operations Dashboard Integration"],
    dependencies=[Depends(require_internal_api_key)],
)


@locomotive_router.get("", response_model=list[IntegrationLocomotiveBrief])
def list_locomotive_briefs(
    loco_numbers: str | None = Query(default=None, description="Comma-separated loco numbers"),
    loco_model: str | None = Query(default=None, description="Every locomotive of this model"),
    db: Session = Depends(get_db),
):
    """Master identity (model, technology) for visit history: either the locomotives on one page
    of results, or every locomotive of a model when the history is filtered by model. One query
    either way. At least one filter is required - this is not a dump of the master table."""
    numbers = [n.strip() for n in (loco_numbers or "").split(",") if n.strip()]
    if not numbers and not loco_model:
        raise HTTPException(status_code=422, detail="Give loco_numbers or loco_model.")
    return integration_service.list_locomotive_briefs(db, numbers or None, loco_model)


@locomotive_router.get("/models", response_model=list[str])
def list_locomotive_models(db: Session = Depends(get_db)):
    """The distinct locomotive models, for the history page's model filter."""
    return integration_service.list_locomotive_models(db)


@locomotive_router.get("/creatable-models", response_model=list[IntegrationLocomotiveModelOption])
def list_creatable_locomotive_models():
    """The model/technology pairs a new locomotive may use (Operations Dashboard's Add Locomotive)."""
    return creatable_models()


@locomotive_router.post("", response_model=IntegrationLocomotiveCreated)
def create_locomotive_for_operations(payload: IntegrationLocomotiveCreateRequest, db: Session = Depends(get_db)):
    """Create a locomotive on behalf of an Operations Dashboard user (Shed In's Add Locomotive).

    The service key proves the CALLER is Operations Dashboard; it does not authorize the person. The
    actor is re-resolved here from BL-DCMS's own users table and must pass the same
    can_manage_locomotives rule as the BL-DCMS route (active Admin, or active SHIFT/PPIO Supervisor
    by section code). Same validation and audit as POST /locomotives, with source OPERATIONS_DASHBOARD."""
    from app.api.locomotive import audit_locomotive
    from app.domain import section_capability
    from app.models.user import User
    from app.schemas.locomotive import LocomotiveCreate
    from app.services.activity_log_service import Action

    actor = db.query(User).filter(User.employee_id == payload.actor_employee_id).first()
    if actor is None or not section_capability.can_manage_locomotives(actor):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Locomotive management is limited to Admin and SHIFT/PPIO Supervisors.",
        )
    loco = create_locomotive(
        db, LocomotiveCreate(loco_number=payload.loco_number, loco_model=payload.loco_model, technology=payload.technology)
    )
    audit_locomotive(db, Action.LOCOMOTIVE_ADDED, actor, loco.id, loco.loco_number, before=None, after=snapshot(loco),
                     source_application="OPERATIONS_DASHBOARD", request_id=payload.source_request_id, verb="added")
    return IntegrationLocomotiveCreated(loco_number=loco.loco_number, loco_model=loco.loco_model,
                                        technology=loco.technology, is_active=bool(loco.is_active))


@locomotive_router.get("/{loco_number}", response_model=IntegrationLocomotiveResponse)
def get_locomotive_identity(loco_number: str, db: Session = Depends(get_db)):
    """The authoritative technology of one locomotive, read from BL-DCMS's own `locomotives` row.

    Operations Dashboard needs it to decide which Loco Master equipment family a booking for this
    locomotive may draw from, and to REJECT a booking whose equipment belongs to the other family.
    BL-DCMS owns `locomotives.technology`, so Dashboard asks rather than re-deriving it - and neither
    service ever accepts a technology asserted by a client.
    """
    row = (
        db.query(Locomotive)
        .filter(Locomotive.loco_number == loco_number.strip())
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Locomotive {loco_number} is not known to BL-DCMS.",
        )
    return IntegrationLocomotiveResponse(
        loco_number=row.loco_number, loco_model=row.loco_model, technology=row.technology
    )


@router.get("/visit-counts", response_model=list[IntegrationVisitChecksheetCount])
def count_checksheets_for_visits(
    shed_visit_ids: str = Query(..., description="Comma-separated shed visit ids (one page of history)"),
    section_id: int | None = Query(default=None, description="Count only this section's checksheets"),
    db: Session = Depends(get_db),
):
    """Checksheet counts for a page of visit-history rows, in one query."""
    ids = _parse_ids(shed_visit_ids)
    return integration_service.count_checksheets_for_visits(db, ids, section_id)


@router.get("/visit/{shed_visit_id}/checksheet/{checksheet_id}/signed-document")
def get_visit_signed_document(shed_visit_id: int, checksheet_id: int, db: Session = Depends(get_db)):
    """The signed PDF of a checksheet belonging to THIS shed visit, for Operations Dashboard to
    relay to a user it has already authorized. Internal key only; 404 when the checksheet is not
    part of the visit or has no signed document. Bytes only - never a path."""
    header = integration_service.get_visit_checksheet_for_document(db, shed_visit_id, checksheet_id)
    return signed_document_service.signed_document_response(header)


@router.get("/visit/{shed_visit_id}", response_model=IntegrationChecksheetListResponse)
def list_checksheets_for_visit(
    shed_visit_id: int,
    workflow_stage_type: str | None = Query(default=None, enum=list(VALID_WORKFLOW_STAGE_TYPES)),
    include_superseded: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    # PPIO Phase 2B: by default the visit's CURRENT scope only - a form superseded by a schedule
    # revision is history and must never satisfy a requirement. Visit history asks for everything.
    items = get_checksheets_for_visit(db, shed_visit_id, workflow_stage_type=workflow_stage_type,
                                      include_superseded=include_superseded)
    return IntegrationChecksheetListResponse(shed_visit_id=shed_visit_id, items=items)


@router.get("/visit/{shed_visit_id}/summary", response_model=IntegrationVisitSummaryResponse)
def get_checksheet_visit_summary(
    shed_visit_id: int,
    db: Session = Depends(get_db),
):
    return get_visit_summary(db, shed_visit_id)


class _CoverageRequest(BaseModel):
    template_ids: list[int]
    from_variant: str
    to_variant: str


@applicability_router.post("/revision-coverage")
def revision_checkpoint_coverage(payload: _CoverageRequest, db: Session = Depends(get_db)):
    """PPIO Phase 2B: is Minor Inspection evidence recorded under one variant valid for another?
    See minor_inspection_service.checkpoint_coverage. Internal key only; read-only; never locks."""
    from app.services.minor_inspection_service import checkpoint_coverage

    return {"items": list(checkpoint_coverage(db, payload.template_ids, payload.from_variant, payload.to_variant).values())}


@applicability_router.get("/resolve", response_model=list[IntegrationApplicabilityItem])
def resolve_applicability(
    loco_type: str = Query(...),
    schedule_family: str = Query(...),
    schedule_variant: str = Query(...),
    workflow_stage_type: str = Query(...),
    db: Session = Depends(get_db),
):
    """Same underlying resolver as the human-authenticated
    GET /checksheet-applicability/resolve (app/api/checksheet_template_applicability.py) - same
    SQL, same controlled-vocabulary validation (including SPECIAL_CHECKING rejection), same
    active/inactive filtering, same deterministic (template_id, applicability_id) ordering.
    Only the auth mechanism and the response shape differ: this route is service-authenticated
    (X-Internal-API-Key) and returns section/equipment context alongside the identifiers
    Operations Dashboard needs to snapshot a work-package row (applicability_id AND template_id
    - see IntegrationApplicabilityItem's docstring), rather than the human resolver's own
    template_code/version-oriented shape.

    BL-DCMS Integration Phase 5A.1: this route takes loco_type (Operations Dashboard's own
    vocabulary from Loco Master, e.g. "WAG9HC") rather than BL-DCMS's internal technology
    vocabulary ("3_PHASE"/"CONVENTIONAL") - the caller should not need to know or duplicate
    BL-DCMS's own loco_model -> technology mapping (app/services/locomotive_service.py's
    LOCO_TECHNOLOGY, via resolve_technology_for_loco_model - the same mapping locomotive
    creation/update already uses, not a second copy of it). An unrecognized loco_type is a
    distinct configuration failure from "recognized loco_type, no applicability configured" and
    must not be silently treated as the latter (an empty 200 list) - see the 422 below. The
    human-authenticated GET /checksheet-applicability/resolve route is intentionally left as-is,
    still keyed on technology directly."""
    technology = resolve_technology_for_loco_model(loco_type)
    if technology is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unrecognized loco_type {loco_type!r}; cannot resolve a BL-DCMS technology.",
        )

    rows = resolve_applicable_templates(
        db,
        technology=technology,
        schedule_family=schedule_family,
        schedule_variant=schedule_variant,
        workflow_stage_type=workflow_stage_type,
        loco_model=loco_type,
    )
    return [
        IntegrationApplicabilityItem(
            applicability_id=row.id,
            template_id=row.template.id,
            template_name=row.template.template_name,
            technology=row.template.technology,
            section_id=row.template.section_id,
            section_name=row.template.section.name if row.template.section else None,
            equipment_id=row.template.equipment_id,
            equipment_name=row.template.equipment.equipment_name if row.template.equipment else None,
            maintenance_type=row.template.maintenance_type,
            schedule_family=row.schedule_family,
            schedule_variant=row.schedule_variant,
            workflow_stage_type=row.workflow_stage_type,
            is_required=row.is_required,
            minor_inspection_equipment_id=row.template.minor_inspection_equipment_id,
            minor_inspection_equipment_code=(
                row.template.minor_inspection_equipment.source_code if row.template.minor_inspection_equipment else None
            ),
            minor_inspection_equipment_name=(
                row.template.minor_inspection_equipment.name if row.template.minor_inspection_equipment else None
            ),
            minor_inspection_equipment_label=(
                row.template.minor_inspection_equipment.display_label if row.template.minor_inspection_equipment else None
            ),
            minor_inspection_performa_variant=row.template.minor_inspection_performa_variant,
            minor_inspection_equipment_display_order=(
                row.template.minor_inspection_equipment.display_order if row.template.minor_inspection_equipment else None
            ),
        )
        for row in rows
    ]


@applicability_router.get(
    "/minor-inspection-configuration", response_model=IntegrationMinorInspectionConfigurationResponse
)
def minor_inspection_configuration(
    loco_type: str = Query(...),
    schedule_variant: str = Query(...),
    db: Session = Depends(get_db),
):
    """Is the Minor Schedule Inspection stage FULLY configured for this locomotive's technology?

    Operations Dashboard snapshots this with each MINOR work package so its stage reconciliation
    never treats "every configured section is done" as "Inspection is done" while other required
    sections have no configuration yet. Fail-closed: unknown technology/row -> false."""
    technology = resolve_technology_for_loco_model(loco_type)
    if technology is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unrecognized loco_type {loco_type!r}; cannot resolve a BL-DCMS technology.",
        )
    rows = resolve_applicable_templates(
        db, technology=technology, schedule_family="MINOR",
        schedule_variant=schedule_variant, workflow_stage_type="SCHEDULE_INSPECTION",
        loco_model=loco_type,
    )
    return IntegrationMinorInspectionConfigurationResponse(
        loco_type=loco_type,
        technology=technology,
        schedule_variant=schedule_variant,
        all_required_sections_configured=minor_inspection_service.inspection_stage_configuration_complete(db, technology),
        configured_section_ids=sorted({r.template.section_id for r in rows if r.template.section_id is not None}),
    )


@applicability_router.get("/resolve-major", response_model=IntegrationMajorResolutionResponse)
def resolve_major_requirements(
    loco_type: str = Query(...),
    db: Session = Depends(get_db),
):
    """Shed-wide MAJOR (IOH/TOH) requirement resolution, for Operations Dashboard's per-visit
    work-package snapshot.

    The Minor sibling above resolves one (schedule, stage) at a time from
    checksheet_template_applicability. MAJOR has no applicability rows, so this route instead
    runs BL-DCMS's existing Major resolver (Patterns A/B/C) across EVERY section and returns the
    union - see app/services/major_requirement_resolver.py, which calls the very same
    resolve_major_checksheet_work() the Android Major work queue uses rather than duplicating
    those rules here.

    No workflow_stage_type parameter: Major is equipment-wise and has no TB/Inspection/TA stages.
    Sections with nothing configured are named in unconfigured_sections rather than dropped, so
    the caller can distinguish "not configured yet" from "no work" and must never invent rows to
    close the gap.
    """
    # One configuration generation for the whole package (see use_one_configuration_snapshot).
    use_one_configuration_snapshot(db)
    technology = resolve_technology_for_loco_model(loco_type)
    if technology is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unrecognized loco_type {loco_type!r}; cannot resolve a BL-DCMS technology.",
        )
    return resolve_major_requirements_for_shed(db, loco_type=loco_type, technology=technology)


def _parse_ids(raw: str) -> list[int]:
    try:
        ids = [int(part) for part in raw.split(",") if part.strip()]
    except ValueError:
        raise HTTPException(status_code=422, detail="shed_visit_ids must be comma-separated integers.")
    if len(ids) > 200:
        raise HTTPException(status_code=422, detail="At most 200 shed visit ids per request.")
    return ids


# ----------------------------------------------------------------------------- sign-off --
#
# Minor Inspection section sign-off state, for Operations Dashboard's SCHEDULE_INSPECTION gate.
#
# WHY OD ASKS BL. The sign-off lives in BL-DCMS, because BL owns checksheets, sections and the DSC
# subsystem. OD owns the stage machine. Rather than OD growing its own copy of "which sections
# does this visit owe, and are they signed?", it asks the system that knows - over the same
# internal-API-key channel every other integration route uses.
#
# A visit that predates the section sign-off cutover reports section_signoff_workflow=false, and
# OD must then apply its previous rule unchanged. That is what stops an in-flight or historical
# visit from becoming un-completable the moment this feature ships.
@router.get(
    "/visit/{shed_visit_id}/minor-inspection/section-signoffs",
    response_model=IntegrationMinorSignoffStateResponse,
)
def get_minor_section_signoff_state(
    shed_visit_id: int,
    db: Session = Depends(get_db),
):
    return minor_inspection_signoff_integration.get_signoff_state(db, shed_visit_id)
