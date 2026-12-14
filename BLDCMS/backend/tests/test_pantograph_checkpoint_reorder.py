"""Migration 077's checkpoint reordering, against the REAL unique constraint.

WHY THIS FILE EXISTS. The first run of 077 aborted in production on

    duplicate key value violates unique constraint "uq_minor_inspection_checkpoint_order"
    Key (template_id, display_order)=(360, 6) already exists

and the scratch proof had not caught it, because the hand-built scratch schema carried NO
constraints at all. A proof that removes the thing that can fail proves nothing. These tests
therefore build the real UNIQUE (template_id, display_order) and exercise a reorder against it.

They run only where a real PostgreSQL is available - the constraint is the whole point, and
SQLite's handling of a same-statement unique shift is not the behaviour under test.
"""

import os
import shutil
import subprocess
import tempfile

import pytest

pytestmark = pytest.mark.skipif(
    shutil.which("initdb") is None and not os.path.exists("/usr/lib/postgresql/18/bin/initdb"),
    reason="needs a real PostgreSQL to exercise uq_minor_inspection_checkpoint_order",
)

INITDB = shutil.which("initdb") or "/usr/lib/postgresql/18/bin/initdb"
BINDIR = os.path.dirname(INITDB)

SCHEMA = """
CREATE TABLE minor_inspection_checkpoint (
    id SERIAL PRIMARY KEY,
    minor_inspection_equipment_id INT,
    template_field_id INT,
    template_id INT,
    display_order INT,
    CONSTRAINT uq_minor_inspection_checkpoint_field UNIQUE (template_field_id),
    CONSTRAINT uq_minor_inspection_checkpoint_order UNIQUE (template_id, display_order)
);
"""


@pytest.fixture(scope="module")
def pg():
    """A throwaway cluster. Nothing here touches any real database."""
    root = tempfile.mkdtemp(prefix="pt-reorder-")
    data, sock = os.path.join(root, "d"), os.path.join(root, "s")
    os.makedirs(sock)
    env = {**os.environ, "PATH": BINDIR + os.pathsep + os.environ.get("PATH", "")}
    subprocess.run([INITDB, "-D", data, "-U", "t", "--auth=trust"], check=True,
                   capture_output=True, env=env)
    subprocess.run([os.path.join(BINDIR, "pg_ctl"), "-D", data, "-o",
                    f"-p 5601 -k {sock} -c listen_addresses=''", "-l",
                    os.path.join(root, "log"), "start"], check=True, capture_output=True, env=env)
    url = f"postgresql://t@/postgres?host={sock}&port=5601"
    try:
        yield url, env
    finally:
        subprocess.run([os.path.join(BINDIR, "pg_ctl"), "-D", data, "stop", "-m", "fast"],
                       capture_output=True, env=env)
        shutil.rmtree(root, ignore_errors=True)


def run_sql(pg, sql):
    url, env = pg
    return subprocess.run([os.path.join(BINDIR, "psql"), url, "-X", "-v", "ON_ERROR_STOP=1",
                           "-q", "-c", sql], capture_output=True, text=True, env=env)


def reset(pg):
    run_sql(pg, "DROP TABLE IF EXISTS minor_inspection_checkpoint; " + SCHEMA)


def seed(pg, rows):
    values = ", ".join(f"({fid}, 1, {order})" for fid, order in rows)
    assert run_sql(
        pg, f"INSERT INTO minor_inspection_checkpoint (template_field_id, template_id, "
            f"display_order) VALUES {values};"
    ).returncode == 0


def orders(pg):
    url, env = pg
    out = subprocess.run(
        [os.path.join(BINDIR, "psql"), url, "-X", "-At", "-c",
         "SELECT template_field_id || '=' || display_order FROM minor_inspection_checkpoint "
         "ORDER BY display_order;"],
        capture_output=True, text=True, env=env).stdout.split()
    return out


def test_the_constraint_really_is_enforced(pg):
    """If this ever passes trivially, every other test in this file is worthless."""
    reset(pg)
    seed(pg, [(10, 5)])
    result = run_sql(pg, "INSERT INTO minor_inspection_checkpoint (template_field_id, "
                         "template_id, display_order) VALUES (11, 1, 5);")
    assert result.returncode != 0
    assert "uq_minor_inspection_checkpoint_order" in result.stderr


