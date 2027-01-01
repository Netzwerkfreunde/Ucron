#!/usr/bin/env python3
"""
Ucron — manages the cron jobs of a UGREEN NAS in a web interface in the style
of UGOS.

- signs administrators in: NAS administrators with their UGOS password and
  2FA code (ugos.py), and one app password, which also works when UGOS does
  not answer. The sign-in is the one of iCloud Sync for UGREEN; unlike there,
  only administrators get in: a crontab runs commands on the NAS, so whoever
  may edit one controls the NAS.
- reads and writes the crontabs in /var/spool/cron/crontabs (crontab.py),
  shows /etc/crontab, /etc/cron.d and the cron log
- explains schedules and computes the next runs (schedule.py)

Only the standard library is used. HTTPS with a certificate of its own;
plain HTTP on the same port is redirected.
"""
import base64
import contextlib
import datetime
import hashlib
import hmac
import http.server
import json
import logging
import mimetypes
import os
import re
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import zoneinfo

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)
import crontab  # noqa: E402
import i18n  # noqa: E402
import runner  # noqa: E402
import schedule as sched  # noqa: E402
import ugos  # noqa: E402

LOGGER = logging.getLogger("ucron")
VERSION = "1.2.0"

WEB_DIR = os.path.join(HERE, "web")
CONFIG_DIR = os.environ.get("UCRON_CONFIG") or "/config"
AUTH_FILE = os.path.join(CONFIG_DIR, "auth.json")
MACHINE_ID_FILE = os.path.join(CONFIG_DIR, "machine-id")
AUDIT_FILE = os.path.join(CONFIG_DIR, "audit.log")
COOKIE = "ucron_session"  # plus an id of this installation, see Auth.cookie
# Who signs in with the app password
APP_USER = os.environ.get("UCRON_ADMIN_USER") or "admin"
SESSION_DAYS = 7
# NAS users: a changed password, a lost admin role or a disabled account in
# UGOS takes effect at the next sign-in
NAS_SESSION_HOURS = 12
OTP_SECONDS = 300
MIN_PASSWORD = 10
MAX_BODY = 512 * 1024
MAX_BODY_ANONYMOUS = 16 * 1024  # before the sign-in: a form, nothing more
NEXT_RUNS = 5
SETTINGS_LOCK = threading.Lock()  # config/tasks.json

# Readable without a session: what the login page needs
PUBLIC = ("/web/login.css", "/web/login.js", "/web/icon.svg", "/web/texts.js")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def zone():
    """The time zone cron runs in: the NAS's, passed in as TZ."""
    with contextlib.suppress(zoneinfo.ZoneInfoNotFoundError, ValueError):
        if os.environ.get("TZ"):
            return zoneinfo.ZoneInfo(os.environ["TZ"])
    return datetime.datetime.now().astimezone().tzinfo


# --- login (as in iCloud Sync for UGREEN) -------------------------------------

