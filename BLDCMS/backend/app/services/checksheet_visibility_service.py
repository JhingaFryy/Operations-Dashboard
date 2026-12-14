"""Shared-checksheet visibility: one checksheet per requirement per shed visit, for everyone.

THE RULE
Within one shed visit, once the checksheet for a requirement has been SUBMITTED by any technician,
that requirement is no longer actionable work for ANYONE. It disappears from every technician's
work list and no second instance can be created for it. It comes back only if a Supervisor
REJECTS it - and then the SAME row is resumed and corrected, never a new one.

    DRAFT        -> actionable (resume the existing row - unchanged behaviour)
    SUBMITTED    -> hidden from work lists, creation refused
    UNDER_REVIEW -> hidden from work lists, creation refused
    APPROVED     -> hidden from work lists, creation refused
    REJECTED     -> actionable again, resuming the SAME row

THE BOUNDARY IS THE SHED VISIT, NEVER THE LOCOMOTIVE
Everything below is keyed on (shed_visit_id, requirement identity). The same locomotive arriving
again gets a new shed_visit_id and therefore a completely fresh set of work; an IA visit's
submitted checksheet cannot hide an IB visit's requirement, because they are different visits.
Loco number, schedule name and variant are never used as the key.

REQUIREMENT IDENTITY - REUSED, NOT REINVENTED
Each family keeps the identity the rest of this codebase already uses:
  * Minor Inspection -> (visit, SCHEDULE_INSPECTION, minor_inspection_equipment_id), owned by
    minor_inspection_service.find_instance() and enforced by the DB's own
    uq_checksheet_minor_inspection_instance index. An equipment's alternative performas share ONE
    identity, so opening one make settles that requirement and the other makes stop being offered.
  * Minor TB/TA -> (visit, workflow_stage_type). One Test Before and one Test After per visit -
    which is exactly what the stage model already means; the 3-phase TB/TA shared-template
    arrangement is unaffected because the stage, not the template, is the key.
  * Major -> (visit, template_id, section_id, equipment_id, maintenance_type) - the same tuple
    Major applicability resolves on, so Pattern A (section/equipment), Pattern B (equipment-NULL
    direct) and Pattern C (equipment + maintenance_type) each settle independently and a GC
    checksheet never settles an OVERHAUL requirement.

WHAT THIS IS NOT
It hides work; it never deletes or alters a checksheet. Every row stays fully readable for
Supervisor review, PDF, reporting, analytics, the READY gate and the Shed Out gate - the
integration endpoints (app/api/integration.py) deliberately keep returning completed rows, which
is what Operations Dashboard's readiness reconciliation depends on.
"""

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.models.checksheet_header import ChecksheetHeader

# The statuses that make a requirement settled for the whole visit. Identical to
# checksheet_work_service.OPERATIONALLY_SATISFIED_STATUSES and to the Android app's
# ChecksheetStatus.OPERATIONALLY_SATISFIED - the same three states, not a new vocabulary.
SHARED_SETTLED_STATUSES = frozenset({"SUBMITTED", "UNDER_REVIEW", "APPROVED"})

# The statuses that keep a requirement open for work. REJECTED is here on purpose: a rejected
# checksheet must come back to the technicians and be corrected in place.
ACTIONABLE_STATUSES = frozenset({"DRAFT", "REJECTED"})

CHECKSHEET_ALREADY_SUBMITTED = "CHECKSHEET_ALREADY_SUBMITTED"

ALREADY_SUBMITTED_MESSAGE = (
    "This checksheet has already been submitted for this shed visit and is no longer available. "
    "Refresh your work list."
)


def is_settled(header: ChecksheetHeader | None) -> bool:
    """True when this requirement is done as far as the shed floor is concerned."""
    return header is not None and header.status in SHARED_SETTLED_STATUSES


def is_actionable(header: ChecksheetHeader | None) -> bool:
    """True when a technician may still work on this requirement: nothing exists yet (create), or
    the existing row is a DRAFT / REJECTED one to resume."""
    return header is None or header.status in ACTIONABLE_STATUSES


