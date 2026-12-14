"""Migration 094 (PPIO Phase 2A) against a RESTORE of the production database, on PostgreSQL.

Opt-in and isolated: set P2A_PG_CLUSTER (libpq "host=<socket dir> port=<port> user=postgres") and
P2A_TEMPLATE_DB (a pristine restore of the 26 Nov backup). Every test creates its OWN throwaway copy
(CREATE DATABASE ... TEMPLATE), seeds the Phase 1 shapes the backup predates, applies 094 with psql
exactly as the DBA will, and drops the copy. Never point this at production.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

CLUSTER = os.environ.get("P2A_PG_CLUSTER")
TEMPLATE = os.environ.get("P2A_TEMPLATE_DB")
SQL_DIR = Path(os.environ.get("P2A_SQL_DIR", "/home/elsbl/dev-workspaces/ppio-planning/phase2a/sql"))
PSQL = "/usr/lib/postgresql/18/bin/psql"
pytestmark = pytest.mark.skipif(not (CLUSTER and TEMPLATE), reason="set P2A_PG_CLUSTER and P2A_TEMPLATE_DB")

#: Tables whose PRE-EXISTING columns must be byte-identical after 094, and their row order key.
EVIDENCE_TABLES = {
    "shed_visits": "id", "shed_visit_events": "id", "shed_visit_stages": "id",
    "shed_visit_checksheet_packages": "id", "shed_visit_checksheet_requirements": "id",
    "checksheet_header": "id", "checksheet_value": "id", "digital_signatures": "id",
    "minor_inspection_section_signoff": "id",
    "minor_inspection_section_signoff_checksheet": "signoff_id, checksheet_header_id",
    "bookings": "id", "booking_section_assignments": "id", "booking_events": "id",
    "shed_visit_checksheet_signoff_mode": "shed_visit_id", "users": "id",
}


def _dsn(db: str) -> str:
    return f"{CLUSTER} dbname={db}"


def _connect(db: str, autocommit=True):
    return psycopg.connect(_dsn(db), autocommit=autocommit)


def _psql(db: str, path: Path):
    parts = dict(p.split("=", 1) for p in CLUSTER.split())
    return subprocess.run([PSQL, "-h", parts["host"], "-p", parts["port"], "-U", parts["user"], "-d", db,
                           "-v", "ON_ERROR_STOP=1", "-q", "-f", str(path)], capture_output=True, text=True)


@pytest.fixture()
def copy_db():
    name = f"p2a_t_{uuid.uuid4().hex[:10]}"
    with _connect("postgres") as c:
        c.execute(f'CREATE DATABASE "{name}" TEMPLATE "{TEMPLATE}"')
    try:
        yield name
    finally:
        with _connect("postgres") as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _fingerprint(db: str, columns: dict[str, list[str]] | None = None):
    out, cols_used = {}, {}
    with _connect(db) as c:
        for table, order in EVIDENCE_TABLES.items():
            cols = columns[table] if columns else [r[0] for r in c.execute(
                "SELECT column_name FROM information_schema.columns WHERE table_name=%s ORDER BY ordinal_position",
                (table,))]
            cols_used[table] = cols
            collist = ", ".join(f'"{x}"' for x in cols)
            out[table] = c.execute(
                f"SELECT count(*), md5(coalesce(string_agg(row({collist})::text, '|' ORDER BY {order}), '')) FROM {table}"
            ).fetchone()
    return out, cols_used


def _seed_phase1_shapes(db: str) -> dict:
    """What production has gained since the 26 Nov backup: an UNPLANNED visit, and a visit planned
    through PPIO Schedule Planning (Phase 1) with its SCHEDULE_CHANGED/SCHEDULE_ASSIGNED event."""
    with _connect(db) as c:
        locos = [r[0] for r in c.execute(
            "SELECT loco_number FROM locomotives l WHERE is_active AND NOT EXISTS (SELECT 1 FROM shed_visits v "
            "WHERE v.loco_number=l.loco_number AND v.status IN ('IN_SHED','READY')) ORDER BY loco_number LIMIT 3")]
        actor = c.execute("SELECT min(id) FROM users WHERE is_active").fetchone()[0]
        unplanned = c.execute(
            "INSERT INTO shed_visits (loco_number, arrival_at, arrival_source, visit_type, status, created_by, created_at,"
            " updated_by, updated_at, arrival_condition) VALUES (%s, now() - interval '3 hours', 'DASHBOARD', 'SCHEDULED',"
            " 'IN_SHED', %s, now(), %s, now(), 'WORKING') RETURNING id", (locos[0], actor, actor)).fetchone()[0]
        c.execute("INSERT INTO shed_visit_events (shed_visit_id, event_type, event_time, source, event_data, created_by, created_at)"
                  " VALUES (%s, 'SHED_IN', now() - interval '3 hours', 'DASHBOARD', %s, %s, now() - interval '3 hours')",
                  (unplanned, psycopg.types.json.Jsonb({"schedule_family": None, "schedule_variant": None,
                                                         "planning_status": "UNPLANNED"}), actor))
        planned = c.execute(
            "INSERT INTO shed_visits (loco_number, arrival_at, arrival_source, schedule_family, schedule_variant, visit_type,"
            " status, created_by, created_at, updated_by, updated_at, arrival_condition) VALUES (%s, now() - interval '4 hours',"
            " 'DASHBOARD', 'MINOR', 'IB', 'SCHEDULED', 'IN_SHED', %s, now(), %s, now(), 'WORKING') RETURNING id",
            (locos[1], actor, actor)).fetchone()[0]
        c.execute("INSERT INTO shed_visit_events (shed_visit_id, event_type, event_time, source, event_data, created_by, created_at)"
                  " VALUES (%s, 'SHED_IN', now() - interval '4 hours', 'DASHBOARD', %s, %s, now() - interval '4 hours')",
                  (planned, psycopg.types.json.Jsonb({"schedule_family": None, "schedule_variant": None}), actor))
        assigned_event = c.execute(
            "INSERT INTO shed_visit_events (shed_visit_id, event_type, event_time, source, remarks, event_data, created_by, created_at)"
            " VALUES (%s, 'SCHEDULE_CHANGED', now() - interval '210 minutes', 'DASHBOARD', 'morning meeting', %s, %s,"
            " now() - interval '1 hour') RETURNING id, event_time, created_at",
            (planned, psycopg.types.json.Jsonb({"action": "SCHEDULE_ASSIGNED", "actor_role": "Technician",
                                                 "actor_section_code": "PPIO"}), actor)).fetchone()
        pkg = c.execute("INSERT INTO shed_visit_checksheet_packages (shed_visit_id, generated_by, generated_at)"
                        " VALUES (%s, %s, now()) RETURNING id", (planned, actor)).fetchone()[0]
        for order, stage in enumerate(("TEST_BEFORE", "SCHEDULE_INSPECTION", "TEST_AFTER"), 1):
            c.execute("INSERT INTO shed_visit_stages (shed_visit_id, stage_type, stage_order, status, created_at, updated_at)"
                      " VALUES (%s, %s, %s, 'PENDING', now(), now())", (planned, stage, order))
    return {"unplanned": unplanned, "planned": planned, "event": assigned_event, "package": pkg, "actor": actor,
            "spare_loco": locos[2]}


def _migrate(db: str):
    r = _psql(db, SQL_DIR / "094_ppio_schedule_revision_foundation.sql")
    assert r.returncode == 0, r.stderr


@pytest.fixture()
def migrated(copy_db):
    seeds = _seed_phase1_shapes(copy_db)
    before, cols = _fingerprint(copy_db)
    with _connect(copy_db) as c:
        reqs = dict(c.execute("SELECT p.shed_visit_id, count(r.id) FROM shed_visit_checksheet_packages p "
                              "LEFT JOIN shed_visit_checksheet_requirements r ON r.package_id=p.id GROUP BY 1").fetchall())
        pkg_ids = dict(c.execute("SELECT shed_visit_id, id FROM shed_visit_checksheet_packages").fetchall())
    _migrate(copy_db)
    return {"db": copy_db, "seeds": seeds, "before": before, "cols": cols, "reqs": reqs, "pkg_ids": pkg_ids}


# ============================================================================= the migration ==

def test_migration_preserves_every_existing_row_and_id(migrated):
    after, _ = _fingerprint(migrated["db"], migrated["cols"])
    assert after == migrated["before"]  # original columns of every evidence table, byte-identical


def test_planned_visits_are_revision_1_with_their_own_package_and_requirements(migrated):
    with _connect(migrated["db"]) as c:
        assert c.execute("SELECT count(*) FROM shed_visits WHERE schedule_family IS NOT NULL AND schedule_revision <> 1").fetchone()[0] == 0
        active = dict(c.execute("SELECT shed_visit_id, id FROM shed_visit_checksheet_packages WHERE superseded_at IS NULL").fetchall())
        assert active == migrated["pkg_ids"]                       # same package ids, all active
        assert c.execute("SELECT count(*) FROM shed_visit_checksheet_packages WHERE version <> 1").fetchone()[0] == 0
        reqs = dict(c.execute("SELECT p.shed_visit_id, count(r.id) FROM shed_visit_checksheet_packages p "
                              "LEFT JOIN shed_visit_checksheet_requirements r ON r.package_id=p.id GROUP BY 1").fetchall())
        assert reqs == migrated["reqs"]
        assert c.execute("SELECT count(*) FROM shed_visit_stages WHERE scope_version <> 1 OR retired_at IS NOT NULL").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM minor_inspection_section_signoff WHERE scope_version <> 1 OR superseded_at IS NOT NULL").fetchone()[0] == 0
        assert c.execute("SELECT count(*) FROM minor_inspection_section_signoff_checksheet WHERE scope_version <> 1").fetchone()[0] == 0


def test_history_is_recorded_without_inventing_facts(migrated):
    s = migrated["seeds"]
    with _connect(migrated["db"]) as c:
        rows = c.execute("SELECT source, count(*), count(effective_from), count(recorded_at), count(actor_user_id) "
                         "FROM shed_visit_schedule_revisions GROUP BY 1 ORDER BY 1").fetchall()
        legacy = next(r for r in rows if r[0] == "LEGACY_SHED_IN")
        assert legacy[2] == 0                                    # never recorded -> NULL, not guessed
        p1 = c.execute("SELECT source, effective_from, recorded_at, actor_user_id, actor_role, actor_section_code, reason, "
                       "source_event_id, to_package_version FROM shed_visit_schedule_revisions WHERE shed_visit_id=%s",
                       (s["planned"],)).fetchone()
        ev_id, ev_time, ev_created = s["event"]
        assert p1 == ("INITIAL_ASSIGNMENT", ev_time, ev_created, s["actor"], "Technician", "PPIO", "morning meeting", ev_id, 1)
        v = c.execute("SELECT schedule_revision, schedule_effective_from, schedule_assigned_at FROM shed_visits WHERE id=%s",
                      (s["planned"],)).fetchone()
        assert v == (1, ev_time, ev_created)
        # Shed In events that carried a DIFFERENT schedule than the visit has now give no actor/time.
        assert c.execute("SELECT count(*) FROM shed_visit_schedule_revisions r JOIN shed_visit_events e ON e.id=r.source_event_id "
                         "WHERE r.source='LEGACY_SHED_IN' AND (e.event_data->>'schedule_variant') IS DISTINCT FROM r.to_schedule_variant"
                         ).fetchone()[0] == 0


def test_unplanned_visit_stays_unplanned(migrated):
    u = migrated["seeds"]["unplanned"]
    with _connect(migrated["db"]) as c:
        assert c.execute("SELECT schedule_revision, schedule_family FROM shed_visits WHERE id=%s", (u,)).fetchone() == (0, None)
        assert c.execute("SELECT count(*) FROM shed_visit_schedule_revisions WHERE shed_visit_id=%s", (u,)).fetchone()[0] == 0
        with pytest.raises(psycopg.errors.CheckViolation):       # no active package for an unplanned visit
            c.execute("INSERT INTO shed_visit_checksheet_packages (shed_visit_id, generated_at) VALUES (%s, now())", (u,))


# ================================================================================ constraints ==

def test_exactly_one_active_package_and_history_coexists(migrated):
    s = migrated["seeds"]
    with _connect(migrated["db"]) as c:
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute("INSERT INTO shed_visit_checksheet_packages (shed_visit_id, version, generated_at) VALUES (%s, 2, now())",
                      (s["planned"],))
    # A revision, done properly in ONE transaction: supersede v1, add v2, advance the visit, record it.
    with _connect(migrated["db"], autocommit=False) as c:
        rid = c.execute("INSERT INTO shed_visit_schedule_revisions (shed_visit_id, revision, source, from_schedule_family,"
                        " from_schedule_variant, to_schedule_family, to_schedule_variant, effective_from, recorded_at,"
                        " actor_user_id, reason) VALUES (%s, 2, 'REVISION', 'MINOR', 'IB', 'MINOR', 'IC', now(), now(), %s,"
                        " 'scope change') RETURNING id", (s["planned"], s["actor"])).fetchone()[0]
        c.execute("UPDATE shed_visit_checksheet_packages SET superseded_at=now(), superseded_by_revision_id=%s WHERE id=%s",
                  (rid, s["package"]))
        c.execute("INSERT INTO shed_visit_checksheet_packages (shed_visit_id, version, generated_at) VALUES (%s, 2, now())",
                  (s["planned"],))
        c.execute("UPDATE shed_visits SET schedule_variant='IC', schedule_revision=2 WHERE id=%s", (s["planned"],))
        c.commit()
    with _connect(migrated["db"]) as c:
        assert c.execute("SELECT version, superseded_at IS NULL FROM shed_visit_checksheet_packages WHERE shed_visit_id=%s "
                         "ORDER BY version", (s["planned"],)).fetchall() == [(1, False), (2, True)]


def test_revision_without_history_row_or_package_is_refused_at_commit(migrated):
    s = migrated["seeds"]
    with _connect(migrated["db"], autocommit=False) as c:
        c.execute("UPDATE shed_visits SET schedule_revision=2 WHERE id=%s", (s["planned"],))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.commit()
    with _connect(migrated["db"], autocommit=False) as c:   # planning without a package
        c.execute("UPDATE shed_visits SET schedule_family='MINOR', schedule_variant='IA' WHERE id=%s", (s["unplanned"],))
        with pytest.raises(psycopg.errors.CheckViolation):
            c.commit()


def test_revision_is_monotonic_and_never_returns_to_unplanned(migrated):
    s = migrated["seeds"]
    with _connect(migrated["db"]) as c:
        for sql in ("UPDATE shed_visits SET schedule_revision=0 WHERE id=%s",
                    "UPDATE shed_visits SET schedule_revision=3 WHERE id=%s",
                    "UPDATE shed_visits SET schedule_family=NULL, schedule_variant=NULL WHERE id=%s"):
            with pytest.raises(psycopg.errors.CheckViolation):
                c.execute(sql, (s["planned"],))


def test_revision_history_is_immutable_except_audited_admin_deletion(migrated):
    s = migrated["seeds"]
    with _connect(migrated["db"]) as c:
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("UPDATE shed_visit_schedule_revisions SET reason='x' WHERE shed_visit_id=%s", (s["planned"],))
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("DELETE FROM shed_visit_schedule_revisions WHERE shed_visit_id=%s", (s["planned"],))
    with _connect(migrated["db"], autocommit=False) as c:
        c.execute("SET LOCAL rdcms.admin_deletion_event_id = '1'")
        assert c.execute("DELETE FROM shed_visit_schedule_revisions WHERE shed_visit_id=%s", (s["planned"],)).rowcount == 1
        c.rollback()


def test_version_aware_stage_signoff_pin_and_checksheet_uniques(migrated):
    s = migrated["seeds"]
    with _connect(migrated["db"]) as c:
        with pytest.raises(psycopg.errors.UniqueViolation):     # a second CURRENT Test Before
            c.execute("INSERT INTO shed_visit_stages (shed_visit_id, stage_type, stage_order, status, created_at, updated_at)"
                      " VALUES (%s, 'TEST_BEFORE', 9, 'PENDING', now(), now())", (s["planned"],))
        c.execute("UPDATE shed_visit_stages SET retired_at=now() WHERE shed_visit_id=%s AND stage_type='TEST_BEFORE'", (s["planned"],))
        c.execute("INSERT INTO shed_visit_stages (shed_visit_id, stage_type, stage_order, status, scope_version, created_at, updated_at)"
                  " VALUES (%s, 'TEST_BEFORE', 1, 'PENDING', 2, now(), now())", (s["planned"],))   # retired + current coexist
        so = c.execute("SELECT id, shed_visit_id, section_id FROM minor_inspection_section_signoff WHERE status='SIGNED' LIMIT 1").fetchone()
        pin = c.execute("SELECT checksheet_header_id FROM minor_inspection_section_signoff_checksheet WHERE signoff_id=%s LIMIT 1",
                        (so[0],)).fetchone()[0]
        cols = [r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_name="
                                        "'minor_inspection_section_signoff' AND column_name NOT IN ('id','scope_version','superseded_at',"
                                        "'status','signed_by_user_id','signed_by_name','signed_by_employee_id','signed_at','signed_pdf_path',"
                                        "'document_hash','certificate_subject','certificate_issuer','certificate_serial_number',"
                                        "'certificate_thumbprint','certificate_valid_from','certificate_valid_to','signature_hash',"
                                        "'verification_status','provider')")]
        collist = ", ".join(cols)
        with pytest.raises(psycopg.errors.UniqueViolation):     # second CURRENT sign-off for the section
            c.execute(f"INSERT INTO minor_inspection_section_signoff ({collist}, status) SELECT {collist}, 'READY_TO_SIGN' "
                      f"FROM minor_inspection_section_signoff WHERE id=%s", (so[0],))
        # Phase 2B shape: supersede the signed v1 (history) and open scope 2 for the same section.
        c.execute("UPDATE minor_inspection_section_signoff SET superseded_at=now() WHERE id=%s", (so[0],))
        new_id = c.execute(f"INSERT INTO minor_inspection_section_signoff ({collist}, status, scope_version) SELECT {collist},"
                           f" 'READY_TO_SIGN', 2 FROM minor_inspection_section_signoff WHERE id=%s RETURNING id", (so[0],)).fetchone()[0]
        c.execute("INSERT INTO minor_inspection_section_signoff_checksheet (signoff_id, checksheet_header_id, display_order)"
                  " VALUES (%s, %s, 1)", (new_id, pin))                 # same checksheet, new scope: allowed
        assert c.execute("SELECT scope_version FROM minor_inspection_section_signoff_checksheet WHERE signoff_id=%s",
                         (new_id,)).fetchone()[0] == 2                   # copied by the trigger
        with pytest.raises(psycopg.errors.UniqueViolation):     # pinned twice in the SAME scope
            c.execute("INSERT INTO minor_inspection_section_signoff_checksheet (signoff_id, checksheet_header_id, display_order)"
                      " SELECT %s, checksheet_header_id, 2 FROM minor_inspection_section_signoff_checksheet WHERE signoff_id=%s"
                      " AND checksheet_header_id=%s", (new_id, so[0], pin))
        h = c.execute("SELECT id, shed_visit_id, minor_inspection_equipment_id FROM checksheet_header WHERE "
                      "minor_inspection_equipment_id IS NOT NULL LIMIT 1").fetchone()
        dup = ("INSERT INTO checksheet_header (locomotive_id, section_id, template_id, technician_mobile, work_type, status,"
               " shed_visit_id, schedule_family, schedule_variant, workflow_stage_type, minor_inspection_equipment_id, created_at)"
               " SELECT locomotive_id, section_id, template_id, technician_mobile, work_type, 'DRAFT', shed_visit_id,"
               " schedule_family, schedule_variant, workflow_stage_type, minor_inspection_equipment_id, now()"
               " FROM checksheet_header WHERE id=%s")
        with pytest.raises(psycopg.errors.UniqueViolation):
            c.execute(dup, (h[0],))
        c.execute("UPDATE checksheet_header SET superseded_at=now(), superseded_by_revision_id=1 WHERE id=%s", (h[0],))
        c.execute(dup, (h[0],))                                  # superseded form no longer blocks a fresh one


# ================================================================================ concurrency ==

def _lock(conn, visit, exclusive, expected=None):
    return conn.execute("SELECT ppio_lock_visit_scope(%s, %s, %s)", (visit, exclusive, expected)).fetchone()[0]


def test_scope_lock_serialises_revision_against_writers(migrated):
    v = migrated["seeds"]["planned"]
    db = migrated["db"]
    w1, w2, rev = (_connect(db, autocommit=False) for _ in range(3))
    try:
        assert _lock(w1, v, False) == 1 and _lock(w2, v, False) == 1      # writers run in parallel
        rev.execute("SET lock_timeout = '300ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):              # revision waits for writers
            _lock(rev, v, True)
        rev.rollback()
        w1.rollback(); w2.rollback()                                      # writers commit/end
        assert _lock(rev, v, True) == 1                                   # now the revision proceeds
        w1.execute("SET lock_timeout = '300ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):              # and new writers wait for it
            _lock(w1, v, False)
        w1.rollback()
        rev.rollback()
        with pytest.raises(psycopg.errors.SerializationFailure):          # stale scope is refused
            _lock(w2, v, False, 0)
        w2.rollback()
    finally:
        for c in (w1, w2, rev):
            c.close()


def test_a_revision_cannot_commit_between_a_writers_check_and_commit(migrated):
    """The writer locks, checks scope (here: reads the active package), sleeps as if calling the other
    service, then writes and commits. A revision attempted meanwhile only proceeds after that commit,
    and then sees the writer's committed result."""
    v, db = migrated["seeds"]["planned"], migrated["db"]
    order: list[str] = []
    writer = _connect(db, autocommit=False)
    _lock(writer, v, False)
    writer.execute("SELECT id FROM shed_visit_checksheet_packages WHERE shed_visit_id=%s AND superseded_at IS NULL", (v,))
    order.append("writer checked scope")

    def revision():
        with _connect(db, autocommit=False) as r:
            _lock(r, v, True)
            order.append("revision acquired")
            r.rollback()

    t = threading.Thread(target=revision)
    t.start()
    time.sleep(0.5)
    order.append("writer commits")
    writer.commit()
    writer.close()
    t.join(5)
    assert order == ["writer checked scope", "writer commits", "revision acquired"]


