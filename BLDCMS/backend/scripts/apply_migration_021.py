"""
Applies migrations/021_checksheet_visit_integration.sql against the live database.

Run once: `venv/bin/python scripts/apply_migration_021.py`

Adds four nullable integration-metadata columns to checksheet_header (shed_visit_id,
schedule_family, schedule_variant, workflow_stage_type), their controlled-vocabulary CHECK
constraints, the all-or-none integration-metadata CHECK constraint, and one composite index -
purely additive, touches zero existing rows, no behavior change to anything that already reads
this table. See the migration file's own header comment for the full rationale (why
shed_visit_id, why no cross-database FK, why nullable, why one composite index).

IMPORTANT (BL-DCMS Integration Phase 3 deployment safety): do NOT restart/reload the running
production Gunicorn service as part of applying this migration. Run this script only; the
already-running worker processes keep serving on their existing in-memory code until a separate,
deliberate deployment restart - see the Phase 3 report's "exact manual deployment sequence".
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.database import engine

MIGRATION_FILE = Path(__file__).resolve().parent.parent / "migrations" / "021_checksheet_visit_integration.sql"


def main():
    sql = MIGRATION_FILE.read_text()

    lines = sql.splitlines()
    stripped = "\n".join(line for line in lines if not line.strip().startswith("--"))
    statements = [s.strip() for s in stripped.split(";") if s.strip()]

    with engine.begin() as conn:
        for statement in statements:
            conn.exec_driver_sql(statement)

    print(f"Applied {MIGRATION_FILE.name} ({len(statements)} statement(s)).")


if __name__ == "__main__":
    main()
