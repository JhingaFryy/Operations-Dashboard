#!/usr/bin/env bash
#
# Rehearse migration 079 against a COPY of the production database.
#
# WHY THIS EXISTS. 079 has failed in production twice, both times on a predicate of mine, and both
# times the scratch proof passed because my hand-built fixture was a simplification of the real data.
# A reconstructed fixture is therefore no longer trusted. This rehearses against the actual rows.
#
# WHAT IT DOES TO PRODUCTION: reads. Two SELECT-only reports and one pg_dump. Nothing else. There is
# no statement in this script that writes to the production database, and the one destructive step -
# applying 079 - refuses to run unless it is connected to a database literally named
# rdcms_m2hr079_rehearsal.
#
# USAGE
#   export PROD_URL='postgresql://USER:PASS@HOST:5432/rdcms'        # your production connection
#   export ADMIN_URL='postgresql://USER:PASS@HOST:5432/postgres'    # a connection that may CREATE DATABASE
#   bash scripts/m2hr079_rehearsal.sh
#
# Neither URL is printed, logged or written to a file by this script.
#
# If the role cannot CREATE DATABASE, the script stops and prints the exact commands to run as the
# postgres superuser. It never tries to grant itself anything.

set -euo pipefail

REHEARSAL_DB="rdcms_m2hr079_rehearsal"
MIGRATION="migrations/079_m2hr_split_converter_rack_equipment.sql"
EXPECTED_SHA="838a27e3247935127abe084aa9622218a94f9639843370399b29e16fa1eeebe9"
FINGERPRINT="diagnostics/m2hr079_fingerprint.sql"
OUT="${OUT:-/tmp/m2hr079_rehearsal}"

: "${PROD_URL:?set PROD_URL to the production rdcms connection string}"
: "${ADMIN_URL:?set ADMIN_URL to a connection on the same server that may CREATE DATABASE}"

mkdir -p "$OUT"
cd "$(dirname "$0")/.."

say() { printf '\n=== %s\n' "$*"; }
fail() { printf '\n*** STOP: %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 0. the candidate is the one audited
say "0. VERIFY THE MIGRATION CANDIDATE"
ACTUAL_SHA="$(sha256sum "$MIGRATION" | cut -d' ' -f1)"
printf '  expected %s\n  actual   %s\n' "$EXPECTED_SHA" "$ACTUAL_SHA"
[ "$ACTUAL_SHA" = "$EXPECTED_SHA" ] || fail "079 does not match the audited hash - do not proceed"
echo "  PASS"

# ---------------------------------------------------------------- 1. production baseline, read only
say "1. PRODUCTION BASELINE (read-only)"
psql "$PROD_URL" -v ON_ERROR_STOP=1 -f "$FINGERPRINT" > "$OUT/prod_before.txt"
echo "  $(wc -l < "$OUT/prod_before.txt") fingerprint lines -> $OUT/prod_before.txt"
grep -E '^(equipment_count|template_count|state\.079_applied|history\.checksheet_count)' \
  "$OUT/prod_before.txt" | sed 's/^/  /'
grep -q '^state.079_applied=false' "$OUT/prod_before.txt" \
  || fail "production already carries G2/H2/I2 - 079 appears applied; stop and investigate"
echo "  PASS: 079 is not applied in production"

# ---------------------------------------------------------------- 2. can we create the rehearsal DB?
say "2. CREATE DATABASE PERMISSION"
CAN_CREATE="$(psql "$ADMIN_URL" -tAc "SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user;")"
echo "  role may create databases: $CAN_CREATE"
if [ "$CAN_CREATE" != "t" ]; then
  cat <<MANUAL

  This role cannot CREATE DATABASE, and this script will not try to change that.
  Run these as the postgres superuser, then re-run this script:

      sudo -u postgres createdb --encoding=UTF8 --template=template0 $REHEARSAL_DB
      sudo -u postgres psql -c "REVOKE CONNECT ON DATABASE $REHEARSAL_DB FROM PUBLIC;"
      sudo -u postgres psql -c "GRANT ALL ON DATABASE $REHEARSAL_DB TO \"\$(whoami)\";"

  Then set SKIP_CREATE=1 so the script restores into the database you just made:

      SKIP_CREATE=1 bash scripts/m2hr079_rehearsal.sh
MANUAL
  [ "${SKIP_CREATE:-0}" = "1" ] || fail "cannot create $REHEARSAL_DB - see the commands above"
fi

# ---------------------------------------------------------------- 3. dump production
say "3. DUMP PRODUCTION (pg_dump, read-only)"
DUMP="$OUT/rdcms_prod.dump"
pg_dump -Fc --no-owner --no-acl -f "$DUMP" "$PROD_URL"
printf '  path   %s\n  size   %s\n  sha256 %s\n' \
  "$DUMP" "$(du -h "$DUMP" | cut -f1)" "$(sha256sum "$DUMP" | cut -d' ' -f1)"

# ---------------------------------------------------------------- 4. restore into the isolated copy
say "4. RESTORE INTO $REHEARSAL_DB"
REHEARSAL_URL="$(python3 - "$ADMIN_URL" "$REHEARSAL_DB" <<'PY'
import sys
from urllib.parse import urlsplit, urlunsplit
parts = urlsplit(sys.argv[1])
print(urlunsplit(parts._replace(path="/" + sys.argv[2])))
PY
)"
if [ "${SKIP_CREATE:-0}" != "1" ]; then
  psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -c "DROP DATABASE IF EXISTS $REHEARSAL_DB WITH (FORCE);"
  psql "$ADMIN_URL" -v ON_ERROR_STOP=1 \
    -c "CREATE DATABASE $REHEARSAL_DB ENCODING 'UTF8' TEMPLATE template0;"
  # No application should ever reach this database.
  psql "$ADMIN_URL" -v ON_ERROR_STOP=1 \
    -c "REVOKE CONNECT ON DATABASE $REHEARSAL_DB FROM PUBLIC;" || true
