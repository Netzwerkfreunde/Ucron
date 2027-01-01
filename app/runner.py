"""
Result monitoring and "run now" for cron jobs.

cron itself only logs that a job started. For a monitored job Ucron puts a
small wrapper around the command in the crontab line; it calls the runner
script on the NAS, which notes start, end, exit code and the end of the
output in a state folder of the job's user:

    c='<command>'; R=/var/lib/ucron/ucron-run; [ -r $R ] && exec /bin/sh $R <key> "$c"; exec "${SHELL:-/bin/sh}" -c "$c"

- The line fails open: without the runner (e.g. after a UGOS update) the
  command runs as before, only unmonitored.
- cron cuts a line at the first unescaped % (even inside quotes) and feeds
  the rest to the job as input. The wrapper therefore quotes only the part
  before it and puts the %-part after the whole wrapper, where cron cuts it
  off again: the job gets the same input as without the wrapper.
- The runner lives in /var/lib/ucron (root:root 755), not on /volume1:
  /volume1/docker is writable for everyone, and whoever can swap the folder
  would get their script run by root's cron.

"Run now" adds a one-shot line below the job, `* * * * *` plus a token the
runner consumes atomically (rename) before it runs anything. That line fails
closed: without the runner or the token nothing runs. Ucron removes it once
the token is used, and at every start. One-shot lines are not part of what
the browser sees: no index, no version, no backup (crontab.visible()).

The state folders belong to the users (mode 700); what is in them is read
as untrusted (no symlinks, size limits).
"""
import contextlib
import os
import re
import secrets
import stat
import time

# The runner folder on the NAS (as written into crontab lines) and where the
# container sees it; an empty UCRON_RUNNER switches monitoring off
HOST_DIR = os.environ.get("UCRON_RUNNER_HOST") or "/var/lib/ucron"
DIR = os.environ.get("UCRON_RUNNER", "/host/runner")
SCRIPT = "ucron-run"
KEEP_RUNS = 30
OUTPUT_TAIL = 64 * 1024
ONCE_SECONDS = 180  # a token not used by then counts as "cron did not start it"

RUNNER = r"""#!/bin/sh
# Ucron runner: runs one cron job and notes when it ran, how it ended and the
# end of its output, for the web interface of Ucron. Written by the Ucron
# container at every start; changes here are overwritten.
#   /bin/sh ucron-run KEY COMMAND                 a monitored job
#   /bin/sh ucron-run --once TOKEN KEY COMMAND    "run now": only with its token
base=$(dirname "$0")
state="$base/status/$(id -u)"
shell=${SHELL:-/bin/sh}
if [ "$1" = "--once" ]; then
    token=$2
    shift 2
    case "$token" in ""|*[!0-9a-f]*) exit 0 ;; esac
    # Only one run may take the token; without it nothing runs
    mv "$state/once.$token" "$state/once.$token.taken" 2>/dev/null || exit 0
    rm -f "$state/once.$token.taken"
fi
key=$1
cmd=$2
case "$key" in ""|*[!0-9a-f]*) exec "$shell" -c "$cmd" ;; esac
# No state folder: run the job anyway, just without notes
if [ ! -d "$state" ] || [ ! -w "$state" ]; then exec "$shell" -c "$cmd"; fi
start=$(date +%s)
run="$state/$key.$start.$$"
echo "$start" > "$run.running" 2>/dev/null || exec "$shell" -c "$cmd"
{ "$shell" -c "$cmd"; echo $? > "$run.rc"; } 2>&1 | tail -c 65536 > "$run.out"
rc=$(cat "$run.rc" 2>/dev/null)
[ -n "$rc" ] || rc=255
echo "$start $(date +%s) $rc" > "$run.done"
rm -f "$run.rc" "$run.running"
# Keep the last 30 runs of this job
ls -1 "$state" | grep "^$key\.[0-9]*\.[0-9]*\.done\$" | sort -t. -k2,2n -k3,3n | head -n -30 |
    while read -r old; do rm -f "$state/$old" "$state/${old%.done}.out"; done
exit "$rc"
"""