def already_submitted_error(existing: ChecksheetHeader) -> HTTPException:
    """The stale-client answer. Carries the settled row's id and status so the client can say what
    happened and refresh, rather than showing a bare conflict."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": CHECKSHEET_ALREADY_SUBMITTED,
            "message": ALREADY_SUBMITTED_MESSAGE,
            "existing_checksheet_id": existing.id,
            "existing_status": existing.status,
        },
    )


def find_stage_instance(
    db: Session, shed_visit_id: int, workflow_stage_type: str, template_id: int | None = None
) -> ChecksheetHeader | None:
    """This visit's Test Before / Test After checksheet FOR ONE PERFORMA.

    The identity is (visit, stage, template). A stage now carries more than one performa - a
    3_PHASE visit's Test Before is the Electrical/Pneumatic performa AND the Bogie & Underframe
    one - and each is independently created, filled and submitted, so keying on the stage alone
    would make the second performa look like a duplicate of the first and silently resume it.
    What must still never happen is TWO instances of the SAME performa in the same stage, which is
    exactly what template_id pins.

    template_id=None keeps the old stage-wide lookup for callers that genuinely want "any
    instance of this stage", such as a stage-wide display fallback.
    """
    query = db.query(ChecksheetHeader).filter(
        ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
        ChecksheetHeader.workflow_stage_type == workflow_stage_type,
    )
    if template_id is not None:
        query = query.filter(ChecksheetHeader.template_id == template_id)
    return query.order_by(ChecksheetHeader.id).first()


def find_major_instance(
    db: Session,
    shed_visit_id: int,
    template_id: int,
    section_id: int | None,
    equipment_id: int | None,
    maintenance_type: str | None,
) -> ChecksheetHeader | None:
    """The visit's checksheet for one Major requirement.

    maintenance_type is part of the key because Pattern C resolves one equipment to several
    templates distinguished only by it. equipment_id is compared as NULL for Pattern B (a
    section-level direct template), so a direct requirement is settled only by its own checksheet.
    """
    query = db.query(ChecksheetHeader).filter(
        ChecksheetHeader.superseded_at.is_(None), ChecksheetHeader.shed_visit_id == shed_visit_id,
        ChecksheetHeader.workflow_stage_type.is_(None),
        ChecksheetHeader.template_id == template_id,
    )
    query = _match(query, ChecksheetHeader.section_id, section_id)
    query = _match(query, ChecksheetHeader.equipment_id, equipment_id)
    query = _match(query, ChecksheetHeader.maintenance_type, maintenance_type)
    return query.order_by(ChecksheetHeader.id).first()


def _match(query, column, value):
    return query.filter(column.is_(None) if value is None else column == value)


def assert_requirement_actionable(db: Session, checksheet) -> None:
    """Refuses a create whose requirement is already settled for this shed visit - the server-side
    half of the rule, which is the half that matters: two technicians with the same work list open
    is the normal case, and the loser of that race must be told, not allowed to write a duplicate.

    Minor Inspection equipment is NOT handled here: minor_inspection_service.validate_new_instance
    already refuses every duplicate for that identity (and the DB unique index backs it up), so
    this would be a second implementation of a rule that already works. This covers the two
    identities that had no such guard: Minor TB/TA and Major.
    """
    if checksheet.shed_visit_id is None:
        return  # not visit-correlated; _ensure_active_shed_visit_ownership has already refused it.

    if checksheet.workflow_stage_type in ("TEST_BEFORE", "TEST_AFTER"):
        # (visit, stage, template): a DIFFERENT performa in the same stage is new work, not a
        # duplicate - see find_stage_instance.
        existing = find_stage_instance(
            db, checksheet.shed_visit_id, checksheet.workflow_stage_type, checksheet.template_id
        )
    elif checksheet.schedule_family == "MAJOR":
        existing = find_major_instance(
            db,
            checksheet.shed_visit_id,
            checksheet.template_id,
            checksheet.section_id,
            checksheet.equipment_id,
            checksheet.maintenance_type,
        )
    else:
        return

    if existing is None:
        return
    if is_settled(existing):
        raise already_submitted_error(existing)
    # DRAFT or REJECTED: the row is still open, so it is resumed rather than duplicated. Same
    # answer the Minor Inspection identity already gives, with the existing id to open.
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "CHECKSHEET_ALREADY_EXISTS",
            "message": (
                "A checksheet for this work already exists for this shed visit; open the existing "
                "checksheet instead of creating another."
            ),
            "existing_checksheet_id": existing.id,
            "existing_status": existing.status,
        },
    )
