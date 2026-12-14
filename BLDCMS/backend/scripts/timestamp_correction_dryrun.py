"""Read-only dry run for migration 059 (the IST-wall-clock timestamp correction).

Run this with the backend ALREADY STOPPED, immediately before applying the migration: with nothing
writing, the numbers it prints are exactly the numbers the migration must report. Compare the two;
if they differ, something wrote to the database in between and the correction must be re-planned.

    ./venv/bin/python scripts/timestamp_correction_dryrun.py [--database rdcms]

Writes nothing: every statement runs in a READ ONLY transaction.

Only meaningful BEFORE the correction. Afterwards the counts it prints are simply "values at or
after the cutoff", which stay non-zero because corrected values are still recent - that is not a
sign the migration needs re-running. After the fact, timestamp_correction_audit is the authority.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from sqlalchemy import create_engine, text

CUTOFF = "2026-08-22 08:00:00"
GAP_LO = "2026-08-22 03:11:05.3"
GAP_HI = "2026-08-22 13:00:02.2"

# Category A - application clock-writes, classified by their own value.
CLOCK_WRITE = [
    ("activity_logs", "created_at"),
    ("checksheet_header", "created_at"), ("checksheet_header", "submitted_at"),
    ("checksheet_header", "approved_at"), ("checksheet_header", "rejected_at"),
    ("checksheet_header", "last_modified_at"),
    ("checksheet_template_applicability", "created_at"),
    ("checksheet_template_applicability", "updated_at"),
    ("checksheet_templates", "created_at"),
    ("checksheet_value", "created_at"),
    ("device_info", "created_at"), ("device_info", "last_seen_at"),
    ("device_info", "disclosure_acknowledged_at"),
    ("digital_signatures", "created_at"), ("digital_signatures", "signing_timestamp"),
    ("equipment", "created_at"),
    ("minor_inspection_checkpoint", "created_at"),
    ("minor_inspection_equipment", "created_at"), ("minor_inspection_equipment", "updated_at"),
    ("minor_inspection_instance_field", "created_at"),
    ("minor_inspection_stage_configuration", "updated_at"),
    ("notifications", "created_at"),
    ("sections", "created_at"),
    ("system_settings", "created_at"), ("system_settings", "updated_at"),
    ("template_fields", "deleted_at"),
    ("user_sessions", "created_at"), ("user_sessions", "last_activity"),
    ("user_sessions", "revoked_at"),
    ("users", "created_at"),
    ("locomotives", "created_at"),
]

# Category C - never shifted, listed here so the dry run states it explicitly.
NEVER_SHIFT = [
    ("digital_signatures", "certificate_valid_from"),
    ("digital_signatures", "certificate_valid_to"),
]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default=None,
                        help="Override the database name in DATABASE_URL (leave unset to use it as given).")
    parser.add_argument("--url", default=os.getenv("DATABASE_URL"))
    args = parser.parse_args()

    url = args.url
    if url is None:
        print("set DATABASE_URL (or pass --url) - this script never embeds credentials", file=sys.stderr)
        return 2
    if args.database:
        base, _, query = url.partition("?")
        url = base.rsplit("/", 1)[0] + "/" + args.database + (("?" + query) if query else "")

    engine = create_engine(url)
    counts: dict[str, int] = {}
    total = 0
    with engine.connect() as conn:
        conn.execute(text("SET TRANSACTION READ ONLY"))

        print(f"database        : {conn.execute(text('select current_database()')).scalar()}")
        print(f"database TimeZone: {conn.execute(text('show timezone')).scalar()}")
        others = conn.execute(text("""
            select count(*) from pg_stat_activity
             where datname = current_database() and pid <> pg_backend_pid()
               and backend_type = 'client backend'""")).scalar()
        print(f"other connections: {others}" + ("   <-- STOP: the backend is still running" if others else ""))

        gap = 0
        for table, column in conn.execute(text("""
                select table_name, column_name from information_schema.columns
                 where table_schema='public' and data_type='timestamp without time zone'""")):
            gap += conn.execute(text(
                f'select count(*) from "{table}" where "{column}" > :lo and "{column}" < :hi'),
                {"lo": GAP_LO, "hi": GAP_HI}).scalar()
        print(f"values inside the transition window {GAP_LO}..{GAP_HI}: {gap}"
              + ("   <-- STOP: unclassifiable rows" if gap else "  (expected 0)"))

        print("\nexpected corrections (-05:30):")
        for table, column in CLOCK_WRITE:
            n = conn.execute(text(
                f'select count(*) from "{table}" where "{column}" is not null and "{column}" >= :cutoff'),
                {"cutoff": CUTOFF}).scalar()
            if n:
                counts[f"{table}.{column}"] = n
                total += n
                print(f"  {(table + chr(46) + column):<52} {n:6}")

        n = conn.execute(text(
            "select count(*) from user_sessions where expires_at is not null and created_at >= :cutoff"),
            {"cutoff": CUTOFF}).scalar()
        counts["user_sessions.expires_at"] = n
        total += n
        print(f"  {'user_sessions.expires_at':<52} {n:6}   (classified by its row's created_at)")

        print("\nnever shifted:")
        for table, column in NEVER_SHIFT:
            n = conn.execute(text(f'select count("{column}") from "{table}"')).scalar()
            print(f"  {(table + chr(46) + column):<52} {n:6} value(s) left exactly as they are")

        print(f"\nTOTAL values to correct: {total}")
        print(json.dumps(counts, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
