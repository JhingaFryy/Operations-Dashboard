"""Combined Test Before / Test After PDF report - read-only pairing logic.

Scoped strictly by shed_visit_id (the Operations Dashboard visit correlation key - see
ChecksheetHeader.shed_visit_id's own Module Phase 3 docstring). This is the structural guarantee
that a Test Before checksheet from one visit can never be paired with a Test After checksheet from
a different visit: both lookups below are filtered on the same shed_visit_id, nothing else.

Deliberately its own module rather than added to checksheet_service.py - this is presentation/
report composition (read-only, never writes a row), not part of the checksheet CRUD/status-machine
surface that module owns.
"""

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.models.checksheet_header import ChecksheetHeader
from app.models.checksheet_value import ChecksheetValue
from app.models.user import User
from app.services.checksheet_service import authorize_checksheet_access


def _load_stage_header(
    db: Session, shed_visit_id: int, workflow_stage_type: str, template_id: int | None = None
) -> ChecksheetHeader | None:
    return (
        db.query(ChecksheetHeader)
        .options(
            joinedload(ChecksheetHeader.template),
            joinedload(ChecksheetHeader.technician),
            joinedload(ChecksheetHeader.locomotive),
            joinedload(ChecksheetHeader.equipment),
            joinedload(ChecksheetHeader.section),
            joinedload(ChecksheetHeader.digital_signature),
            joinedload(ChecksheetHeader.values).joinedload(ChecksheetValue.field),
        )
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            ChecksheetHeader.workflow_stage_type == workflow_stage_type,
            *( [ChecksheetHeader.template_id == template_id] if template_id is not None else [] ),
        )
        # Deterministic within one performa: the earliest-created checksheet for this
        # visit/stage/template. template_id is what makes the pair honest now that a stage carries
        # more than one performa - "earliest header of the stage" would pair an Electrical/
        # Pneumatic Test Before with a Bogie & Underframe Test After.
        .order_by(ChecksheetHeader.id.asc())
        .first()
    )


def list_stage_templates(db: Session, shed_visit_id: int, workflow_stage_type: str) -> list[int]:
    """Every performa (template_id) this visit has a checksheet for in one stage, earliest first."""
    rows = (
        db.query(ChecksheetHeader.template_id, func.min(ChecksheetHeader.id).label("first_id"))
        .filter(
            ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
            ChecksheetHeader.workflow_stage_type == workflow_stage_type,
        )
        .group_by(ChecksheetHeader.template_id)
        .order_by(func.min(ChecksheetHeader.id).asc())
        .all()
    )
    return [template_id for template_id, _first_id in rows]


def get_tb_ta_pair(
    db: Session, shed_visit_id: int, current_user: User | None = None, template_id: int | None = None
) -> tuple[ChecksheetHeader, ChecksheetHeader | None]:
    """Locates the Test Before and (if it exists yet) Test After checksheets for one
    shed_visit_id. Both lookups are independently filtered by shed_visit_id - there is no code
    path here that could pick up a Test After row from a different visit.

    Refuses (409) rather than silently rendering a mismatched report if the two rows somehow
    disagree on locomotive or template (which, since TEST_BEFORE and TEST_AFTER share one
    template_id by design, also pins technology - see checksheet_template_applicability's Phase 2
    docstring on why technology is never duplicated on the applicability row itself).
    """
    # ONE REPORT PER PERFORMA. A visit's Test Before is now several checksheets on several
    # templates; a report pairs the Test Before and Test After of the SAME template, never the
    # earliest header of each stage. Without an explicit template_id the visit's first Test Before
    # performa is reported, and its own template pins the Test After side.
    if template_id is None:
        available = (list_stage_templates(db, shed_visit_id, "TEST_BEFORE")
                     or list_stage_templates(db, shed_visit_id, "TEST_AFTER"))
        template_id = available[0] if available else None

    tb_header = _load_stage_header(db, shed_visit_id, "TEST_BEFORE", template_id)
    if tb_header is None:
        ta_header = _load_stage_header(db, shed_visit_id, "TEST_AFTER", template_id)
        if ta_header is not None:
            if current_user is not None:
                authorize_checksheet_access(ta_header, current_user, read_only=True)
            # A previously signed combined document remains readable after shed-out.
            from pathlib import Path
            if ta_header.digital_signature and Path(ta_header.pdf_path or '').name.startswith('tbta_'):
                return None, ta_header
            from app.services.tbta_signing_service import resolve_pair
            resolve_pair(db, ta_header, require_approval=False)
            return None, ta_header
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No Test Before checksheet found for shed_visit_id {shed_visit_id}",
        )

    if current_user is not None:
        authorize_checksheet_access(tb_header, current_user, read_only=True)

    # Pinned to the Test Before's own template: a Bogie & Underframe Test After can never be
    # rendered as the Test After column of an Electrical/Pneumatic Test Before.
    ta_header = _load_stage_header(db, shed_visit_id, "TEST_AFTER", tb_header.template_id)
    if ta_header is not None:
        if current_user is not None:
            authorize_checksheet_access(ta_header, current_user, read_only=True)

        if ta_header.locomotive_id != tb_header.locomotive_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Test Before and Test After checksheets for shed_visit_id {shed_visit_id} "
                    "reference different locomotives; refusing to render a mismatched report."
                ),
            )

        tb_technology = getattr(tb_header.locomotive, "technology", None)
        ta_technology = getattr(ta_header.locomotive, "technology", None)
        if tb_technology != ta_technology:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Test Before and Test After checksheets for shed_visit_id {shed_visit_id} "
                    "reference different technologies; refusing to render a mismatched report."
                ),
            )

    return tb_header, ta_header