fi
pg_restore --no-owner --no-acl --exit-on-error -d "$REHEARSAL_URL" "$DUMP"
echo "  restored"

# ---------------------------------------------------------------- 5. the copy must match production
say "5. RESTORED BASELINE vs PRODUCTION"
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -f "$FINGERPRINT" > "$OUT/rehearsal_before.txt"
if diff -u "$OUT/prod_before.txt" "$OUT/rehearsal_before.txt" > "$OUT/baseline_diff.txt"; then
  echo "  PASS: the copy is identical to production across all $(wc -l < "$OUT/prod_before.txt") lines"
else
  sed 's/^/  /' "$OUT/baseline_diff.txt" | head -40
  fail "the restored copy differs from production - the rehearsal would prove nothing"
fi

# ---------------------------------------------------------------- 6. apply 079, rehearsal ONLY
say "6. APPLY 079 TO THE REHEARSAL DATABASE ONLY"
# The guard that makes this script safe to run twice, or by mistake: the migration is applied only if
# the connection really is the rehearsal copy. A mis-set variable cannot reach production here.
ON_DB="$(psql "$REHEARSAL_URL" -tAc 'SELECT current_database();')"
echo "  connected to: $ON_DB"
[ "$ON_DB" = "$REHEARSAL_DB" ] || fail "refusing to apply 079: connected to '$ON_DB', not $REHEARSAL_DB"
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -f "$MIGRATION" 2>&1 | tee "$OUT/079_apply.log"
grep -q 'migration 079:' "$OUT/079_apply.log" || fail "079 did not reach its post-conditions"
echo "  PASS: COMMIT with post-conditions satisfied"

# ---------------------------------------------------------------- 7. what changed, and nothing else
say "7. POST-MIGRATION FINGERPRINT"
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -f "$FINGERPRINT" > "$OUT/rehearsal_after.txt"
diff -u "$OUT/rehearsal_before.txt" "$OUT/rehearsal_after.txt" > "$OUT/migration_diff.txt" || true
echo "  full diff -> $OUT/migration_diff.txt"

echo
echo "  --- lines that MUST NOT appear in the diff ---"
BAD=0
while read -r pattern label; do
  if grep -qE "^[-+]$pattern" "$OUT/migration_diff.txt"; then
    echo "  *** CHANGED: $label"; BAD=1
  else
    echo "  unchanged: $label"
  fi
