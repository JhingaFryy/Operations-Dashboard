from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.activity_log import ActivityLog
from app.models.checksheet_header import ChecksheetHeader
from app.models.section import Section
from app.models.section_equipment_map import SectionEquipmentMap
from app.models.user import User


def get_sections(db: Session):
    return db.query(Section).all()


def create_section(db: Session, name: str, code: str):
    """Create a section.

    `code` is now written, which is the whole repair: sections.code is NOT NULL UNIQUE in the
    database and this function used to omit it, so creating ANY new section raised an
    IntegrityError. Both uniqueness constraints are checked here so the caller gets a 400 naming
    which one collided, rather than a 500 from the database.

    Creating a section grants no capability. Whether it performs Minor Inspection comes from
    app/domain/minor_inspection_sections.REQUIRED_MINOR_SECTIONS, and whether it performs
    checksheet work at all from app/domain/section_capability.
    """
    if db.query(Section).filter(Section.name == name).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Section name already exists"
        )
    if db.query(Section).filter(Section.code == code).first():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Section code already exists"
        )

    section = Section(name=name, code=code)
    db.add(section)
    db.commit()
    db.refresh(section)
    return section


def update_section(db: Session, section_id: int, name: str, code: str | None = None):
    """Rename a section, and re-code it only when a code is explicitly supplied.

    `code is None` LEAVES THE STORED CODE ALONE, deliberately. A section's code is the identity
    Operations Dashboard matches its own authorization against (LOCO_MOVEMENT_SECTION_CODES,
    equipment-section mapping, booking routing), so changing it is a privilege change rather than
    a label change. A rename must not be able to cause one as a side effect.
    """
    section = db.query(Section).filter(Section.id == section_id).first()

    if not section:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Section not found"
        )

    duplicate = db.query(Section).filter(Section.name == name, Section.id != section_id).first()
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Section name already exists"
        )

    if code is not None and code != section.code:
        code_duplicate = (
            db.query(Section).filter(Section.code == code, Section.id != section_id).first()
        )
        if code_duplicate:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Section code already exists"
            )
        section.code = code

    section.name = name
    db.commit()
    db.refresh(section)
    return section


def delete_section(db: Session, section_id: int):
    section = db.query(Section).filter(Section.id == section_id).first()

    if not section:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Section not found"
        )

    linked_user = db.query(User).filter(User.section_id == section_id).first()
    linked_mapping = db.query(SectionEquipmentMap).filter(SectionEquipmentMap.section_id == section_id).first()
    linked_checksheet = db.query(ChecksheetHeader).filter(ChecksheetHeader.section_id == section_id).first()

    if linked_user or linked_mapping or linked_checksheet:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Section is in use and cannot be deleted"
        )

    # activity_logs.section_id is NOT an active-use relationship like the three checked above -
    # it's historical audit trail (e.g. the SECTION_CREATED entry from when this section was made
    # in the first place), which every real section accumulates almost immediately. Blocking
    # deletion on its presence would make virtually every section permanently undeletable; letting
    # it hit the DB's restrictive FK unhandled crashed with a raw 500 instead. The column is
    # nullable and already tolerated as such elsewhere (get_activities() outer-joins section for
    # exactly this reason) - detach it rather than either blocking the delete or losing the log
    # rows themselves.
    db.query(ActivityLog).filter(ActivityLog.section_id == section_id).update({"section_id": None})

    db.delete(section)
    db.commit()
    return {"message": "Section deleted successfully"}
