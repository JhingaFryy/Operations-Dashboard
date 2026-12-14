"""Cross-service scope coordination for a shed visit (migration 094, PPIO Phase 2A).

THE PROBLEM. A schedule revision changes what a visit's scope IS. A write that depends on the
current scope - checksheet submission/approval, section sign-off, stage completion, Mark Ready, Shed
Out - checks the scope and then commits. If a revision commits between that check and that commit,
the write lands against scope that no longer exists. BL-DCMS and Operations Dashboard are separate
processes, so no in-process lock helps, and an HTTP pre-check alone is not atomic.

THE MECHANISM. Both services share one PostgreSQL database, so the coordination lives there:
ppio_lock_visit_scope(visit, exclusive, expected_revision) takes a TRANSACTION-SCOPED advisory lock
on the visit (namespace 940001) and returns the visit's schedule_revision read after the lock.
  * scope-dependent writers take it SHARED, at the START of their transaction, before their scope
    check, and hold it to COMMIT - many writers proceed in parallel;
  * initial assignment and (Phase 2B) revision take it EXCLUSIVE - they wait for every in-flight
    writer to commit or roll back, and every new writer waits for them.
So no revision can commit between any writer's scope check and that writer's commit - even when the
check itself is an HTTP call to the other service, because the caller holds the lock across it.
`expected_revision` lets a writer that validated scope EARLIER (e.g. a client-held form) be refused
with SQLSTATE 40001 "SCHEDULE_REVISED" if the visit moved on.

RULES FOR CALLERS (Phase 2B wires these):
  * take the lock FIRST in the transaction and never release it early (it ends with the transaction);
  * an EXCLUSIVE holder must not make an HTTP call whose handler takes the SHARED lock on the same
    visit (it would wait for this very transaction): resolve previews before taking it;
  * a bounded lock_timeout is set so a wait fails cleanly (fail closed) instead of hanging.

SQLite (unit tests) has no advisory locks: there the call only reads the revision.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models import ShedVisit

#: How long a writer may wait for a revision (or a revision for writers) before failing closed.
LOCK_TIMEOUT = "5s"


class ScheduleRevisedError(Exception):
    """The visit's schedule revision is no longer the one the caller validated against."""

    def __init__(self, visit_id: int, expected: int, actual: int):
        super().__init__(f"visit {visit_id} is at schedule revision {actual}, expected {expected}")
        self.visit_id, self.expected, self.actual = visit_id, expected, actual


def _is_postgres(db: Session) -> bool:
    return db.get_bind().dialect.name == "postgresql"


def lock_visit_scope(db: Session, visit_id: int, *, exclusive: bool, expected_revision: int | None = None) -> int:
    """Take the visit's scope lock for the rest of the current transaction; return its revision."""
    if not _is_postgres(db):
        visit = db.get(ShedVisit, visit_id)
        actual = visit.schedule_revision if visit is not None else 0
        if expected_revision is not None and actual != expected_revision:
            raise ScheduleRevisedError(visit_id, expected_revision, actual)
        return actual
    db.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
    from sqlalchemy.exc import DBAPIError

    try:
        return db.execute(
            text("SELECT ppio_lock_visit_scope(:v, :x, :e)"),
            {"v": int(visit_id), "x": bool(exclusive), "e": expected_revision},
        ).scalar_one()
    except DBAPIError as exc:
        if "SCHEDULE_REVISED" in str(exc.orig):
            db.rollback()
            actual = db.get(ShedVisit, visit_id).schedule_revision
            raise ScheduleRevisedError(visit_id, expected_revision or 0, actual) from exc
        raise


def lock_for_scope_write(db: Session, visit_id: int, expected_revision: int | None = None) -> int:
    return lock_visit_scope(db, visit_id, exclusive=False, expected_revision=expected_revision)


def lock_for_replan(db: Session, visit_id: int, expected_revision: int | None = None) -> int:
    return lock_visit_scope(db, visit_id, exclusive=True, expected_revision=expected_revision)


# ------------------------------------------------------------- Phase 2B: write-path guards ------
#
# Every scope-dependent OD write calls guard_visit_write FIRST - before any SELECT ... FOR UPDATE -
# so the lock order is always: visit scope lock, then row locks. A revision takes the same lock
# EXCLUSIVE first, so writer and revision can never hold each other's next lock (no cycle).
# OD endpoints that BL-DCMS calls do so only AFTER BL commits (reconcile, stage-started, bookings),
# never from inside a BL transaction holding this lock, so taking it here cannot close a
# BL -> OD -> BL wait cycle; OD -> BL calls made while holding it are read-only BL endpoints that
# never lock.

from sqlalchemy.exc import DBAPIError as _DBAPIError

from app.services.workflow_common import error as _error


def guard_visit_write(db: Session, visit_id: int | None) -> int:
    """SHARED scope lock for the rest of the transaction; 503 (fail closed) if it cannot be had."""
    if visit_id is None:
        return 0
    try:
        revision = lock_for_scope_write(db, visit_id)
    except _DBAPIError as exc:
        db.rollback()
        raise _error(503, "SCOPE_LOCK_UNAVAILABLE",
                     "This shed visit is being re-planned right now; nothing was changed. Try again in a moment.") from exc
    # PPIO Phase 2D: a client-declared scope version (X-Expected-Scope-Version) must still be the active one.
    from app.core.expected_scope import expected_scope_version
    expected = expected_scope_version()
    if expected is not None:
        actual = active_package_version(db, visit_id)
        if expected != (actual or 1):
            db.rollback()
            raise _error(409, "SCOPE_CHANGED", "This visit's maintenance scope was revised by PPIO since you loaded it. "
                         "Nothing was changed - reload to see the current scope.",
                         expected_scope_version=expected, current_scope_version=actual)
    return revision


def active_package_version(db: Session, visit_id: int) -> int | None:
    from app.db.models import ShedVisitChecksheetPackage

    return (db.query(ShedVisitChecksheetPackage.version)
            .filter(ShedVisitChecksheetPackage.shed_visit_id == visit_id,
                    ShedVisitChecksheetPackage.superseded_at.is_(None)).scalar())


def is_scope_revised(db: Session, visit_id: int) -> bool:
    """A schedule revision changed this visit's maintenance scope (active package version >= 2)."""
    version = active_package_version(db, visit_id)
    return version is not None and version >= 2


