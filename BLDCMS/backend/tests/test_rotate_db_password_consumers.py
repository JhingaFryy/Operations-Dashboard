"""Consumer classification for deploy/systemd/rotate_db_password.sh.

The rotation refused on the live host because it saw four "unknown" users of the database role:
the three bldcms-backup@ timer jobs and a transient systemd-run unit from a manual test. The backup
jobs are covered by the rotation (they load the same env file it rewrites) and the transient unit
is history. These tests pin the rules that now accept those - and that anything else still blocks.

Unit fixtures mirror the live `systemctl show` output captured on 2026-10-07.
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
SYSTEMD_DIR = BACKEND / "deploy" / "systemd"
sys.path.insert(0, str(SYSTEMD_DIR))
import db_role_consumers as c  # noqa: E402

ROLE = "rdcms_app"
BL_ENV = "/etc/bldcms/bldcms-backend.env"
OD_ENV = "/opt/operations-dashboard/backend/.env"
TRIP = "TRIPWIRE_PW_5e1d"
URL = f"postgresql://{ROLE}:{TRIP}@127.0.0.1:5432/rdcms"


def unit(name, **kw):
    """A unit that loads BL_ENV unless told otherwise; BL_ENV's content names the role."""
    files = kw.pop("env_files", [BL_ENV])
    contents = kw.pop("file_contents", {BL_ENV: f'DATABASE_URL="{URL}"\n', OD_ENV: f"RDCMS_DATABASE_URL={URL}\n"})
    return c.Unit(name=name, env_files=files, file_contents=contents, **kw)


def verdict(u):
    return c.classify(u, ROLE, BL_ENV, OD_ENV)[0]


# =============================================================================================
# The units the live rotation refused on.
# =============================================================================================


@pytest.mark.parametrize("tier", ["daily", "weekly", "monthly"])
def test_backup_units_are_handled_consumers(tier):
    u = unit(f"bldcms-backup@{tier}.service", type="oneshot", active_state="inactive",
             triggered_by=[f"bldcms-backup-{tier}.timer"], inline_env="BLDCMS_BACKUP_ROOT=/mnt/storage/BL-DCMS")
    assert c.classify(u, ROLE, BL_ENV, OD_ENV) == ("handled", f"oneshot; re-reads {BL_ENV} on every run")


@pytest.mark.parametrize("state", ["failed", "inactive"])
def test_an_inactive_transient_systemd_run_unit_does_not_block(state):
    u = unit("run-p1905139-i1906204.service", transient=True, active_state=state, type="simple",
             inline_env="TERM=xterm-256color BLDCMS_BACKUP_ROOT=/mnt/storage/BL-DCMS")
    assert verdict(u) == "ignored"


def test_bl_and_od_are_handled():
    assert verdict(unit("bldcms-backend.service", active_state="active")) == "handled"
    assert verdict(unit("operations-dashboard-backend.service", active_state="active", env_files=[OD_ENV])) == "handled"


# =============================================================================================
# What must STILL block.
# =============================================================================================


def test_an_active_unknown_persistent_consumer_blocks():
    assert verdict(unit("loco-master-sync.service", active_state="active")) == "BLOCK"


def test_an_inactive_unknown_persistent_consumer_still_blocks():
    """Not running now does not mean it will not run later with the old password."""
    assert verdict(unit("loco-master-sync.service", active_state="inactive")) == "BLOCK"


@pytest.mark.parametrize("state", ["active", "activating", "deactivating", "reloading"])
def test_a_RUNNING_transient_unit_blocks(state):
    assert verdict(unit("run-p1-i2.service", transient=True, active_state=state)) == "BLOCK"


def test_a_transient_unit_with_a_trigger_blocks():
    u = unit("run-p1-i2.service", transient=True, active_state="inactive", triggered_by=["run-p1-i2.timer"])
    assert verdict(u) == "BLOCK"


def test_a_backup_unit_that_gained_an_inline_url_blocks():
    """Its inline copy would NOT be rotated - name alone must not get it through."""
    u = unit("bldcms-backup@daily.service", type="oneshot", inline_env=f"DATABASE_URL={URL}")
    v, reason = c.classify(u, ROLE, BL_ENV, OD_ENV)
    assert v == "BLOCK" and "inline" in reason


def test_a_backup_unit_reading_a_different_env_file_blocks():
    other = "/etc/other/creds.env"
    u = unit("bldcms-backup@daily.service", type="oneshot", env_files=[other],
             file_contents={other: f"DATABASE_URL={URL}\n"})
    assert verdict(u) == "BLOCK"


def test_a_backup_run_in_progress_blocks():
    u = unit("bldcms-backup@weekly.service", type="oneshot", active_state="activating")
    v, reason = c.classify(u, ROLE, BL_ENV, OD_ENV)
    assert v == "BLOCK" and "in progress" in reason


def test_a_non_oneshot_backup_unit_blocks():
    assert verdict(unit("bldcms-backup@daily.service", type="simple")) == "BLOCK"


def test_a_lookalike_backup_name_is_not_trusted():
    for name in ("bldcms-backup@hourly.service", "bldcms-backup-daily.service", "xbldcms-backup@daily.service"):
        assert verdict(unit(name, type="oneshot")) == "BLOCK", name


