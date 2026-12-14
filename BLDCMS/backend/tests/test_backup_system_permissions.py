"""Scheduled backups must survive optional inputs the unprivileged backup user cannot read.

THE FAILURE: the backup runs as elsbl (never root), and the config-file list included the
root-owned /etc/systemd/system/bldcms-backend.service. One PermissionError on that single file
failed every Daily/Weekly/Monthly run - and the manifest then listed NO archives, although the
database dump had already been written to disk.

Permission errors here are REAL: files are chmod 000 in tmp_path and the suite runs unprivileged.
Under root they would be readable, so those tests skip rather than pass vacuously.
"""

import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import make_url

from app.backup_system import backup_logging, daily, full_snapshot, manifest, runner, steps
from app.backup_system.manifest import SUCCESS_STATUSES, ArchiveEntry
from app.backup_system.steps import BackupStepError, archive_config_files

needs_unprivileged = pytest.mark.skipif(
    os.geteuid() == 0, reason="root can read chmod-000 files, so a permission test would be vacuous"
)

TRIPWIRE_DB_PASSWORD = "TRIPWIRE_DB_PASSWORD_7f3c"
TRIPWIRE_JWT = "TRIPWIRE_JWT_KEY_91ab"


def _file(path: Path, text="content", mode=0o644) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)
    return path


def _unreadable(path: Path) -> Path:
    return _file(path, "root-only unit contents", mode=0)


