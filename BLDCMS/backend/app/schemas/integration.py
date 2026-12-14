"""Response schemas for the read-only Operations Dashboard integration API
(app/api/integration.py). Deliberately separate from checksheet_header.py's own response
schemas: this is a narrower, purpose-built contract for an external system, not the full
Dashboard/Android checksheet payload - see the Phase 3 report for why (avoids ever
accidentally growing a private/internal field, e.g. digital_signatures.certificate_thumbprint or
signature_hash, into what an outside system consumes just because ChecksheetHeaderResponse
happens to already include it)."""

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class IntegrationSignatureInfo(BaseModel):
    """Deliberately minimal - presence/finalization metadata only. No certificate
    subject/issuer/serial/thumbprint, no signature_hash - those stay internal to BL-DCMS. A
    checksheet's APPROVED status is already the authoritative "signed" signal (see the Phase 3
    report's "APPROVED meaning" section); this exists only to let a consumer show *when* and
    with what confidence, without exposing anything that could aid impersonation or that has no
    legitimate external use."""

    signed: bool
    signing_timestamp: Optional[datetime] = None
    verification_status: Optional[str] = None


class IntegrationChecksheetItem(BaseModel):
    checksheet_id: int
    template_id: int
    template_name: Optional[str] = None
    section_id: int
    section_name: Optional[str] = None
    equipment_id: Optional[int] = None
    equipment_name: Optional[str] = None
    locomotive_id: int
    locomotive_number: Optional[str] = None
    schedule_family: Optional[str] = None
    schedule_variant: Optional[str] = None
    workflow_stage_type: Optional[str] = None
    # Operational Control phase: required to match a checksheet against a MAJOR Pattern C
    # requirement, where one equipment resolves to several templates distinguished ONLY by
    # maintenance_type (e.g. Traction Motor GC vs OVERHAUL). Without it those two are
    # indistinguishable to a consumer correlating requirements to instances.
    maintenance_type: Optional[str] = None
    # Minor Inspection equipment identity (migrations/028). Distinct from the legacy equipment_id -
    # a consumer correlating requirements must match on this, never reuse equipment_id for it.
    minor_inspection_equipment_id: Optional[int] = None
    minor_inspection_equipment_code: Optional[str] = None
    minor_inspection_equipment_name: Optional[str] = None
    minor_inspection_equipment_label: Optional[str] = None
    minor_inspection_performa_variant: Optional[str] = None
    status: str
    #: PPIO Phase 2B: set when a schedule revision superseded this form (history; never evidence).
    superseded_at: Optional[datetime] = None
    created_at: datetime
    submitted_at: Optional[datetime] = None
    approved_at: Optional[datetime] = None
    rejected_at: Optional[datetime] = None
    # True exactly when status == APPROVED - see the Phase 3 report's "APPROVED meaning" section.
    # No new SIGNED/COMPLETED state is invented here; this is a convenience projection of the
    # existing state machine, not a second source of truth for it.
    is_final: bool
    digital_signature: Optional[IntegrationSignatureInfo] = None
    # Visit history (additive): who did what, by NAME, exactly as recorded - None where the row
    # never recorded an actor (older checksheets), never a guess.
    created_by_name: Optional[str] = None
    submitted_by_name: Optional[str] = None
    approved_by_name: Optional[str] = None
    rejected_by_name: Optional[str] = None
    rejection_reason: Optional[str] = None
    signed_by_name: Optional[str] = None
    # True only when a signed PDF genuinely exists (signature row AND file). No path is ever sent;
    # consumers fetch the document through an authorized route.
    signed_document_available: bool = False
    # Migration 091 / gate B3 (additive; None everywhere except a Test After submitted under it).
    ta_evidence_basis: Optional[str] = None

    class Config:
        from_attributes = True


class IntegrationChecksheetListResponse(BaseModel):
    shed_visit_id: int
    items: List[IntegrationChecksheetItem]


class IntegrationStageSummary(BaseModel):
    workflow_stage_type: str
    total_checksheets: int
    approved_checksheets: int
    pending_checksheets: int


class IntegrationVisitSummaryResponse(BaseModel):
    shed_visit_id: int
    # Phase 3 scope note (see the brief's "VISIT/STAGE SUMMARY API" section): this counts
    # EXISTING checksheet rows tagged with this shed_visit_id. It is NOT yet a statement that
    # total_checksheets equals the complete required work package for that stage - that requires
    # the applicability model (Phase 2) to be consumed for required-checksheet materialization,
    # which is explicitly out of scope this phase.
    stages: List[IntegrationStageSummary]