def test_bl_with_an_extra_inline_url_blocks():
    u = unit("bldcms-backend.service", active_state="active", inline_env=f"DATABASE_URL={URL}")
    assert verdict(u) == "BLOCK"


def test_a_unit_that_does_not_use_the_role_is_not_reported():
    u = unit("cron.service", env_files=[], file_contents={}, inline_env="PATH=/usr/bin")
    assert verdict(u) == "none"


def test_a_different_role_is_not_this_role():
    u = unit("loco-master.service", env_files=[], inline_env=f"DATABASE_URL=postgresql://other_role:{TRIP}@h/db")
    assert verdict(u) == "none"


def test_the_live_backup_env_file_path_is_the_one_the_script_rewrites():
    """bldcms-backup@.service must load exactly the file rotate_db_password.sh rewrites for BL."""
    service = (SYSTEMD_DIR / "bldcms-backup@.service").read_text()
    script = (SYSTEMD_DIR / "rotate_db_password.sh").read_text()
    assert f"EnvironmentFile={BL_ENV}" in service
    assert f'BL_ENV="${{BLDCMS_ENVFILE:-{BL_ENV}}}"' in script


def test_cli_prints_verdicts_but_never_a_secret(tmp_path):
    fixture = tmp_path / "units.json"
    units = [unit("bldcms-backup@daily.service", type="oneshot"),
             unit("run-p1-i2.service", transient=True, active_state="failed"),
             unit("rogue.service", active_state="active", inline_env=f"DATABASE_URL={URL}")]
    fixture.write_text(json.dumps([u.__dict__ for u in units]))
    r = subprocess.run([sys.executable, "-I", str(SYSTEMD_DIR / "db_role_consumers.py"), ROLE, BL_ENV, OD_ENV, str(fixture)],
                       capture_output=True, text=True)
    assert r.returncode == 3, "a BLOCK must make the CLI fail"
    assert "handled  bldcms-backup@daily.service" in r.stdout
    assert "ignored  run-p1-i2.service" in r.stdout
    assert "BLOCK    rogue.service" in r.stdout
    assert TRIP not in r.stdout + r.stderr


# =============================================================================================
# End to end: the real script, a throwaway PostgreSQL, and the live-shaped unit list.
# =============================================================================================


PGBIN = Path("/usr/lib/postgresql/18/bin")
pg_available = pytest.mark.skipif(not (PGBIN / "initdb").exists(), reason="PostgreSQL 18 server binaries not installed")


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def pg(tmp_path_factory):
    base = Path(tmp_path_factory.mktemp("pg"))
    data, sock, port = base / "data", base / "s", _free_port()
    sock.mkdir()
    env = {**os.environ, "PATH": f"{PGBIN}:{os.environ['PATH']}"}
    subprocess.run([PGBIN / "initdb", "-D", data, "-U", "postgres", "--auth-local=trust", "--auth-host=scram-sha-256"],
                   check=True, capture_output=True, env=env)
    subprocess.run([PGBIN / "pg_ctl", "start", "-D", data, "-l", base / "log", "-w", "-o",
                    f"-p {port} -k {sock} -c listen_addresses=127.0.0.1"], check=True, capture_output=True, env=env)
    psql = ["psql", "-h", str(sock), "-p", str(port), "-U", "postgres", "-X", "-q", "-v", "ON_ERROR_STOP=1"]
    subprocess.run(psql + ["-d", "postgres", "-c", f"CREATE ROLE {ROLE} LOGIN PASSWORD '{TRIP}'"], check=True, env=env)
    subprocess.run(psql + ["-d", "postgres", "-c", f"CREATE DATABASE rdcms OWNER {ROLE}"], check=True, env=env)
    subprocess.run(["psql", "-h", "127.0.0.1", "-p", str(port), "-U", ROLE, "-d", "rdcms", "-q", "-c",
                    "CREATE TABLE users(id int); INSERT INTO users VALUES (1),(2),(3);"],
                   check=True, env={**env, "PGPASSWORD": TRIP})
    yield {"sock": sock, "port": port, "env": env, "base": base}
    subprocess.run([PGBIN / "pg_ctl", "-D", data, "stop", "-m", "fast"], capture_output=True, env=env)


