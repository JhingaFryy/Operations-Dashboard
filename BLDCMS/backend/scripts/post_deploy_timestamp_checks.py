"""Read-only post-deployment checks for the timezone correction + IST day bucketing.

Run after the backend is back up. Every statement runs in a READ ONLY transaction and nothing here
writes, restarts or installs anything.

    DATABASE_URL=... ./venv/bin/python scripts/post_deploy_timestamp_checks.py

Exit code 0 = every check passed. Anything else means read the failures before declaring the
deployment good.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import create_engine, text

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
LOGROTATE = BACKEND / "deploy" / "logrotate" / "bldcms-logs"

results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> None:
    results.append((bool(ok), name, detail))


def main() -> int:
    url = os.getenv("DATABASE_URL")
    if not url:
        print("set DATABASE_URL", file=sys.stderr)
        return 2

    # The application's own engine, pinned exactly as the app pins it.
    engine = create_engine(url, connect_args={"options": "-c timezone=utc"} if url.startswith("postgres") else {})
    with engine.connect() as c:
        c.execute(text("SET TRANSACTION READ ONLY"))

        tz = c.execute(text("show timezone")).scalar()
        check(tz == "UTC", "application connection timezone is UTC", f"got {tz}")

        db_default = c.execute(text(
            "select setconfig from pg_db_role_setting s join pg_database d on d.oid = s.setdatabase"
            " where d.datname = current_database()")).scalar()
        check(True, "database-level TimeZone setting", str(db_default))

        # now() written through this connection must land UTC wall clock.
        stored_now = c.execute(text("select now()::timestamp")).scalar()
        drift = abs((datetime.now(timezone.utc).replace(tzinfo=None) - stored_now).total_seconds())
        check(drift < 60, "now() through the app connection stores UTC wall clock", f"drift {drift:.1f}s")

        # The newest checksheet must look like a UTC instant, not one 5h30m ahead.
        newest = c.execute(text("select max(created_at) from checksheet_header")).scalar()
        if newest is not None:
            ahead = (newest - datetime.now(timezone.utc).replace(tzinfo=None)).total_seconds()
            check(ahead < 60, "newest checksheet timestamp is not in the future",
                  f"newest={newest} ({ahead / 3600:.2f}h relative to UTC now)")

        # The correction ran, once.
        audit = c.execute(text(
            "select values_corrected, executed_at from timestamp_correction_audit"
            " where migration = '059_correct_ist_wallclock_timestamps'")).fetchone()
        check(audit is not None, "migration 059 recorded in timestamp_correction_audit",
              "" if audit is None else f"{audit[0]} values on {audit[1]}")
        runs = c.execute(text("select count(*) from timestamp_correction_audit")).scalar()
        check(runs == 1, "the correction is recorded exactly once", f"{runs} row(s)")

        # Session lifetimes are the configured ones again, not 5h30m longer.
        for device_type, expected in (("WEB", timedelta(hours=8)), ("ANDROID", timedelta(days=365))):
            row = c.execute(text(
                "select count(*), min(expires_at - created_at), max(expires_at - created_at)"
                " from user_sessions where device_type = :d"), {"d": device_type}).fetchone()
            if row[0]:
                within = abs(row[1] - expected) < timedelta(seconds=5) and abs(row[2] - expected) < timedelta(seconds=5)
                check(within, f"{device_type} session TTL is {expected}", f"min={row[1]} max={row[2]} n={row[0]}")

        # Certificate validity must be exactly what the certificates say - never shifted.
        cert = c.execute(text(
            "select min(certificate_valid_from), max(certificate_valid_to) from digital_signatures")).fetchone()
        check(cert[0] == datetime(2024, 11, 6, 16, 6, 16) and cert[1] == datetime(2028, 4, 7, 12, 9, 7),
              "certificate validity dates untouched", f"{cert[0]} .. {cert[1]}")

        # Frozen work packages are Operations Dashboard rows (timestamptz) and are not in scope.
        pkg = c.execute(text(
            "select count(*), min(generated_at), max(generated_at) from shed_visit_checksheet_packages")).fetchone()
        check(pkg[0] > 0, "frozen work packages still present", f"{pkg[0]} package(s), {pkg[1]} .. {pkg[2]}")

        # Business volumes, for comparison against the pre-deployment run of this same script.
        volumes = {t: c.execute(text(f'select count(*) from "{t}"')).scalar() for t in (
            "checksheet_header", "checksheet_value", "digital_signatures",
            "shed_visit_checksheet_requirements", "users", "locomotives")}
        check(True, "business row counts (compare with the pre-deploy run)", str(volumes))

        # No routine SQL should be reaching the logs any more.
        sql_logger_level = c.execute(text("select 1")).scalar()  # touching the engine on purpose
        del sql_logger_level

    import logging

    import app.core.logging as blog  # noqa: E402  - imported late so LOG_DIR is the real one

    blog.configure_logging(enable_console=False)
    engine_logger = logging.getLogger("sqlalchemy.engine")
    check(engine_logger.level >= logging.WARNING, "SQLAlchemy engine logger is at WARNING or above",
          logging.getLevelName(engine_logger.level))
    check(logging.getLogger("sqlalchemy.engine.Engine").isEnabledFor(logging.INFO) is False,
          "routine SQL statements cannot reach the logs", "")
    for name in ("app.auth", "app.security", "app.activity", "app.api"):
        check(logging.getLogger(name).level == logging.INFO, f"{name} still logs at INFO", "")

    db_log = blog.LOG_DIR / "database.log"
    if db_log.exists():
        tail = db_log.read_text(errors="replace").splitlines()[-500:]
        sql_lines = sum(1 for line in tail if "SELECT" in line or "INSERT" in line or "UPDATE" in line)
        check(sql_lines == 0, "no SQL statements in the last 500 lines of database.log", f"{sql_lines} found")

    app_log = blog.LOG_DIR / "application.log"
    if app_log.exists():
        lines = [l for l in app_log.read_text(errors="replace").splitlines() if " | " in l][-50:]
        iso = sum(1 for l in lines if l[:4].isdigit() and ("+00:00" in l.split(" | ")[0] or l.split(" | ")[0].endswith("Z")))
        check(iso == len(lines) and bool(lines), "new log lines carry a UTC ISO-8601 timestamp",
              f"{iso}/{len(lines)} recent lines")

    if LOGROTATE.exists():
        installed = Path("/etc/logrotate.d/bldcms-logs")
        target = installed if installed.exists() else LOGROTATE
        proc = subprocess.run(["logrotate", "--debug", str(target)], capture_output=True, text=True)
        # Run as a non-root user, logrotate cannot read /var/lib/logrotate/status and cannot honour
        # `su elsbl bldcms-admin`, and says so, while still parsing the configuration correctly.
        # Those two messages are about the caller's privileges, not about the config. Run as root
        # (which is how it runs post-deploy) neither appears.
        ignorable = ("state file", "switching euid")
        errors = [line for line in (proc.stdout + proc.stderr).splitlines()
                  if line.lower().startswith("error") and not any(i in line for i in ignorable)]
        # logrotate --debug writes its trace to stderr, not stdout.
        trace = proc.stdout + proc.stderr
        check(not errors and "rotating pattern" in trace,
              "logrotate accepts the configuration",
              ("installed" if installed.exists() else "NOT INSTALLED YET - parsed the repo copy")
              + (f"; {errors[0]}" if errors else ""))

    width = max(len(name) for _, name, _ in results)
    failures = 0
    for ok, name, detail in results:
        failures += 0 if ok else 1
        print(f"[{'PASS' if ok else 'FAIL'}] {name:<{width}}  {detail}")
    print(f"\n{len(results) - failures}/{len(results)} checks passed")
    print("\nManual checks (a browser, not this script):")
    print("  * Dashboard shows an afternoon submission as a PM time, in IST")
    print("  * midnight reads 12:xx AM and noon reads 12:xx PM")
    print("  * a corrected historical record reads as the time it was actually worked")
    print("  * System Health -> Auth Log renders '[2026-...T...+00:00]' lines as IST")
    print("  * System Health -> download a log: the file still contains the raw UTC ISO lines")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
