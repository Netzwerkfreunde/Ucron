// Sign-in page; on first start the page that sets the app password.
// The flow is the one of iCloud Sync for UGREEN: NAS account (with 2FA code
// if the account has one) or the app password of the administrator.
// Texts: texts.js, in the language the server names in /auth/state.
(function () {
    "use strict";
    var L = window.UcronTexts, t = L.t;
    var form = document.getElementById("form"), error = document.getElementById("error");
    var button = form.querySelector("button[type=submit]"), change = document.getElementById("switch");
    var field = function (id) { return document.getElementById(id); };
    // nas: NAS account; otp: its 2FA code; app: app password; setup: first start
    var mode = "app", nas = false, ticket = "", min = 10;
    var URLS = { nas: "/auth/nas", otp: "/auth/otp", app: "/auth/login", setup: "/auth/setup" };

    function translate() {
        document.title = t("login.title");
        form.querySelectorAll("[data-t]").forEach(function (el) { el.textContent = t(el.dataset.t); });
    }

    fetch("/auth/state").then(function (r) { return r.json(); }).then(function (state) {
        L.setLang(state.lang);
        translate();
        nas = state.nas;
        min = state.min_password;
        form.hidden = false;
        enter(state.setup ? "setup" : nas ? "nas" : "app");
    }).catch(function () {
        L.setLang((navigator.language || "").slice(0, 2));
        translate();
        form.hidden = false;
        show("failed");
    });

    function enter(next) {
        mode = next;
        error.textContent = "";
        field("intro").textContent = { setup: t("login.intro_setup"), nas: t("login.intro_nas"),
                                       otp: t("login.intro_otp"), app: nas ? t("login.intro_app") : "" }[mode];
        form.querySelectorAll("[data-mode]").forEach(function (d) {
            d.hidden = d.dataset.mode.split(" ").indexOf(mode) < 0;
        });
        form.querySelector("label[for=code]").textContent = mode === "otp" ? t("login.otp") : t("login.code");
        field("code").value = "";
        field("code").autocomplete = mode === "otp" ? "one-time-code" : "off";
        field("code").inputMode = mode === "otp" ? "numeric" : "text";
        field("password").autocomplete = mode === "setup" ? "new-password" : "current-password";
        button.textContent = mode === "setup" ? t("login.submit_setup") : t("login.submit");
        change.hidden = !nas || mode === "setup";
        change.textContent = { nas: t("login.to_app"), app: t("login.to_nas"), otp: t("login.back") }[mode] || "";
        field({ nas: "username", app: "password" }[mode] || "code").focus();
    }

    change.addEventListener("click", function () {
        field("password").value = "";
        enter(mode === "nas" ? "app" : "nas");
    });

    form.addEventListener("submit", function (e) {
        e.preventDefault();
        error.textContent = "";
        var password = field("password").value, data = new URLSearchParams();
        if (mode === "setup" && password.length < min) return show("password_too_short");
        if (mode === "setup" && password !== field("repeat").value) return show("mismatch");
        if (mode === "nas") data.set("username", field("username").value);
        if (mode === "otp") data.set("ticket", ticket); else data.set("password", password);
        if (mode === "otp" || mode === "setup") data.set("code", field("code").value);
        button.disabled = true;
        fetch(URLS[mode], { method: "POST", body: data })
            .then(function (r) { return r.json(); })
            .then(function (r) {
                if (r.success || r.error === "already_set_up") return location.reload();
                button.disabled = false;
                if (r.error === "otp") {
                    ticket = r.ticket;
                    field("password").value = "";
                    return enter("otp");
                }
                if (r.error === "otp_expired") enter("nas");
                show(r.error);
            })
            .catch(function () { button.disabled = false; show("failed"); });
    });

    // Error keys come from the server (ugos.py, server.py) or from above
    function show(key) {
        var text = t("login." + key);
        error.textContent = text === "login." + key ? t("login.failed") : text.replace("{0}", min);
    }
})();
