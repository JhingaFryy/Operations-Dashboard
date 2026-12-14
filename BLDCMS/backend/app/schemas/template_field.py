from datetime import datetime
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel


class TemplateFieldType(str, Enum):
    TEXT = 'text'
    TEXTAREA = 'textarea'
    NUMBER = 'number'
    NUMERIC_RANGE = 'numeric_range'
    GROUP = 'group'
    SELECT = 'select'
    RADIO = 'radio'
    CHECKBOX = 'checkbox'
    DATE = 'date'
    DATETIME = 'datetime'
    BOOLEAN = 'boolean'


class TemplateFieldCreate(BaseModel):
    template_id: int
    field_key: str
    field_label: str
    field_type: TemplateFieldType
    # Optional: give a position instead (insert_before_field_id / insert_after_field_id) and the
    # backend computes every display_order. Omitting all three appends to the end.
    display_order: Optional[int] = None
    required: bool = True
    unit: Optional[str] = None
    default_value: Optional[str] = None
    options: Optional[str] = None
    help_text: Optional[str] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    decimal_precision: Optional[int] = None
    standard_value: Optional[str] = None
    authority_reference: Optional[str] = None
    parent_field_id: Optional[int] = None
    page_number: int = 1
    # Minor Inspection templates only, and required there: the runtime schedule this manually added
    # checkpoint renders on, as a Sch. label ('IA/IB/IC', 'IC', 'IA/IC', ...) materialized by the
    # schedule resolver. It is NOT source provenance - a manual field has none.
    schedule_label: Optional[str] = None
    # Anchored placement: "put this new checkpoint before / after that one". The backend renumbers
    # the whole template in one transaction, so adding at position 7 of a 300-row template never
    # means renumbering 8..300 by hand.
    insert_before_field_id: Optional[int] = None
    insert_after_field_id: Optional[int] = None
    # migrations/090: bound inclusivity (default inclusive, as always) and the message shown with a
    # FAIL result. Per-locomotive-model scope (migrations/060/064) is now Admin-editable too.
    min_inclusive: Optional[bool] = None
    max_inclusive: Optional[bool] = None
    validation_message: Optional[str] = None
    loco_models: Optional[List[str]] = None
    required_for_loco_models: Optional[List[str]] = None


class TemplateFieldUpdate(BaseModel):
    field_key: Optional[str] = None
    field_label: Optional[str] = None
    field_type: Optional[TemplateFieldType] = None
    display_order: Optional[int] = None
    required: Optional[bool] = None
    unit: Optional[str] = None
    default_value: Optional[str] = None
    options: Optional[str] = None
    help_text: Optional[str] = None
    is_active: Optional[bool] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    decimal_precision: Optional[int] = None
    standard_value: Optional[str] = None
    authority_reference: Optional[str] = None
    parent_field_id: Optional[int] = None
    page_number: Optional[int] = None
    # Minor Inspection checkpoints only: replace the field's RUNTIME schedule. The printed
    # source_schedule_label (provenance) is never changed by this.
    schedule_label: Optional[str] = None
    # migrations/090: bound inclusivity (default inclusive, as always) and the message shown with a
    # FAIL result. Per-locomotive-model scope (migrations/060/064) is now Admin-editable too.
    min_inclusive: Optional[bool] = None
    max_inclusive: Optional[bool] = None
    validation_message: Optional[str] = None
    loco_models: Optional[List[str]] = None
    required_for_loco_models: Optional[List[str]] = None


class TemplateFieldResponse(BaseModel):
    id: int
    template_id: int
    field_key: str
    field_label: str
    field_type: TemplateFieldType
    display_order: int
    required: bool
    unit: Optional[str] = None
    default_value: Optional[str] = None
    options: Optional[str] = None
    help_text: Optional[str] = None
    is_active: bool
    # Archival status (set by DELETE when blocked by real historical checksheet_value
    # references) - never settable via Create/Update, only ever produced by delete_field().
    is_deleted: bool = False
    deleted_at: Optional[datetime] = None
    min_value: Optional[float] = None
    max_value: Optional[float] = None
    decimal_precision: Optional[int] = None
    standard_value: Optional[str] = None
    authority_reference: Optional[str] = None
    parent_field_id: Optional[int] = None
    page_number: int = 1
    # Minor Inspection checkpoint provenance (migrations/028) - null for every other template.
    source_serial_no: Optional[str] = None
    source_schedule_label: Optional[str] = None
    schedule_variants: Optional[List[str]] = None
    # Minor Inspection instance metadata (migration 031): a per-checksheet identification value such as
    # a pantograph serial number - not a checkpoint, never schedule-filtered, optional.
    instance_metadata: bool = False
    source_group_label: Optional[str] = None
    source_page: Optional[int] = None
    # The field's current runtime schedule as a Sch. label (derived from schedule_variants).
    runtime_schedule_label: Optional[str] = None
    # True when the owning template originated from an approved source definition ("Source-generated").
    # Provenance only - it does not make the field read-only.
    is_source_controlled: bool = False
    # A field added live to a source-generated template: no printed source row exists for it.
    is_manually_added: bool = False
    # Saved checksheet values reference this field: DELETE archives it, and its type may only change
    # within text / textarea / select / radio.
    has_checksheet_values: bool = False
    # migrations/090
    min_inclusive: bool = True
    max_inclusive: bool = True
    validation_message: Optional[str] = None
    retired_options: Optional[str] = None
    revision_of_field_id: Optional[int] = None
    loco_models: Optional[List[str]] = None
    required_for_loco_models: Optional[List[str]] = None

    class Config:
        from_attributes = True


class TemplateFieldRevise(TemplateFieldUpdate):
    """POST /template-fields/{id}/revise: the changes for the successor of an answered field. The
    current field is archived unchanged; field_key may not be changed (it is the stable identity)."""
    # A revision keeps the template id, so OPEN checksheets of this template (drafts, submitted,
    # rejected) see it at once. Refused with 409 OPEN_CHECKSHEETS_AFFECTED unless acknowledged.
    acknowledge_open_checksheets: bool = False


class TemplateFieldOptionChange(BaseModel):
    option: str


class TemplateFieldClone(BaseModel):
    """POST /template-fields/{id}/clone: copies a checkpoint (not its answers) next to itself, or into
    another group of the same template. field_key must be new."""
    field_key: str
    field_label: Optional[str] = None
    parent_field_id: Optional[int] = None
    schedule_label: Optional[str] = None
