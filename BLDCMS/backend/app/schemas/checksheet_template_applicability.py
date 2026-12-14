from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class ChecksheetTemplateApplicabilityCreate(BaseModel):
    template_id: int
    schedule_family: str
    schedule_variant: str
    workflow_stage_type: str
    # No default - see the model's docstring on why this must always be an explicit choice.
    is_required: bool


class ChecksheetTemplateApplicabilityUpdate(BaseModel):
    # template_id and the three identity dimensions are intentionally not editable here - the
    # identity of a mapping (which template, for which schedule/stage) is what the unique
    # constraint protects; changing it is really "retire this mapping, create a different one",
    # not an update. Only the two flags that describe how the mapping behaves are mutable.
    is_required: Optional[bool] = None
    is_active: Optional[bool] = None


class ChecksheetTemplateApplicabilityResponse(BaseModel):
    id: int
    template_id: int
    schedule_family: str
    schedule_variant: str
    workflow_stage_type: str
    is_required: bool
    is_active: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class ResolvedApplicableTemplate(BaseModel):
    """One row of a resolver result - the applicability mapping plus enough of its template's
    own identity that a caller doesn't need a second round-trip to checksheet_templates just to
    show/use the result."""

    applicability_id: int
    template_id: int
    template_code: str
    template_name: str
    version: int
    equipment_id: Optional[int] = None
    section_id: Optional[int] = None
    technology: str
    is_required: bool

    class Config:
        from_attributes = True


# ------------------------------------------------------------ one configuration per template/stage --
# The Dashboard edits ALL Minor schedule variants of one (template, schedule family, workflow stage) at
# once. Storage is unchanged: one checksheet_template_applicability row per variant (the unique
# identity), so every resolver, frozen package and history keeps working exactly as before.


class ApplicabilityConfigResponse(BaseModel):
    template_id: int
    schedule_family: str
    workflow_stage_type: str
    #: Every mapping row of this group, active or not, in variant order.
    mappings: list[ChecksheetTemplateApplicabilityResponse]
    #: Opaque fingerprint of `mappings`; send it back as expected_signature so a concurrent edit is
    #: detected instead of overwritten.
    signature: str


class ApplicabilityBulkRequest(BaseModel):
    template_id: int
    schedule_family: str = "MINOR"
    workflow_stage_type: str
    #: The variants that must be ACTIVE after the save. Variants not listed that are currently active
    #: are deactivated - only with confirm_deactivate_removed. Inactive, unlisted rows are untouched.
    schedule_variants: list[str]
    #: Applied to every listed variant.
    is_required: bool
    confirm_deactivate_removed: bool = False
    acknowledge_open_visits: bool = False
    expected_signature: Optional[str] = None
    #: Plan only: validate and report, change nothing.
    dry_run: bool = False


class ApplicabilityVariantChange(BaseModel):
    schedule_variant: str
    #: CREATE | REACTIVATE | UPDATE | DEACTIVATE | UNCHANGED
    action: str
    applicability_id: Optional[int] = None
    before: Optional[dict] = None
    after: Optional[dict] = None


class ApplicabilityOpenVisitImpact(BaseModel):
    #: Variants whose effective requirement changes with this save.
    affected_variants: list[str]
    #: Open Minor visits of an affected variant whose work package is frozen - NOT changed (they keep
    #: the requirements frozen at Shed In); reported for information.
    frozen_open_visits: int
    #: Open Minor visits of an affected variant with NO frozen package - their work follows live
    #: applicability, so this save changes it. Requires acknowledge_open_visits.
    unfrozen_open_visits: int


class ApplicabilityBulkResponse(BaseModel):
    template_id: int
    schedule_family: str
    workflow_stage_type: str
    dry_run: bool
    applied: bool
    changes: list[ApplicabilityVariantChange]
    #: Active variants this save would deactivate - each needs confirm_deactivate_removed.
    removals_needing_confirmation: list[str]
    open_visits: ApplicabilityOpenVisitImpact
    #: Dry run only: reasons this save would be refused (e.g. a variant with no checkpoint to fill).
    problems: list[str] = []
    mappings: list[ChecksheetTemplateApplicabilityResponse]
    signature: str
