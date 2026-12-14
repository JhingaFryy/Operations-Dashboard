"""Response schema for GET /shed-visits/{shed_visit_id}/checksheet-work.

This is the technician work-queue the Android "Active Shed Locomotives" flow is built on: given
an authenticated technician (their section is derived from their own User row, never a client-
supplied parameter) and a shed visit, the SERVER decides which checksheets that technician is
authorized and expected to fill for that visit - Android only renders the result. See
app/services/checksheet_work_service.py for the authorization/gating rules this encodes.
"""

from pydantic import BaseModel


class CheckAvailability(BaseModel):
    """One TEST_BEFORE/TEST_AFTER slot for a SHIFT technician.

    `available` is always server-derived. For TEST_AFTER specifically it folds together two
    conditions the technician's own section (SHIFT) cannot see the full picture of: Test Before's
    own status, and every OTHER section's required Minor Inspection checksheets - see
    checksheet_work_service.compute_test_after_availability. `locked_reason` is set whenever
    `available` is False and is safe to render verbatim; it never mentions digital
    signature/DSC as the unlock requirement, per the task brief.
    """

    workflow_stage_type: str
    applicability_id: int | None = None
    template_id: int | None = None
    template_name: str | None = None
    # Migration 091 (parallel Test After), TEST_AFTER only - additive, so older clients that ignore
    # unknown keys (Android) are unaffected. Judged against Operations Dashboard's maintenance state
    # (gate B3). provisional: maintenance is not complete yet (inspection stage not COMPLETED or a
    # blocking defect unattended), so readings saved now cannot be finally submitted.
    # recheck_required: readings taken before the current maintenance state need a SHIFT Supervisor
    # recheck. evidence_invalidated: a submitted Test After whose maintenance state changed since.
    provisional: bool = False
    recheck_required: bool = False
    evidence_invalidated: bool = False
    final_submission_note: str | None = None
    existing_checksheet_id: int | None = None
    existing_status: str | None = None
    available: bool = True
    locked_reason: str | None = None


class InspectionWorkItem(BaseModel):
    """One SCHEDULE_INSPECTION (Minor Inspection) checksheet, already scoped server-side to the
    requesting technician's own section - a non-SHIFT technician never receives another section's
    row here, regardless of what Android asks for."""

    applicability_id: int
    template_id: int
    template_name: str
    section_id: int
    equipment_id: int | None = None
    is_required: bool
    existing_checksheet_id: int | None = None
    existing_status: str | None = None
    # Minor Inspection equipment directory (migrations/028). Set for an equipment checksheet such as
    # M2-HR "A - VCD"; null for any non-directory template. equipment_id above is the LEGACY
    # equipment id and is always null for these rows - the two identities are never mixed.
    minor_inspection_equipment_id: int | None = None
    minor_inspection_equipment_code: str | None = None
    minor_inspection_equipment_name: str | None = None
    # Human label: "A - VCD" for a printed code, otherwise the equipment name. Clients show this.
    minor_inspection_equipment_label: str | None = None
    # Set when the equipment has alternative performas (e.g. pantograph make); each is its own item
    # until one is opened for the visit, after which only that one is returned.
    minor_inspection_performa_variant: str | None = None
    # Result checkpoints of this performa that apply to the visit's real schedule variant.
    applicable_checkpoint_count: int | None = None


class MajorMaintenanceTypeChoice(BaseModel):
    """One (template_id, maintenance_type) option within a MajorEquipmentChoiceItem - e.g.
    Traction Motor's GC vs Overhaul templates (checksheet_templates.id 25/26, both
    equipment_id=26). `maintenance_type` is whatever checksheet_templates.maintenance_type
    actually stores for that template (today, system-wide, only 'GC' and 'OVERHAUL' - both on
    equipment 26 - but this schema does not assume or hardcode either value or that equipment
    id)."""

    template_id: int
    template_name: str
    # Nullable defensively (not by design): every real >1-template equipment in this data
    # (equipment 26) has maintenance_type set on both its templates, since that is the only way
    # they get disambiguated at all - but this schema does not assume that will always be true of
    # future data, and would rather surface a null maintenance_type here than 500 on a data
    # anomaly.
    maintenance_type: str | None = None
    # Shared visibility: each choice is its own requirement (BL-DCMS's Major resolver emits one
    # row per choice), so each carries its own visit instance. Populated only for a DRAFT or
    # REJECTED row to resume - a settled choice is not returned at all.
    existing_checksheet_id: int | None = None
    existing_status: str | None = None


class MajorEquipmentTemplateItem(BaseModel):
    """Pattern A: one piece of equipment mapped to the technician's own section (via
    section_equipment_map, filtered to the locomotive's technology) that resolves to exactly one
    active checksheet_templates row. Equipment with zero matching active templates is never
    turned into one of these (see checksheet_work_service.py's Major resolver) - only equipment
    that is actually actionable is represented.

    `existing_checksheet_id`/`existing_status` are always null for Major work items - Major
    checksheets structurally cannot carry a shed_visit_id under the current
    chk_checksheet_visit_integration_all_or_none/chk_checksheet_schedule_family/
    chk_checksheet_schedule_variant/chk_checksheet_workflow_stage_type CHECK constraints (a MAJOR
    header would need schedule_family='MAJOR', a non-NULL workflow_stage_type Major has no
    stages for, etc.) - see the module docstring in checksheet_work_service.py's Major section.
    The fields are kept on the schema (rather than omitted) so a future phase that resolves this
    blocker (e.g. a migration widening those constraints) is a value change here, not a new
    field."""

    equipment_id: int
    equipment_name: str | None = None
    template_id: int
    template_name: str
    maintenance_type: str | None = None
    existing_checksheet_id: int | None = None
    existing_status: str | None = None


