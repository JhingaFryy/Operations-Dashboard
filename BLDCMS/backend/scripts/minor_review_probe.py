"""READ-ONLY probe: what does GET /minor-inspection/review actually decide, right now?

WHY THIS EXISTS. The production SQL audit proved the database state for visits 58 and 60 is valid,
and tests/test_minor_tab_production_shape.py proves the real build_review returns section 8 for an
M2-HR Supervisor when handed that exact shape. Both halves check out, so reasoning further from
code or schema cannot say where the work disappears. This runs the REAL service function against
the REAL database and the REAL Operations Dashboard integration, as a named user, and prints what
it decided at every step.

It calls the same two OD endpoints the live page calls, so it also shows whether the active-visit
list and the frozen package actually arrive - the one link no local test can stub honestly.

WHY IT DOES NOT IMPORT app.database.database
--------------------------------------------
That module calls initialize_db() -> Base.metadata.create_all(engine) AT IMPORT TIME, and falls
back to a hardcoded DATABASE_URL when the environment has none. For a read-only probe both are
wrong: create_all() is DDL (checkfirst, so usually a no-op - but it is still a write-capable
operation against production), and the fallback silently connects somewhere nobody asked for,
which is what made this script fail as a stale-credential authentication error instead of a
diagnosis.

So this probe builds its OWN engine and session from the same DATABASE_URL the application reads,
with the same UTC connection pinning, and never touches Base.metadata. Nothing about application
startup is changed - the fix is entirely inside this file. (Verified: app.database.database is not
in this script's transitive import closure, so the side effect cannot fire by accident either.)

The session is opened READ ONLY at the server for a PostgreSQL target, so even a mistake in this
file cannot write: PostgreSQL itself refuses any INSERT/UPDATE/DELETE/DDL in the transaction.

ENVIRONMENT
-----------
Required, and deliberately NOT defaulted:

    DATABASE_URL                    the BL-DCMS database, exactly as the service is configured
    OPERATIONS_DASHBOARD_BASE_URL   so the active-visit list and frozen package can be fetched
    OPERATIONS_INTERNAL_API_KEY     same
    OPERATIONS_DASHBOARD_TIMEOUT_SECONDS   optional

If DATABASE_URL is absent the probe stops and says so, rather than connecting to the hardcoded
default. If the OD variables are absent it still runs and tells you, because "OD not configured"
is itself a possible answer - but it is NOT the answer when the live page shows an empty state.

    cd /home/elsbl/Checksheet/backend
    source venv/bin/activate
    python -m scripts.minor_review_probe --employee-id SUP2 --visit 58 --visit 60

READ ONLY. SELECTs and HTTP GETs only; rollback, close and dispose on every exit path. No
password, token, API key or connection URL is read for display, printed or logged - the database
is identified by `SELECT current_database()` and the OD variables are reported only as present or
absent.
"""

from __future__ import annotations

import argparse
import os as _os
import sys

from sqlalchemy import create_engine, text as _text
from sqlalchemy.orm import sessionmaker


