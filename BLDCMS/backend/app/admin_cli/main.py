"""
Module 44: System Administration CLI - `bldcms-admin` entry point.

This module is intentionally NOT imported by main.py (the FastAPI app) or by any HTTP-reachable
code path - it is only ever invoked directly, as a standalone process, by an already
OS-authenticated Linux user (see scripts/install_admin_cli.sh and docs/ADMIN_CLI.md). Running
`python -m app.admin_cli.main ...` (or the installed `bldcms-admin` wrapper) is the only way to
reach anything in this package.

Command structure:
    bldcms-admin devices list
    bldcms-admin devices info <device-id>
    bldcms-admin devices force-logout <device-id>
    bldcms-admin devices clear-app-data <device-id>
    bldcms-admin sessions list
    bldcms-admin sessions revoke <jti>
    bldcms-admin sessions revoke-user <employee-id>
    bldcms-admin sessions revoke-all [--device-type WEB|ANDROID]
    bldcms-admin diagnostics create [--output-dir DIR]
    bldcms-admin health
    bldcms-admin services status
    bldcms-admin backup create [--output-dir DIR]
    bldcms-admin backup restore <file> --confirm --database <db-name>
    bldcms-admin logs archive [--output-dir DIR]
    bldcms-admin pdfs archive [--output-dir DIR]
    bldcms-admin checksheets export [--output-dir DIR] [--format csv]
"""
from __future__ import annotations

import argparse
import importlib
import json
import os
import pwd
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

# Must run before any other app.* import - the first call to app.core.logging.get_logger()
# (transitively triggered by app.database.database/the service layer these commands use) would
# otherwise call configure_logging() with its default enable_console=True, which is what was
# spilling every SQLAlchemy query and API-style log line into this CLI's stdout alongside the
# actual queried result. File logging (application.log, database.log, ...) is unaffected -
# admin_cli's activity is still fully captured there, exactly as before.
from app.core.logging import configure_logging
configure_logging(enable_console=False)

from app.admin_cli import os_auth
from app.admin_cli.audit import AuditEntry, write_audit_entry

# Command modules are imported only when their command runs (see _cmd): most of them import
# app.database.database, which refuses to load without DATABASE_URL - importing them all up front
# made even `bldcms-admin --help` crash before argparse ran.

# Commands that need the database. Everything else (help, `logs archive`, `pdfs archive`) runs
# without DATABASE_URL.
DATABASE_COMMANDS = {
    "devices list", "devices info", "devices force-logout", "devices clear-app-data",
    "sessions list", "sessions revoke", "sessions revoke-user", "sessions revoke-all",
    "diagnostics create", "health", "services status",
    "backup create", "backup restore", "checksheets export",
}

# DATABASE_URL lives only in the service's root-only EnvironmentFile (deploy/systemd/
# move_secrets_to_envfile.sh: root:root 600 - "systemd reads that file as root before dropping to
# User=elsbl, so the service user never needs read access"). Database commands use that same
# mechanism: a transient systemd unit loads the file and runs this CLI as the INVOKING user (never
# as root), so group authorization, the audit trail and confirmations behave exactly as before and
# the secret is never printed, copied or readable by the caller.
ENVFILE = os.environ.get("BLDCMS_ENVFILE", "/etc/bldcms/bldcms-backend.env")
BACKEND_DIR = Path(__file__).resolve().parents[2]
_VIA_SYSTEMD = "BLDCMS_ADMIN_VIA_SYSTEMD"
# Passed through to the transient unit so os_auth's SSH source-network check and any log-dir
# override still see the caller's values (systemd starts units with a clean environment).
_PASSTHROUGH = ("SSH_CONNECTION", "SSH_CLIENT", "BLDCMS_ADMIN_ALLOWED_CIDRS", "BLDCMS_LOG_DIR", "TERM", "LANG")


def _cmd(module: str, func: str) -> Callable[..., Any]:
    """Resolves app.admin_cli.commands.<module>.<func> at call time (inside _run, after
    authorization), so a missing dependency surfaces as an audited `Error: ...`, not an import crash."""
    def call(*args: Any) -> Any:
        return getattr(importlib.import_module(f"app.admin_cli.commands.{module}"), func)(*args)
    return call


def _database_config_error(command_label: str) -> str | None:
    """None when this command can run in-process; else why it cannot (no exec has happened)."""
    if command_label not in DATABASE_COMMANDS or os.environ.get("DATABASE_URL"):
        return None
    if os.environ.get(_VIA_SYSTEMD):
        return (f"'{command_label}' needs DATABASE_URL, but {ENVFILE} did not provide it. "
                "Check the service EnvironmentFile (the backend service reads the same file).")
    if not shutil.which("sudo") or not shutil.which("systemd-run"):
        return (f"'{command_label}' needs the production database settings, which are loaded through "
                "sudo + systemd-run, and one of those is not available here.")
    return ""   # can be loaded: _reexec_with_service_environment()