class Auth:
    """The app password, signed session cookies and the limit on attempts.

    A session is "<user>.<generation>.<expiry>.<random>.<HMAC>", the user name
    in base64; nothing is stored per session. Logging out raises the user's
    generation, which ends all sessions of this user and of nobody else.
    """

    def __init__(self, path=AUTH_FILE):
        self.path = path
        self.lock = threading.Lock()
        self.attempts = {}  # client address or ("user", name) -> times
        self.pending = {}   # ticket -> (expiry, client address, name, UGOS token id)
        try:
            with open(path, "r") as f:
                self.data = json.load(f)
        except FileNotFoundError:
            self.data = {}
        # Whoever reaches the port first must not be able to take over the
        # app: choosing the password needs this code from the container log
        self.setup_code = None if self.data else "%s-%s" % (
            secrets.token_hex(3), secrets.token_hex(3))

    @property
    def needs_setup(self):
        return not self.data

    def _save(self):
        write_private(self.path, self.data)

    @staticmethod
    def _hash(password, salt):
        return hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt),
                              n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024).hex()

    def attempt(self, key, limit):
        """Count an attempt; False if there were `limit` within 5 minutes.

        Counted before the check, so that parallel requests cannot get past
        the limit; a success takes it back with succeeded().
        """
        with self.lock:
            now = time.time()
            for k in list(self.attempts):
                self.attempts[k] = [t for t in self.attempts[k] if now - t < 300]
                if not self.attempts[k]:
                    del self.attempts[k]
            if len(self.attempts.get(key, ())) >= limit:
                return False
            self.attempts.setdefault(key, []).append(now)
            return True

    def succeeded(self, *keys):
        with self.lock:
            for k in keys:
                self.attempts.pop(k, None)

    def setup(self, code, password):
        """Set the first password. Returns an error key or None."""
        if not self.needs_setup:
            return "already_set_up"
        if not hmac.compare_digest(code.strip().lower().encode(), self.setup_code.encode()):
            return "wrong_code"
        if len(password) < MIN_PASSWORD:
            return "password_too_short"
        salt = secrets.token_hex(16)
        digest = self._hash(password, salt)
        with self.lock:
            if self.data:
                return "already_set_up"
            self.data = {"salt": salt, "hash": digest, "key": secrets.token_hex(32)}
            self.setup_code = None
            self._save()
        return None

    def change_password(self, current, new):
        """Replace the app password. Returns an error key or None.

        Key and generations stay; the generation of the app user goes up,
        which ends every session signed in with the old password.
        """
        if self.needs_setup or not self.login(current):
            return "pw.wrong"
        if len(new) < MIN_PASSWORD:
            return "pw.short"
        salt = secrets.token_hex(16)
        digest = self._hash(new, salt)
        with self.lock:
            self.data["salt"], self.data["hash"] = salt, digest
            generations = self.data.setdefault("generations", {})
            generations[APP_USER] = generations.get(APP_USER, 0) + 1
            self._save()
        return None

    def login(self, password):
        return not self.needs_setup and hmac.compare_digest(
            self._hash(password, self.data["salt"]), self.data["hash"])

    # The second step of a sign-in with 2FA. UGOS's token id stays here, the
    # browser gets a ticket that is good for a few tries.

    def new_ticket(self, client, username, token_id):
        with self.lock:
            now = time.time()
            self.pending = {k: v for k, v in self.pending.items() if v[0] > now}
            ticket = secrets.token_urlsafe(24)
            self.pending[ticket] = (now + OTP_SECONDS, client, username, token_id)
            return ticket

    def ticket(self, ticket, client):
        """(user name, UGOS token id) or None."""
        with self.lock:
            entry = self.pending.get(ticket)
        if not entry or entry[0] < time.time() or entry[1] != client:
            return None
        return entry[2:]

    def drop_ticket(self, ticket):
        with self.lock:
            self.pending.pop(ticket, None)

    # sessions

    @property
    def cookie(self):
        """Name of the session cookie, different for every installation.

        Browsers do not tell ports apart: with one name, signing in to another
        app on the same NAS would end this session.
        """
        return COOKIE if self.needs_setup else "%s_%s" % (COOKIE, self._sign("cookie name")[:8])

    def _sign(self, payload):
        return hmac.new(bytes.fromhex(self.data["key"]), payload.encode(), "sha256").hexdigest()

    def _generation(self, user):
        return self.data.get("generations", {}).get(user, 0)

    def new_session(self, user, seconds):
        payload = "%s.%d.%d.%s" % (base64.urlsafe_b64encode(user.encode()).decode().rstrip("="),
                                   self._generation(user), time.time() + seconds, secrets.token_hex(8))
        return payload + "." + self._sign(payload)

    def user_of(self, session):
        """The signed-in user, or "" if the session is not valid."""
        if self.needs_setup or not session or session.count(".") != 4:
            return ""
        payload, mac = session.rsplit(".", 1)
        if not hmac.compare_digest(mac.encode(), self._sign(payload).encode()):
            return ""
        name, generation, expiry, _ = payload.split(".")
        try:
            user = base64.urlsafe_b64decode(name + "=" * (-len(name) % 4)).decode()
        except ValueError:
            return ""
        if int(expiry) <= time.time() or int(generation) != self._generation(user):
            return ""
        return user

    def logout(self, user):
        with self.lock:
            generations = self.data.setdefault("generations", {})
            generations[user] = generations.get(user, 0) + 1
            self._save()


