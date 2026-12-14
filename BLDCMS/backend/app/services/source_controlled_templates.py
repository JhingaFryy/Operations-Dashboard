"""Source-generated Minor Inspection templates: provenance, not a lock.

Every Minor Schedule Inspection template is produced by scripts/build_minor_inspection_seed.py from
a transcribed performa JSON and applied as a reviewed migration. The one column that identifies them
is

    checksheet_templates.minor_inspection_equipment_id IS NOT NULL

set by the seed migrations and by nothing else (the create-template API does not accept it). Major,
TB/TA and ad-hoc templates all have it NULL.

`is_source_controlled` (kept under that name for API compatibility) now means "this template
originated from an approved source definition" - shown in the Dashboard as "Source-generated". It
does NOT make the template read-only: an Admin may add, edit, deactivate and archive its fields,
edit its metadata and manage its applicability directly. Those edits change the live template only;
the source JSON, its audit and the historical migrations are never updated from them, and the live
database may intentionally diverge from source history. The authoring rules that keep live edits safe
(provenance never rewritten, no empty requirements, history kept) live in minor_template_authoring.py.

Two things remain here:

  * Mutating a source-generated template requires the Admin role - the same permission that manages
    templates everywhere else. Other roles gain nothing from the lock's removal.
  * Section deletion stays conservative: a section that holds source-generated templates is refused,
    because deleting a section takes many objects with it at once.
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.checksheet_template import ChecksheetTemplate
from app.models.user import User

# Retained for section-delete protection and for clients that still recognise the code.
SOURCE_CONTROLLED_MINOR_TEMPLATE = "SOURCE_CONTROLLED_MINOR_TEMPLATE"


def is_source_controlled_template(template: ChecksheetTemplate | None) -> bool:
    """True for a source-generated Minor Inspection template - the one column that identifies them."""
    return template is not None and template.minor_inspection_equipment_id is not None


def assert_admin_for_source_generated(db: Session, template_id: int | None, user: User) -> None:
    """Source-generated templates are managed by Admins only. Unknown/None template: not our call -
    the endpoint's own 404 handling still applies. Other templates keep their existing permissions."""
    if template_id is None:
        return
    template = db.get(ChecksheetTemplate, template_id)
    if is_source_controlled_template(template) and getattr(user, "role", None) != "Admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")


def assert_section_has_no_source_controlled_templates(db: Session, section_id: int) -> None:
    """Deleting a section would take its templates with it. A section that holds source-generated
    Minor templates (M1-HR, M2-HR, M4-HR, M35-*) is refused."""
    template = (
        db.query(ChecksheetTemplate)
        .filter(ChecksheetTemplate.section_id == section_id,
                ChecksheetTemplate.minor_inspection_equipment_id.isnot(None))
        .first()
    )
    if template is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": SOURCE_CONTROLLED_MINOR_TEMPLATE,
                "message": (
                    "This section holds Minor Inspection checksheets generated from an approved source "
                    "definition, so it cannot be deleted. Deactivate the section or its templates instead."
                ),
                "template_id": template.id,
                "template_code": template.template_code,
            },
        )