_QUOTED = r"'((?:[^']|'\\'')*)'"
WRAPPED = re.compile(r"^c=" + _QUOTED + r"; R=(\S+)/" + SCRIPT + r"; \[ -r \$R \] && exec /bin/sh \$R "
                     r"([0-9a-f]{8}) \"\$c\"; exec \"\$\{SHELL:-/bin/sh\}\" -c \"\$c\"(%.*)?$")
ONCE = re.compile(r"^c=" + _QUOTED + r"; R=(\S+)/" + SCRIPT + r"; \[ -r \$R \] && exec /bin/sh \$R "
                  r"--once ([0-9a-f]{16}) ([0-9a-f]{8}) \"\$c\"(%.*)?$")


def available():
    """Whether the runner folder is mounted and writable."""
    return bool(DIR) and os.path.isdir(DIR) and os.access(DIR, os.W_OK)


def new_key():
    return secrets.token_hex(4)


def first_percent(command):
    """Index of the first % that cron treats as end of the command, or None.

    Same scan as cron: a backslash right before a % escapes it.
    """
    i = 0
    while i < len(command):
        if command[i] == "\\" and command[i + 1:i + 2] == "%":
            i += 2
            continue
        if command[i] == "%":
            return i
        i += 1
    return None


def _quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


def _split(command):
    p = first_percent(command)
    return (command, "") if p is None else (command[:p], command[p:])


def wrap(command, key):
    """The crontab command of a monitored job."""
    head, tail = _split(command)
    return ('c=%s; R=%s/%s; [ -r $R ] && exec /bin/sh $R %s "$c"; exec "${SHELL:-/bin/sh}" -c "$c"%s'
            % (_quote(head), HOST_DIR, SCRIPT, key, tail))


def unwrap(command):
    """(key, original command) of a monitored job, else (None, command).

    Only a wrapper exactly as wrap() writes it counts; anything else is left
    alone as a command of its own.
    """
    m = WRAPPED.match(command or "")
    if not m:
        return None, command
    original = m.group(1).replace("'\\''", "'") + (m.group(4) or "")
    host_dir = m.group(2)
    head, tail = _split(original)
    again = ('c=%s; R=%s/%s; [ -r $R ] && exec /bin/sh $R %s "$c"; exec "${SHELL:-/bin/sh}" -c "$c"%s'
             % (_quote(head), host_dir, SCRIPT, m.group(3), tail))
    return (m.group(3), original) if again == command else (None, command)


def once_command(command, key, token):
    """The command of the one-shot line for "run now"."""
    head, tail = _split(command)
    return 'c=%s; R=%s/%s; [ -r $R ] && exec /bin/sh $R --once %s %s "$c"%s' % (
        _quote(head), HOST_DIR, SCRIPT, token, key, tail)


def once_of(command):
    """(token, key) of a one-shot line's command, or None."""
    m = ONCE.match(command or "")
    return (m.group(3), m.group(4)) if m else None


# --- on the NAS ----------------------------------------------------------------

def install():
    """Write the runner script (atomically) and the state folder."""
    if not available():
        return False
    os.chmod(DIR, 0o755)
    tmp = os.path.join(DIR, ".%s.%s" % (SCRIPT, secrets.token_hex(4)))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "w") as f:
        f.write(RUNNER)
        os.fchmod(f.fileno(), 0o644)
        if os.geteuid() == 0:
            os.fchown(f.fileno(), 0, 0)
    os.replace(tmp, os.path.join(DIR, SCRIPT))
    status = os.path.join(DIR, "status")
    os.makedirs(status, exist_ok=True)
    os.chmod(status, 0o755)
    return True


def state_dir(uid):
    return os.path.join(DIR, "status", str(int(uid)))


def ensure_state(uid, gid):
    """The user's own state folder (mode 700), where the runner writes."""
    path = state_dir(uid)
    if not os.path.isdir(path):
        os.mkdir(path, 0o700)
        os.chmod(path, 0o700)  # before chown: without FOWNER only as owner
        os.chown(path, uid, gid)
    return path