def _reexec_with_service_environment(argv: list[str]) -> None:
    """Replaces this process with `sudo systemd-run ... <this CLI>` running as the invoking user
    with the service's EnvironmentFile. Does not return on success."""
    user = pwd.getpwuid(os.getuid())
    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if not interactive and subprocess.run(["sudo", "-n", "true"], stdout=subprocess.DEVNULL,
                                          stderr=subprocess.DEVNULL).returncode != 0:
        raise RuntimeError(
            "this command needs the production database settings, loaded through sudo. "
            "Run it from an interactive terminal so sudo can ask for your password.")
    print("bldcms-admin: loading the production database settings via systemd "
          "(sudo may ask for your password)...", file=sys.stderr)
    command = [
        "sudo", "systemd-run", "--quiet", "--wait", "--collect", "--service-type=exec",
        "--pty" if interactive else "--pipe",
        f"--uid={user.pw_name}", f"--gid={user.pw_gid}",
        f"--working-directory={BACKEND_DIR}",
        "-p", f"EnvironmentFile={ENVFILE}",
        "-p", "NoNewPrivileges=yes",
        f"--setenv={_VIA_SYSTEMD}=1",
        *[f"--setenv={name}={os.environ[name]}" for name in _PASSTHROUGH if os.environ.get(name)],
        "--", sys.executable, "-m", "app.admin_cli.main", *argv,
    ]
    sys.stdout.flush()
    os.execvp("sudo", command)


def _print(data: Any) -> None:
    print(json.dumps(data, indent=2, default=str))


def _run(command_label: str, parameters: dict, fn: Callable[[], Any]) -> None:
    """Every command funnels through here: authorize -> run -> audit (Success or Failure) ->
    exit with the appropriate code. This is the single place that guarantees no command can run
    without an authorization check and no command outcome goes unaudited."""
    authz = os_auth.authorize()

    if not authz.allowed:
        write_audit_entry(AuditEntry(
            linux_username=authz.linux_username,
            command=command_label,
            parameters=parameters,
            source_host=authz.source_host,
            result="Failure",
            error=authz.reason,
        ))
        print(f"Access denied: {authz.reason}", file=sys.stderr)
        sys.exit(1)

    try:
        db_error = _database_config_error(command_label)
        if db_error:
            raise RuntimeError(db_error)
        if db_error == "":
            # Authorized, but the database settings are only in the root-only EnvironmentFile:
            # rerun through systemd (that run authorizes and audits this invocation itself).
            _reexec_with_service_environment(_ARGV)
        result = fn()
        write_audit_entry(AuditEntry(
            linux_username=authz.linux_username,
            command=command_label,
            parameters=parameters,
            source_host=authz.source_host,
            result="Success",
        ))
        if result is not None:
            _print(result)
    except Exception as exc:
        write_audit_entry(AuditEntry(
            linux_username=authz.linux_username,
            command=command_label,
            parameters=parameters,
            source_host=authz.source_host,
            result="Failure",
            error=str(exc),
        ))
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bldcms-admin",
        description="BL-DCMS System Administration CLI - internal, Linux-authenticated, audited.",
        suggest_on_error=True,   # e.g. `service status` -> "maybe you meant 'services'?"
    )
    subparsers = parser.add_subparsers(dest="group", required=True)

    devices_parser = subparsers.add_parser("devices", help="Registered device inventory")
    devices_sub = devices_parser.add_subparsers(dest="action", required=True)
    devices_sub.add_parser("list", help="List all registered devices")
    devices_info = devices_sub.add_parser("info", help="Show full detail for one device")
    devices_info.add_argument("device_id")
    devices_logout = devices_sub.add_parser("force-logout", help="Revoke every active session for a device")
    devices_logout.add_argument("device_id")
    devices_clear = devices_sub.add_parser(
        "clear-app-data",
        help="Queue a BL-DCMS app-data clear for a device (application data only, never personal files)",
    )
    devices_clear.add_argument("device_id")

    sessions_parser = subparsers.add_parser("sessions", help="Active login sessions")
    sessions_sub = sessions_parser.add_subparsers(dest="action", required=True)
    sessions_sub.add_parser("list", help="List active (not revoked, not expired) sessions")
    sessions_revoke = sessions_sub.add_parser("revoke", help="Revoke one session by jti")
    sessions_revoke.add_argument("jti")
    sessions_revoke_user = sessions_sub.add_parser("revoke-user", help="Revoke every session for a user")
    sessions_revoke_user.add_argument("employee_id")
    sessions_revoke_all = sessions_sub.add_parser(
        "revoke-all", help="Revoke every active session (optionally only one device type)")
    sessions_revoke_all.add_argument(
        "--device-type", choices=["WEB", "ANDROID"], default=None,
        help="Limit to one device type. Omit to revoke every active session.")

    diagnostics_parser = subparsers.add_parser("diagnostics", help="Diagnostic bundle generation")
    diagnostics_sub = diagnostics_parser.add_subparsers(dest="action", required=True)
    diagnostics_create = diagnostics_sub.add_parser("create", help="Generate a diagnostic bundle (.tar.gz)")
    diagnostics_create.add_argument("--output-dir", default=None)

    subparsers.add_parser("health", help="Backend/database/service health overview")

    services_parser = subparsers.add_parser("services", help="Individual service status")
    services_sub = services_parser.add_subparsers(dest="action", required=True)
    services_sub.add_parser("status", help="Status of each backend service check")

    backup_parser = subparsers.add_parser("backup", help="Database backup and restore")
    backup_sub = backup_parser.add_subparsers(dest="action", required=True)
    backup_create = backup_sub.add_parser("create", help="Create a pg_dump backup (.dump)")
    backup_create.add_argument("--output-dir", default=None)
    backup_restore = backup_sub.add_parser(
        "restore", help="Restore a pg_dump backup - DESTRUCTIVE, overwrites the live database",
    )
    backup_restore.add_argument("file")
    backup_restore.add_argument("--confirm", action="store_true", help="Required to proceed")
    backup_restore.add_argument(
        "--database", default=None,
        help="Must exactly match the live database name, as a second confirmation",
    )

    logs_parser = subparsers.add_parser("logs", help="Log file archiving")
    logs_sub = logs_parser.add_subparsers(dest="action", required=True)
    logs_archive = logs_sub.add_parser("archive", help="Archive the entire logs/ directory (.tar.gz)")
    logs_archive.add_argument("--output-dir", default=None)

    pdfs_parser = subparsers.add_parser("pdfs", help="Signed PDF archiving")
    pdfs_sub = pdfs_parser.add_subparsers(dest="action", required=True)
    pdfs_archive = pdfs_sub.add_parser("archive", help="Archive all signed checksheet PDFs (.tar.gz)")
    pdfs_archive.add_argument("--output-dir", default=None)

    checksheets_parser = subparsers.add_parser("checksheets", help="Checksheet data export")
    checksheets_sub = checksheets_parser.add_subparsers(dest="action", required=True)
    checksheets_export = checksheets_sub.add_parser("export", help="Export a header-level checksheet summary")
    checksheets_export.add_argument("--output-dir", default=None)
    checksheets_export.add_argument("--format", default="csv", choices=["csv"])

    return parser