def _read_only_session_factory():
    """A session factory for the application's configured database, built HERE.

    Mirrors app/database/database.py's connection configuration - the same DATABASE_URL variable
    and the same `-c timezone=utc` pinning, so timestamps read exactly as the application reads
    them - without importing that module, whose import runs create_all(). Returns
    (factory, engine, is_postgres), or (None, ...) after explaining what is missing.
    """
    url = _os.getenv("DATABASE_URL")
    if not url:
        print(
            "DATABASE_URL is not set.\n"
            "\n"
            "This probe deliberately does NOT fall back to the hardcoded default in\n"
            "app/database/database.py - that default is what produced a stale-credential\n"
            "authentication failure instead of a diagnosis. Export the same DATABASE_URL the\n"
            "bldcms-backend service runs with, then re-run.\n"
            "\n"
            "The Operations Dashboard variables are needed too, for the same reason the live\n"
            "page needs them: OPERATIONS_DASHBOARD_BASE_URL and OPERATIONS_INTERNAL_API_KEY."
        )
        return None, None, False

    is_postgres = url.startswith("postgres")
    engine = create_engine(
        url,
        # Same as the application: this app's columns are `timestamp without time zone` holding
        # UTC wall clock, and the connection timezone is what decides that.
        connect_args={"options": "-c timezone=utc"} if is_postgres else {},
        # A probe needs one connection, not the app's pool. pre_ping so a stale server-side
        # connection cannot surface as a confusing failure.
        pool_pre_ping=True,
        pool_size=1,
        max_overflow=0,
    )
    if is_postgres:
        # Refused at the server, not merely avoided by this code.
        engine = engine.execution_options(postgresql_readonly=True, postgresql_deferrable=True)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False), engine, is_postgres



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--employee-id", required=True,
        help="The Supervisor/Admin to build the review AS - their own section is what scopes it.",
    )
    parser.add_argument(
        "--visit", action="append", type=int, default=[],
        help="Also report the gate-by-gate decision for this shed_visit_id. Repeatable.",
    )
    args = parser.parse_args()

    # SQLAlchemy mapper configuration, declared EXPLICITLY.
    #
    # app.database.database.initialize_db() used to do this as a side effect of importing every
    # model before calling create_all(). Dropping that import (see the module docstring) also
    # dropped the registration, so User's relationship to UserSession could not resolve
    # ("failed to locate a name ('UserSession')"). Importing the classes is all that is needed -
    # it populates the registry and touches no table, whereas create_all() issues DDL.
    from app.models import checksheet_header  # noqa: F401
    from app.models import checksheet_template  # noqa: F401
    from app.models import checksheet_template_applicability  # noqa: F401
    from app.models import checksheet_value  # noqa: F401
    from app.models import device_info  # noqa: F401
    from app.models import digital_signature  # noqa: F401
    from app.models import equipment  # noqa: F401
    from app.models import locomotive  # noqa: F401
    from app.models import minor_inspection  # noqa: F401
    from app.models import minor_inspection_signoff  # noqa: F401
    from app.models import notification  # noqa: F401
    from app.models import section  # noqa: F401
    from app.models import section_equipment_map  # noqa: F401
    from app.models import system_setting  # noqa: F401
    from app.models import template_field  # noqa: F401
    from app.models import user_session  # noqa: F401
    from app.models.user import User
    from app.services import frozen_work_package
    from app.services import minor_inspection_review_service as review_service
    from app.services import minor_inspection_signoff_service as signoff_service
    from app.services.operations_dashboard_client import OperationsDashboardIntegrationError
    from app.services.shed_visit_service import list_active_shed_visits

    session_factory, engine, is_postgres = _read_only_session_factory()
    if session_factory is None:
        return 2

    db = session_factory()
    try:
        if is_postgres:
            # Belt and braces: the server refuses any write in this transaction, whatever this
            # file does. Emitted on the live connection so it covers the session that follows.
            db.execute(_text("SET TRANSACTION READ ONLY"))
        current_db = db.execute(_text("SELECT current_database()")).scalar()
        print("=" * 90)
        print("CONNECTION")
        print("=" * 90)
        # The database NAME only - never the URL, user or password.
        print(f"  database        : {current_db!r}")
        print(f"  read-only txn   : {is_postgres}")
        for name in (
            "OPERATIONS_DASHBOARD_BASE_URL",
            "OPERATIONS_INTERNAL_API_KEY",
        ):
            # Presence only. The value is never read into a printable variable.
            print(f"  {name:<30}: {'set' if _os.getenv(name) else 'NOT SET'}")
        print()

        user = db.query(User).filter(User.employee_id == args.employee_id).first()
        if user is None:
            print(f"NO SUCH USER: employee_id={args.employee_id!r}")
            return 2

        print("=" * 90)
        print("THE USER THE REVIEW IS SCOPED BY")
        print("=" * 90)
        print(f"  employee_id   : {user.employee_id}")
        print(f"  role          : {user.role!r}")
        print(f"  is_active     : {user.is_active}")
        # The exact value _visible_section_ids compares, and its Python type - a string here
        # would never equal the integer section ids the requirements resolve to.
        print(f"  section_id    : {user.section_id!r}  (type {type(user.section_id).__name__})")
        section = getattr(user, "section", None)
        print(f"  section.name  : {getattr(section, 'name', None)!r}")
        print(f"  section.id    : {getattr(section, 'id', None)!r}")
        if user.role == "Supervisor" and user.section_id is None:
            print("  >> VERDICT: Supervisor with NO section - every section is filtered out.")

        print()
        print("=" * 90)
        print("STEP 1 - THE ACTIVE VISIT LIST, AS OPERATIONS DASHBOARD RETURNS IT")
        print("=" * 90)
        try:
            active = list_active_shed_visits(db)
        except OperationsDashboardIntegrationError as exc:
            print(f"  OD UNREACHABLE/UNCONFIGURED: {exc}")
            print("  >> The page would show its 'could not determine the work' notice, not an")
            print("     empty state. If the live page shows 'No Minor Inspection work', this is")
            print("     NOT the cause.")
            return 1

        print(f"  visits returned        : {len(active)}")
        minor = [v for v in active if v.schedule_family == "MINOR"]
        print(f"  of those, MINOR family : {len(minor)}")
        families = sorted({repr(v.schedule_family) for v in active})
        print(f"  schedule_family values : {', '.join(families) or '(none)'}")
        if not minor:
            print("  >> VERDICT: build_review's first line yields NOTHING, so the response is")
            print("     visits: [] and the page shows 'No Minor Inspection work'. The database")
            print("     may still say IN_SHED/MINOR - what matters here is what arrived over")
            print("     HTTP. Compare these ids against the SQL audit's section 2.")
        for v in active:
            print(
                f"    visit {v.shed_visit_id:>6}  {v.loco_number:>8}  "
                f"{str(v.schedule_family):<8} {str(v.schedule_variant):<5} {v.status:<8} "
                f"tech={v.technology!r}"
            )

        print()
        print("=" * 90)
        print("STEP 2 - PER VISIT: FROZEN PACKAGE, SECTIONS, AND WHAT THIS USER CAN SEE")
        print("=" * 90)
        for v in minor:
            vid = v.shed_visit_id
            print(f"\n  visit {vid}  loco {v.loco_number}  {v.schedule_variant}")
            mode_is_section = signoff_service.is_section_signoff_visit(db, vid)
            print(f"    signoff mode is SECTION_SIGNOFF : {mode_is_section}")
            try:
                package = frozen_work_package.fetch(vid)
            except OperationsDashboardIntegrationError as exc:
                print(f"    FROZEN PACKAGE UNAVAILABLE : {exc}")
                print("    >> sections_for_visit() returns [] - this visit renders empty.")
                continue
            print(f"    package.frozen                  : {package.frozen}")
            print(f"    requirements in package         : {len(package.requirements)}")
            inspection = package.active("SCHEDULE_INSPECTION")
            print(f"    active SCHEDULE_INSPECTION      : {len(inspection)}")
            print(f"    of those, is_required           : {sum(1 for r in inspection if r.is_required)}")
            if not package.frozen:
                print("    >> VERDICT: unfrozen - no sections, by design.")
                continue
            section_ids = signoff_service.sections_for_visit(db, vid, package=package)
            print(f"    sections_for_visit()            : {section_ids}")
            visible = review_service._visible_section_ids(user, section_ids)
            print(f"    visible to this user            : {visible}")
            if section_ids and not visible:
                print(f"    >> VERDICT: section {user.section_id} is not among {section_ids} -")
                print("       the user's section owes no requirement on THIS visit.")

        print()
        print("=" * 90)
        print("STEP 3 - THE ACTUAL SERIALIZED RESPONSE (what the Dashboard receives)")
        print("=" * 90)
        review = review_service.build_review(db, user)
        print(f"  unavailable_reason : {review.unavailable_reason!r}")
        print(f"  visits             : {len(review.visits)}")
        if not review.visits:
            print("  >> The page shows 'No Minor Inspection work'. The cause is in step 1 or 2.")
        for visit in review.visits:
            print(
                f"\n    visit {visit.shed_visit_id}  loco {visit.loco_number}  "
                f"{visit.schedule_variant}  section_signoff={visit.section_signoff_workflow}  "
                f"sections_total={visit.sections_total}  sections_returned={len(visit.sections)}"
            )
            if not visit.sections:
                print("      >> card renders with NO sections for this user.")
            for s in visit.sections:
                print(
                    f"      section {s.section_id:>3} {s.section_name:<10} "
                    f"required={s.total_required:<4} approved={s.approved_count:<4} "
                    f"submitted={s.submitted_count:<4} rejected={s.rejected_count:<4} "
                    f"not_started={s.not_started_count:<4} readiness={s.readiness} "
                    f"can_sign={s.can_sign} checksheets={len(s.checksheets)}"
                )

        print()
        print("=" * 90)
        print("STEP 4 - EXPLICITLY REQUESTED VISITS")
        print("=" * 90)
        for vid in args.visit:
            in_active = any(v.shed_visit_id == vid for v in active)
            in_minor = any(v.shed_visit_id == vid for v in minor)
            in_response = any(v.shed_visit_id == vid for v in review.visits)
            print(f"\n  visit {vid}")
            print(f"    in OD's active list   : {in_active}")
            print(f"    in it as MINOR        : {in_minor}")
            print(f"    in the response       : {in_response}")
            if not in_active:
                print("    >> DROPPED AT STEP 1: Operations Dashboard did not report this visit")
                print("       as active over HTTP. Everything downstream is irrelevant.")
            elif not in_minor:
                print("    >> DROPPED AT STEP 1: reported, but not with schedule_family 'MINOR'.")
            elif not in_response:
                print("    >> DROPPED INSIDE build_review - see this visit's step 2 block.")
            else:
                sections = next(v for v in review.visits if v.shed_visit_id == vid).sections
                print(f"    sections returned     : {[s.section_id for s in sections]}")
                if not sections:
                    print("    >> PRESENT but with no visible section for this user.")
                else:
                    print("    >> PRESENT with sections. If the live page is still empty here,")
                    print("       the fault is in the browser: check the Network tab for this")
                    print("       request's response body and status.")

        print()
        print("=" * 90)
        print("PROBE COMPLETE - nothing was written")
        print("=" * 90)
        return 0
    finally:
        db.rollback()
        db.close()
        engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
