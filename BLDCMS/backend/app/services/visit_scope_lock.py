"""Cross-service scope coordination for a shed visit (migration 094, PPIO Phase 2A) - BL-DCMS side.

Identical contract to Operations Dashboard's app/services/visit_scope_lock.py; both call the SAME
database function, ppio_lock_visit_scope(visit, exclusive, expected_revision), so the two services
share one lock per visit with no shared code and no table privilege (advisory lock, namespace 940001).

Phase 2B wiring (not done in 2A): a scope-dependent BL write - checksheet submission/approval,
section sign-off prepare/complete, Test After stamping - calls lock_for_scope_write() FIRST in its
transaction, BEFORE its scope check (which may be an HTTP call to Operations Dashboard), and commits
while still holding it. A revision (EXCLUSIVE, in Operations Dashboard) can then never commit between
that check and that commit. Pass the revision the client validated against as expected_revision to
be refused with SCHEDULE_REVISED when it moved on. SQLite (unit tests) has no advisory locks: there
the call returns None and protects nothing.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

LOCK_TIMEOUT = "5s"


class ScheduleRevisedError(Exception):
    """The visit's schedule revision is no longer the one the caller validated against."""


def lock_for_scope_write(db: Session, shed_visit_id: int, expected_revision: int | None = None) -> int | None:
    """SHARED scope lock for the rest of the current transaction; returns the visit's revision."""
    if db.get_bind().dialect.name != "postgresql":
        return None
    db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    try:
        return db.execute(
            text("SELECT ppio_lock_visit_scope(:v, false, :e)"),
            {"v": int(shed_visit_id), "e": expected_revision},
        ).scalar_one()
    except DBAPIError as exc:
        if "SCHEDULE_REVISED" in str(exc.orig):
            db.rollback()
            raise ScheduleRevisedError(str(exc.orig).splitlines()[0]) from exc
        raise


# ------------------------------------------------------------- Phase 2B: write-path guards ------
#
# Every scope-dependent BL write calls guard_checksheet_write / guard_visit_write FIRST - before any
# row lock and before any scope check (remote or local) - and commits while still holding the lock.
# A revision (Operations Dashboard, EXCLUSIVE) therefore commits either entirely before the write
# (the write then sees the superseded marker / revised scope below and is refused) or entirely after
# it (the revision then sees, and reconciles, the committed write). Never in between.
#
# Refusals are plain strings beginning "Schedule mismatch:" - APK 1.10 renders that as "This
# checksheet does not match the shed visit's schedule. Refresh your work list." and keeps its draft.

from fastapi import HTTPException, status as _status


def _pg(db: Session) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def active_package_version(db: Session, shed_visit_id: int) -> int | None:
    """The visit's ACTIVE work-package version (Operations Dashboard table, same database)."""
    if not _pg(db):
        return None
    return db.execute(text("SELECT version FROM shed_visit_checksheet_packages "
                           "WHERE shed_visit_id = :v AND superseded_at IS NULL"), {"v": int(shed_visit_id)}).scalar()


def _conflict(message: str) -> HTTPException:
    return HTTPException(status_code=_status.HTTP_409_CONFLICT, detail=message)


def guard_visit_write(db: Session, shed_visit_id: int | None) -> int | None:
    """SHARED scope lock for a visit-level write. Returns the visit's schedule revision."""
    if shed_visit_id is None:
        return None
    try:
        revision = lock_for_scope_write(db, shed_visit_id)
    except DBAPIError as exc:
        db.rollback()
        raise HTTPException(status_code=_status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="The shed visit is being re-planned right now. Your draft is retained - try again "
                                   "in a moment.") from exc
    _check_expected_scope(db, shed_visit_id)
    return revision


def _check_expected_scope(db: Session, shed_visit_id: int) -> None:
    """PPIO Phase 2D: under the shared lock, a client-declared scope version must still be the active one."""
    from app.core.expected_scope import expected_scope_version

    expected = expected_scope_version()
    if expected is None:
        return
    actual = active_package_version(db, shed_visit_id)
    if actual is None and not _pg(db):
        return                                   # SQLite unit tests carry no OD package table
    if expected != (actual or 1):
        db.rollback()
        raise HTTPException(status_code=_status.HTTP_409_CONFLICT, detail={
            "code": "SCOPE_CHANGED", "expected_scope_version": expected, "current_scope_version": actual,
            "message": f"Schedule mismatch: shed visit {shed_visit_id}'s maintenance scope was revised by PPIO "
                       f"(scope {expected} -> {actual}). Nothing was saved - reload to see the current scope."})


CLOSED_VISIT_READ_ONLY = "CLOSED_VISIT_READ_ONLY"


