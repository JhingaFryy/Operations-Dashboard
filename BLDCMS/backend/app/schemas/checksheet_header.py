from enum import Enum
from pydantic import BaseModel, Field, model_validator
from typing import List, Optional
from datetime import datetime

from app.schemas.digital_signature import DigitalSignatureResponse


class ChecksheetStatus(str, Enum):
    DRAFT = 'DRAFT'
    SUBMITTED = 'SUBMITTED'
    UNDER_REVIEW = 'UNDER_REVIEW'
    APPROVED = 'APPROVED'
    REJECTED = 'REJECTED'


# BL-DCMS Integration Phase 3: same controlled vocabulary as
# app/models/checksheet_template_applicability.py (Phase 2) - deliberately reused rather than
# redefined, so the two phases never drift apart on what "MINOR"/"IA"/"TEST_BEFORE" etc. mean.
VALID_SCHEDULE_FAMILIES = ("MINOR", "MAJOR")
# Per-family variants: a Minor checksheet can never be IOH, a Major one can never be IA.
# IA0/IC0 are distinct variants (not IA/IC aliases); mirrored by migrations/025.
MINOR_SCHEDULE_VARIANTS = ("IA", "IA0", "IB", "IC", "IC0")
MAJOR_SCHEDULE_VARIANTS = ("IOH", "TOH")
VALID_SCHEDULE_VARIANTS = MINOR_SCHEDULE_VARIANTS + MAJOR_SCHEDULE_VARIANTS
# The only legal workflow stages, and they are MINOR-only. Major is equipment-wise and carries a
# NULL stage - no fake MAJOR stage is invented anywhere in this codebase.
VALID_WORKFLOW_STAGE_TYPES = ("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER")


class ChecksheetFieldValue(BaseModel):
    field_id: int
    value: str


class ChecksheetHeaderCreate(BaseModel):
    locomotive_id: int
    section_id: int
    # Module 36: optional - NULL for sections with no equipment at all (M6-HR), whose template
    # selection depends only on section_id + locomotive technology. Every other section's
    # checksheets continue to always provide this, unchanged.
    equipment_id: Optional[int] = None
    template_id: int

    technician_mobile: Optional[str] = Field(default=None, max_length=15)

    work_type: str = Field(max_length=20)
    # Module 32: optional checksheet-level metadata, only meaningful for Traction Motor
    # checksheets - null for every other equipment, exactly like most other equipment never
    # populate a Traction Motor Number.
    traction_motor_number: Optional[str] = Field(default=None, max_length=20)
    maintenance_type: Optional[str] = Field(default=None, max_length=20)
    status: Optional[ChecksheetStatus] = ChecksheetStatus.DRAFT

    # BL-DCMS Integration Phase 3: all four optional and all NULL by default ("legacy") - an
    # existing client that never sends these fields behaves exactly as before. An
    # integration-aware caller must supply all four together ("integrated") - see the
    # model_validator below, which is defense-in-depth alongside the identical DB CHECK
    # constraint (chk_checksheet_visit_integration_all_or_none, migrations/021).
    shed_visit_id: Optional[int] = None
    schedule_family: Optional[str] = None
    schedule_variant: Optional[str] = None
    workflow_stage_type: Optional[str] = None

    values: List[ChecksheetFieldValue]

    @model_validator(mode="after")
    def _validate_visit_integration_metadata(self) -> "ChecksheetHeaderCreate":
        """Family-aware mirror of the DB constraint chk_checksheet_visit_family_model.

        The old rule here was "all four fields together or none", which could only ever describe
        MINOR: Major is equipment-wise and has NO workflow stage, so demanding one made a Major
        checksheet impossible to correlate to its visit. The rule is now per-family - MINOR
        requires a stage, MAJOR requires the absence of one - so each family is validated against
        its own shape rather than against Minor's.
        """
        core = (self.shed_visit_id, self.schedule_family, self.schedule_variant)
        populated_core = [f for f in core if f is not None]

        # PPIO (migration 096): Test Before / Test After for a visit PPIO has not planned yet - the visit, the
        # stage, and NO variant. APK 1.10 declares its Minor route (family MINOR) here; the service normalises
        # that to "no schedule" and accepts it only while the visit really is unplanned.
        if (self.shed_visit_id is not None and self.schedule_variant is None
                and self.schedule_family in (None, "MINOR") and self.workflow_stage_type in ("TEST_BEFORE", "TEST_AFTER")):
            return self

        # Legacy shape: nothing supplied at all. Still expressible at schema level; the service
        # layer (checksheet_service._ensure_active_shed_visit_ownership) is what actually refuses
        # it for any new checksheet.
        if not populated_core and self.workflow_stage_type is None:
            return self

        if len(populated_core) < len(core):
            raise ValueError(
                "shed_visit_id, schedule_family and schedule_variant must be provided together "
                "(an integrated checksheet) or all omitted (a legacy checksheet) - partial "
                "combinations are not allowed."
            )

        if self.schedule_family not in VALID_SCHEDULE_FAMILIES:
            raise ValueError(
                f"Invalid schedule_family {self.schedule_family!r}; expected one of {list(VALID_SCHEDULE_FAMILIES)}."
            )

        if self.schedule_family == "MINOR":
            if self.schedule_variant not in MINOR_SCHEDULE_VARIANTS:
                raise ValueError(
                    f"Invalid schedule_variant {self.schedule_variant!r} for MINOR; expected one "
                    f"of {list(MINOR_SCHEDULE_VARIANTS)}."
                )
            if self.workflow_stage_type is None:
                raise ValueError(
                    "workflow_stage_type is required for a MINOR checksheet; expected one of "
                    f"{list(VALID_WORKFLOW_STAGE_TYPES)}."
                )
            if self.workflow_stage_type not in VALID_WORKFLOW_STAGE_TYPES:
                raise ValueError(
                    f"Invalid workflow_stage_type {self.workflow_stage_type!r}; expected one of "
                    f"{list(VALID_WORKFLOW_STAGE_TYPES)}."
                )
            return self

        # MAJOR
        if self.schedule_variant not in MAJOR_SCHEDULE_VARIANTS:
            raise ValueError(
                f"Invalid schedule_variant {self.schedule_variant!r} for MAJOR; expected one of "
                f"{list(MAJOR_SCHEDULE_VARIANTS)}."
            )
        if self.workflow_stage_type is not None:
            raise ValueError(
                "workflow_stage_type must be null for a MAJOR checksheet - Major is "
                "equipment-wise and has no Test Before / Inspection / Test After stages. The "
                "work is identified by section, equipment, template and maintenance_type."
            )
        return self


