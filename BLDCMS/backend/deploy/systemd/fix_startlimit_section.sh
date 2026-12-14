#!/usr/bin/env bash
# fix_startlimit_section.sh - check, and optionally fix, misplaced StartLimit* settings in the LIVE unit.
#
#   sudo bash deploy/systemd/fix_startlimit_section.sh           # report only, changes nothing
#   sudo bash deploy/systemd/fix_startlimit_section.sh --apply   # fix
#
# StartLimitIntervalSec / StartLimitBurst belong in [Unit]. Under [Service] systemd ignores
# StartLimitIntervalSec ("Unknown key ... ignoring"), so the restart-loop guard never applies and a
# broken configuration (e.g. a missing EnvironmentFile) restarts every RestartSec forever.
#
# --apply: backs up the unit + drop-ins, writes the values into drop-in 20-start-limit.conf under
# [Unit], comments out the misplaced [Service] lines, daemon-reloads (NO service restart - start
# limits are read by systemd itself), and verifies. Restores the backup on any failure.
set -euo pipefail
SCRIPT_TAG=startlimit
. "$(dirname "$(readlink -f "$0")")/lib_secret_ops.sh"
UNIT_NAME=bldcms-backend.service
UNIT="${BLDCMS_UNIT:-/etc/systemd/system/$UNIT_NAME}"
DROPIN_DIR="${BLDCMS_DROPIN_DIR:-/etc/systemd/system/$UNIT_NAME.d}"
NEW="$DROPIN_DIR/20-start-limit.conf"
APPLY=0; [ "${1:-}" = "--apply" ] && APPLY=1
require_root

FILES=("$UNIT"); [ -d "$DROPIN_DIR" ] && while IFS= read -r -d '' f; do FILES+=("$f"); done < <(find "$DROPIN_DIR" -maxdepth 1 -name '*.conf' -print0 | sort -z)

# Report: which StartLimit* keys sit in which section of which file.
python3 -I - "${FILES[@]}" > /tmp/.startlimit.$$ <<'PY'
import sys, re
for path in sys.argv[1:]:
    sec = None
    for n, line in enumerate(open(path, encoding="utf-8"), 1):
        s = line.strip()
        if re.fullmatch(r"\[[A-Za-z]+\]", s): sec = s; continue
        m = re.match(r"(StartLimitIntervalSec|StartLimitBurst|StartLimitInterval)\s*=\s*(\S+)", s)
        if m: print(f"{path}\t{n}\t{sec}\t{m.group(1)}\t{m.group(2)}")
PY
if [ ! -s /tmp/.startlimit.$$ ]; then log "no StartLimit* settings in $UNIT or its drop-ins (systemd defaults apply)"; rm -f /tmp/.startlimit.$$; exit 0; fi
while IFS=$'\t' read -r f n sec k v; do log "  $(basename "$f"):$n  $sec  $k=$v $([ "$sec" = "[Service]" ] && echo '<-- MISPLACED')"; done < /tmp/.startlimit.$$
systemd-analyze verify "$UNIT" 2>&1 | grep -E "StartLimit" | sed "s/^/[$SCRIPT_TAG]   systemd-analyze: /" || true
log "effective now: $(systemctl show $UNIT_NAME -p StartLimitIntervalUSec -p StartLimitBurst | tr '\n' ' ')"
MISPLACED=$(awk -F'\t' '$3=="[Service]"' /tmp/.startlimit.$$ | wc -l)
if [ "$MISPLACED" -eq 0 ]; then log "nothing misplaced - no change needed"; rm -f /tmp/.startlimit.$$; exit 0; fi
if [ "$APPLY" != "1" ]; then log "REPORT ONLY. Re-run with --apply to fix."; rm -f /tmp/.startlimit.$$; exit 0; fi

INTERVAL=$(awk -F'\t' '$4 ~ /^StartLimitInterval/ {v=$5} END{print v}' /tmp/.startlimit.$$); INTERVAL=${INTERVAL:-300}
BURST=$(awk -F'\t' '$4=="StartLimitBurst" {v=$5} END{print v}' /tmp/.startlimit.$$); BURST=${BURST:-10}
BK="${BLDCMS_BACKUP_ROOT:-/root}/bldcms-unit-backup-$(date +%Y%m%d-%H%M%S)-startlimit"
for f in "${FILES[@]}"; do backup_file "$f" "$BK"; done
log "backed up ${#FILES[@]} file(s) to $BK"
rollback() { for f in "${FILES[@]}"; do restore_file "$f" "$BK"; done; rm -f "$NEW"; systemctl daemon-reload; die "restored the previous unit files"; }

printf '# Restart-loop guard, moved from [Service] (where systemd ignores StartLimitIntervalSec).\n[Unit]\nStartLimitIntervalSec=%s\nStartLimitBurst=%s\n' "$INTERVAL" "$BURST" > "$NEW"
chmod 644 "$NEW"
awk -F'\t' '$3=="[Service]" {print $1"\t"$2}' /tmp/.startlimit.$$ | while IFS=$'\t' read -r f n; do
  sed -i "${n}s/^/# moved to [Unit] in 20-start-limit.conf: /" "$f"; done
rm -f /tmp/.startlimit.$$
systemctl daemon-reload || rollback
systemd-analyze verify "$UNIT" 2>&1 | grep -q "Unknown key 'StartLimit" && { log "still reported as unknown"; rollback; }
EFF_B=$(systemctl show $UNIT_NAME -p StartLimitBurst --value)
[ "$EFF_B" = "$BURST" ] || { log "effective StartLimitBurst is $EFF_B, expected $BURST"; rollback; }
log "SUCCESS: $(systemctl show $UNIT_NAME -p StartLimitIntervalUSec -p StartLimitBurst | tr '\n' ' ')- service NOT restarted (not needed)"