done <<'INVARIANTS'
history\. historical checksheets, values, signatures and PDFs
frozen\. frozen work-package rows, name snapshots and Under AMC state
signoff\. section sign-off rows and pins
equipment\.CONVENTIONAL CONVENTIONAL equipment rows
template\.CONVENTIONAL CONVENTIONAL templates
definition\.CONVENTIONAL CONVENTIONAL field definitions
checkpoints\.CONVENTIONAL CONVENTIONAL checkpoints
applicability\.CONVENTIONAL CONVENTIONAL applicability
INVARIANTS
[ "$BAD" = "0" ] || fail "an invariant changed - see $OUT/migration_diff.txt"

echo
echo "  --- counts after ---"
grep -E '^(equipment_count|template_count|state\.)' "$OUT/rehearsal_after.txt" | sed 's/^/  /'

echo
echo "  --- the new 3_PHASE slots ---"
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -c "
SELECT e.display_order, e.source_code, e.name, t.template_code
  FROM minor_inspection_equipment e
  JOIN sections s ON s.id = e.section_id
  LEFT JOIN checksheet_templates t ON t.minor_inspection_equipment_id = e.id
 WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE'
   AND e.source_code IN ('G','G2','H','H2','I','I2')
 ORDER BY e.display_order;"

echo "  --- TK-2 Resistance (the row the last failure aborted on) ---"
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -c "
SELECT e.id, e.technology, e.source_code, e.name, e.display_order
  FROM minor_inspection_equipment e JOIN sections s ON s.id = e.section_id
 WHERE s.code = 'M2-HR' AND e.name = 'TK-2 Resistance';"

echo "  --- pair definitions must be identical within each pair ---"
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -c "
WITH d AS (
  SELECT e.source_code, md5(coalesce(string_agg(
           concat_ws('|', f.field_key, f.field_label, f.field_type, f.required::text,
                     f.display_order::text, coalesce(f.options,''), coalesce(f.standard_value,'')),
           chr(10) ORDER BY f.display_order, f.field_key), '')) AS fp,
         count(f.id) AS fields
    FROM minor_inspection_equipment e
    JOIN sections s ON s.id = e.section_id
    JOIN checksheet_templates t ON t.minor_inspection_equipment_id = e.id AND t.is_active
    LEFT JOIN template_fields f ON f.template_id = t.id
   WHERE s.code = 'M2-HR' AND e.technology = '3_PHASE'
     AND e.source_code IN ('G','G2','H','H2','I','I2')
   GROUP BY e.source_code)
SELECT left(a.source_code,1) AS pair, a.fields,
       CASE WHEN a.fp = b.fp THEN 'IDENTICAL' ELSE '*** DIFFERENT' END AS verdict
  FROM d a JOIN d b ON b.source_code = a.source_code || '2'
 WHERE a.source_code IN ('G','H','I') ORDER BY 1;"

# ---------------------------------------------------------------- 8. rerun must refuse
say "8. RERUN SAFETY"
if psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -f "$MIGRATION" > "$OUT/079_rerun.log" 2>&1; then
  fail "the second run SUCCEEDED - rerun refusal is broken"
fi
grep -o 'ERROR:.*' "$OUT/079_rerun.log" | head -1 | sed 's/^/  /'
psql "$REHEARSAL_URL" -v ON_ERROR_STOP=1 -f "$FINGERPRINT" > "$OUT/rehearsal_after_rerun.txt"
if diff -q "$OUT/rehearsal_after.txt" "$OUT/rehearsal_after_rerun.txt" >/dev/null; then
  echo "  PASS: refused, and the database is unchanged by the attempt"
else
  fail "the refused rerun still altered the database"
fi

say "REHEARSAL COMPLETE"
cat <<DONE
  Evidence in $OUT:
    prod_before.txt           production baseline
    rehearsal_before.txt      restored copy (must equal the above)
    baseline_diff.txt         empty on success
    079_apply.log             migration output
    rehearsal_after.txt       state after 079
    migration_diff.txt        EXACTLY what 079 changed
    079_rerun.log             the refusal

  Production was only read. The rehearsal database still exists so you can inspect it.
  To remove it when you are finished:

      psql "\$ADMIN_URL" -c 'DROP DATABASE $REHEARSAL_DB WITH (FORCE);'
DONE