def _read_small(path, limit):
    """A regular file, not through a symlink, at most `limit` bytes (the end)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None
        os.lseek(fd, max(0, st.st_size - limit), os.SEEK_SET)
        return os.read(fd, limit)
    finally:
        os.close(fd)


RUN_FILE = re.compile(r"^([0-9a-f]{8})\.(\d{1,12})\.(\d{1,10})\.(done|running)$")


def boot_time():
    """When the NAS started (the container shares its kernel), or 0."""
    try:
        with open("/proc/stat") as f:
            for line in f:
                if line.startswith("btime "):
                    return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def results(uid, keys=None):
    """{key: [{"start", "end", "code", "run", "interrupted"} …] newest first}
    from the state folder.

    end and code are None while a run is still going. A run that started
    before the NAS did never ended: "interrupted" (e.g. the NAS was switched
    off meanwhile, UGOS has scheduled power-off).
    """
    booted = boot_time()
    try:
        names = os.listdir(state_dir(uid))
    except OSError:
        return {}
    found = {}  # run -> entry; a finished run beats its .running file
    for name in names:
        m = RUN_FILE.match(name)
        if not m or (keys is not None and m.group(1) not in keys):
            continue
        run = "%s.%s.%s" % m.group(1, 2, 3)
        entry = {"key": m.group(1), "start": int(m.group(2)), "end": None, "code": None, "run": run,
                 "interrupted": False}
        if m.group(4) == "running":
            entry["interrupted"] = entry["start"] < booted
            found.setdefault(run, entry)
            continue
        data = _read_small(os.path.join(state_dir(uid), name), 100)
        parts = (data or b"").decode("ascii", "replace").split()
        if len(parts) == 3 and all(p.lstrip("-").isdigit() for p in parts):
            entry["end"], entry["code"] = int(parts[1]), int(parts[2])
            found[run] = entry
    out = {}
    for entry in sorted(found.values(), key=lambda r: (r["start"], r["run"]), reverse=True):
        runs = out.setdefault(entry.pop("key"), [])
        if len(runs) < KEEP_RUNS:
            runs.append(entry)
    return out


def output(uid, run):
    """The end of the output of one run, as text."""
    if not re.fullmatch(r"[0-9a-f]{8}\.\d{1,12}\.\d{1,10}", run or ""):
        return None
    data = _read_small(os.path.join(state_dir(uid), run + ".out"), OUTPUT_TAIL)
    return None if data is None else data.decode("utf-8", errors="replace")


def new_token(uid, gid):
    """A token file the runner may take exactly once."""
    folder = ensure_state(uid, gid)
    token = secrets.token_hex(8)
    fd = os.open(os.path.join(folder, "once." + token), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    return token


def token_state(uid, token):
    """"waiting" (not yet taken), "taken", or "expired" (not taken in time)."""
    path = os.path.join(state_dir(uid), "once." + token)
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return "taken"
    except OSError:
        return "taken"
    return "expired" if time.time() - st.st_mtime > ONCE_SECONDS else "waiting"


def prune_interrupted(uid):
    """Drop notes of interrupted runs once a later run of the job ended
    (the runner itself only prunes finished runs)."""
    for key, runs in results(uid).items():
        newest_done = max((r["start"] for r in runs if r["end"] is not None), default=None)
        for r in runs:
            if r["interrupted"] and newest_done is not None and r["start"] < newest_done:
                for suffix in (".running", ".out", ".rc"):
                    with contextlib.suppress(OSError):
                        os.unlink(os.path.join(state_dir(uid), r["run"] + suffix))


def prune_tokens(uid, active):
    """Token files without a one-shot line any more (e.g. the crontab was
    edited meanwhile), once they are old enough not to be just made."""
    try:
        names = os.listdir(state_dir(uid))
    except OSError:
        return
    for name in names:
        m = re.fullmatch(r"once\.([0-9a-f]{16})", name)
        if m and m.group(1) not in active:
            with contextlib.suppress(OSError):
                if time.time() - os.lstat(os.path.join(state_dir(uid), name)).st_mtime > 60:
                    os.unlink(os.path.join(state_dir(uid), name))


def drop_token(uid, token):
    with contextlib.suppress(OSError):
        os.unlink(os.path.join(state_dir(uid), "once." + token))