class IntegrationApplicabilityItem(BaseModel):
    """One row of GET /integration/applicability/resolve - BL-DCMS Integration Phase 5A.

    Deliberately exposes BOTH applicability_id and template_id, not just the latter: a single
    template can have several applicability rows (e.g. the same template mapped to both IA and
    IB SCHEDULE_INSPECTION) - Operations Dashboard's future work-package row needs to retain
    which specific applicability decision produced it, for audit/history, not just which
    template. is_active is deliberately omitted - every row returned here is already filtered to
    is_active=True on both the applicability row and its template (see
    resolve_applicable_templates), so including it would only ever say "true", which isn't
    useful information for a caller to act on.
    """

    applicability_id: int
    template_id: int
    template_name: str
    technology: str
    section_id: Optional[int] = None
    section_name: Optional[str] = None
    equipment_id: Optional[int] = None
    equipment_name: Optional[str] = None
    maintenance_type: Optional[str] = None
    schedule_family: str
    schedule_variant: str
    workflow_stage_type: str
    is_required: bool
    # Minor Inspection equipment identity (migrations/028); null for every other template.
    minor_inspection_equipment_id: Optional[int] = None
    minor_inspection_equipment_code: Optional[str] = None
    minor_inspection_equipment_name: Optional[str] = None
    minor_inspection_equipment_label: Optional[str] = None
    minor_inspection_performa_variant: Optional[str] = None
    minor_inspection_equipment_display_order: Optional[int] = None

    class Config:
        from_attributes = True


class IntegrationMajorRequirementItem(BaseModel):
    """One resolved MAJOR (IOH/TOH) checksheet requirement candidate, for
    GET /integration/applicability/resolve-major.

    Major has no `checksheet_template_applicability` rows at all - its resolution is driven by
    section_equipment_map plus the section's own templates (see
    app/services/major_checksheet_work_service.py). So unlike the Minor resolver above there is
    no applicability_id to carry; identity is (section_id, template_id, equipment_id,
    maintenance_type) and `source` records which of the three Major patterns produced the row.

    `is_required` is deliberately NOT always True. Pattern C (one equipment resolving to several
    templates distinguished only by maintenance_type, e.g. Traction Motor GC vs OVERHAUL) cannot
    be narrowed to a single correct choice from the resolver alone - nothing in the data says
    which maintenance_type a given IOH visit needs. Guessing would fabricate a requirement, so
    every choice is emitted with is_required=False and the Admin promotes the applicable one on
    the operational panel. Patterns A and B are unambiguous and come back required.
    """

    section_id: int
    section_name: Optional[str] = None
    template_id: int
    template_name: str
    technology: str
    equipment_id: Optional[int] = None
    equipment_name: Optional[str] = None
    maintenance_type: Optional[str] = None
    # "MAJOR_EQUIPMENT" (Pattern A) | "MAJOR_EQUIPMENT_CHOICE" (Pattern C) | "MAJOR_DIRECT" (B)
    source: str
    is_required: bool


class IntegrationMajorResolutionResponse(BaseModel):
    """Sections that resolved to nothing are reported in `unconfigured_sections` rather than
    being silently omitted, so Operations Dashboard can tell "this shed has no Major content
    configured for that section yet" apart from "that section genuinely has no work" - the
    caller must never fabricate requirements to fill the gap."""

    loco_type: str
    technology: str
    requirements: list[IntegrationMajorRequirementItem]
    unconfigured_sections: list[str] = []


class IntegrationMinorInspectionConfigurationResponse(BaseModel):
    """GET /integration/applicability/minor-inspection-configuration.

    all_required_sections_configured is the authoritative "the WHOLE Minor Inspection stage is
    configured for this technology" flag. configured_section_ids lists sections that currently have
    active SCHEDULE_INSPECTION applicability for the variant - informational only: a non-empty list
    never implies the stage is fully configured."""

    loco_type: str
    technology: str
    schedule_variant: str
    all_required_sections_configured: bool
    configured_section_ids: list[int] = []


class IntegrationLocomotiveResponse(BaseModel):
    """One locomotive's authoritative identity for Operations Dashboard: `technology` is the value
    BL-DCMS stores, and is what decides the Loco Master equipment family a booking may use."""

    loco_number: str
    loco_model: Optional[str] = None
    technology: str


class IntegrationLocomotiveBrief(BaseModel):
    """One locomotive's master identity for visit history: its model and technology."""

    loco_number: str
    loco_model: Optional[str] = None
    technology: Optional[str] = None


class IntegrationVisitChecksheetCount(BaseModel):
    shed_visit_id: int
    checksheets: int


class IntegrationLocomotiveCreateRequest(BaseModel):
    """Operations Dashboard's Add Locomotive (Shed In). BL-DCMS owns the locomotive master, so the
    write and its audit happen here. `actor_employee_id` is the OD user who asked; BL-DCMS re-resolves
    that user from its OWN users/sections tables and re-checks can_manage_locomotives - the role and
    section are never taken from the request."""

    loco_number: str
    loco_model: str
    technology: Optional[str] = None
    actor_employee_id: str
    source_request_id: Optional[str] = None


class IntegrationLocomotiveCreated(BaseModel):
    loco_number: str
    loco_model: str
    technology: str
    is_active: bool


class IntegrationLocomotiveModelOption(BaseModel):
    loco_model: str
    technology: str