class ChecksheetHeaderUpdate(BaseModel):
    locomotive_id: Optional[int] = None
    section_id: Optional[int] = None
    equipment_id: Optional[int] = None
    template_id: Optional[int] = None
    technician_mobile: Optional[str] = Field(default=None, max_length=15)
    work_type: Optional[str] = Field(default=None, max_length=20)
    traction_motor_number: Optional[str] = Field(default=None, max_length=20)
    maintenance_type: Optional[str] = Field(default=None, max_length=20)
    values: Optional[List[ChecksheetFieldValue]] = None


class ChecksheetStatusUpdate(BaseModel):
    status: ChecksheetStatus
    rejection_reason: Optional[str] = None


class ChecksheetFieldValueResponse(BaseModel):
    field_id: int
    field_label: str
    field_key: str
    field_type: str
    display_order: int
    required: bool
    unit: Optional[str] = None
    default_value: Optional[str] = None
    options: Optional[str] = None
    help_text: Optional[str] = None
    field_value: Optional[str] = None
    # Module 29.8: Standard/Authority reference values for the Supervisor Review screen and PDF -
    # read directly from the submitted field's own TemplateField metadata, never generated.
    standard_value: Optional[str] = None
    authority_reference: Optional[str] = None
    # Module 29.9: "PASS" or "FAIL", produced entirely by app.services.validation_service against
    # this field's template metadata - never computed by the Dashboard/Android/PDF themselves.
    validation_status: Optional[str] = None

    class Config:
        from_attributes = True