def test_concurrent_active_package_inserts_cannot_both_succeed(migrated):
    s, db = migrated["seeds"], migrated["db"]
    a, b = _connect(db, autocommit=False), _connect(db, autocommit=False)
    try:
        for conn in (a, b):
            conn.execute("SET lock_timeout = '3s'")
        a.execute("UPDATE shed_visit_checksheet_packages SET superseded_at=now(), superseded_by_revision_id=99 WHERE id=%s",
                  (s["package"],))
        a.execute("INSERT INTO shed_visit_checksheet_packages (shed_visit_id, version, generated_at) VALUES (%s, 2, now())",
                  (s["planned"],))
        result = {}

        def second():
            try:
                b.execute("INSERT INTO shed_visit_checksheet_packages (shed_visit_id, version, generated_at) VALUES (%s, 3, now())",
                          (s["planned"],))
                result["b"] = "inserted"
            except psycopg.Error as exc:
                result["b"] = type(exc).__name__

        t = threading.Thread(target=second)
        t.start()
        time.sleep(0.4)
        a.commit()
        t.join(5)
        assert result["b"] == "UniqueViolation"        # waited on a's uncommitted active row, then refused
    finally:
        a.close(); b.close()


# =================================================================================== rollback ==

def test_rollback_restores_the_original_schema_when_no_history_exists(copy_db):
    def schema(db):
        parts = dict(p.split("=", 1) for p in CLUSTER.split())
        out = subprocess.run(["/usr/lib/postgresql/18/bin/pg_dump", "-h", parts["host"], "-p", parts["port"], "-U", "postgres",
                              "-s", "-d", db], capture_output=True, text=True, check=True).stdout
        return sorted(l for l in out.splitlines() if l and not l.startswith(("--", "\\restrict", "\\unrestrict")))
    original = schema(copy_db)
    _migrate(copy_db)
    r = _psql(copy_db, SQL_DIR / "094_rollback.sql")
    assert r.returncode == 0, r.stderr
    assert schema(copy_db) == original


def test_rollback_is_refused_once_versioned_history_exists(migrated):
    test_exactly_one_active_package_and_history_coexists(migrated)   # creates revision 2 + package v2
    r = _psql(migrated["db"], SQL_DIR / "094_rollback.sql")
    assert r.returncode != 0 and "094 rollback REFUSED" in r.stderr
    with _connect(migrated["db"]) as c:
        assert c.execute("SELECT count(*) FROM shed_visit_schedule_revisions WHERE revision = 2").fetchone()[0] == 1
