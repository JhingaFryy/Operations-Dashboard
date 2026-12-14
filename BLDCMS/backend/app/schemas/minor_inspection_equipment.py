"""Request/response shapes for Minor Inspection equipment administration.

WHAT IS ABSENT IS DELIBERATE, in both directions.

No `description`: minor_inspection_equipment has no such column. A field the server would have to
discard is worse than no field, because an administrator who types into it believes it was saved.

No `source_code` on update, and no `technology` on update: both are fixed at creation. source_code
is the stable section-local identifier that seed and reference migrations resolve equipment by, and
technology scopes BOTH unique constraints as well as deciding which locomotives resolve this
equipment at all. Renaming is safe; re-identifying is not.

No section on update either - moving an equipment has to re-home its display_order, so it is its
own endpoint with its own audit action (see change_section).
"""

from typing import Optional

from pydantic import BaseModel, Field


class MinorEquipmentResponse(BaseModel):
    id: int
    name: str
    source_code: str
    source_code_is_printed: bool
    #: What people are shown - the code is only prefixed when it is actually printed on the
    #: performa, so a synthetic code never leaks into the UI.
    display_label: str
    section_id: int
    section_name: str
    technology: str
    display_order: int
    is_active: bool
    loco_models: Optional[list[str]] = None
    #: Templates (performas) using this equipment. The administrator needs this BEFORE acting:
    #: deactivating equipment with active templates stops future requirements being generated.
    template_count: int = 0
    active_template_count: int = 0


class MinorEquipmentTemplateItem(BaseModel):
    id: int
    template_code: str
    template_name: str
    section_name: Optional[str] = None
    technology: str
    performa_variant: Optional[str] = None
    is_active: bool


class CreateMinorEquipmentRequest(BaseModel):
    section_id: int
    technology: str
    source_code: str = Field(..., max_length=40)
    name: str = Field(..., max_length=200)
    #: Omitted means "append at the end of this section and technology", which is what an
    #: administrator adding one new item almost always wants and cannot collide.
    display_order: Optional[int] = None
    source_code_is_printed: bool = False
    #: None/omitted = every locomotive model of this technology. A non-empty list restricts it.
    loco_models: Optional[list[str]] = None


class UpdateMinorEquipmentRequest(BaseModel):
    """Every field optional - this is a partial update, and an omitted field is NOT a change.

    loco_models needs the omitted/null distinction: null means "clear the restriction, applies to
    every model", which is a real and different intent from "leave the restriction alone". The
    service is told which, via a separate flag derived from model_fields_set.
    """

    name: Optional[str] = Field(default=None, max_length=200)
    is_active: Optional[bool] = None
    loco_models: Optional[list[str]] = None


class ChangeMinorEquipmentSectionRequest(BaseModel):
    section_id: int


class ReorderMinorEquipmentRequest(BaseModel):
    section_id: int
    technology: str
    #: EVERY equipment id in that (section, technology), in the new order. The service rejects a
    #: partial list: renumbering half a group would silently reposition the rest.
    ordered_ids: list[int]