@pytest.fixture(autouse=True)
def _restore_permissions(tmp_path):
    """chmod 000 files would otherwise make tmp_path cleanup noisy."""
    yield
    for p in tmp_path.rglob("*"):
        try:
            p.chmod(p.stat().st_mode | stat.S_IRUSR | stat.S_IWUSR | (stat.S_IXUSR if p.is_dir() else 0))
        except OSError:
            pass


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A complete daily backup confined to tmp_path. Only the DB dump is faked (no PostgreSQL in the
    test environment); config archiving, manifests, logging and retention are the real code."""
    root = tmp_path / "backup_root"
    pdfs = _file(tmp_path / "src" / "pdfs" / "a.pdf").parent
    logs = _file(tmp_path / "src" / "logs" / "app.log").parent

    monkeypatch.setattr(daily, "DAILY_DIR", root / "Daily")
    monkeypatch.setattr(daily, "DATABASE_LATEST_DIR", root / "Database")
    monkeypatch.setattr(daily, "PDFS_LATEST_DIR", root / "PDFs")
    monkeypatch.setattr(daily, "LOGS_LATEST_DIR", root / "Logs")
    monkeypatch.setattr(daily, "STORAGE_PDFS_DIR", pdfs)
    monkeypatch.setattr(daily, "LOGS_DIR", logs)
    monkeypatch.setattr(manifest, "MANIFEST_DIR", root / "Manifest")
    monkeypatch.setattr(runner.storage, "verify_writable", lambda: None)
    monkeypatch.setattr(runner, "ensure_folder_structure", lambda: None)
    monkeypatch.setattr(backup_logging, "BACKUP_LOG_PATH", tmp_path / "backup_system.log")
    activity = []
    monkeypatch.setattr(runner, "log_activity_best_effort",
                        lambda action, **kw: activity.append((action, kw)))
    retention = []
    monkeypatch.setattr(runner, "enforce_retention", lambda tier, d: retention.append(tier) or [])

    def fake_dump(dest_dir, filename):
        dest_dir.mkdir(parents=True, exist_ok=True)
        p = _file(dest_dir / filename, "PGDMP")
        return ArchiveEntry(label="database", path=str(p), size_bytes=p.stat().st_size, checksum_sha256="0" * 64)

    monkeypatch.setattr(daily, "dump_database", fake_dump)

    required = [_file(tmp_path / "cfg" / "requirements.txt", "fastapi\n")]
    optional_readable = _file(tmp_path / "cfg" / "local.properties", "sdk.dir=/x\n")
    monkeypatch.setattr(daily, "REQUIRED_CONFIG_FILES", required)
    monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [optional_readable])
    return SimpleNamespace(tmp=tmp_path, root=root, required=required, optional_readable=optional_readable,
                           activity=activity, retention=retention, monkeypatch=monkeypatch)


def _run():
    return daily.run_daily_backup()


def _log_lines(w):
    path = w.tmp / "backup_system.log"
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


# =============================================================================================
# 1-2. An unreadable OPTIONAL file is skipped with a warning; the backup succeeds.
# =============================================================================================


@needs_unprivileged
def test_unreadable_optional_systemd_file_does_not_fail_the_backup(world):
    unit = _unreadable(world.tmp / "etc" / "bldcms-backend.service")
    world.monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [world.optional_readable, unit])

    m = _run()

    assert m.status == "success_with_warnings"
    assert m.errors == []
    labels = [a.label for a in m.archives]
    assert "database" in labels and "config" in labels, "the dump and the config archive must both be kept"


@needs_unprivileged
def test_the_skip_is_recorded_as_a_warning_naming_only_the_path(world):
    unit = _unreadable(world.tmp / "etc" / "bldcms-backend.service")
    world.monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [world.optional_readable, unit])

    m = _run()

    assert m.warnings == [f"skipped unreadable optional file: {unit}"]
    on_disk = json.loads((world.root / "Manifest" / f"daily-{m.run_id}.json").read_text())
    assert on_disk["status"] == "success_with_warnings"
    assert on_disk["warnings"] == m.warnings
    completed = [l for l in _log_lines(world) if l["event"] == "completed"]
    assert completed and completed[0]["warnings"] == m.warnings
    assert completed[0]["status"] == "success_with_warnings"


@needs_unprivileged
def test_the_config_archive_holds_the_readable_files_and_not_the_skipped_one(world):
    import tarfile

    unit = _unreadable(world.tmp / "etc" / "bldcms-backend.service")
    world.monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [world.optional_readable, unit])

    m = _run()
    config = next(a for a in m.archives if a.label == "config")
    with tarfile.open(config.path) as tar:
        assert sorted(tar.getnames()) == ["local.properties", "requirements.txt"]
    # files_included reports what was ARCHIVED - not merely what exists on disk.
    listed = next(f for f in m.files_included if f.startswith("Configuration files"))
    assert str(unit) not in listed
    assert str(world.optional_readable) in listed


def test_a_missing_optional_file_is_skipped_silently_as_before(world):
    world.monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [world.tmp / "does-not-exist"])
    m = _run()
    assert m.status == "success"
    assert m.warnings == []


@needs_unprivileged
def test_success_with_warnings_counts_as_success_for_retention_and_activity(world):
    unit = _unreadable(world.tmp / "etc" / "bldcms-backend.service")
    world.monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [unit])

    _run()

    assert world.retention == ["Daily"], "retention must still run - a warning is not a failure"
    action, kw = world.activity[-1]
    assert action == "BACKUP_DAILY_COMPLETED"
    assert kw["metadata"]["status"] == "success_with_warnings"
    assert "1 warning(s)" in kw["description"]


# =============================================================================================
# 3. REQUIRED files still fail the run.
# =============================================================================================


@needs_unprivileged
def test_an_unreadable_required_file_fails_the_backup(world):
    required = _unreadable(world.tmp / "cfg2" / "requirements.txt")
    world.monkeypatch.setattr(daily, "REQUIRED_CONFIG_FILES", [required])

    m = _run()

    assert m.status == "failed"
    assert any("required config file unreadable" in e for e in m.errors)
    assert world.retention == [], "retention must not run after a failed backup"
    assert world.activity[-1][0] == "BACKUP_DAILY_FAILED"


def test_a_missing_required_file_fails_the_backup(world):
    world.monkeypatch.setattr(daily, "REQUIRED_CONFIG_FILES", [world.tmp / "gone" / "requirements.txt"])
    m = _run()
    assert m.status == "failed"
    assert any("required config file missing" in e for e in m.errors)


# =============================================================================================
# 4. A database failure still fails the run.
# =============================================================================================


def test_a_database_dump_failure_fails_the_backup(world):
    def failing_dump(dest_dir, filename):
        raise BackupStepError("pg_dump failed: could not connect to server")

    world.monkeypatch.setattr(daily, "dump_database", failing_dump)
    m = _run()
    assert m.status == "failed"
    assert any("pg_dump failed" in e for e in m.errors)
    assert world.retention == []


def test_an_unwritable_backup_root_fails_the_backup(world):
    from app.backup_system.storage import BackupStorageError

    def not_writable():
        raise BackupStorageError("backup root is not writable")

    world.monkeypatch.setattr(runner.storage, "verify_writable", not_writable)
    m = _run()
    assert m.status == "failed"
    assert any("Storage error" in e for e in m.errors)


# =============================================================================================
# 5. No secret reaches a log, manifest or stdout - through the REAL pg_dump failure path.
# =============================================================================================


def test_a_real_pg_dump_failure_never_leaks_the_password_or_jwt(world, capsys):
    """Runs the real dump_database against a URL carrying a tripwire password at a port nothing
    listens on. pg_dump really runs, really fails, and its stderr becomes the error message - the
    one place a secret could plausibly escape into a log."""
    import shutil

    if not shutil.which("pg_dump"):
        pytest.skip("pg_dump not installed")
    world.monkeypatch.setattr(daily, "dump_database", steps.dump_database)
    world.monkeypatch.setattr(steps, "engine", SimpleNamespace(
        url=make_url(f"postgresql://backup_user:{TRIPWIRE_DB_PASSWORD}@127.0.0.1:1/rdcms")))
    world.monkeypatch.setenv("JWT_SECRET_KEY", TRIPWIRE_JWT)
    world.monkeypatch.setenv("DATABASE_URL", f"postgresql://backup_user:{TRIPWIRE_DB_PASSWORD}@127.0.0.1:1/rdcms")

    m = _run()
    print(json.dumps(m.to_dict(), default=str))     # exactly what run.py prints to the log

    assert m.status == "failed" and any("pg_dump failed" in e for e in m.errors)
    texts = {
        "stdout": capsys.readouterr().out,
        "manifest": (world.root / "Manifest" / f"daily-{m.run_id}.json").read_text(),
        "backup_system.log": (world.tmp / "backup_system.log").read_text(),
        "activity": json.dumps(world.activity, default=str),
    }
    for name, text in texts.items():
        assert TRIPWIRE_DB_PASSWORD not in text, f"DB password leaked into {name}"
        assert TRIPWIRE_JWT not in text, f"JWT key leaked into {name}"
        assert "PGPASSWORD" not in text, f"PGPASSWORD named in {name}"


@needs_unprivileged
def test_a_warning_never_contains_file_contents(world):
    unit = _file(world.tmp / "etc" / "bldcms-backend.service",
                 f'Environment="DATABASE_URL=postgresql://u:{TRIPWIRE_DB_PASSWORD}@h/db"', mode=0)
    world.monkeypatch.setattr(daily, "OPTIONAL_CONFIG_FILES", [unit])
    m = _run()
    assert m.status == "success_with_warnings"
    assert TRIPWIRE_DB_PASSWORD not in json.dumps(m.to_dict())
    assert TRIPWIRE_DB_PASSWORD not in (world.tmp / "backup_system.log").read_text()


# =============================================================================================
# 6. Exit codes.
# =============================================================================================


@pytest.mark.parametrize("status,code", [("success", 0), ("success_with_warnings", 0), ("failed", 1)])
def test_run_exit_code_follows_status(monkeypatch, capsys, status, code):
    from app.backup_system import run

    fake = manifest.new_manifest("Daily", "20990101T000000Z", __import__("datetime").datetime.now())
    fake.status = status
    monkeypatch.setattr(daily, "run_daily_backup", lambda: fake)
    monkeypatch.setattr("sys.argv", ["bldcms-backup", "daily"])
    with pytest.raises(SystemExit) as exc:
        run.main()
    assert exc.value.code == code


def test_success_statuses_are_defined_once():
    assert SUCCESS_STATUSES == ("success", "success_with_warnings")


# =============================================================================================
# Weekly/Monthly share the same config step, so they get the same tolerance.
# =============================================================================================


@needs_unprivileged
def test_full_snapshot_also_tolerates_an_unreadable_optional_file(tmp_path, monkeypatch):
    unit = _unreadable(tmp_path / "etc" / "bldcms-backend.service")
    req = _file(tmp_path / "cfg" / "requirements.txt")

    def fake_dump(dest_dir, filename):
        p = _file(Path(dest_dir) / filename, "PGDMP")
        return ArchiveEntry(label="database", path=str(p), size_bytes=1, checksum_sha256="0" * 64)

    monkeypatch.setattr(full_snapshot, "dump_database", fake_dump)
    monkeypatch.setattr(full_snapshot, "FULL_SNAPSHOT_SOURCES", {})
    monkeypatch.setattr(full_snapshot, "REQUIRED_CONFIG_FILES", [req])
    monkeypatch.setattr(full_snapshot, "OPTIONAL_CONFIG_FILES", [unit])

    archives, files_included, warnings = full_snapshot.produce_full_snapshot(tmp_path / "run", "RUNID")
    assert warnings == [f"skipped unreadable optional file: {unit}"]
    assert {a.label for a in archives} == {"database", "config"}


# =============================================================================================
# The real configuration: only the systemd unit is outside the service user's reach.
# =============================================================================================


def test_the_live_systemd_unit_is_classified_optional_and_requirements_required():
    from app.backup_system import config

    assert Path("/etc/systemd/system/bldcms-backend.service") in config.OPTIONAL_CONFIG_FILES
    assert Path("/etc/systemd/system/bldcms-backend.service") not in config.REQUIRED_CONFIG_FILES
    assert [p.name for p in config.REQUIRED_CONFIG_FILES] == ["requirements.txt"]


def test_no_secret_file_is_ever_a_backup_input():
    from app.backup_system import config

    inputs = [str(p) for p in config.CONFIG_FILE_CANDIDATES]
    assert not any("/etc/bldcms" in p for p in inputs)
    assert not any(p.endswith("backend/.env") for p in inputs)
