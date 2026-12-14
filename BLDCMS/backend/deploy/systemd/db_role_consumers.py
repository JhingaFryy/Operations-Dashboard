#!/usr/bin/env python3
"""Classify every systemd service that uses a given PostgreSQL role, before that role's password is
rotated. Used by rotate_db_password.sh; importable for tests. Prints unit names and verdicts only -
never an environment value, a URL or a file's contents.

A service "uses the role" when a postgres URL naming it (`postgres...://ROLE:`) appears in its
inline Environment= or in any of its EnvironmentFile= files. Each such place is a SOURCE.

VERDICTS
  handled   the rotation keeps this consumer working:
              * bldcms-backend / operations-dashboard-backend - restarted and health-checked by the
                script, PROVIDED every source of the role is a file the script rewrites;
              * bldcms-backup@{daily,weekly,monthly} - oneshot jobs that re-read their
                EnvironmentFile on every run, PROVIDED the role comes ONLY from the BL env file the
                script rewrites, and no run is in progress right now.
  ignored   a TRANSIENT unit (systemd-run, e.g. a manual test) that is not running and that nothing
            triggers. It is history, not a consumer.
  BLOCK     anything else that uses the role - including a known unit that fails its proviso above
            (e.g. a backup unit that gained an inline DATABASE_URL, whose copy would NOT be
            rotated). Any BLOCK refuses the whole rotation.

Nothing is allowed through by name alone: every handled verdict is re-derived from where the
role actually comes from.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass, field

PRIMARY = {"bldcms-backend.service", "operations-dashboard-backend.service"}
BACKUP_RE = re.compile(r"^bldcms-backup@(daily|weekly|monthly)\.service$")
RUNNING_STATES = {"active", "activating", "deactivating", "reloading"}
INLINE = "<inline Environment=>"


@dataclass
class Unit:
    name: str
    active_state: str = "inactive"
    transient: bool = False
    type: str = "simple"
    triggered_by: list[str] = field(default_factory=list)
    inline_env: str = ""                                     # raw Environment= text (never printed)
    env_files: list[str] = field(default_factory=list)
    file_contents: dict[str, str] = field(default_factory=dict)  # never printed


def role_sources(unit: Unit, role: str) -> list[str]:
    pat = re.compile(rf"postgres[a-z0-9+]*://{re.escape(role)}:")
    found = [INLINE] if pat.search(unit.inline_env or "") else []
    found += [f for f in unit.env_files if pat.search(unit.file_contents.get(f, "") or "")]
    return found


def classify(unit: Unit, role: str, bl_env: str, od_env: str) -> tuple[str, str]:
    """Returns (verdict, reason). verdict is 'none' (role not used), 'handled', 'ignored' or 'BLOCK'."""
    sources = role_sources(unit, role)
    if not sources:
        return "none", "does not use the role"
    rewritten = {bl_env, od_env}
    unrotated = [s for s in sources if s not in rewritten]

    if unit.name in PRIMARY:
        if unrotated:
            return "BLOCK", f"also gets the role from {', '.join(unrotated)}, which this script does not rewrite"
        return "handled", "restarted and health-checked by this script"

    if BACKUP_RE.match(unit.name):
        if any(s != bl_env for s in sources):
            return "BLOCK", f"gets the role from {', '.join(s for s in sources if s != bl_env)} - only {bl_env} is rewritten for backups"
        if bl_env not in unit.env_files:
            return "BLOCK", f"does not load {bl_env}"
        if unit.type != "oneshot":
            return "BLOCK", f"Type={unit.type}: a long-running backup would keep the old password until restarted"
        if unit.active_state in RUNNING_STATES:
            return "BLOCK", "a backup run is in progress - retry after it finishes"
        return "handled", f"oneshot; re-reads {bl_env} on every run"

    if unit.transient:
        if unit.active_state in RUNNING_STATES:
            return "BLOCK", f"transient unit is {unit.active_state} right now"
        if unit.triggered_by:
            return "BLOCK", f"transient unit is triggered by {', '.join(unit.triggered_by)}"
        return "ignored", f"transient (systemd-run) unit, {unit.active_state}, nothing triggers it"

    return "BLOCK", f"unknown {'running' if unit.active_state in RUNNING_STATES else unit.active_state} service using the role"


# ------------------------------------------------------------------ collection (root, live system)
PROPS = ["Id", "ActiveState", "Transient", "Type", "TriggeredBy", "Environment", "EnvironmentFiles"]


def collect_live() -> list[Unit]:
    """ONE `systemctl show` call for every loaded service (not one call per property per unit).
    Must run as root so root-only EnvironmentFiles can be read; contents stay in memory."""
    names = [n for n in subprocess.run(
        ["systemctl", "list-units", "--type=service", "--all", "--no-legend", "--plain"],
        capture_output=True, text=True).stdout.split() if n.endswith(".service")]
    if not names:
        return []
    out = subprocess.run(["systemctl", "show", *[f"-p{p}" for p in PROPS], *names],
                         capture_output=True, text=True).stdout
    units = []
    for block in out.split("\n\n"):
        rec = {"EnvironmentFiles": []}
        for line in block.splitlines():
            key, sep, val = line.partition("=")
            if not sep:
                continue
            if key == "EnvironmentFiles":          # one line per file
                rec["EnvironmentFiles"].append(re.sub(r" \(ignore_errors=\w+\)$", "", val))
            else:
                rec[key] = val
        if not rec.get("Id"):
            continue
        contents = {}
        for f in rec["EnvironmentFiles"]:
            try:
                contents[f] = open(f, encoding="utf-8", errors="replace").read()
            except OSError:
                contents[f] = ""
        units.append(Unit(
            name=rec["Id"],
            active_state=rec.get("ActiveState", ""),
            transient=rec.get("Transient") == "yes",
            type=rec.get("Type", ""),
            triggered_by=rec.get("TriggeredBy", "").split(),
            inline_env=rec.get("Environment", ""),
            env_files=rec["EnvironmentFiles"],
            file_contents=contents,
        ))
    return units


def load_fixture(path: str) -> list[Unit]:
    return [Unit(**u) for u in json.load(open(path))]


def main(argv: list[str]) -> int:
    role, bl_env, od_env = argv[1], argv[2], argv[3]
    fixture = argv[4] if len(argv) > 4 and argv[4] else None
    units = load_fixture(fixture) if fixture else collect_live()
    blocked = False
    for u in units:
        verdict, reason = classify(u, role, bl_env, od_env)
        if verdict == "none":
            continue
        print(f"[rotate-db]   {verdict:8} {u.name}: {reason}")
        blocked |= verdict == "BLOCK"
    return 3 if blocked else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
