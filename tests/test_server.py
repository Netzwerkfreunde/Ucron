"""Tests of the HTTP side: sign-in, admin only, CSRF guards, changes via the API."""
import http.client
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse

TMP = tempfile.TemporaryDirectory()
for name in ("config", "spool"):
    os.mkdir(os.path.join(TMP.name, name))
with open(os.path.join(TMP.name, "passwd"), "w") as f:
    f.write("root:x:0:0:root:/root:/bin/bash\nnas:x:%d:%d:UGREEN USER:/home/nas:/bin/bash\n" % (os.getuid(), os.getgid()))
os.environ.update({"UCRON_CONFIG": os.path.join(TMP.name, "config"), "UCRON_SPOOL": os.path.join(TMP.name, "spool"),
                   "UCRON_PASSWD": os.path.join(TMP.name, "passwd"), "UCRON_CRON_LOG": os.path.join(TMP.name, "cron.log"),
                   "UCRON_TLS": "off", "UCRON_LANG": "", "TZ": "Europe/Amsterdam", "UCRON_NEW_GID": str(os.getgid())})
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app"))
import crontab  # noqa: E402
import runner  # noqa: E402
import server  # noqa: E402
import ugos  # noqa: E402

# crontab.py may already be imported by another test module, before the
# environment above was set
crontab.SPOOL, crontab.PASSWD = os.environ["UCRON_SPOOL"], os.environ["UCRON_PASSWD"]
crontab.CRON_LOG, crontab.NEW_GID = os.environ["UCRON_CRON_LOG"], os.getgid()
# /home/nas on the host is TMP/home/nas in the container
os.makedirs(os.path.join(TMP.name, "home", "nas"))
crontab.READ_MOUNTS = [("/home", os.path.join(TMP.name, "home"))]
os.mkdir(os.path.join(TMP.name, "runner"))
runner.DIR = os.path.join(TMP.name, "runner")
runner.install()