def test_a_naive_rotation_fails_the_way_production_did(pg):
    """A=5 B=6 C=7 -> B=5 C=6 A=7, assigned directly. This is the bug: the first UPDATE lands
    on a row that has not moved yet."""
    reset(pg)
    seed(pg, [(10, 5), (11, 6), (12, 7)])
    result = run_sql(pg, "UPDATE minor_inspection_checkpoint SET display_order = 5 "
                         "WHERE template_field_id = 11;")
    assert result.returncode != 0
    assert "uq_minor_inspection_checkpoint_order" in result.stderr


def test_two_phase_staging_makes_the_same_rotation_succeed(pg):
    """The strategy migration 077 now uses: vacate the namespace, then assign finals."""
    reset(pg)
    seed(pg, [(10, 5), (11, 6), (12, 7)])
    assert run_sql(pg, """
        UPDATE minor_inspection_checkpoint SET display_order = display_order + 1000000
         WHERE template_id = 1;
        UPDATE minor_inspection_checkpoint SET display_order = 5 WHERE template_field_id = 11;
        UPDATE minor_inspection_checkpoint SET display_order = 6 WHERE template_field_id = 12;
        UPDATE minor_inspection_checkpoint SET display_order = 7 WHERE template_field_id = 10;
    """).returncode == 0
    assert orders(pg) == ["11=5", "12=6", "10=7"]


def test_staging_then_inserting_a_new_row_mid_sequence_succeeds(pg):
    """Template 360's actual shape: an INSERT at order 6 while a row already holds it, plus a
    shift of everything below. Naively this is what aborted production."""
    reset(pg)
    seed(pg, [(21084, 1), (21085, 2), (21086, 3), (21087, 4), (21088, 5), (21089, 6)])
    assert run_sql(pg, """
        UPDATE minor_inspection_checkpoint SET display_order = display_order + 1000000
         WHERE template_id = 1;
        INSERT INTO minor_inspection_checkpoint (template_field_id, template_id, display_order)
        VALUES (22741, 1, 6);
        UPDATE minor_inspection_checkpoint SET display_order =  4 WHERE template_field_id = 21084;
        UPDATE minor_inspection_checkpoint SET display_order =  5 WHERE template_field_id = 21085;
        UPDATE minor_inspection_checkpoint SET display_order =  7 WHERE template_field_id = 21086;
        UPDATE minor_inspection_checkpoint SET display_order =  8 WHERE template_field_id = 21087;
        UPDATE minor_inspection_checkpoint SET display_order =  9 WHERE template_field_id = 21088;
        UPDATE minor_inspection_checkpoint SET display_order = 10 WHERE template_field_id = 21089;
    """).returncode == 0
    assert orders(pg) == ["21084=4", "21085=5", "22741=6", "21086=7", "21087=8",
                          "21088=9", "21089=10"]


def test_the_staging_offset_cannot_collide_with_real_orders(pg):
    """The bulk shift is safe whatever order rows are visited in, because the offset exceeds
    every real display_order - so a new value can never equal an old one."""
    reset(pg)
    seed(pg, [(fid, order) for order, fid in enumerate(range(100, 160), start=1)])
    assert run_sql(pg, "UPDATE minor_inspection_checkpoint "
                       "SET display_order = display_order + 1000000 WHERE template_id = 1;").returncode == 0


def test_the_migration_stages_before_it_inserts(pg):
    """Order matters in the file itself, not only in principle."""
    from pathlib import Path

    sql = (Path(__file__).resolve().parents[1] / "migrations"
           / "077_m1hr_pantograph_standardization.sql").read_text(encoding="utf-8")
    stage = sql.index("display_order = display_order + 1000000")
    first_checkpoint_insert = sql.index("INSERT INTO minor_inspection_checkpoint")
    first_final = sql.index("PHASE 4")
    assert stage < first_checkpoint_insert, "staging must precede every checkpoint insert"
    assert stage < first_final, "staging must precede the final order assignment"
    assert "staging range (>= 1000000) is not empty" in sql[: sql.index("PHASE 1")]
    assert "checkpoint rows are still in the staging range" in sql