def write_private(path, data):
    """Write JSON so that a crash leaves the old or the new file, mode 600."""
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def audit(user, client, action, target, detail=None):
    """One JSON line per change: who changed which crontab how."""
    entry = {"time": datetime.datetime.now(zone()).isoformat(timespec="seconds"), "by": user,
             "from": client, "action": action, "crontab": target}
    if detail:
        entry.update(detail)
    LOGGER.info("%s (%s): %s %s %s", user, client, action, target, json.dumps(detail or {}))
    with open(AUDIT_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


# --- what the interface shows ---------------------------------------------------

def _iso(moment):
    return moment.isoformat(timespec="minutes") if moment else None


def _epoch(seconds):
    return datetime.datetime.fromtimestamp(seconds, zone()).isoformat(timespec="seconds") if seconds else None


def result_view(entry):
    """One run noted by the runner."""
    return {"start": _epoch(entry["start"]), "end": _epoch(entry["end"]), "code": entry["code"],
            "running": entry["end"] is None and not entry["interrupted"], "interrupted": entry["interrupted"],
            "run": entry["run"]}


def job_view(tab, index, user, now, last_runs, settings, lang, results, pending):
    """A job of a crontab as the browser gets it.

    `command` is the command as written by the user; for a monitored job the
    crontab line holds it inside the wrapper (runner.py), `key` names it.
    """
    line = tab.lines[index]
    parsed = line.parsed
    key, command = runner.unwrap(line.command)
    logged = list(dict.fromkeys([crontab.logged_command(line.command), crontab.logged_command(command)]))
    starts = [last_runs[(user, c)] for c in logged if (user, c) in last_runs]
    if key and (user, ("key", key)) in last_runs:  # also "run now"
        starts.append(last_runs[(user, ("key", key))])
    own = results.get(key) or []
    return {
        "index": index,
        "name": tab.name(index),
        "schedule": line.schedule,
        "command": command,
        "logged": logged,  # as the cron log shows it
        "enabled": line.kind == "job",
        # UGOS's own jobs (scheduled power): not changed here
        "managed": user == "root" and bool(crontab.UGOS_MANAGED.search(line.command)),
        "description": sched.describe(parsed, lang),
        "next": [_iso(t) for t in sched.next_runs(parsed, now, NEXT_RUNS)] if line.kind == "job" else [],
        "last": _iso(max(starts)) if starts else None,
        "warnings": [i18n.t(lang, k) for k in crontab.command_warnings(command)],
        # set in Ucron, otherwise taken from the command's redirect
        "logfile": settings.get(crontab.task_key(user, line.command), {}).get("logfile", ""),
        "redirect": crontab.redirect_target(command, crontab.home_of(user)),
        "monitored": key is not None,
        "result": result_view(own[0]) if own else None,
        "pending": key is not None and key in pending,
    }


def last_runs():
    """{(user, command) or (user, ("key", key)): time of the last run} from
    the cron log; the key is the one of a monitored job (runner.py)."""
    out = {}
    for run in crontab.cron_log():
        out[(run["user"], run["command"])] = run["time"]
        if run["key"]:
            out[(run["user"], ("key", run["key"]))] = run["time"]
    return out


def crontab_view(user, lang):
    tab, version, once = crontab.read(user)
    now = datetime.datetime.now(zone())
    runs = last_runs()
    settings = crontab.task_settings(CONFIG_DIR)
    uid = crontab.users()[user][0]
    results = runner.results(uid)
    pending = {runner.once_of(line.command)[1] for line in once}
    return {
        "user": user,
        "version": version,
        "exists": bool(version),
        "jobs": [job_view(tab, i, user, now, runs, settings, lang, results, pending) for i in tab.jobs()],
        "env": [line.raw.strip() for line in tab.lines if line.kind == "env"],
        "problems": [{"line": i + 1, "text": line.raw, "error": line.error.text(lang) if isinstance(line.error, i18n.Message) else str(line.error)}
                     for i, line in enumerate(tab.lines) if line.kind == "invalid"],
        "text": tab.text(),
    }


def system_view(lang):
    now = datetime.datetime.now(zone())
    runs = last_runs()
    out = []
    for entry in crontab.system_jobs():
        parsed = entry.pop("parsed")
        entry["description"] = sched.describe(parsed, lang) if parsed else None
        entry["next"] = [_iso(t) for t in sched.next_runs(parsed, now, NEXT_RUNS)] if parsed else []
        entry["last"] = _iso(runs.get((entry["user"], crontab.logged_command(entry["command"]))))
        out.append(entry)
    return out


# --- HTTP -------------------------------------------------------------------

class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "Ucron"
    sys_version = ""
    timeout = 120
    auth = None  # set by main()
    ugos = None  # set by main(); None if NAS users may not sign in

    def log_message(self, fmt, *args):
        LOGGER.debug("%s %s", self.client_address[0], fmt % args)

    # helpers

    def _send(self, status, body, ctype="text/plain; charset=utf-8", extra=()):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status, data, extra=()):
        # ensure_ascii: a crontab may hold bytes that are not UTF-8
        self._send(status, json.dumps(data), "application/json; charset=utf-8",
                   (("Cache-Control", "no-store"),) + tuple(extra))

    def _lang(self):
        return i18n.pick(self.headers.get("Accept-Language"))

    def _error(self, status, key, **params):
        """An error as text in the language of the request (unknown keys
        stay as they are: the login page translates those itself)."""
        self._json(status, {"success": False, "error": i18n.t(self._lang(), key, **params)})

    def _fail(self, status, error, **extra):
        self._json(status, dict(extra, success=False, error=error.text(self._lang())))

    def _session(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == self.auth.cookie:
                return value
        return ""

    def _user(self):
        return self.auth.user_of(self._session())

    def _secure(self):
        """HTTPS up to here, or up to a reverse proxy in front."""
        return (isinstance(self.connection, ssl.SSLSocket)
                or self.headers.get("X-Forwarded-Proto", "").lower() == "https")

    def _to_https(self):
        """Send plain HTTP on to HTTPS. True if the request is answered."""
        if self.server.tls is None or self._secure() or self.path == "/healthz":
            return False
        host = self.headers.get("Host", "")
        if self.command == "POST" or not re.fullmatch(r"[A-Za-z0-9.:\[\]_-]+", host):
            self.close_connection = True  # the body stays unread
            self._error(403, "https_required")
        else:
            self._send(307, "", extra=(("Location", "https://" + host + "/"), ("Cache-Control", "no-store")))
        return True

    def _cookie(self, value, age):
        secure = "; Secure" if self._secure() else ""
        return ("Set-Cookie", "%s=%s; Path=/; Max-Age=%d; HttpOnly; SameSite=Strict%s"
                % (self.auth.cookie, value, age, secure))

    def _same_origin(self):
        """Refuse POSTs from other pages. SameSite alone is not enough:
        another app on the NAS (same address, other port) is the same site."""
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = urllib.parse.urlsplit(origin).netloc.lower()
        return host in {self.headers.get(h, "").lower() for h in ("Host", "X-Forwarded-Host")} - {""}

    def _body(self, limit):
        """The request body, or None if it is missing its length or too big."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if length < 0 or length > limit:
            return None
        return self.rfile.read(length)

    # requests

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self._to_https():
            return None
        url = urllib.parse.urlsplit(self.path)
        path, query = url.path, {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        if path == "/healthz":
            return self._send(200, "ok")
        user = self._user()
        if path == "/":
            page = "index.html" if user else "login.html"
            with open(os.path.join(WEB_DIR, page), "rb") as f:
                return self._send(200, f.read(), "text/html; charset=utf-8",
                                  (("Cache-Control", "no-store"), ("Content-Security-Policy", CSP)))
        if path == "/auth/state":
            return self._json(200, {"setup": self.auth.needs_setup,
                                    "nas": self.ugos is not None and self._secure(),
                                    "min_password": MIN_PASSWORD, "lang": self._lang(),
                                    "version": VERSION})
        if path in PUBLIC:
            return self._static(path)
        if not user:
            return self._error(401, "http.not_signed_in")
        lang = self._lang()
        try:
            if path == "/api/state":
                return self._json(200, self._state(user))
            if path == "/api/crontab":
                return self._json(200, crontab_view(query.get("user", ""), lang))
            if path == "/api/joblog":
                return self._json(200, self._joblog(query))
            if path == "/api/system":
                return self._json(200, {"jobs": system_view(lang)})
            if path == "/api/log":
                return self._json(200, {"runs": self._log(query.get("user", ""))})
            if path == "/api/backups":
                return self._json(200, {"backups": crontab.backups(query.get("user", ""), CONFIG_DIR)})
            if path == "/api/backup":
                return self._json(200, {"text": crontab.read_backup(query.get("user", ""), query.get("name"),
                                                                   CONFIG_DIR)})
        except crontab.Conflict as e:
            return self._fail(409, e, conflict=True)
        except crontab.CrontabError as e:
            return self._fail(400, e)
        if path.startswith("/web/"):
            return self._static(path)
        self._error(404, "http.not_found")

    def do_POST(self):
        if self._to_https():
            return None
        path = urllib.parse.urlsplit(self.path).path
        if not self._same_origin():
            return self._error(403, "http.foreign")
        user = self._user()
        body = self._body(MAX_BODY if user else MAX_BODY_ANONYMOUS)
        if body is None:
            return self._error(413, "http.too_big")
        if path in ("/auth/setup", "/auth/login", "/auth/nas", "/auth/otp"):
            return self._sign_in(path, body)
        if not user:
            return self._error(401, "http.not_signed_in")
        if path == "/auth/logout":
            self.auth.logout(user)
            return self._json(200, {"success": True}, [self._cookie("", 0)])
        # JSON only: a form on another page cannot send that without CORS
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._error(415, "http.json")
        try:
            data = json.loads(body or b"{}")
            if not isinstance(data, dict):
                raise ValueError
        except ValueError:
            return self._error(400, "job.bad_request")
        if path == "/auth/password":
            return self._password(user, data)
        lang = self._lang()
        try:
            if path == "/api/preview":
                return self._json(200, self._preview(data))
            if path == "/api/crontab":
                return self._json(200, self._change(user, data))
            if path == "/api/run":
                return self._json(200, self._run_now(user, data))
            if path == "/api/restore":
                crontab.restore(data.get("user"), data.get("name"), data.get("version"), CONFIG_DIR)
                audit(user, self.client_address[0], "restore", data.get("user"), {"backup": data.get("name")})
                return self._json(200, crontab_view(data.get("user"), lang))
        except crontab.Conflict as e:
            return self._fail(409, e, conflict=True)
        except crontab.CrontabError as e:
            return self._fail(400, e)
        except PermissionError:
            LOGGER.exception("Writing a crontab failed")
            return self._error(500, "http.no_write")
        self._error(404, "http.not_found")

    # API

    def _state(self, user):
        users = crontab.users()
        existing = set()
        with contextlib.suppress(OSError):
            existing = set(os.listdir(crontab.SPOOL))
        tz = zone()
        return {
            "user": user,
            "timezone": getattr(tz, "key", str(tz)),
            "now": datetime.datetime.now(tz).isoformat(timespec="seconds"),
            "users": [{"name": n, "uid": uid, "has_crontab": n in existing}
                      for n, (uid, _) in sorted(users.items(), key=lambda u: (u[0] != "root", u[0]))],
            "log": os.path.isfile(crontab.CRON_LOG),
            "lang": self._lang(),
            "version": VERSION,
            "app_user": user == APP_USER,
            "admin_user": APP_USER,
            "runner": runner.available(),
            "min_password": MIN_PASSWORD,
        }

    def _preview(self, data):
        """Explanation and next runs of a schedule while it is being typed."""
        lang = self._lang()
        try:
            parsed = sched.parse(data.get("schedule"))
        except sched.ScheduleError as e:
            return {"valid": False, "error": e.text(lang)}
        command = data.get("command") if isinstance(data.get("command"), str) else ""
        return {"valid": True, "schedule": parsed.text, "description": sched.describe(parsed, lang),
                "next": [_iso(t) for t in sched.next_runs(parsed, datetime.datetime.now(zone()), NEXT_RUNS)],
                "warnings": [i18n.t(lang, k) for k in crontab.command_warnings(command)]}

    def _change(self, user, data):
        """create / update / toggle / delete one job of one crontab."""
        target, op, index = data.get("user"), data.get("op"), data.get("index")
        version = data.get("version")
        if not isinstance(version, str):
            raise crontab.CrontabError("job.bad_request")
        # The log file is Ucron's own setting, not part of the crontab line
        logfile = crontab.check_logfile(data.get("logfile")) if op in ("create", "update") else None
        job = data.get("job")
        monitor = op in ("create", "update") and isinstance(job, dict) and job.get("monitor") is True
        if monitor:
            if not runner.available():
                raise crontab.CrontabError("run.unavailable")
            crontab.path_of(target)  # only known users
            uid, gid = crontab.users()[target]
            runner.ensure_state(uid, gid)

        def monitored(tab_job, key):
            """The job as it goes into the crontab: wrapped if monitored."""
            out = dict(tab_job)
            if monitor and isinstance(out.get("command"), str) and out["command"].strip():
                out["command"] = runner.wrap(out["command"].strip(), key or runner.new_key())
            return out

        def change(tab):
            key = None
            if op != "create":
                line = tab._job_at(index)
                if target == "root" and crontab.UGOS_MANAGED.search(line.command):
                    raise crontab.CrontabError("job.ugos_managed")
                before = {"schedule": line.schedule, "command": line.command, "enabled": line.kind == "job"}
                key = runner.unwrap(line.command)[0]  # a monitored job keeps its key
            else:
                before = None
            if op in ("create", "update"):
                crontab.check_ugos(target, job)
            if op == "create":
                done = tab.create(monitored(job, None))
            elif op == "update":
                done = tab.update(index, monitored(job, key))
            elif op == "toggle":
                done = tab.set_enabled(index, data.get("enabled") is True)
            elif op == "delete":
                tab.delete(index)
                done = None
            else:
                raise crontab.CrontabError("job.unknown_op")
            after = None
            if done is not None:
                line = tab.lines[done]
                after = {"schedule": line.schedule, "command": line.command, "enabled": line.kind == "job"}
            return {"before": before, "after": after, "index": done}

        detail = crontab.write(target, change, version, CONFIG_DIR)
        # The line of the job afterwards: a name added or removed above it
        # moves it, so the browser must not keep the old one
        index = detail.pop("index")
        self._remember_logfile(target, op, detail, logfile)
        audit(user, self.client_address[0], op, target, detail)
        return dict(crontab_view(target, self._lang()), selected=index)

    def _run_now(self, user, data):
        """Run a monitored job once, at the next full minute (runner.py)."""
        target, index, version = data.get("user"), data.get("index"), data.get("version")
        tab, current, _ = crontab.read(target)
        if not isinstance(version, str) or version != current:
            raise crontab.Conflict("crontab.changed")
        line = tab._job_at(index)
        if target == "root" and crontab.UGOS_MANAGED.search(line.command):
            raise crontab.CrontabError("job.ugos_managed")
        key, command = runner.unwrap(line.command)
        if key is None:
            raise crontab.CrontabError("run.not_monitored")
        if not runner.available():
            raise crontab.CrontabError("run.unavailable")
        uid, gid = crontab.users()[target]
        token = runner.new_token(uid, gid)
        try:
            crontab.add_once(target, index, version, runner.once_command(command, key, token), CONFIG_DIR)
        except BaseException:
            runner.drop_token(uid, token)
            raise
        audit(user, self.client_address[0], "run", target, {"command": line.command})
        return crontab_view(target, self._lang())

    def _remember_logfile(self, target, op, detail, logfile):
        """Keep the log file setting with the task: keyed by user and
        command, so it moves along when the command changes."""
        before = detail["before"]["command"] if detail["before"] else None
        after = detail["after"]["command"] if detail["after"] else None
        # A copy may share the command: keep the setting while a job has it
        tab = crontab.read(target)[0]
        still = {tab.lines[i].command for i in tab.jobs()}
        with SETTINGS_LOCK:
            settings = crontab.task_settings(CONFIG_DIR)
            old = settings.get(crontab.task_key(target, before)) if before is not None else None
            if before is not None and before not in still:
                settings.pop(crontab.task_key(target, before), None)
            if op == "toggle" and old is not None:
                settings[crontab.task_key(target, after)] = old
            elif op in ("create", "update") and logfile:
                settings[crontab.task_key(target, after)] = {"logfile": logfile}
            elif op in ("create", "update") and after is not None:
                settings.pop(crontab.task_key(target, after), None)
            crontab.save_task_settings(CONFIG_DIR, settings)

    def _joblog(self, query):
        """What is known about the runs of one job: its starts in the cron
        log and the end of its log file. Takes the job, never a path."""
        target = query.get("user", "")
        tab, version, _ = crontab.read(target)
        if query.get("version") != version:
            raise crontab.Conflict("crontab.changed")
        try:
            index = int(query.get("index", ""))
        except ValueError:
            raise crontab.CrontabError("job.bad_request") from None
        line = tab._job_at(index)
        key, command = runner.unwrap(line.command)
        setting = crontab.task_settings(CONFIG_DIR).get(crontab.task_key(target, line.command), {})
        path, source = setting.get("logfile"), "setting"
        if not path:
            path, source = crontab.redirect_target(command, crontab.home_of(target)), "command"
        runs = crontab.runs_of(target, line.command, command, key=key)
        results = runner.results(crontab.users()[target][0], {key}).get(key, []) if key else []
        last_done = next((r for r in results if r["end"] is not None), None)
        return {
            "monitored": key is not None,
            "results": [result_view(r) for r in results],
            "output": runner.output(crontab.users()[target][0], last_done["run"]) if last_done else None,
            "output_run": result_view(last_done) if last_done else None,
            "runs": [{"time": r["time"].isoformat(timespec="seconds"),
                      "end": r["end"].isoformat(timespec="seconds") if r["end"] else None}
                     for r in runs[:200]],
            "total": len(runs),
            "log": os.path.isfile(crontab.CRON_LOG),
            "file": dict(crontab.read_tail(path), source=source) if path else None,
        }

    def _password(self, user, data):
        """Change the app password; the current one is always needed."""
        client = self.client_address[0]
        if not self.auth.attempt(("password", client), 5):
            return self._error(429, "pw.too_many")
        current, new = data.get("current"), data.get("new")
        if not isinstance(current, str) or not isinstance(new, str):
            return self._error(400, "job.bad_request")
        error = self.auth.change_password(current, new)
        if error:
            LOGGER.warning("Password change by %s from %s refused: %s", user, client, error)
            return self._error(403 if error == "pw.wrong" else 400, error, min=MIN_PASSWORD)
        self.auth.succeeded(("password", client))
        audit(user, client, "password", None)
        extra = []
        if user == APP_USER:  # this session ended with the old password
            seconds = SESSION_DAYS * 86400
            extra.append(self._cookie(self.auth.new_session(APP_USER, seconds), seconds))
        return self._json(200, {"success": True}, extra)

    def _log(self, user):
        """The last runs, newest first; of one user or of all."""
        # Monitored jobs and "run now" appear with their plain command
        plain = {}
        for name in crontab.users():
            try:
                tab = crontab.read(name)[0]
            except (crontab.CrontabError, OSError):
                continue
            for i in tab.jobs():
                key, command = runner.unwrap(tab.lines[i].command)
                if key:
                    plain[(name, key)] = crontab.logged_command(command)
        runs = [{"time": _iso(r["time"]), "user": r["user"],
                 "command": plain.get((r["user"], r["key"]), r["command"])}
                for r in reversed(crontab.cron_log()) if not user or r["user"] == user]
        return runs[:500]

    # sign-in

    @staticmethod
    def _form(body):
        return {k: v[0] for k, v in urllib.parse.parse_qs(
            body.decode("utf-8", "replace"), keep_blank_values=True).items()}

    def _sign_in(self, path, body):
        client = self.client_address[0]
        if not self.auth.attempt(client, 8):
            return self._json(429, {"success": False, "error": "too_many"})
        form = self._form(body)
        password = form.get("password", "")
        user, seconds, error, extra = APP_USER, SESSION_DAYS * 86400, None, {}
        if path == "/auth/setup":
            error = self.auth.setup(form.get("code", ""), password)
        elif path == "/auth/login":
            error = None if self.auth.login(password) else "wrong_password"
        else:
            seconds = NAS_SESSION_HOURS * 3600
            try:
                user = self._nas_user(path, form, client)
            except ugos.CodeNeeded as e:
                self.auth.succeeded(client)
                error = "otp"
                extra["ticket"] = self.auth.new_ticket(client, form["username"].strip(), e.token_id)
            except ugos.Refused as e:
                error = e.key
        if error:
            if error != "otp":
                LOGGER.warning("Sign-in refused for %s: %s", client, error)
            return self._json(403, dict(extra, success=False, error=error))
        self.auth.succeeded(client, ("user", user.casefold()))
        LOGGER.info("%s signed in from %s", user, client)
        self._json(200, {"success": True}, [self._cookie(self.auth.new_session(user, seconds), seconds)])

    def _nas_user(self, path, form, client):
        """Let UGOS check a NAS user. Returns the name as UGOS spells it."""
        if self.ugos is None or self.auth.needs_setup:
            raise ugos.Refused("failed")
        if not self._secure():
            raise ugos.Refused("https_required")
        ticket = form.get("ticket", "")
        if path == "/auth/otp":
            entry = self.auth.ticket(ticket, client)
            if not entry:
                raise ugos.Refused("otp_expired")
            name, token_id = entry
        else:
            name, token_id = form.get("username", "").strip(), None
            if not name or not form.get("password"):
                raise ugos.Refused("wrong_nas_login")
        # UGOS locks an account for 5 minutes after 6 failures, for its own
        # login page and SSH too: stop earlier
        if not self.auth.attempt(("user", name.casefold()), 4):
            raise ugos.Refused("too_many")
        if token_id is None:
            answer = self.ugos.login(name, form["password"])
        else:
            answer = self.ugos.verify_code(token_id, re.sub(r"\s", "", form.get("code", "")))
            self.auth.drop_ticket(ticket)
        self.auth.succeeded(("user", name.casefold()))
        if not answer["admin"]:
            # Password was right, but crontabs are for administrators only
            raise ugos.Refused("not_admin")
        return answer["username"]

    def _static(self, path):
        file = os.path.realpath(os.path.join(WEB_DIR, urllib.parse.unquote(path[len("/web/"):])))
        if not (file.startswith(os.path.realpath(WEB_DIR) + os.sep) and os.path.isfile(file)):
            return self._send(404, "Not found")
        stamp = '"%x-%x"' % (os.stat(file).st_mtime_ns, os.path.getsize(file))
        if self.headers.get("If-None-Match") == stamp:
            self.send_response(304)
            self.send_header("ETag", stamp)
            self.end_headers()
            return None
        ctype = mimetypes.guess_type(file)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith(("javascript", "svg+xml")):
            ctype += "; charset=utf-8"
        with open(file, "rb") as f:
            self._send(200, f.read(), ctype, (("ETag", stamp), ("Cache-Control", "no-cache")))


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    tls = None  # ssl.SSLContext; None: plain HTTP only

    def finish_request(self, request, client_address):
        """HTTPS and HTTP on one port, told apart by the first byte."""
        if self.tls is None:
            return super().finish_request(request, client_address)
        request.settimeout(15)
        if request.recv(1, socket.MSG_PEEK) != b"\x16":  # TLS handshake record
            return super().finish_request(request, client_address)
        with self.tls.wrap_socket(request, server_side=True) as connection:
            super().finish_request(connection, client_address)
            with contextlib.suppress(OSError):
                connection.shutdown(socket.SHUT_WR)

    def handle_error(self, request, client_address):
        # SSLError: browsers drop the connection while they ask the user
        # about the certificate
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError, ssl.SSLError)):
            LOGGER.exception("Request from %s failed", client_address[0])


def tls_context():
    """The certificate in config/tls, created on first start. Put your own
    cert.pem and key.pem there to replace it; UCRON_TLS=off for plain HTTP."""
    if os.environ.get("UCRON_TLS", "").lower() in ("off", "0", "no", "false"):
        return None
    directory = os.path.join(CONFIG_DIR, "tls")
    cert, key = os.path.join(directory, "cert.pem"), os.path.join(directory, "key.pem")
    own = os.path.join(directory, "self-signed")  # marks a certificate made here
    os.makedirs(directory, mode=0o700, exist_ok=True)
    expired = os.path.exists(own) and subprocess.run(
        ["openssl", "x509", "-in", cert, "-noout", "-checkend", "604800"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0
    if expired or not (os.path.exists(cert) and os.path.exists(key)):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "825", "-subj", "/CN=Ucron", "-addext", "subjectAltName=DNS:ucron",
             "-addext", "extendedKeyUsage=serverAuth", "-keyout", key, "-out", cert],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        os.chmod(key, 0o600)
        with open(own, "w"):
            pass
        LOGGER.info("Created a self-signed certificate in %s", directory)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert, key)
    return context


def ugos_client():
    """UGOS as login, unless switched off with UCRON_UGOS_URL=off."""
    url = os.environ.get("UCRON_UGOS_URL") or "https://host.docker.internal:9443"
    if url.lower() == "off":
        return None
    with open(MACHINE_ID_FILE, "r") as f:
        machine_id = f.read().strip()
    # Always the same id, so that UGOS sees one device, not a new one each time
    client_id = hashlib.sha256(b"ugos-client:" + machine_id.encode()).hexdigest()[:24] + "WEB"
    return ugos.Client(url, client_id)


def tidy_once(everything=False):
    """Remove one-shot lines of "run now" whose token was taken (the run has
    started) or not taken in time; `everything` at start."""
    for user, (uid, _) in crontab.users().items():
        try:
            once = crontab.read(user)[2]
        except (crontab.CrontabError, OSError):
            continue
        active = {runner.once_of(line.command)[0] for line in once}
        runner.prune_tokens(uid, active)
        runner.prune_interrupted(uid)
        if not once:
            continue

        def change(full, uid=uid, user=user):
            keep, changed = [], False
            for line in full.lines:
                if crontab.is_once(line):
                    token = runner.once_of(line.command)[0]
                    state = runner.token_state(uid, token)
                    if everything or state != "waiting":
                        if state == "expired":
                            LOGGER.warning("Run now for %s was not started by cron in time", user)
                        runner.drop_token(uid, token)
                        changed = True
                        continue
                keep.append(line)
            full.lines = keep
            return changed

        try:
            crontab.write_once(user, change, CONFIG_DIR)
        except (crontab.CrontabError, OSError):
            LOGGER.exception("Removing a one-shot line of %s failed", user)


def ensure_states():
    """State folders for every user with a monitored job: /var/lib/ucron may
    have been emptied (e.g. by a UGOS update), and without its folder the
    runner runs the job but notes nothing."""
    for user, (uid, gid) in crontab.users().items():
        try:
            tab = crontab.read(user)[0]
        except (crontab.CrontabError, OSError):
            continue
        if any(runner.unwrap(tab.lines[i].command)[0] for i in tab.jobs()):
            try:
                runner.ensure_state(uid, gid)
            except OSError:
                LOGGER.exception("State folder for %s", user)


def tidy_loop():
    while True:
        time.sleep(15)
        try:
            tidy_once()
        except Exception:  # keep the thread alive
            LOGGER.exception("Tidying one-shot lines failed")


def prepare():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    # Session key and backups of crontabs: not for others
    try:
        os.chmod(CONFIG_DIR, 0o700)
    except PermissionError:
        LOGGER.warning("Cannot restrict %s to its owner (it belongs to another user)", CONFIG_DIR)
    if os.stat(CONFIG_DIR).st_mode & 0o077:
        LOGGER.warning("%s is readable by others: whoever reads auth.json can sign in", CONFIG_DIR)
    if not os.path.isfile(MACHINE_ID_FILE):
        fd = os.open(MACHINE_ID_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    prepare()
    Handler.auth = Auth()
    Handler.ugos = ugos_client()
    if Handler.auth.needs_setup:
        LOGGER.warning("First start. Setup code: %s", Handler.auth.setup_code)
    if not os.path.isdir(crontab.SPOOL):
        LOGGER.error("%s is not mounted — no crontab can be shown", crontab.SPOOL)
    if runner.install():
        ensure_states()
        tidy_once(everything=True)
        threading.Thread(target=tidy_loop, daemon=True).start()
    else:
        LOGGER.warning("Runner folder %r is not mounted: no result monitoring, no run now", runner.DIR)
    LOGGER.info("Crontabs in %s, time zone %s, NAS users sign in %s", crontab.SPOOL, zone(),
                "through " + Handler.ugos.base if Handler.ugos else "not at all")
    server = Server(("", int(os.environ.get("UCRON_PORT") or 8080)), Handler)
    server.tls = tls_context()

    def stop(signum, frame):
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    LOGGER.info("Listening on port %d (%s)", server.server_port, "HTTPS" if server.tls else "plain HTTP")
    server.serve_forever()


if __name__ == "__main__":
    main()
