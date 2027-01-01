#!/bin/sh
# Checks Ucron's crontabs against a real Debian cron (the one UGOS runs).
# Needs root and the Debian package "cron"; only for a throwaway machine or
# container: it creates the user ucrontest and starts cron. Never on the NAS.
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
OUT=/tmp/ucron-real
CONFIG=$(mktemp -d)
rm -rf "$OUT"; mkdir -m 777 "$OUT"
id ucrontest >/dev/null 2>&1 || useradd -M -c "UGREEN USER" -s /usr/sbin/nologin ucrontest

# cron first, so that the test also shows that it notices a new crontab
pkill -x cron 2>/dev/null || true
cron -L 0
sleep 2

UCRON_SPOOL=/var/spool/cron/crontabs UCRON_PASSWD=/etc/passwd python3 - "$HERE/app" "$CONFIG" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import crontab
def change(tab):
    tab.create({"name": "läuft", "schedule": "* * * * *", "command": "id -un > /tmp/ucron-real/on"})
    i = tab.create({"name": "aus", "schedule": "* * * * *", "command": "touch /tmp/ucron-real/off"})
    tab.set_enabled(i, False)
    tab.create({"schedule": "*/1 * * * *", "command": r"date +\%M > /tmp/ucron-real/pct"})
_, version, _ = crontab.read("ucrontest")
crontab.write("ucrontest", change, version, sys.argv[2])
PY
ls -l /var/spool/cron/crontabs/ucrontest
echo "--- crontab -l (without header):"
crontab -u ucrontest -l
crontab -u ucrontest -l | grep -q "DO NOT EDIT" && { echo "FAIL: header shown"; exit 1; }

# wait for the next full minute plus a margin
sleep $(( 62 - $(date +%S | sed 's/^0//') + 3 ))
fail=0
[ "$(cat $OUT/on 2>/dev/null)" = ucrontest ] && echo "OK: job ran as ucrontest" || { echo "FAIL: job did not run"; fail=1; }
[ ! -e $OUT/off ] && echo "OK: disabled job did not run" || { echo "FAIL: disabled job ran"; fail=1; }
grep -qE '^[0-9]{2}$' $OUT/pct 2>/dev/null && echo "OK: \\% reached date as %" || { echo "FAIL: \\% job"; fail=1; }

pkill -x cron || true
rm -f /var/spool/cron/crontabs/ucrontest
userdel ucrontest 2>/dev/null || true
rm -rf "$OUT" "$CONFIG"
exit $fail