_ARGV: list[str] = []


def main(argv: list[str] | None = None) -> None:
    global _ARGV
    _ARGV = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(_ARGV)

    if args.group == "devices":
        if args.action == "list":
            _run("devices list", {}, _cmd("devices", "list_devices"))
        elif args.action == "info":
            _run("devices info", {"device_id": args.device_id}, lambda: _cmd("devices", "device_info")(args.device_id))
        elif args.action == "force-logout":
            _run(
                "devices force-logout", {"device_id": args.device_id},
                lambda: _cmd("devices", "force_logout")(args.device_id),
            )
        elif args.action == "clear-app-data":
            _run(
                "devices clear-app-data", {"device_id": args.device_id},
                lambda: _cmd("devices", "clear_app_data")(args.device_id),
            )

    elif args.group == "sessions":
        if args.action == "list":
            _run("sessions list", {}, _cmd("sessions", "list_sessions"))
        elif args.action == "revoke":
            _run("sessions revoke", {"jti": args.jti}, lambda: _cmd("sessions", "revoke_session")(args.jti))
        elif args.action == "revoke-all":
            _run(
                "sessions revoke-all", {"device_type": args.device_type or "ALL"},
                lambda: _cmd("sessions", "revoke_all")(args.device_type),
            )
        elif args.action == "revoke-user":
            _run(
                "sessions revoke-user", {"employee_id": args.employee_id},
                lambda: _cmd("sessions", "revoke_all_for_user")(args.employee_id),
            )

    elif args.group == "diagnostics":
        if args.action == "create":
            _run(
                "diagnostics create", {"output_dir": args.output_dir},
                lambda: _cmd("diagnostics", "create_bundle")(args.output_dir),
            )

    elif args.group == "health":
        _run("health", {}, _cmd("health", "get_overview"))

    elif args.group == "services":
        if args.action == "status":
            _run("services status", {}, _cmd("health", "get_services_status"))

    elif args.group == "backup":
        if args.action == "create":
            _run(
                "backup create", {"output_dir": args.output_dir},
                lambda: _cmd("backup", "create_backup")(args.output_dir),
            )
        elif args.action == "restore":
            _run(
                "backup restore",
                {"file": args.file, "confirm": args.confirm, "database": args.database},
                lambda: _cmd("backup", "restore_backup")(args.file, args.confirm, args.database),
            )

    elif args.group == "logs":
        if args.action == "archive":
            _run(
                "logs archive", {"output_dir": args.output_dir},
                lambda: _cmd("backup", "archive_logs")(args.output_dir),
            )

    elif args.group == "pdfs":
        if args.action == "archive":
            _run(
                "pdfs archive", {"output_dir": args.output_dir},
                lambda: _cmd("backup", "archive_pdfs")(args.output_dir),
            )

    elif args.group == "checksheets":
        if args.action == "export":
            _run(
                "checksheets export", {"output_dir": args.output_dir, "format": args.format},
                lambda: _cmd("backup", "export_checksheets")(args.output_dir, args.format),
            )


if __name__ == "__main__":
    main()
