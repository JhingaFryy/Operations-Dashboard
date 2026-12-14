"""Checksheet Builder document (migrations/108). One JSON document per draft; see
app/services/checksheet_builder_service.py for what each part becomes on publish."""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field


class BuilderBasic(BaseModel):
    name: str = ""
    description: Optional[str] = None
    schedule_family: Literal["MAJOR", "MINOR"] = "MAJOR"
    # MINOR only: which Minor workflow stage(s) the checksheet belongs to. TEST_BEFORE_AND_AFTER is one
    # template offered at both stages (existing shape, e.g. Loco Bogie & Under Frame TB/TA).
    minor_kind: Optional[Literal["INSPECTION", "TEST_BEFORE", "TEST_AFTER", "TEST_BEFORE_AND_AFTER"]] = None
    # MINOR only: the schedule types (IA, IA0, IB, IC, IC0) it is offered on.
    schedule_variants: List[str] = Field(default_factory=list)
    # MINOR only: required (counts toward completion) or optional on those schedules.
    required: bool = True
    # MAJOR only: disambiguates two active templates of one equipment (e.g. GC / OVERHAUL).
    maintenance_type: Optional[str] = None
    section_id: Optional[int] = None
    technology: Optional[Literal["3_PHASE", "CONVENTIONAL"]] = None
    # Locomotive types this configuration is for. Applied to a NEW Minor Inspection slot; for every other
    # configuration it is informational (Major resolution has no template-level model filter - see the
    # compatibility notes the plan returns).
    loco_models: List[str] = Field(default_factory=list)


class BuilderEquipment(BaseModel):
    # MAJOR: NONE = a section-level checksheet (no equipment); EXISTING / NEW = an equipment checksheet.
    # MINOR Test Before / Test After: always NONE. MINOR Inspection: uses the slot fields below.
    mode: Literal["NONE", "EXISTING", "NEW"] = "NONE"
    equipment_id: Optional[int] = None
    new_code: Optional[str] = None
    new_name: Optional[str] = None
    new_description: Optional[str] = None
    # Explicit Admin acknowledgement to ADD this section's mapping for equipment already mapped to another
    # section. Existing mappings are never changed or removed.
    allow_shared_mapping: bool = False
    slot_mode: Literal["EXISTING", "NEW"] = "EXISTING"
    slot_id: Optional[int] = None
    new_slot_name: Optional[str] = None
    new_slot_code: Optional[str] = None
    performa_variant: Optional[str] = None


class BuilderTemplate(BaseModel):
    # NEW: a new template. CLONE: a new template whose fields were copied from source_template_id (the
    # fields are in the document; the source is recorded for audit). NEW_VERSION: the next version of
    # source_template_id (same code); publishing it archives the source.
    mode: Literal["NEW", "CLONE", "NEW_VERSION"] = "NEW"
    source_template_id: Optional[int] = None
    template_code: Optional[str] = None


class BuilderField(BaseModel):
    client_id: str
    # The field of source_template_id this row came from (NEW_VERSION only).
    source_field_id: Optional[int] = None
    field_key: str = ""
    field_label: str = ""
    field_type: str = "text"
    required: bool = True
    unit: Optional[str] = None
    default_value: Optional[str] = None
    options: List[str] = Field(default_factory=list)
    help_text: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    decimal_precision: Optional[int] = None
    standard_value: Optional[str] = None
    authority_reference: Optional[str] = None
    validation_message: Optional[str] = None
    parent_client_id: Optional[str] = None
    page_number: int = 1
    # Minor Inspection checkpoints only: 'IA/IB/IC', 'IC', ...
    schedule_label: Optional[str] = None
    loco_models: Optional[List[str]] = None
    # Read-only: a Minor Inspection identification prompt carried over by NEW_VERSION.
    instance_metadata: bool = False


class BuilderDocument(BaseModel):
    basic: BuilderBasic = Field(default_factory=BuilderBasic)
    equipment: BuilderEquipment = Field(default_factory=BuilderEquipment)
    template: BuilderTemplate = Field(default_factory=BuilderTemplate)
    fields: List[BuilderField] = Field(default_factory=list)


class BuilderDraftSave(BaseModel):
    document: BuilderDocument
    # Required when updating: the revision the client last loaded (optimistic concurrency).
    expected_revision: Optional[int] = None


class BuilderPublishRequest(BaseModel):
    expected_revision: int


class BuilderSubmitRequest(BaseModel):
    expected_revision: int


class BuilderReturnRequest(BaseModel):
    expected_revision: int
    note: str = Field(..., min_length=1, max_length=1000)
