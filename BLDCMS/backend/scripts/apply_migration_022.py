"""
Applies migrations/022_drop_otp_logs.sql against the live database.

Run once: `venv/bin/python scripts/apply_migration_022.py`

Drops the otp_logs table now that the OTP implementation has been fully removed from the backend
application code. Destructive - see the migration file's header comment for the pre-drop
verification performed (row count, FK/view/function/trigger dependency check, table ownership,
and backup) before this was written and applied.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.database import engine

MIGRATION_FILE = Path(__file__).resolve().parent.parent / "migrations" / "022_drop_otp_logs.sql"


def main():
    sql = MIGRATION_FILE.read_text()

    lines = sql.splitlines()
    stripped = "\n".join(line for line in lines if not line.strip().startswith("--"))
    statements = [s.strip() for s in stripped.split(";") if s.strip()]

    with engine.begin() as conn:
        for statement in statements:
            conn.exec_driver_sql(statement)

    print(f"Applied {len(statements)} statements from {MIGRATION_FILE.name}.")


if __name__ == "__main__":
    main()