class ChecksheetHeaderResponse(BaseModel):
    id: int
    locomotive_id: int
    section_id: int
    # Nullable since Module 36 - sections with no equipment at all (e.g. M6-HR) submit checksheets
    # with equipment_id = NULL; the service layer (checksheet_service.py) and the create/update
    # request schemas below already treat this as valid. This response schema was the one place
    # still declaring it non-optional, which made FastAPI fail to serialize ANY response
    # containing such a row - both the create response (masking an otherwise-successful submit as
    # a 500) and the list response (breaking the whole page for any account, e.g. Admin, whose
    # results include even one such checksheet).
    equipment_id: Optional[int] = None
    template_id: int
    template_name: Optional[str] = None
    technician_mobile: str
    technician_name: Optional[str] = None
    technician_employee_id: Optional[str] = None
    work_type: Optional[str] = None
    traction_motor_number: Optional[str] = None
    maintenance_type: Optional[str] = None
    locomotive_number: Optional[str] = None
    locomotive_type: Optional[str] = None
    technology: Optional[str] = None
    equipment_name: Optional[str] = None
    minor_inspection_equipment_id: Optional[int] = None
    minor_inspection_equipment_code: Optional[str] = None
    minor_inspection_equipment_name: Optional[str] = None
    minor_inspection_equipment_label: Optional[str] = None
    section_name: Optional[str] = None
    # Migration 091 (parallel Test After), TEST_AFTER only.
    ta_provisional_at: Optional[datetime] = None
    ta_recheck_confirmed_at: Optional[datetime] = None
    ta_recheck_confirmed_by: Optional[int] = None
    ta_recheck_required: bool = False
    ta_values_basis: Optional[str] = None
    ta_evidence_basis: Optional[str] = None
    ta_submission_provisional: bool = False
    # Gate B3: fingerprint of the readings + maintenance state shown to a reviewing Supervisor (see
    # test_after_recheck_service.review_token); echoed by the recheck / revalidation to refuse stale pages.
    ta_review_token: Optional[str] = None
    # The ONE submitted Test After whose readings a SHIFT Supervisor may correct during revalidation (unsigned,
    # SUBMITTED, provisional evidence) - test_after_recheck_service.supervisor_may_correct. Advisory for the UI.
    ta_supervisor_correctable: bool = False
    # BL-DCMS Integration Phase 3: NULL for every legacy checksheet, all four populated together
    # for an integrated one - see ChecksheetHeaderCreate's model_validator and migrations/021's
    # chk_checksheet_visit_integration_all_or_none.
    shed_visit_id: Optional[int] = None
    schedule_family: Optional[str] = None
    schedule_variant: Optional[str] = None
    workflow_stage_type: Optional[str] = None
    status: Optional[ChecksheetStatus] = None
    submitted_at: Optional[datetime] = None
    submitted_by: Optional[int] = None
    approved_at: Optional[datetime] = None
    approved_by: Optional[int] = None
    rejected_at: Optional[datetime] = None
    rejected_by: Optional[int] = None
    rejection_reason: Optional[str] = None
    last_modified_at: Optional[datetime] = None
    last_modified_by: Optional[int] = None
    pdf_path: Optional[str] = None
    created_at: datetime
    # Module 39: present only once this checksheet has actually been digitally signed.
    digital_signature: Optional[DigitalSignatureResponse] = None

    class Config:
        from_attributes = True


class ChecksheetHeaderDetailResponse(ChecksheetHeaderResponse):
    values: List[ChecksheetFieldValueResponse] = Field(default_factory=list)
    status_history: Optional[List[str]] = None
    # Which Minor Inspection review workflow this checksheet's shed visit is governed by.
    # NULL for every checksheet that is not a Minor Inspection equipment instance, and for a
    # visit-less legacy row. 'PER_CHECKSHEET_DSC' is also what an OLD visit carrying no marker
    # row reports, which is exactly the legacy behaviour migration 076 preserved.
    signoff_mode: Optional[str] = None
    # Whether an individual per-checksheet DSC signature is a legal operation on THIS checksheet.
    # False only under SECTION_SIGNOFF, where one combined section signature replaces them. This
    # is advisory for the UI; the signing endpoints enforce it themselves (see
    # digital_signature_v2_service._load_header_for_signing), so a stale or hand-built client
    # cannot sign around it.
    individual_dsc_allowed: bool = True
    # Migration 091 / gate B3 (advisory, single-checksheet read only): a submitted Test After whose
    # maintenance state changed since submission. None = not applicable or Dashboard unreachable.
    ta_evidence_invalidated: Optional[bool] = None


class PaginatedChecksheetResponse(BaseModel):
    items: List[ChecksheetHeaderResponse]
    total: int

    class Config:
        from_attributes = True


class TechnicianFilterOption(BaseModel):
    technician_mobile: str
    technician_name: Optional[str] = None


class ChecksheetFilterEquipmentOption(BaseModel):
    equipment_id: int
    equipment_name: str


class ChecksheetFilterOptionsResponse(BaseModel):
    # Distinct values actually present among the checksheets the requesting user is allowed to
    # see (same scoping as GET /checksheet/ - a Technician/Supervisor never gets an option that
    # would filter to a checksheet they couldn't otherwise view), not every technician/locomotive/
    # equipment in the system - see get_checksheet_filter_options.
    technicians: List[TechnicianFilterOption]
    loco_numbers: List[str]
    equipment: List[ChecksheetFilterEquipmentOption]