def _setup(tmp_path, pg, extra_units=()):
    bl, od = tmp_path / "bl.env", tmp_path / "od.env"
    url = f"postgresql://{ROLE}:{TRIP}@127.0.0.1:{pg['port']}/rdcms"
    bl.write_text(f'# header\nDATABASE_URL="{url}"\nJWT_SECRET_KEY="TRIP_JWT"\n'); bl.chmod(0o600)
    od.write_text(f"RDCMS_DATABASE_URL=postgresql+psycopg://{url.split('://', 1)[1]}\n"); od.chmod(0o640)
    contents = {str(bl): bl.read_text(), str(od): od.read_text()}
    units = [  # exactly the live-shaped set the real rotation refused on, plus BL and OD
        c.Unit("bldcms-backend.service", active_state="active", env_files=[str(bl)], file_contents=contents),
        c.Unit("operations-dashboard-backend.service", active_state="active", env_files=[str(od)], file_contents=contents),
        *[c.Unit(f"bldcms-backup@{t}.service", type="oneshot", triggered_by=[f"bldcms-backup-{t}.timer"],
                 inline_env="BLDCMS_BACKUP_ROOT=/mnt/storage/BL-DCMS", env_files=[str(bl)], file_contents=contents)
          for t in ("daily", "weekly", "monthly")],
        c.Unit("run-p1905139-i1906204.service", transient=True, active_state="failed",
               inline_env="TERM=xterm BLDCMS_BACKUP_ROOT=/mnt/storage/BL-DCMS", env_files=[str(bl)], file_contents=contents),
        *[u(contents, str(bl)) for u in extra_units],
    ]
    fixture = tmp_path / "units.json"; fixture.write_text(json.dumps([u.__dict__ for u in units]))
    (tmp_path / "bk").mkdir()
    env = {**pg["env"], "BLDCMS_ENVFILE": str(bl), "OD_ENVFILE": str(od), "BLDCMS_BACKUP_ROOT": str(tmp_path / "bk"),
           "BLDCMS_SKIP_SYSTEMD": "1", "BLDCMS_UNITS_FIXTURE": str(fixture),
           "BLDCMS_PSQL_CMD": f"psql -h {pg['sock']} -p {pg['port']} -U postgres",
           "BLDCMS_PG_DUMP_CMD": f"pg_dump -h {pg['sock']} -p {pg['port']} -U postgres",
           "BLDCMS_PY": str(BACKEND / "venv" / "bin" / "python")}
    return bl, od, env


def _run_script(env):
    return subprocess.run(["bash", str(SYSTEMD_DIR / "rotate_db_password.sh")], capture_output=True, text=True, env=env, timeout=120)


def _login(pg, password):
    return subprocess.run(["psql", "-h", "127.0.0.1", "-p", str(pg["port"]), "-U", ROLE, "-d", "rdcms", "-Atc", "select 1"],
                          capture_output=True, env={**pg["env"], "PGPASSWORD": password}).returncode == 0


def _password_in(path, key):
    from urllib.parse import urlsplit
    line = next(l for l in path.read_text().splitlines() if l.startswith(key + "="))
    return urlsplit(line.split("=", 1)[1].strip().strip('"')).password


@pg_available
def test_rotation_proceeds_past_the_live_shaped_consumers_and_updates_both_env_files(tmp_path, pg):
    bl, od, env = _setup(tmp_path, pg)
    r = _run_script(env)
    out = r.stdout + r.stderr
    assert r.returncode == 0, out[-2000:]
    for name in ("bldcms-backup@daily.service", "bldcms-backup@weekly.service", "bldcms-backup@monthly.service"):
        assert f"handled  {name}" in out
    assert "ignored  run-p1905139-i1906204.service" in out
    new_bl, new_od = _password_in(bl, "DATABASE_URL"), _password_in(od, "RDCMS_DATABASE_URL")
    assert new_bl == new_od != TRIP, "BL and OD must BOTH carry the same NEW password"
    assert _login(pg, new_bl) and not _login(pg, TRIP)
    # The BL env file is the backup jobs' credential source; the script proved it by reading it back.
    assert "BL env file (also loaded by bldcms-backup@*): login with the credentials now in the file OK" in out
    assert "OD env file: login with the credentials now in the file OK" in out
    assert TRIP not in out and new_bl not in out, "no password, old or new, may be printed"


@pg_available
def test_an_active_unknown_consumer_still_refuses_and_changes_nothing(tmp_path, pg):
    rogue = lambda contents, bl: c.Unit("rogue-reporting.service", active_state="active",
                                        env_files=[bl], file_contents=contents)
    bl, od, env = _setup(tmp_path, pg, extra_units=[rogue])
    before = (bl.read_bytes(), od.read_bytes())
    r = _run_script(env)
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert "BLOCK    rogue-reporting.service" in out and "refusing" in out
    assert (bl.read_bytes(), od.read_bytes()) == before, "env files must be untouched"
    assert _login(pg, TRIP), "the role password must be untouched"
    assert not list((tmp_path / "bk").glob("bldcms-db-backup-*")), "refusal must happen before any work"


@pg_available
def test_a_failure_after_the_change_rolls_back_both_files_and_the_role(tmp_path, pg):
    """The rollback path, re-proved after the verification step changed: a forced failure AFTER the
    password was changed must restore both env files byte-for-byte and the role's old password."""
    bl, od, env = _setup(tmp_path, pg)
    before = (bl.read_bytes(), od.read_bytes())
    r = _run_script({**env, "BLDCMS_TEST_FORCE_FAIL": "1"})
    out = r.stdout + r.stderr
    assert r.returncode != 0
    assert "PostgreSQL password changed" in out, "the failure must come AFTER the change for this to test rollback"
    assert "previous password verifier restored" in out
    assert (bl.read_bytes(), od.read_bytes()) == before
    assert _login(pg, TRIP), "the OLD password must work again"
    assert TRIP not in out
