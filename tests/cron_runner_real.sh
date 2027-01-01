#!/bin/sh
# Checks result monitoring and "run now" (app/runner.py) against a real
# Debian cron (the one UGOS runs). Needs root and the Debian package "cron";
# only for a throwaway machine or container: it creates the user ucrontest,
# a runner folder /var/lib/ucron-test and starts cron. Never on the NAS.
# Takes about four minutes (cron ticks once a minute).
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
OUT=/tmp/ucron-rt
RUN=/var/lib/ucron-test
CONFIG=$(mktemp -d)
rm -rf "$OUT" "$RUN"; mkdir -m 777 "$OUT"; mkdir -m 755 "$RUN"
id ucrontest >/dev/null 2>&1 || useradd -M -c "UGREEN USER" -s /usr/sbin/nologin ucrontest
export UCRON_SPOOL=/var/spool/cron/crontabs UCRON_PASSWD=/etc/passwd UCRON_RUNNER_HOST=$RUN UCRON_RUNNER=$RUN

py() { python3 - "$HERE/app" "$CONFIG" "$@"; }
tick() { sleep $(( 62 - $(date +%S | sed 's/^0//') + 4 )); }

pkill -x cron 2>/dev/null || true
cron -L 0
sleep 2

py <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import crontab, runner
runner.install()
uid, gid = crontab.users()["ucrontest"]
runner.ensure_state(uid, gid)
O = "/tmp/ucron-rt/"
def wrapped(key, command, schedule="* * * * *"):
    return {"schedule": schedule, "command": runner.wrap(command, key)}
def change(tab):
    tab.create(wrapped("0000000a", "echo \"it's M\u00e4rz\" > " + O + "quote"))
    tab.create(wrapped("0000000b", r"date +\%M > " + O + "pct"))
    tab.create(wrapped("0000000c", "cat > " + O + "stdin%Zeile eins%Zeile zwei"))
    tab.create({"schedule": "* * * * *", "command": "cat > " + O + "stdin_plain%Zeile eins%Zeile zwei"})
    tab.create(wrapped("0000000d", "echo kaputt; exit 3"))
    tab.create(wrapped("0000000e", "echo ok >> " + O + "fallback"))
    tab.create(wrapped("0000000f", "echo once >> " + O + "once", "0 0 1 1 *"))
_, version, _ = crontab.read("ucrontest")
crontab.write("ucrontest", change, version, sys.argv[2])
tab, version, _ = crontab.read("ucrontest")
index = [i for i in tab.jobs() if "0000000f" in tab.lines[i].command][0]
token = runner.new_token(uid, gid)
crontab.add_once("ucrontest", index, version, runner.once_command("echo once >> " + O + "once", "0000000f", token), sys.argv[2])
PY
echo "--- crontab -l:"; crontab -u ucrontest -l

tick   # 1: everything runs, the one-shot takes its token
tick   # 2: the one-shot line is still there, but without a token
fail=0
ok() { echo "OK: $1"; }
bad() { echo "FAIL: $1"; fail=1; }
[ "$(cat $OUT/quote 2>/dev/null)" = "it's März" ] && ok "quotes and umlaut" || bad "quote: $(cat $OUT/quote 2>&1)"
grep -qE '^[0-9]{2}$' $OUT/pct 2>/dev/null && ok "\\% reached date as %" || bad "pct"
cmp -s $OUT/stdin $OUT/stdin_plain && [ -s $OUT/stdin ] && ok "%-input same as without wrapper" || bad "stdin: $(od -c $OUT/stdin | head -3)"
[ "$(wc -l < $OUT/once)" = 1 ] && ok "one-shot ran exactly once in two ticks" || bad "once ran $(wc -l < $OUT/once 2>/dev/null) times"
py <<'PY' || fail=1
import sys
sys.path.insert(0, sys.argv[1])
import crontab, runner
uid = crontab.users()["ucrontest"][0]
res = runner.results(uid)
ok = True
def check(cond, text):
    global ok
    print(("OK: " if cond else "FAIL: ") + text)
    ok = ok and cond
d = res.get("0000000d", [])
check(d and d[0]["code"] == 3, "exit code 3 noted: %s" % d[:1])
check(d and runner.output(uid, d[0]["run"]) == "kaputt\n", "output noted")
check(res.get("0000000a", [{}])[0].get("code") == 0, "exit code 0 noted")
check(len(res.get("0000000f", [])) == 1, "one-shot run noted once")
sys.exit(0 if ok else 1)
PY

# 3: runner gone (e.g. after a UGOS update): monitored jobs still run, a
# one-shot does not
mv "$RUN/ucron-run" "$RUN/ucron-run.away"
before=$(wc -l < $OUT/fallback)
py <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import crontab, runner
uid, gid = crontab.users()["ucrontest"]
tab, version, _ = crontab.read("ucrontest")
index = [i for i in tab.jobs() if "0000000f" in tab.lines[i].command][0]
token = runner.new_token(uid, gid)
crontab.add_once("ucrontest", index, version, runner.once_command("echo once >> /tmp/ucron-rt/once", "0000000f", token), sys.argv[2])
PY
tick
[ "$(wc -l < $OUT/fallback)" -gt "$before" ] && ok "without runner the job still runs" || bad "fallback did not run"
[ "$(wc -l < $OUT/once)" = 1 ] && ok "without runner the one-shot does not run" || bad "one-shot ran without runner"

pkill -x cron || true
rm -f /var/spool/cron/crontabs/ucrontest
userdel ucrontest 2>/dev/null || true
rm -rf "$OUT" "$RUN" "$CONFIG"
exit $fail
