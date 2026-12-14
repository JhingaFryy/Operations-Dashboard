"""
Applies migrations/020_checksheet_template_applicability.sql against the live database.

Run once: `venv/bin/python scripts/apply_migration_020.py`

Creates the new checksheet_template_applicability table (BL-DCMS Integration Phase 2) - purely
additive, no existing table is touched, no existing checksheet/template/signature data or
behavior changes. Not run automatically by anything; this script must be invoked deliberately.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.database import engine

MIGRATION_FILE = Path(__file__).resolve().parent.parent / "migrations" / "020_checksheet_template_applicability.sql"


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