class MajorEquipmentChoiceItem(BaseModel):
    """Pattern C: one piece of equipment (e.g. Traction Motor) that resolves to MORE THAN ONE
    active template for the locomotive's technology, disambiguated only by maintenance_type. The
    choices are always returned explicitly and distinctly - never collapsed to "pick the first"
    or hidden behind a single template_id."""

    equipment_id: int
    equipment_name: str | None = None
    choices: list[MajorMaintenanceTypeChoice]


class MajorDirectChecksheetItem(BaseModel):
    """Pattern B (e.g. M6-HR): a section with no equipment at all, whose Major checksheet
    resolves directly by section_id + locomotive technology - no equipment chooser, and never a
    synthesized/fake equipment row."""

    template_id: int
    template_name: str
    existing_checksheet_id: int | None = None
    existing_status: str | None = None


class ChecksheetWorkResponse(BaseModel):
    """The full work queue for one shed visit, for the calling technician's own section.

    `configured` is False whenever the visit's (schedule_family, schedule_variant) pair isn't one
    this backend has ANY checksheet domain model for at all (see
    app/domain/schedule_matrix.py:SCHEDULE_MATRIX - MINOR/{IA,IB,IC} and MAJOR/{IOH,TOH} are both
    now valid pairs) - this is an honest "not configured yet" signal, never an empty-list
    stand-in for it. It is ALSO False for a MAJOR visit whose section has no Major checksheet
    capability at all (major_status == "NO_CAPABILITY", e.g. PRE-MONSOON/MILL-WRIGHT/MACHINE
    SHOP/CMS Lab - sections with zero mapped equipment and zero equipment-less templates of their
    own) - the same "honest, not a blank success" signal the task brief requires, extended to a
    per-section capability gap rather than only a whole-family gap.

    `major_status`/the three `major_*` item lists are populated only for a MAJOR visit; all are
    null/empty for MINOR (byte-for-byte unchanged from before Major support existed) - see
    major_status's own docstring below and checksheet_work_service.py's dispatch.
    """

    shed_visit_id: int
    loco_number: str
    schedule_family: str | None = None
    schedule_variant: str | None = None
    technology: str | None = None

    section_id: int
    section_name: str | None = None
    is_shift_section: bool

    configured: bool = True
    message: str | None = None

    # SHIFT-only. Always empty for a non-SHIFT technician. MINOR-only (never populated for a
    # MAJOR visit - Major has no TEST_BEFORE/TEST_AFTER workflow stages to represent).
    #
    # A stage carries ONE ITEM PER PERFORMA. A 3_PHASE visit's Test Before is the
    # Electrical/Pneumatic performa AND the Bogie & Underframe performa; each has its own
    # template, its own checksheet, its own status, and must be filled and submitted separately.
    # The stage is complete only when every required performa in it is satisfied. A stage that is
    # not configured at all still returns exactly one item, carrying `available=False` and the
    # reason - never an empty list, which a client could read as "nothing to do".
    test_before_items: list[CheckAvailability] = []
    test_after_items: list[CheckAvailability] = []

    # TRANSITIONAL, for clients built when a stage could only carry one performa: the first item
    # of the corresponding list. An older client therefore keeps seeing exactly what it saw
    # before, and never silently loses work - but it cannot see the second performa, which is why
    # the new Android build reads the lists. Remove once no such client is in the field.
    test_before: CheckAvailability | None = None
    test_after: CheckAvailability | None = None

    # non-SHIFT-only (own-section Minor Inspection). Always empty for a SHIFT technician.
    # MINOR-only, same as test_before/test_after above.
    inspection_items: list[InspectionWorkItem] = []
    # MINOR only: whether EVERY section required for this technology's Minor Inspection has been
    # configured. False means the Inspection stage cannot complete yet even if this section's own
    # work is done (Test After stays locked). Null for MAJOR / unconfigured responses.
    inspection_stage_configuration_complete: bool | None = None

    # MAJOR-only (null for every MINOR response). One of:
    #   "OK"                      - major_equipment_items and/or major_choice_items is non-empty,
    #                                OR major_direct_item is set. message is null.
    #   "NOT_CONFIGURED"          - the section has a Major capability model (equipment-based or
    #                                equipment-less) but nothing resolves for THIS locomotive's
    #                                technology today - all three item fields empty/null, message
    #                                explains why. Mirrors MINOR's own "no work for your section"
    #                                message pattern (configured stays True: the visit's schedule
    #                                domain and the section's capability model both exist).
    #   "AMBIGUOUS_CONFIGURATION" - Pattern B (equipment-less) found more than one active,
    #                                technology-matching template for the section - a data
    #                                problem, never silently resolved by picking one. All item
    #                                fields empty/null, message explains why.
    #   "NO_CAPABILITY"           - the section has no Major checksheet model at all (see
    #                                `configured` above). All item fields empty/null.
    major_status: str | None = None
    major_equipment_items: list[MajorEquipmentTemplateItem] = []
    major_choice_items: list[MajorEquipmentChoiceItem] = []
    major_direct_item: MajorDirectChecksheetItem | None = None