class FakeUgos:
    """Stands in for UGOS: "boss" is an administrator, "user" is not."""
    base = "fake"

    def login(self, username, password):
        if password != "richtig":
            raise ugos.Refused("wrong_nas_login")
        return {"username": username, "admin": username == "boss"}


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.prepare()
        server.Handler.auth = server.Auth()
        server.Handler.ugos = FakeUgos()
        cls.httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.port = cls.httpd.server_port
        code = server.Handler.auth.setup_code
        status, _, headers = cls.call("POST", "/auth/setup", form={"code": code, "password": "geheim-genug"})
        assert status == 200, status

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    @classmethod
    def call(cls, method, path, body=None, form=None, cookie=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=10)
        h = {"X-Forwarded-Proto": "https", "Accept-Language": "de-DE,de;q=0.9,en;q=0.8"}
        data = None
        if form is not None:
            data = urllib.parse.urlencode(form).encode()
            h["Content-Type"] = "application/x-www-form-urlencoded"
        elif body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if cookie:
            h["Cookie"] = cookie
        h.update(headers or {})
        conn.request(method, path, body=data, headers=h)
        r = conn.getresponse()
        raw = r.read()
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = raw
        return r.status, payload, r.headers

    def session(self, path="/auth/login", **form):
        status, payload, headers = self.call("POST", path, form=form or {"password": "geheim-genug"})
        self.assertEqual(status, 200, payload)
        return headers["Set-Cookie"].split(";")[0]

    def test_api_needs_session(self):
        for path in ("/api/state", "/api/crontab?user=nas", "/api/system", "/api/log", "/api/backups?user=nas",
                     "/api/backup?user=nas&name=x", "/web/app.js", "/web/index.html"):
            self.assertEqual(self.call("GET", path)[0], 401, path)
        for path in ("/api/crontab", "/api/preview", "/api/restore"):
            self.assertEqual(self.call("POST", path, body={})[0], 401, path)

    def test_non_admin_gets_no_session(self):
        status, payload, headers = self.call("POST", "/auth/nas", form={"username": "user", "password": "richtig"})
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "not_admin")
        self.assertIsNone(headers.get("Set-Cookie"))

    def test_nas_admin_and_wrong_password(self):
        self.assertEqual(self.call("POST", "/auth/nas", form={"username": "boss", "password": "falsch"})[1]["error"],
                         "wrong_nas_login")
        cookie = self.session("/auth/nas", username="boss", password="richtig")
        self.assertEqual(self.call("GET", "/api/state", cookie=cookie)[1]["user"], "boss")

    def test_guards(self):
        cookie = self.session()
        status, _, _ = self.call("POST", "/api/preview", body={"schedule": "* * * * *"}, cookie=cookie,
                                 headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _, _ = self.call("POST", "/api/preview", form={"schedule": "* * * * *"}, cookie=cookie)
        self.assertEqual(status, 415)

    def test_change_via_api(self):
        cookie = self.session()
        status, view, _ = self.call("GET", "/api/crontab?user=nas", cookie=cookie)
        self.assertEqual(status, 200, view)
        self.assertFalse(view["exists"])
        job = {"name": "Probe", "schedule": "*/5 * * * *", "command": "true"}
        status, view, _ = self.call("POST", "/api/crontab", cookie=cookie,
                                    body={"user": "nas", "version": view["version"], "op": "create", "job": job})
        self.assertEqual(status, 200, view)
        self.assertEqual(view["jobs"][0]["name"], "Probe")
        self.assertEqual(view["jobs"][0]["description"], "Alle 5 Minuten")
        self.assertEqual(len(view["jobs"][0]["next"]), 5)
        # an old version is refused
        status, payload, _ = self.call("POST", "/api/crontab", cookie=cookie,
                                       body={"user": "nas", "version": "", "op": "toggle", "index": 1, "enabled": False})
        self.assertEqual(status, 409)
        self.assertTrue(payload["conflict"])
        status, payload, _ = self.call("POST", "/api/crontab", cookie=cookie,
                                       body={"user": "../etc", "version": "", "op": "create", "job": job})
        self.assertEqual(status, 400)
        with open(server.AUDIT_FILE) as f:
            self.assertIn('"action": "create"', f.read())

    def test_crontab_with_bytes_that_are_not_utf8(self):
        cookie = self.session()
        with open(os.path.join(os.environ["UCRON_SPOOL"], "root"), "wb") as f:
            f.write(b"# M\xe4rz\n0 3 * * * echo \xe4\n")
        try:
            status, view, _ = self.call("GET", "/api/crontab?user=root", cookie=cookie)
            self.assertEqual(status, 200)
            self.assertEqual(view["jobs"][0]["name"], "M\udce4rz")
        finally:
            os.unlink(os.path.join(os.environ["UCRON_SPOOL"], "root"))

    def test_preview(self):
        cookie = self.session()
        status, p, _ = self.call("POST", "/api/preview", cookie=cookie, body={"schedule": "0 3 * * *", "command": "date +%F"})
        self.assertEqual((status, p["valid"], p["description"]), (200, True, "Täglich um 03:00"))
        self.assertTrue(p["warnings"])
        self.assertFalse(self.call("POST", "/api/preview", cookie=cookie, body={"schedule": "x"})[1]["valid"])

    def test_logout_ends_session(self):
        cookie = self.session()
        self.assertEqual(self.call("POST", "/auth/logout", cookie=cookie)[0], 200)
        self.assertEqual(self.call("GET", "/api/state", cookie=cookie)[0], 401)

    def test_english(self):
        cookie = self.session()
        en = {"Accept-Language": "en-US,en;q=0.9"}
        p = self.call("POST", "/api/preview", cookie=cookie, headers=en, body={"schedule": "0 3 * * *"})[1]
        self.assertEqual(p["description"], "Daily at 03:00")
        p = self.call("POST", "/api/preview", cookie=cookie, headers=en, body={"schedule": "61 * * * *"})[1]
        self.assertEqual(p["error"], "Minute: 61 is not between 0 and 59.")
        self.assertEqual(self.call("GET", "/api/state", headers=en)[1]["error"], "Not signed in.")
        self.assertEqual(self.call("GET", "/api/state", cookie=cookie, headers=en)[1]["lang"], "en")
        self.assertEqual(self.call("GET", "/auth/state")[1]["lang"], "de")

    def test_password_change(self):
        cookie = self.session()
        nas = self.session("/auth/nas", username="boss", password="richtig")
        status, p, _ = self.call("POST", "/auth/password", cookie=cookie, body={"current": "falsch", "new": "x" * 12})
        self.assertEqual((status, p["error"]), (403, "Das bisherige Passwort stimmt nicht."))
        status, p, _ = self.call("POST", "/auth/password", cookie=cookie, body={"current": "geheim-genug", "new": "kurz"})
        self.assertEqual(status, 400)
        self.assertIn("10", p["error"])
        status, _, headers = self.call("POST", "/auth/password", cookie=cookie,
                                       body={"current": "geheim-genug", "new": "ganz-neues-passwort"})
        self.assertEqual(status, 200)
        renewed = headers["Set-Cookie"].split(";")[0]
        # old app sessions end, the one that changed it goes on, NAS users stay
        self.assertEqual(self.call("GET", "/api/state", cookie=cookie)[0], 401)
        self.assertEqual(self.call("GET", "/api/state", cookie=renewed)[0], 200)
        self.assertEqual(self.call("GET", "/api/state", cookie=nas)[0], 200)
        self.assertEqual(self.call("POST", "/auth/login", form={"password": "geheim-genug"})[0], 403)
        with open(server.AUDIT_FILE) as f:
            log = f.read()
        self.assertIn('"action": "password"', log)
        self.assertNotIn("ganz-neues-passwort", log)
        self.assertEqual(self.call("POST", "/auth/password", cookie=renewed,
                                   body={"current": "ganz-neues-passwort", "new": "geheim-genug"})[0], 200)
        server.Handler.auth.succeeded(("password", "127.0.0.1"), "127.0.0.1")

    def test_joblog(self):
        cookie = self.session()
        with open(os.path.join(TMP.name, "home", "nas", "job.log"), "w") as f:
            f.write("erste Zeile\nfertig\n")
        with open(crontab.CRON_LOG, "w") as f:
            f.write("2026-12-30T03:00:01.123+01:00 nas CRON[1]: (nas) CMD (~/job.sh >> ~/job.log 2>&1 date +%F)\n"
                    "2026-12-31T03:00:01.123+01:00 nas CRON[2]: (nas) CMD ([77] ~/job.sh >> ~/job.log 2>&1 date +%F)\n"
                    "2026-12-31T03:00:09.000+01:00 nas CRON[2]: (nas) END ([77] ~/job.sh >> ~/job.log 2>&1 date +%F)\n"
                    "2026-12-31T04:00:01.000+01:00 nas CRON[3]: (root) CMD (~/job.sh >> ~/job.log 2>&1 date +%F)\n")
        view = self.call("GET", "/api/crontab?user=nas", cookie=cookie)[1]
        for job in reversed(view["jobs"]):
            view = self.call("POST", "/api/crontab", cookie=cookie,
                             body={"user": "nas", "version": view["version"], "op": "delete", "index": job["index"]})[1]
        # the log shows "\%" as "%": cron writes the command after its % handling
        job = {"name": "Mit Log", "schedule": "0 3 * * *", "command": "~/job.sh >> ~/job.log 2>&1 date +\\%F"}
        view = self.call("POST", "/api/crontab", cookie=cookie,
                         body={"user": "nas", "version": view["version"], "op": "create", "job": job})[1]
        index = view["jobs"][0]["index"]
        self.assertEqual(view["jobs"][0]["redirect"], "/home/nas/job.log")
        self.assertEqual(view["jobs"][0]["last"], "2026-12-31T03:00+01:00")
        status, log, _ = self.call("GET", "/api/joblog?user=nas&index=%d&version=%s" % (index, view["version"]),
                                   cookie=cookie)
        self.assertEqual(status, 200, log)
        self.assertEqual(log["total"], 2)
        self.assertEqual(log["runs"][0]["end"], "2026-12-31T03:00:09+01:00")
        self.assertEqual((log["file"]["state"], log["file"]["source"]), ("ok", "command"))
        self.assertIn("fertig", log["file"]["text"])
        self.assertEqual(self.call("GET", "/api/joblog?user=nas&index=%d&version=alt" % index, cookie=cookie)[0], 409)
        # an own log file outside the mounted folders is not read
        view = self.call("POST", "/api/crontab", cookie=cookie,
                         body={"user": "nas", "version": view["version"], "op": "update", "index": index,
                               "job": job, "logfile": "/config/auth.json"})[1]
        self.assertEqual(view["jobs"][0]["logfile"], "/config/auth.json")
        log = self.call("GET", "/api/joblog?user=nas&index=%d&version=%s" % (index, view["version"]), cookie=cookie)[1]
        self.assertEqual((log["file"]["state"], log["file"]["source"], log["file"]["text"]),
                         ("not_mounted", "setting", ""))
        # a symlink inside a mounted folder must not lead out of it
        os.symlink(server.AUTH_FILE, os.path.join(TMP.name, "home", "nas", "link.log"))
        self.assertEqual(crontab.read_tail("/home/nas/link.log")["state"], "not_mounted")
        self.assertEqual(crontab.read_tail("/home/nas")["state"], "not_file")
        self.assertEqual(crontab.read_tail("/home/nas/fehlt.log")["state"], "missing")
        status, p, _ = self.call("POST", "/api/crontab", cookie=cookie,
                                 body={"user": "nas", "version": view["version"], "op": "update", "index": index,
                                       "job": job, "logfile": "relativ.log"})
        self.assertEqual((status, p["error"]), (400, "Die Protokolldatei muss ein absoluter Pfad sein."))

    def test_monitoring_and_run_now(self):
        cookie = self.session()
        view = self.call("GET", "/api/crontab?user=nas", cookie=cookie)[1]
        job = {"name": "Überwacht", "schedule": "0 4 * * *", "command": "echo 'hi' >> /home/nas/m.log", "monitor": True}
        view = self.call("POST", "/api/crontab", cookie=cookie,
                         body={"user": "nas", "version": view["version"], "op": "create", "job": job})[1]
        mine = [j for j in view["jobs"] if j["index"] == view["selected"]][0]
        self.assertEqual((mine["command"], mine["monitored"], mine["redirect"]), (job["command"], True, "/home/nas/m.log"))
        with open(os.path.join(os.environ["UCRON_SPOOL"], "nas")) as f:
            self.assertIn("R=/var/lib/ucron/ucron-run; [ -r $R ] && exec /bin/sh $R ", f.read())
        key = runner.unwrap(crontab.read("nas")[0].lines[mine["index"]].command)[0]
        state = runner.state_dir(os.getuid())
        self.assertTrue(os.path.isdir(state))
        # what the runner writes
        with open(os.path.join(state, key + ".1798700000.42.done"), "w") as f:
            f.write("1798700000 1798700007 3\n")
        with open(os.path.join(state, key + ".1798700000.42.out"), "w") as f:
            f.write("kaputt\n")
        # A run still going: it must have started after the machine booted,
        # otherwise it counts as interrupted (see runner.results), so take
        # the current time and not a fixed one
        now = int(time.time())
        with open(os.path.join(state, key + ".%d.43.running" % now), "w") as f:
            f.write("%d\n" % now)
        view = self.call("GET", "/api/crontab?user=nas", cookie=cookie)[1]
        mine = [j for j in view["jobs"] if j["index"] == mine["index"]][0]
        self.assertTrue(mine["result"]["running"])
        log = self.call("GET", "/api/joblog?user=nas&index=%d&version=%s" % (mine["index"], view["version"]), cookie=cookie)[1]
        self.assertEqual([r["code"] for r in log["results"]], [None, 3])
        self.assertEqual((log["output"], log["output_run"]["code"]), ("kaputt\n", 3))
        # run now: a one-shot line the browser does not see
        status, after, _ = self.call("POST", "/api/run", cookie=cookie,
                                     body={"user": "nas", "index": mine["index"], "version": view["version"]})
        self.assertEqual(status, 200, after)
        self.assertEqual(after["version"], view["version"])
        self.assertTrue([j for j in after["jobs"] if j["index"] == mine["index"]][0]["pending"])
        tokens = [n for n in os.listdir(state) if n.startswith("once.")]
        self.assertEqual(len(tokens), 1)
        server.tidy_once()  # token not taken yet: stays
        self.assertEqual(len(crontab.read("nas")[2]), 1)
        os.rename(os.path.join(state, tokens[0]), os.path.join(state, tokens[0] + ".taken"))
        os.unlink(os.path.join(state, tokens[0] + ".taken"))
        server.tidy_once()
        self.assertEqual(crontab.read("nas")[2], [])
        # an unmonitored job cannot be run now
        plain = [j for j in after["jobs"] if not j["monitored"]]
        if plain:
            status, p, _ = self.call("POST", "/api/run", cookie=cookie,
                                     body={"user": "nas", "index": plain[0]["index"], "version": after["version"]})
            self.assertEqual(status, 400)
        # a run cut off by a restart of the NAS is "interrupted", not running forever
        for n in os.listdir(state):
            os.unlink(os.path.join(state, n))
        with open(os.path.join(state, key + ".1000.5.running"), "w") as f:
            f.write("1000\n")
        view = self.call("GET", "/api/crontab?user=nas", cookie=cookie)[1]
        result = [j for j in view["jobs"] if j["index"] == mine["index"]][0]["result"]
        self.assertEqual((result["running"], result["interrupted"]), (False, True))
        with open(os.path.join(state, key + ".2000.6.done"), "w") as f:
            f.write("2000 2001 0\n")
        server.tidy_once()
        self.assertFalse(os.path.exists(os.path.join(state, key + ".1000.5.running")))
        # an emptied runner folder gets the state folder back at start
        import shutil
        shutil.rmtree(state)
        server.ensure_states()
        self.assertTrue(os.path.isdir(state))
        # switching monitoring off gives the plain command back, same line
        job["monitor"] = False
        view = self.call("POST", "/api/crontab", cookie=cookie,
                         body={"user": "nas", "version": after["version"], "op": "update", "index": mine["index"], "job": job})[1]
        self.assertEqual(crontab.read("nas")[0].lines[view["selected"]].command, job["command"])


if __name__ == "__main__":
    unittest.main()