def is_closed_visit(db: Session, shed_visit_id: int | None) -> bool:
    """Whether the visit has been Shed Out (shed_visits.status = 'CLOSED'). False when there is no visit, and when
    the shared shed_visits table is not present at all (unit-test databases without Operations Dashboard's schema)."""
    if shed_visit_id is None:
        return False
    from sqlalchemy import inspect as _inspect
    if db.get_bind().dialect.name != "postgresql" and not _inspect(db.get_bind()).has_table("shed_visits"):
        return False
    return db.execute(text("SELECT status FROM shed_visits WHERE id = :v"), {"v": int(shed_visit_id)}).scalar() == "CLOSED"


def refuse_closed_visit_write(db: Session, shed_visit_id: int | None) -> None:
    """Historical-visibility hotfix: a visit that has been Shed Out (CLOSED) is a historical record. Its checksheets
    can no longer be created, edited, deleted, submitted, rejected or Test-After-rechecked through BL-DCMS -
    whatever the client. SHIFT workflow correction (2026-12-10): the Supervisor REVIEW of a checksheet that was
    already submitted before Shed Out (SUBMITTED -> UNDER_REVIEW -> APPROVED, and its digital signature) is not a
    change to the record and stays possible - see checksheet_service.change_checksheet_status, the one caller that
    decides that, and closed_visit_review_allowed below. Section sign-off and PDF generation/retrieval do not call
    this. Fails open only when the shared shed_visits table is not present at all."""
    if is_closed_visit(db, shed_visit_id):
        raise HTTPException(status_code=_status.HTTP_409_CONFLICT, detail={
            "code": CLOSED_VISIT_READ_ONLY,
            "message": "This locomotive has been Shed Out. Its checksheets are a historical record and cannot be "
                       "changed. They remain viewable, and signed documents remain downloadable."})


#: The only status changes allowed on a Shed-Out visit: a Supervisor's review of work submitted before Shed Out.
#: Never DRAFT/REJECTED -> SUBMITTED (new evidence) and never -> REJECTED (it would reopen the record for editing).
CLOSED_VISIT_REVIEW_TRANSITIONS = {("SUBMITTED", "UNDER_REVIEW"), ("SUBMITTED", "APPROVED"), ("UNDER_REVIEW", "APPROVED")}


def closed_visit_review_allowed(current_status: str, next_status: str) -> bool:
    return (getattr(current_status, "value", current_status), getattr(next_status, "value", next_status)) \
        in CLOSED_VISIT_REVIEW_TRANSITIONS


def guard_checksheet_write(db: Session, header) -> None:
    """guard_visit_write for the header's visit, then - UNDER the lock - refuse a form a schedule
    revision superseded. Re-read from the database, never from the session's earlier snapshot."""
    if header is None or header.shed_visit_id is None:
        return
    guard_visit_write(db, header.shed_visit_id)
    if not _pg(db):
        superseded = getattr(header, "superseded_at", None)
    else:
        superseded = db.execute(text("SELECT superseded_at FROM checksheet_header WHERE id = :i"),
                                {"i": int(header.id)}).scalar()
    if superseded is not None:
        raise _conflict(
            f"Schedule mismatch: checksheet {header.id} was superseded by a schedule revision of shed visit "
            f"{header.shed_visit_id} and is kept as history. Refresh your work list; your draft is retained.")


TEST_BEFORE_NOT_PRE_MAINTENANCE = "TEST_BEFORE_NOT_PRE_MAINTENANCE"


def refuse_test_before_after_maintenance_began(db: Session, shed_visit_id: int | None, package) -> None:
    """PPIO Phase 2C: on a REVISED scope (package version >= 2) whose maintenance already began (the
    schedule was started - possibly under the previous Major or Minor scope), a NEW Test Before form would
    be recorded after maintenance and so could not honestly be a pre-maintenance test. Refused; nothing is
    back-dated and no waiver is invented. A Test Before carried unchanged by the revision is unaffected
    (its stage is already satisfied, so no new form is needed). Unrevised visits: no change."""
    if shed_visit_id is None or not getattr(package, "scope_revised", False) or not _pg(db):
        return
    started = db.execute(text("SELECT schedule_started_at FROM shed_visits WHERE id = :v"),
                         {"v": int(shed_visit_id)}).scalar()
    if started is not None:
        # Plain-string detail on purpose: APK 1.10 maps "Schedule mismatch" to "...Refresh your work list" and
        # keeps the draft; a structured code it does not know would degrade to its generic failure text.
        raise HTTPException(status_code=_status.HTTP_409_CONFLICT, detail=(
            f"Schedule mismatch: {TEST_BEFORE_NOT_PRE_MAINTENANCE} - maintenance on this locomotive already began before "
            "its schedule was revised, so a Test Before recorded now would not be a pre-maintenance test. Refresh your "
            "work list; your draft is retained."))
