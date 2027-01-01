// Ucron — the interface, laid out like iCloud Sync for UGREEN: on the left
// the crontabs (one per NAS user, like the accounts there) with their tasks,
// below them system tasks, log, settings and info; on the right tabs with
// cards; a status bar at the bottom.
// Plain JavaScript without a framework. Everything that comes from a crontab
// or a log file is put into the page as text (never as HTML), because
// commands, names and output may contain anything.
(function () {
    "use strict";
    var L = window.UcronTexts, t = L.t;

    // --- small helpers -------------------------------------------------------

    // Line icons, 16 px (constant markup, no user data)
    var ICONS = {
        system: '<rect x="2" y="3" width="12" height="8" rx="1.5"/><path d="M6 14h4M8 11v3"/>',
        log: '<path d="M4 1.8h5.5L12.5 5v9.2H4z"/><path d="M9.5 1.8V5h3M6 8h4.5M6 10.5h4.5"/>',
        settings: '<circle cx="8" cy="8" r="2.2"/><path d="M8 1.8v1.8M8 12.4v1.8M1.8 8h1.8M12.4 8h1.8M3.6 3.6l1.3 1.3M11.1 11.1l1.3 1.3M3.6 12.4l1.3-1.3M11.1 4.9l1.3-1.3"/>',
        about: '<circle cx="8" cy="8" r="6.2"/><path d="M8 7.2v4M8 4.9v.1"/>',
        check: '<path d="m3.5 8.3 3 3 6-6.3"/>',
        pause: '<path d="M6 4.5v7M10 4.5v7"/>',
        excl: '<path d="M8 3.5v5.5M8 12v.2"/>',
        power: '<path d="M8 2.5v5"/><path d="M4.6 4.6a5 5 0 1 0 6.8 0"/>',
        close: '<path d="m4 4 8 8M12 4l-8 8"/>',
        reload: '<path d="M13 8a5 5 0 1 1-1.5-3.6"/><path d="M13 2.5V5h-2.5"/>',
        user: '<circle cx="8" cy="6" r="2.6"/><path d="M3.2 13.5c.8-2.4 2.6-3.6 4.8-3.6s4 1.2 4.8 3.6"/>',
        root: '<path d="M8 2 3 4v3.5c0 3 2.1 5.2 5 6 2.9-.8 5-3 5-6V4z"/>',
        play: '<path d="M5.5 3.8v8.4L12 8z"/>',
        cross: '<path d="m4.5 4.5 7 7M11.5 4.5l-7 7"/>',
        search: '<circle cx="7" cy="7" r="4.5"/><path d="m10.5 10.5 3 3"/>'
    };
    function svg(name, cls) {
        var el = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        el.setAttribute("viewBox", "0 0 16 16");
        el.setAttribute("class", cls || "icon");
        el.setAttribute("aria-hidden", "true");
        el.innerHTML = ICONS[name];
        return el;
    }
    // A round account picture: blue for NAS users, red-brown for root
    function avatar(user) {
        var el = document.createElementNS("http://www.w3.org/2000/svg", "svg");
        el.setAttribute("viewBox", "0 0 32 32");
        el.setAttribute("class", "avatar");
        el.setAttribute("aria-hidden", "true");
        el.innerHTML = '<circle cx="16" cy="16" r="16" fill="' + (user === "root" ? "#c0504d" : "#057feb") + '"/>' +
            '<g transform="translate(4 4) scale(1.5)" fill="none" stroke="#fff" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
            ICONS[user === "root" ? "root" : "user"] + "</g>";
        return el;
    }

    // h("div", {class: "x", onclick: fn}, child, "text", …)
    function h(tag, props) {
        var el = document.createElement(tag);
        Object.keys(props || {}).forEach(function (k) {
            var v = props[k];
            if (v === undefined || v === null || v === false) return;
            if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
            else if (k === "text") el.textContent = v;
            else if (k === "value") el.value = v;
            else if (k === "checked") el.checked = v;
            else el.setAttribute(k, v === true ? "" : v);
        });
        for (var i = 2; i < arguments.length; i++) add(el, arguments[i]);
        return el;
    }
    function add(el, child) {
        if (child === null || child === undefined || child === false) return;
        if (Array.isArray(child)) return child.forEach(function (c) { add(el, c); });
        el.appendChild(typeof child === "string" ? document.createTextNode(child) : child);
    }
    function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); return el; }

    function api(path, body) {
        var options = body === undefined ? {} : {
            method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body)
        };
        return fetch(path, options).then(function (r) {
            if (r.status === 401) { location.reload(); throw new Error(""); }
            return r.json().then(function (data) {
                if (!r.ok) {
                    var e = new Error(data.error || t("error", r.status));
                    e.conflict = data.conflict;
                    throw e;
                }
                return data;
            });
        });
    }
    function q(params) {
        return Object.keys(params).map(function (k) { return k + "=" + encodeURIComponent(params[k]); }).join("&");
    }

    var toastTimer;
    function toast(text, error) {
        if (!text) return;
        var old = document.querySelector(".toast");
        if (old) old.remove();
        var el = h("div", { class: "toast" + (error ? " error" : ""), role: "status", text: text });
        document.body.appendChild(el);
        clearTimeout(toastTimer);
        toastTimer = setTimeout(function () { el.remove(); }, error ? 6000 : 2500);
    }
    function failed(e) { toast(e.message, true); }

    // Times as the NAS sees them (its time zone, not the browser's)
    function locale() { return L.lang() === "de" ? "de-DE" : "en-GB"; }
    function fmt(iso, full) {
        if (!iso) return t("none");
        var d = new Date(iso), tz = state.timezone;
        var day = function (x) { return new Intl.DateTimeFormat(locale(), { timeZone: tz, year: "numeric", month: "2-digit", day: "2-digit" }).format(x); };
        var time = new Intl.DateTimeFormat(locale(), { timeZone: tz, hour: "2-digit", minute: "2-digit" }).format(d);
        var now = new Date(), dd = day(d);
        if (!full) {
            if (dd === day(now)) return t("today") + " " + time;
            if (dd === day(new Date(now.getTime() + 864e5))) return t("tomorrow") + " " + time;
            if (dd === day(new Date(now.getTime() - 864e5))) return t("yesterday") + " " + time;
        }
        return new Intl.DateTimeFormat(locale(), { timeZone: tz, weekday: "short" }).format(d) + " " + dd + " " + time;
    }
    function seconds(iso) {
        if (!iso) return t("none");
        return new Intl.DateTimeFormat(locale(), { timeZone: state.timezone, hour: "2-digit", minute: "2-digit", second: "2-digit" })
            .format(new Date(iso));
    }
    function duration(from, to) {
        if (!from || !to) return t("none");
        var s = Math.max(0, Math.round((new Date(to) - new Date(from)) / 1000));
        return s < 60 ? s + " s" : Math.floor(s / 60) + " min " + (s % 60) + " s";
    }
    function size(n) {
        if (n < 1024) return t("log.bytes", n);
        return (n < 1048576 ? (n / 1024).toFixed(1) + " KB" : (n / 1048576).toFixed(1) + " MB");
    }

    // --- state ----------------------------------------------------------------

    var state = { user: "", timezone: "", users: [], crontabs: {}, log: false, version: "", appUser: false,
                  sel: { kind: "about" }, tab: "" };
    var tree = document.getElementById("tree"), nav = document.getElementById("nav");
    var tabs = document.getElementById("tabs"), pane = document.getElementById("pane");
    var status = document.getElementById("status");

    var AREAS = [["system", "nav.system"], ["log", "nav.log"], ["settings", "nav.settings"], ["about", "nav.about"]];

    function start() {
        status.textContent = t("status.loading");
        api("/api/state").then(function (s) {
            L.setLang(s.lang);
            state.user = s.user;
            state.timezone = s.timezone;
            state.users = s.users;
            state.log = s.log;
            state.version = s.version;
            state.appUser = s.app_user;
            state.adminUser = s.admin_user;
            state.minPassword = s.min_password;
            state.runner = s.runner;
            frame();
            return loadCrontabs();
        }).then(function () {
            state.sel = fromHash() || firstSelection();
            render();
        }).catch(failed);
    }

    // The texts of the fixed parts of the page
    function frame() {
        document.title = t("app.title");
        document.getElementById("who").textContent = state.user;
        document.getElementById("logout").textContent = t("app.logout");
        var addButton = document.getElementById("add"), removeButton = document.getElementById("remove");
        addButton.title = t("app.add");
        addButton.setAttribute("aria-label", t("app.add"));
        removeButton.title = t("app.remove");
        removeButton.setAttribute("aria-label", t("app.remove"));
        tree.setAttribute("aria-label", t("app.accounts"));
        searchInput.placeholder = t("app.search");
        searchInput.setAttribute("aria-label", t("app.search"));
        nav.setAttribute("aria-label", t("app.areas"));
    }

    // The crontabs of root and of everyone who has one
    function loadCrontabs() {
        var names = state.users.filter(function (u) { return u.has_crontab || u.name === "root"; })
            .map(function (u) { return u.name; });
        return Promise.all(names.map(reloadCrontab));
    }
    function reloadCrontab(user) {
        return api("/api/crontab?" + q({ user: user })).then(function (c) { state.crontabs[user] = c; });
    }
    function crontabUsers() {
        return Object.keys(state.crontabs).sort(function (a, b) { return (a !== "root") - (b !== "root") || a.localeCompare(b); });
    }
    function jobOf(sel) {
        var c = sel && sel.kind === "task" && state.crontabs[sel.user];
        if (!c) return null;
        var job = c.jobs.filter(function (j) { return j.index === sel.index; })[0];
        return job ? Object.assign({ user: sel.user }, job) : null;
    }
    function jobTitle(job) { return job.name || job.command; }

    // Selection in the address: #u/<user>, #t/<user>/<line>, #system …
    function fromHash() {
        var p = location.hash.slice(1).split("/").map(decodeURIComponent);
        if (p[0] === "u" && state.crontabs[p[1]]) return { kind: "user", user: p[1] };
        if (p[0] === "t" && jobOf({ kind: "task", user: p[1], index: +p[2] })) return { kind: "task", user: p[1], index: +p[2] };
        if (AREAS.some(function (a) { return a[0] === p[0]; })) return { kind: p[0] };
        return null;
    }
    function toHash(sel) {
        if (sel.kind === "user") return "#u/" + encodeURIComponent(sel.user);
        if (sel.kind === "task") return "#t/" + encodeURIComponent(sel.user) + "/" + sel.index;
        return "#" + sel.kind;
    }
    function firstSelection() {
        var users = crontabUsers();
        // root only if nothing else has tasks: "+" takes the selected crontab
        var withJobs = users.filter(function (u) { return u !== "root" && state.crontabs[u].jobs.length; })[0];
        return { kind: "user", user: withJobs || users.filter(function (u) { return u !== "root"; })[0] || "root" };
    }
    function select(sel, tab) {
        state.sel = sel;
        state.tab = tab || "";
        history.replaceState(null, "", toHash(sel));
        render();
    }
    function same(a, b) {
        return a.kind === b.kind && a.user === b.user && a.index === b.index;
    }

    // --- frame: sidebar, tabs, status bar ---------------------------------------

    function badge(kind) {
        var icon = { ok: "check", off: "pause", warn: "excl", error: "cross", ugos: "power", run: "play" }[kind];
        return h("span", { class: "badge " + kind }, svg(icon, "b"));
    }
    // Result of the last monitored run: "failed", "running", "ok" or ""
    function outcome(job) {
        var r = job.result;
        if (job.pending || (r && r.running)) return "running";
        if (!r) return "";
        return r.code === 0 && !r.interrupted ? "ok" : "failed";
    }
    function jobState(job) {
        if (job.managed) return "ugos";
        var o = outcome(job);
        if (o === "running") return "run";
        if (!job.enabled) return "off";  // a disabled job does not count as failing
        if (o === "failed") return "error";
        return job.warnings.length ? "warn" : "ok";
    }
    function failedCount() {
        var n = 0;
        crontabUsers().forEach(function (u) { state.crontabs[u].jobs.forEach(function (j) { if (j.enabled && outcome(j) === "failed") n++; }); });
        return n;
    }

    function render() {
        if (state.sel.kind === "task" && !jobOf(state.sel)) state.sel = { kind: "user", user: state.sel.user };
        if (state.sel.kind === "user" && !state.crontabs[state.sel.user]) state.sel = firstSelection();
        drawTree();
        var job = jobOf(state.sel);
        var removeButton = document.getElementById("remove");
        removeButton.disabled = !job || job.managed;
        var views = {
            user: [["overview", "tab.overview", userOverview], ["backups", "tab.backups", userBackups]],
            task: [["task", "tab.task", taskView], ["log", "tab.log", taskLog]],
            system: [["system", "sys.title", systemView]],
            log: [["log", "hist.title", historyView]],
            settings: [["settings", "nav.settings", settingsView]],
            about: [["about", "about.title", aboutView]]
        }[state.sel.kind];
        var current = views.filter(function (v) { return v[0] === state.tab; })[0] || views[0];
        state.tab = current[0];
        clear(tabs);
        views.forEach(function (v) {
            tabs.appendChild(h("button", { type: "button", role: "tab", "aria-selected": String(v === current), text: t(v[1]),
                                           onclick: function () { state.tab = v[0]; render(); } }));
        });
        clear(pane);
        pane.scrollTop = 0;
        current[2](job);
        var count = 0;
        crontabUsers().forEach(function (u) { count += state.crontabs[u].jobs.length; });
        var failed = failedCount();
        status.textContent = t("status.ready", count, crontabUsers().length, state.timezone) +
            (failed ? " · " + t("status.failed", failed) : "");
        refreshLater(job);
    }

    // Search over name and command; a crontab shows while one of its tasks matches
    var search = "";
    function matches(user, job) {
        if (!search) return true;
        var q = search.toLowerCase();
        return user.toLowerCase().indexOf(q) >= 0 || (job.name || "").toLowerCase().indexOf(q) >= 0 ||
            job.command.toLowerCase().indexOf(q) >= 0;
    }
    function drawTree() {
        clear(tree);
        crontabUsers().forEach(function (user) {
            var c = state.crontabs[user];
            var sel = { kind: "user", user: user };
            var shown = c.jobs.filter(function (j) { return matches(user, j); });
            if (search && !shown.length && user.toLowerCase().indexOf(search.toLowerCase()) < 0) return;
            tree.appendChild(h("button", { class: "item account", type: "button", "aria-current": String(same(state.sel, sel)),
                                           onclick: function () { select(sel); } },
                avatar(user), h("span", { class: "label", text: user, title: user }),
                c.problems.length ? badge("error") : h("span", { class: "count", text: String(c.jobs.length) })));
            shown.forEach(function (j) {
                var jsel = { kind: "task", user: user, index: j.index };
                var title = jobTitle(j);
                tree.appendChild(h("button", { class: "item task" + (j.enabled ? "" : " off"), type: "button",
                                               "aria-current": String(same(state.sel, jsel)), title: title,
                                               onclick: function () { select(jsel); } },
                    h("span", { class: "label", text: title }), badge(jobState(j))));
            });
        });
        clear(nav);
        AREAS.forEach(function (a) {
            var sel = { kind: a[0] };
            nav.appendChild(h("button", { class: "item", type: "button", "aria-current": String(same(state.sel, sel)),
                                          onclick: function () { select(sel); } }, svg(a[0]), h("span", { class: "label", text: t(a[1]) })));
        });
    }

    function card(title, actions) {
        var el = h("div", { class: "card" });
        if (title) el.appendChild(h("div", { class: "card-title" }, h("span", { text: title }), h("span", { class: "spacer" }),
                                    actions ? h("span", { class: "actions" }, actions) : null));
        pane.appendChild(el);
        return el;
    }
    function statusCard(kind, icon, title, sub, actions) {
        var el = card();
        el.appendChild(h("div", { class: "status" },
            h("div", { class: "status-icon " + kind }, svg(icon, "s")),
            h("div", { class: "status-text" }, h("div", { class: "status-title", text: title }),
              sub ? h("div", { class: "status-sub", text: sub }) : null),
            actions ? h("div", { class: "status-actions" }, actions) : null));
        return el;
    }
    function info(rows) {
        return h("table", { class: "info" }, h("tbody", null, rows.filter(Boolean).map(function (r) {
            return h("tr", null, h("th", { text: r[0] }), h("td", null, r[1]));
        })));
    }
    function notice(kind, content) {
        pane.appendChild(h("div", { class: "notice" + (kind ? " " + kind : "") }, content));
    }
    function button(label, onclick, cls) {
        return h("button", { class: "btn" + (cls ? " " + cls : ""), type: "button", text: label, onclick: onclick });
    }

    // --- one crontab --------------------------------------------------------------

    function userOverview() {
        var user = state.sel.user, c = state.crontabs[user];
        var active = c.jobs.filter(function (j) { return j.enabled; }).length;
        statusCard(c.problems.length ? "warn" : c.jobs.length ? "ok" : "", c.problems.length ? "excl" : "check",
            c.jobs.length ? t("user.status_jobs", c.jobs.length, active) : t("user.status_none"),
            user === "root" ? t("user.sub_root") : t("user.sub", user),
            [button(t("app.add"), function () { editor(null, user); }, "blue")]);
        c.problems.forEach(function (p) {
            notice("error", [t("user.problem", p.line, p.error), " ", h("code", { text: p.text }), h("br"), t("user.problem_hint")]);
        });
        var list = card(t("user.tasks"));
        if (!c.jobs.length) {
            list.appendChild(h("div", { class: "empty", text: c.exists ? t("user.empty") : t("user.no_crontab") }));
        } else {
            list.classList.add("scroll");
            list.appendChild(h("table", { class: "table" },
                h("thead", null, h("tr", null, h("th", { text: t("col.active") }), h("th", { text: t("col.task") }),
                  h("th", { text: t("col.schedule") }), h("th", { text: t("col.next") }), h("th", { text: t("col.last") }),
                  h("th", { text: t("col.result") }))),
                h("tbody", null, c.jobs.map(function (j) {
                    var job = Object.assign({ user: user }, j);
                    var sw = h("button", { class: "switch", type: "button", role: "switch", "aria-checked": String(j.enabled),
                                           "aria-label": (j.enabled ? t("disable") : t("enable")) + ": " + jobTitle(j), disabled: j.managed,
                                           onclick: function (e) { e.stopPropagation(); toggle(job, sw); } });
                    return h("tr", { class: "link" + (j.enabled ? "" : " off"),
                                     onclick: function () { select({ kind: "task", user: user, index: j.index }); } },
                        h("td", null, sw),
                        h("td", null, h("div", { class: "name" }, j.name || h("span", { class: "muted", text: t("unnamed") }),
                            j.managed ? h("span", { class: "tag blue", text: "UGOS" }) : null),
                          h("code", { class: "cmd", text: j.command, title: j.command })),
                        h("td", null, h("div", { text: j.description || t("custom") }), h("code", { class: "muted", text: j.schedule })),
                        h("td", { class: "when", text: j.schedule === "@reboot" ? t("task.boot") : j.enabled ? fmt(j.next[0]) : t("none") }),
                        h("td", { class: "when", text: fmt(j.last) }),
                        h("td", { class: { failed: "red", ok: "green" }[outcome(j)] || "muted",
                                  text: j.monitored ? (j.pending && !(j.result && j.result.running) ? t("task.pending") : resultText(j.result)) : t("none") }));
                }))));
        }
        var uid = (state.users.filter(function (u) { return u.name === user; })[0] || {}).uid;
        card(t("user.info")).appendChild(info([
            [t("user.file"), h("code", { text: "/var/spool/cron/crontabs/" + user })],
            [t("user.uid"), uid === undefined ? t("none") : String(uid)],
            [t("user.count"), String(c.jobs.length)],
            c.env.length ? [t("user.env"), c.env.map(function (e) { return h("div", null, h("code", { text: e })); })] : null
        ]));
    }

    function userBackups() {
        var user = state.sel.user, c = state.crontabs[user];
        card(t("bak.current"), h("code", { class: "muted", text: "/var/spool/cron/crontabs/" + user }))
            .appendChild(c.exists ? h("pre", { class: "file", text: c.text || t("bak.empty_file") })
                                  : h("div", { class: "muted", text: t("bak.no_crontab") }));
        var list = card(t("bak.list"));
        var loading = h("div", { class: "empty", text: t("loading") });
        list.appendChild(loading);
        list.appendChild(h("div", { class: "hint", text: t("bak.hint") }));
        api("/api/backups?" + q({ user: user })).then(function (r) {
            if (!r.backups.length) { loading.textContent = t("bak.none"); return; }
            list.classList.add("scroll");
            list.replaceChild(h("table", { class: "table" },
                h("thead", null, h("tr", null, h("th", { text: t("col.backup") }), h("th", { text: t("col.size") }), h("th"))),
                h("tbody", null, r.backups.map(function (b) {
                    return h("tr", null, h("td", { class: "when", text: fmt(b.time, true) }), h("td", { class: "muted", text: size(b.size) }),
                        h("td", { class: "actions" }, button(t("view"), function () { showBackup(user, b); }, "small"), " ",
                          button(t("restore"), function () { restore(user, b); }, "small")));
                }))), loading);
        }, failed);
    }

    function showBackup(user, b) {
        api("/api/backup?" + q({ user: user, name: b.name })).then(function (r) {
            dialog(t("bak.of", fmt(b.time, true)), [h("pre", { class: "file", text: r.text || t("bak.empty_file") })], function (close) {
                return [button(t("close"), close), button(t("restore"), function () { close(); restore(user, b); }, "blue")];
            });
        }, failed);
    }

    function restore(user, b) {
        confirmDialog(t("bak.restore_q"), [h("p", { text: t("bak.restore_text", user, fmt(b.time, true)) })], t("restore"), function () {
            return api("/api/restore", { user: user, name: b.name, version: state.crontabs[user].version }).then(function (c) {
                state.crontabs[user] = c;
                render();
                toast(t("bak.restored"));
            }, function (e) {
                if (e.conflict) reloadCrontab(user).then(render);
                throw e;
            });
        });
    }

    // --- one task ---------------------------------------------------------------

    // "Erfolgreich", "Fehlgeschlagen (Exit-Code 3)", "Läuft seit …"
    function resultText(r) {
        if (!r) return t("res.none");
        if (r.running) return t("res.running", fmt(r.start, true));
        if (r.interrupted) return t("res.interrupted");
        return r.code === 0 ? t("res.ok") : t("res.failed", r.code);
    }

    function taskView(job) {
        var kind = jobState(job), o = outcome(job);
        if (!job.enabled && o === "failed") o = "";
        var title = job.managed ? t("task.managed") : o === "failed" ? t("task.failed") : o === "running" ?
            (job.pending ? t("task.pending") : t("task.running")) : job.enabled ? t("task.on") : t("task.off");
        var sub = job.managed ? t("task.managed_sub") : o === "failed" ?
            (job.result.interrupted ? t("res.interrupted") : t("task.failed_sub", job.result.code, fmt(job.result.end, true))) :
            job.description || job.schedule;
        var run = job.monitored ? button(t("run.now"), function (e) { runNow(job, e.currentTarget); }) :
            h("button", { class: "btn", type: "button", disabled: true, title: t("run.needs_monitor"), text: t("run.now") });
        if (job.pending) run.disabled = true;
        statusCard({ off: "", ugos: "ugos", warn: "warn", ok: "ok", error: "error", run: "blue" }[kind],
            { ok: "check", warn: "check", off: "pause", ugos: "power", error: "cross", run: "play" }[kind], title, sub,
            job.managed ? null : [
                button(t("edit"), function () { editor(job); }, "blue"),
                run,
                button(job.enabled ? t("disable") : t("enable"), function (e) { toggle(job, e.currentTarget); }),
                button(t("copy"), function () { editor(job, null, true); }),
                button(t("delete"), function () { remove(job); })
            ]);
        if (job.monitored) {
            var r = job.result;
            card(t("res.title")).appendChild(info([
                [t("res.result"), h("span", { class: o === "failed" ? "red" : o === "ok" ? "green" : "", text:
                    job.pending && !(r && r.running) ? t("task.pending_sub") : resultText(r) })],
                r ? [t("res.start"), fmt(r.start, true)] : null,
                r && !r.running ? [t("res.duration"), duration(r.start, r.end)] : null
            ]));
        }
        var logfile = job.logfile ? t("task.logfile_set", job.logfile) : job.redirect ? t("task.logfile_cmd", job.redirect) : null;
        card(t("task.details")).appendChild(info([
            [t("task.name"), job.name || h("span", { class: "muted", text: t("unnamed") })],
            [t("task.user"), job.user],
            [t("task.schedule"), [job.description || t("custom"), " ", h("code", { class: "muted", text: job.schedule })]],
            [t("task.command"), h("code", { text: job.command })],
            [t("task.logfile"), logfile ? h("code", { text: logfile }) : job.managed ? t("none") : h("span", { class: "muted", text: t("task.logfile_none") })],
            [t("task.last"), fmt(job.last, true)],
            job.managed ? null : [t("task.monitor"), job.monitored ? t("task.monitor_on") :
                h("span", { class: "muted", text: t("task.monitor_off") })],
            job.warnings.length ? [t("task.notes"), h("span", { class: "orange", text: job.warnings.join(" ") })] : null
        ]));
        var next = card(t("task.next", state.timezone));
        if (job.schedule === "@reboot") next.appendChild(h("div", { text: t("task.boot") }));
        else if (!job.next.length) next.appendChild(h("div", { class: "muted", text: t("task.no_next") }));
        else next.appendChild(h("ol", { class: "runs" }, job.next.map(function (n) { return h("li", { text: fmt(n, true) }); })));
    }

    // The task's starts in the cron log and the end of its log file
    function taskLog(job) {
        var results = job.monitored ? card(t("res.runs"), button(t("reload"), function () { render(); }, "small")) : null;
        var output = job.monitored ? card(t("res.output")) : null;
        var runs = card(t("log.runs"), job.monitored ? null : button(t("reload"), function () { render(); }, "small"));
        var file = card(t("log.file"));
        runs.appendChild(h("div", { class: "empty", text: t("loading") }));
        var version = state.crontabs[job.user].version;
        api("/api/joblog?" + q({ user: job.user, index: job.index, version: version })).then(function (r) {
            if (results) {
                if (!r.results.length) results.appendChild(h("div", { class: "empty", text: job.pending ? t("task.pending_sub") : t("res.none") }));
                else {
                    results.classList.add("scroll");
                    results.appendChild(h("table", { class: "table" },
                        h("thead", null, h("tr", null, h("th", { text: t("col.start") }), h("th", { text: t("col.duration") }),
                          h("th", { text: t("col.outcome") }))),
                        h("tbody", null, r.results.map(function (x) {
                            return h("tr", null, h("td", { class: "when", text: fmt(x.start, true) }),
                                h("td", { class: "when", text: x.running ? t("none") : duration(x.start, x.end) }),
                                h("td", { class: x.running ? "" : x.code === 0 ? "green" : "red", text: resultText(x) }));
                        }))));
                }
                results.appendChild(h("div", { class: "hint", text: t("res.hint") }));
                if (!r.output_run) output.appendChild(h("div", { class: "empty", text: t("res.none") }));
                else {
                    output.appendChild(info([[t("res.start"), fmt(r.output_run.start, true)], [t("res.result"), resultText(r.output_run)]]));
                    var out = h("pre", { class: "file", text: r.output || t("res.no_output") });
                    output.appendChild(out);
                    out.scrollTop = out.scrollHeight;
                }
            }
            clear(runs).appendChild(h("div", { class: "card-title" }, h("span", { text: t("log.runs") }), h("span", { class: "spacer" }),
                h("span", { class: "actions" }, button(t("reload"), function () { render(); }, "small"))));
            if (!r.log) runs.appendChild(h("div", { class: "notice", text: t("log.no_cron_log") }));
            else if (!r.runs.length) runs.appendChild(h("div", { class: "empty", text: t("log.no_runs") }));
            else {
                var ends = r.runs.some(function (x) { return x.end; });
                runs.classList.add("scroll");
                runs.appendChild(h("table", { class: "table" },
                    h("thead", null, h("tr", null, h("th", { text: t("col.start") }),
                      ends ? h("th", { text: t("col.end") }) : null, ends ? h("th", { text: t("col.duration") }) : null)),
                    h("tbody", null, r.runs.map(function (x) {
                        return h("tr", null, h("td", { class: "when", text: fmt(x.time, true) }),
                            ends ? h("td", { class: "when", text: seconds(x.end) }) : null,
                            ends ? h("td", { class: "when", text: duration(x.time, x.end) }) : null);
                    }))));
                if (r.total > r.runs.length) runs.appendChild(h("div", { class: "hint", text: t("log.runs_more", r.runs.length, r.total) }));
            }
            runs.appendChild(h("div", { class: "hint", text: t("log.runs_hint") }));

            var f = r.file;
            if (!f && job.monitored) { file.remove(); return; }  // the output is noted above
            if (!f) { file.appendChild(h("div", { class: "notice info", text: t("log.no_file") })); return; }
            file.appendChild(info([
                [t("log.path"), h("code", { text: f.source === "setting" ? t("task.logfile_set", f.path) : t("task.logfile_cmd", f.path) })],
                f.state === "ok" ? [t("log.size"), size(f.size)] : null,
                f.state === "ok" ? [t("log.changed"), fmt(f.mtime, true)] : null
            ]));
            if (f.state !== "ok") {
                file.appendChild(h("div", { class: "notice" + (f.state === "missing" ? " info" : ""), text: t("log." + f.state) }));
                return;
            }
            var pre = h("pre", { class: "file", text: f.text || t("log.empty") });
            file.appendChild(pre);
            if (f.size > 65536) file.appendChild(h("div", { class: "hint", text: t("log.tail") }));
            pre.scrollTop = pre.scrollHeight;  // newest lines at the bottom
        }, function (e) {
            if (e.conflict) reloadCrontab(job.user).then(render);
            failed(e);
        });
    }

    // Send one change; the answer is the crontab as it is now
    function change(user, data) {
        data.user = user;
        data.version = state.crontabs[user] ? state.crontabs[user].version : "";
        return api("/api/crontab", data).then(function (c) {
            state.crontabs[user] = c;
            state.users.forEach(function (u) { if (u.name === user) u.has_crontab = c.exists; });
            return c;
        }, function (e) {
            if (e.conflict) reloadCrontab(user).then(render);
            throw e;
        });
    }

    function toggle(job, control) {
        control.disabled = true;
        change(job.user, { op: "toggle", index: job.index, enabled: !job.enabled }).then(function () {
            render();
            toast(job.enabled ? t("task.disabled") : t("task.enabled"));
        }, function (e) { control.disabled = false; failed(e); });
    }

    // Run once at the next full minute (a one-shot line, see app/runner.py)
    function runNow(job, control) {
        control.disabled = true;
        api("/api/run", { user: job.user, index: job.index, version: state.crontabs[job.user].version }).then(function (c) {
            state.crontabs[job.user] = c;
            render();
            toast(t("run.started"));
        }, function (e) {
            control.disabled = false;
            if (e.conflict) reloadCrontab(job.user).then(render);
            failed(e);
        });
    }

    // While a run is pending or going, look again every 10 seconds
    var refreshTimer;
    function refreshLater(job) {
        clearTimeout(refreshTimer);
        if (!job || outcome(job) !== "running") return;
        var sel = state.sel, tab = state.tab;
        refreshTimer = setTimeout(function () {
            if (document.querySelector(".mask") || !same(sel, state.sel)) return refreshLater(jobOf(state.sel));
            reloadCrontab(sel.user).then(function () {
                if (same(sel, state.sel) && state.tab === tab) render();
            }, function () {});
        }, 10000);
    }

    function remove(job) {
        confirmDialog(t("task.delete_q"), [h("p", { text: t("task.delete_text", jobTitle(job), job.user) })], t("delete"), function () {
            return change(job.user, { op: "delete", index: job.index }).then(function () {
                select({ kind: "user", user: job.user });
                toast(t("task.deleted"));
            });
        });
    }

    // --- dialogs ----------------------------------------------------------------

    function dialog(title, body, buttons, small) {
        var previous = document.activeElement;
        var close = function () { mask.remove(); document.removeEventListener("keydown", onKey); if (previous) previous.focus(); };
        var onKey = function (e) { if (e.key === "Escape") close(); };
        var box = h("div", { class: "dialog" + (small ? " small" : ""), role: "dialog", "aria-modal": "true", "aria-label": title },
            h("header", null, h("span", { text: title }), h("button", { type: "button", "aria-label": t("close"), onclick: close }, svg("close"))),
            h("div", { class: "body" }, body),
            h("footer", null, buttons(close)));
        var mask = h("div", { class: "mask", onmousedown: function (e) { if (e.target === mask) close(); } }, box);
        document.body.appendChild(mask);
        document.addEventListener("keydown", onKey);
        var first = box.querySelector(".body input, .body textarea, .body select, footer .blue, footer .red");
        if (first) first.focus();
        return close;
    }

    function confirmDialog(title, body, label, action) {
        dialog(title, body, function (close) {
            var ok = button(label, function () {
                ok.disabled = true;
                action().then(close, function (e) { ok.disabled = false; failed(e); });
            }, "red");
            return [button(t("cancel"), close), ok];
        }, true);
    }

    // --- editor -----------------------------------------------------------------

    // "every n minutes" only where the gap stays n across the full hour
    var MINUTE_STEPS = [1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30];
    var MODES = ["minutes", "hourly", "daily", "weekly", "monthly", "boot", "custom"];

    // The form fields for a schedule expression; "custom" if none fits
    function modeOf(expr) {
        var s = { mode: "custom", expr: expr, every: 10, hours: 1, minute: 0, time: "03:00", days: [1], dom: 1 };
        if (expr === "@reboot") { s.mode = "boot"; return s; }
        var p = expr.split(" "), num = /^\d{1,2}$/;
        if (p.length !== 5) return s;
        var pad = function (n) { return ("0" + n).slice(-2); };
        var rest = p.slice(2).join(" ");
        var m;
        if (p[1] === "*" && rest === "* * *" && (m = /^\*\/(\d{1,2})$/.exec(p[0])) && MINUTE_STEPS.indexOf(+m[1]) >= 0) {
            s.mode = "minutes"; s.every = +m[1];
        } else if (expr === "* * * * *") { s.mode = "minutes"; s.every = 1; }
        else if (num.test(p[0]) && rest === "* * *" && (p[1] === "*" || (m = /^\*\/(\d{1,2})$/.exec(p[1])))) {
            s.mode = "hourly"; s.minute = +p[0]; s.hours = m ? +m[1] : 1;
        } else if (num.test(p[0]) && num.test(p[1])) {
            s.time = pad(p[1]) + ":" + pad(p[0]);
            if (rest === "* * *") s.mode = "daily";
            else if (p[2] === "*" && p[3] === "*" && /^[0-7](,[0-7])*$/.test(p[4])) {
                s.mode = "weekly";
                s.days = p[4].split(",").map(function (d) { return +d % 7; });
            } else if (num.test(p[2]) && p[3] === "*" && p[4] === "*") { s.mode = "monthly"; s.dom = +p[2]; }
        }
        return s;
    }

    function exprOf(s) {
        var tm = (s.time || "00:00").split(":"), hh = +tm[0], mm = +tm[1];
        switch (s.mode) {
            case "minutes": return s.every === 1 ? "* * * * *" : "*/" + s.every + " * * * *";
            case "hourly": return s.minute + (s.hours > 1 ? " */" + s.hours : " *") + " * * *";
            case "daily": return mm + " " + hh + " * * *";
            case "weekly":
                var days = s.days.slice().sort(function (a, b) { return a - b; });
                return mm + " " + hh + " * * " + (days.length ? days.join(",") : "*");
            case "monthly": return mm + " " + hh + " " + s.dom + " * *";
            case "boot": return "@reboot";
            default: return (s.expr || "").trim();
        }
    }

    function userSelect(value, onchange) {
        var sel = h("select", { class: "input", onchange: function () { onchange(sel.value); } },
            state.users.map(function (u) { return h("option", { value: u.name, text: u.name }); }));
        sel.value = value;
        return sel;
    }

    // job: edit it; job + copy: a new task prefilled from it (disabled, so
    // that it does not run twice by accident); no job: a new task
    function editor(job, forUser, copy) {
        var creating = !job || !!copy;
        var s = modeOf(job ? job.schedule : "0 3 * * *");
        // New tasks: the selected crontab, else the one signed in, else the
        // first NAS user; root only if chosen on purpose
        var named = function (n) { return state.users.some(function (u) { return u.name === n; }); };
        var firstUser = (state.users.filter(function (u) { return u.name !== "root"; })[0] || { name: "root" }).name;
        var targetUser = job ? job.user : forUser || (named(state.user) ? state.user : firstUser);
        var enabled = copy ? false : job ? job.enabled : true;
        var monitor = state.runner && (job && !copy ? job.monitored : true);
        var nameValue = job ? job.name || "" : "";
        if (copy) nameValue = t("ed.copy_name", job.name || jobTitle(job)).slice(0, 200);

        var name = h("input", { class: "input", id: "f-name", value: nameValue, maxlength: "200", placeholder: t("ed.name_ph") });
        var command = h("textarea", { class: "input", id: "f-cmd", spellcheck: "false", rows: "3",
                                      placeholder: "/volume1/docker/scripts/backup.sh >> /volume1/docker/scripts/backup.log 2>&1" });
        command.value = job ? job.command : "";
        var logfile = h("input", { class: "input mono", id: "f-log", spellcheck: "false", value: job ? job.logfile || "" : "",
                                   placeholder: "/volume1/…/task.log" });
        var user = creating ? userSelect(targetUser, function (v) { targetUser = v; userHint(); }) :
            h("input", { class: "input", value: job.user, disabled: true });
        user.id = "f-user";
        var hint = h("div", { class: "hint" });
        function userHint() { hint.textContent = targetUser === "root" ? t("ed.runs_as_root") : t("ed.runs_as", targetUser); }
        userHint();
        var sw = h("button", { class: "switch", type: "button", role: "switch", "aria-checked": String(enabled), id: "f-on",
                               onclick: function () { enabled = !enabled; sw.setAttribute("aria-checked", String(enabled)); } });
        var mon = h("button", { class: "switch", type: "button", role: "switch", "aria-checked": String(monitor), id: "f-mon",
                                disabled: !state.runner,
                                onclick: function () { monitor = !monitor; mon.setAttribute("aria-checked", String(monitor)); } });

        var seg = h("div", { class: "seg", role: "group", "aria-label": t("ed.mode_group") });
        var modeBox = h("div");
        var preview = h("div", { class: "preview", "aria-live": "polite" });
        var cmdWarn = h("div", { class: "warn" });

        function drawSeg() {
            clear(seg);
            MODES.forEach(function (m) {
                seg.appendChild(h("button", { type: "button", "aria-pressed": String(s.mode === m), text: t("mode." + m),
                                              onclick: function () {
                                                  if (m === "custom") s.expr = exprOf(s);
                                                  s.mode = m; drawSeg(); drawMode(); update();
                                              } }));
            });
        }
        function numberInput(value, min, max, set, label) {
            var el = h("input", { class: "input", type: "number", min: String(min), max: String(max), value: String(value),
                                  "aria-label": label, oninput: function () {
                                      var v = parseInt(el.value, 10);
                                      if (v >= min && v <= max) { set(v); update(); }
                                  } });
            return el;
        }
        function timeInput() {
            var el = h("input", { class: "input", type: "time", value: s.time, "aria-label": t("ed.time"),
                                  oninput: function () { if (el.value) { s.time = el.value; update(); } } });
            return el;
        }
        function drawMode() {
            clear(modeBox);
            if (s.mode === "minutes") {
                var steps = h("select", { class: "input", "aria-label": t("ed.minute"), onchange: function () { s.every = +steps.value; update(); } },
                    MINUTE_STEPS.map(function (n) { return h("option", { value: String(n), text: n === 1 ? t("ed.every_minute") : t("ed.every_minutes", n) }); }));
                if (MINUTE_STEPS.indexOf(s.every) < 0) s.every = 10;
                steps.value = String(s.every);
                modeBox.appendChild(steps);
            } else if (s.mode === "hourly") {
                var every = h("select", { class: "input auto", "aria-label": t("ed.hours"), onchange: function () { s.hours = +every.value; update(); } },
                    [1, 2, 3, 4, 6, 8, 12].map(function (n) { return h("option", { value: String(n), text: n === 1 ? t("ed.every_hour") : t("ed.every_hours", n) }); }));
                every.value = String(s.hours);
                modeBox.appendChild(h("div", { class: "row" }, every, h("span", { class: "fixed", text: t("ed.at_minute") }),
                    numberInput(s.minute, 0, 59, function (v) { s.minute = v; }, t("ed.minute"))));
            } else if (s.mode === "daily") {
                modeBox.appendChild(h("div", { class: "row" }, h("span", { class: "fixed", text: t("ed.daily_at") }), timeInput()));
            } else if (s.mode === "weekly") {
                var names = t("ed.days_short");
                modeBox.appendChild(h("div", { class: "days", role: "group", "aria-label": t("ed.days") }, [1, 2, 3, 4, 5, 6, 0].map(function (d) {
                    var box = h("input", { type: "checkbox", checked: s.days.indexOf(d) >= 0, onchange: function () {
                        s.days = s.days.filter(function (x) { return x !== d; });
                        if (box.checked) s.days.push(d);
                        update();
                    } });
                    return h("label", null, box, names[d]);
                })));
                modeBox.appendChild(h("div", { class: "row" }, h("span", { class: "fixed", text: t("ed.at") }), timeInput()));
            } else if (s.mode === "monthly") {
                modeBox.appendChild(h("div", { class: "row" }, h("span", { class: "fixed", text: t("ed.on") }),
                    numberInput(s.dom, 1, 31, function (v) { s.dom = v; }, t("ed.dom")),
                    h("span", { class: "fixed", text: t("ed.dom_at") }), timeInput()));
                if (s.dom > 28) modeBox.appendChild(h("div", { class: "hint", text: t("ed.dom_hint") }));
            } else if (s.mode === "boot") {
                modeBox.appendChild(h("div", { class: "hint", text: t("ed.boot_hint") }));
            } else {
                var expr = h("input", { class: "input mono", value: s.expr, spellcheck: "false", "aria-label": t("ed.custom_label"),
                                        oninput: function () { s.expr = expr.value; update(); } });
                modeBox.appendChild(expr);
                var parts = t("ed.custom_hint").split(/(\{\d\})/);
                var codes = ["*/15 8-18 * * 1-5", "@daily", "@hourly", "@reboot"];
                modeBox.appendChild(h("div", { class: "hint" }, parts.map(function (p) {
                    var m = /^\{(\d)\}$/.exec(p);
                    return m ? h("code", { text: codes[+m[1]] }) : p;
                })));
            }
        }

        var timer, seq = 0;
        function update() {
            clearTimeout(timer);
            timer = setTimeout(function () {
                var mine = ++seq;
                if (s.mode === "weekly" && !s.days.length) return showPreview({ valid: false, error: t("ed.pick_day") });
                api("/api/preview", { schedule: exprOf(s), command: command.value }).then(function (p) {
                    if (mine === seq) showPreview(p);
                }, function () {});
            }, 150);
        }
        function showPreview(p) {
            clear(preview);
            preview.className = "preview" + (p.valid ? "" : " bad");
            if (!p.valid) { preview.appendChild(h("div", { text: p.error })); return; }
            preview.appendChild(h("div", { class: "what" }, p.description || t("custom"), h("code", { text: p.schedule })));
            if (p.next.length) {
                preview.appendChild(h("div", { text: t("ed.next", state.timezone) }));
                preview.appendChild(h("ol", null, p.next.map(function (n) { return h("li", { text: fmt(n, true) }); })));
            }
            cmdWarn.textContent = (p.warnings || []).join(" ");
        }
        command.addEventListener("input", update);
        drawSeg();
        drawMode();
        update();

        var body = [
            h("div", { class: "field" }, h("label", { for: "f-name", text: t("ed.name") }), name),
            h("div", { class: "row" },
                h("div", { class: "field" }, h("label", { for: "f-user", text: t("ed.user") }), user, hint),
                h("div", { class: "field fixed" }, h("label", { for: "f-on", text: t("ed.enabled") }), sw)),
            h("div", { class: "field" }, h("div", { class: "label", text: t("ed.schedule") }), seg, modeBox, preview),
            h("div", { class: "field" }, h("label", { for: "f-cmd", text: t("ed.command") }), command,
              h("div", { class: "hint", text: t("ed.command_hint") }), cmdWarn),
            h("div", { class: "field" }, h("div", { class: "row" }, mon, h("label", { for: "f-mon", text: t("ed.monitor") })),
              h("div", { class: "hint", text: state.runner ? t("ed.monitor_hint") : t("ed.monitor_unavailable") })),
            h("div", { class: "field" }, h("label", { for: "f-log", text: t("ed.logfile") }), logfile,
              h("div", { class: "hint", text: t("ed.logfile_hint") }))
        ];
        dialog(copy ? t("ed.copy") : creating ? t("ed.create") : t("ed.edit"), body, function (close) {
            var save = button(creating ? t("create") : t("save"), function () {
                if (s.mode === "weekly" && !s.days.length) return toast(t("ed.pick_day"), true);
                var jobData = { name: name.value, schedule: exprOf(s), command: command.value, enabled: enabled, monitor: monitor };
                var data = creating ? { op: "create", job: jobData } : { op: "update", index: job.index, job: jobData };
                data.logfile = logfile.value.trim();
                save.disabled = true;
                change(targetUser, data).then(function (c) {
                    close();
                    // the server names the job's line: a name added or removed moves it
                    select({ kind: "task", user: targetUser, index: c.selected });
                    toast(creating ? t("task.created") : t("task.saved"));
                }, function (e) {
                    save.disabled = false;
                    failed(e);
                    if (e.conflict) close();
                });
            }, "blue");
            return [button(t("cancel"), close), save];
        });
    }

    // --- system tasks, log, settings, info ----------------------------------------

    function systemView() {
        notice("info", t("sys.hint"));
        var list = card(t("sys.title"));
        list.appendChild(h("div", { class: "empty", text: t("loading") }));
        api("/api/system").then(function (r) {
            clear(list).appendChild(h("div", { class: "card-title", text: t("sys.title") }));
            if (!r.jobs.length) return list.appendChild(h("div", { class: "empty", text: t("sys.none") }));
            list.classList.add("scroll");
            list.appendChild(h("table", { class: "table" },
                h("thead", null, h("tr", null, h("th", { text: t("col.file") }), h("th", { text: t("col.command") }),
                  h("th", { text: t("col.user") }), h("th", { text: t("col.schedule") }), h("th", { text: t("col.next") }))),
                h("tbody", null, r.jobs.map(function (j) {
                    return h("tr", null,
                        h("td", null, h("code", { class: "muted", text: j.file })),
                        h("td", null, j.name ? h("div", { class: "name", text: j.name }) : null, h("code", { class: "cmd", title: j.command, text: j.command })),
                        h("td", { text: j.user }),
                        h("td", null, h("div", { text: j.description || t("custom") }), h("code", { class: "muted", text: j.schedule })),
                        h("td", { class: "when", text: fmt(j.next[0]) }));
                }))));
        }, failed);
    }

    var historyUser = "";
    function historyView() {
        if (!state.log) { notice("", t("log.no_cron_log")); return; }
        notice("info", t("hist.hint"));
        var filter = h("select", { class: "input auto", "aria-label": t("hist.user"),
                                   onchange: function () { historyUser = filter.value; render(); } },
            h("option", { value: "", text: t("hist.all") }),
            state.users.map(function (u) { return h("option", { value: u.name, text: u.name }); }));
        filter.value = historyUser;
        var list = card(t("hist.title"), [filter, button(t("reload"), function () { render(); }, "small")]);
        var loading = h("div", { class: "empty", text: t("loading") });
        list.appendChild(loading);
        api("/api/log?" + q({ user: historyUser })).then(function (r) {
            if (!r.runs.length) { loading.textContent = t("hist.none"); return; }
            // Names of the tasks, matched as cron logs the command
            var names = {};
            crontabUsers().forEach(function (u) {
                state.crontabs[u].jobs.forEach(function (j) { if (j.name) j.logged.forEach(function (l) { names[u + "\n" + l] = { name: j.name, index: j.index }; }); });
            });
            list.classList.add("scroll");
            list.replaceChild(h("table", { class: "table" },
                h("thead", null, h("tr", null, h("th", { text: t("col.time") }), h("th", { text: t("col.user") }), h("th", { text: t("col.task") }))),
                h("tbody", null, r.runs.map(function (run) {
                    var n = names[run.user + "\n" + run.command];
                    return h("tr", n ? { class: "link", onclick: function () { select({ kind: "task", user: run.user, index: n.index }, "log"); } } : null,
                        h("td", { class: "when", text: fmt(run.time, true) }), h("td", { text: run.user }),
                        h("td", null, n ? h("div", { class: "name", text: n.name }) : null, h("code", { class: "cmd", title: run.command, text: run.command })));
                }))), loading);
        }, failed);
    }
    function settingsView() {
        var pw = card(t("set.password"));
        var field = function (id, label, auto) {
            return h("div", { class: "field" }, h("label", { for: id, text: label }),
                h("input", { class: "input", id: id, type: "password", autocomplete: auto }));
        };
        var error = h("div", { class: "form-error", role: "alert" });
        var submit = h("button", { class: "btn blue", type: "submit", text: t("set.change") });
        var form = h("form", { class: "form" },
            h("input", { type: "text", autocomplete: "username", value: state.adminUser, hidden: true, "aria-hidden": "true" }),
            field("pw-current", t("set.current"), "current-password"),
            field("pw-new", t("set.new"), "new-password"),
            field("pw-repeat", t("set.repeat"), "new-password"),
            error, submit);
        pw.appendChild(h("p", { class: "muted lead", text: t("set.password_hint", state.adminUser) }));
        pw.appendChild(form);
        form.addEventListener("submit", function (e) {
            e.preventDefault();
            var value = function (id) { return document.getElementById(id).value; };
            error.textContent = "";
            if (value("pw-new").length < state.minPassword) { error.textContent = t("set.short", state.minPassword); return; }
            if (value("pw-new") !== value("pw-repeat")) { error.textContent = t("set.mismatch"); return; }
            submit.disabled = true;
            api("/auth/password", { current: value("pw-current"), new: value("pw-new") }).then(function () {
                submit.disabled = false;
                form.reset();
                toast(t("set.changed"));
            }, function (err) { submit.disabled = false; error.textContent = err.message; });
        });
        card(t("set.session")).appendChild(info([
            [t("set.signed_in"), state.user],
            [t("set.method"), state.appUser ? t("set.method_app") : t("set.method_nas")],
            [t("set.language"), t("set.language_value")],
            [t("set.timezone"), state.timezone]
        ]));
    }

    function aboutView() {
        card().appendChild(h("div", { class: "about" },
            h("img", { src: "/web/icon.svg", alt: "" }),
            h("h2", { text: t("about.name") }),
            h("p", { text: t("about.version", state.version) }),
            h("p", { text: t("about.what") }),
            h("p", { text: t("about.copyright") }),
            h("p", { text: t("about.license") })));
    }

    // --- top bar and sidebar buttons ----------------------------------------------

    document.getElementById("logout").addEventListener("click", function (e) {
        e.preventDefault();
        fetch("/auth/logout", { method: "POST" }).then(function () { location.reload(); });
    });
    var searchInput = document.getElementById("search");
    searchInput.addEventListener("input", function () { search = searchInput.value.trim(); drawTree(); });
    document.getElementById("add").addEventListener("click", function () {
        editor(null, state.sel.user);
    });
    document.getElementById("remove").addEventListener("click", function () {
        var job = jobOf(state.sel);
        if (job && !job.managed) remove(job); else toast(t("task.select"));
    });

    start();
})();
