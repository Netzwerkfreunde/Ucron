"""
Texts the server sends: error messages and the words of schedule.describe().

German and English. The language comes from the browser (Accept-Language,
"de…" gives German, everything else English) unless UCRON_LANG fixes it.
The texts of the page itself are in web/app.js and web/login.js.

Errors carry a key and parameters (see Message); the server turns them into
text in the language of the request. Nothing here is global per request:
the server is threaded, so the language is always passed along.
"""
import os

LANGS = ("de", "en")

MESSAGES = {
    "de": {
        # schedule.py
        "field.minute": "Minute", "field.hour": "Stunde", "field.dom": "Tag im Monat",
        "field.month": "Monat", "field.dow": "Wochentag",
        "sched.empty": "Kein Zeitplan angegeben.",
        "sched.not_number": "{field}: „{text}“ ist keine Zahl.",
        "sched.range": "{field}: {value} liegt nicht zwischen {low} und {high}.",
        "sched.empty_item": "{field}: leerer Eintrag in der Liste.",
        "sched.bad_step": "{field}: Schrittweite „{step}“ ist ungültig.",
        "sched.backwards": "{field}: Bereich {text} läuft rückwärts.",
        "sched.single_step": "{field}: „{text}“ lehnt cron ab, gemeint ist wohl „{hint}“.",
        "sched.unknown_special": "„{text}“ kennt cron nicht.",
        "sched.five_fields": "Ein Zeitplan hat fünf Felder: Minute Stunde Tag Monat Wochentag.",
        # crontab.py
        "job.no_command": "Der Befehl fehlt.",
        "job.gone": "Diese Aufgabe gibt es nicht mehr. Bitte neu laden.",
        "job.invalid_line": "Die Zeile wäre für cron ungültig.",
        "job.bad_request": "Ungültige Anfrage.",
        "job.newline": "{field}: Zeilenumbrüche sind nicht erlaubt.",
        "job.too_long": "Der Befehl ist zu lang (höchstens {max} Byte). Lege ihn in ein Skript.",
        "job.name_too_long": "Der Name ist zu lang (höchstens {max} Zeichen).",
        "job.name_prefix": "Der Name darf nicht mit „ucron:“ beginnen.",
        "job.ugos_power": "UGOS löscht in der Crontab von root jede Zeile mit /sbin/shutdown oder "
                          "/sbin/TimedShutdown. Zeitgesteuertes Ausschalten bitte in der Systemsteuerung "
                          "von UGOS einstellen.",
        "job.ugos_managed": "Diese Aufgabe verwaltet UGOS selbst (zeitgesteuertes Ein-/Ausschalten). "
                            "Ändere sie in der Systemsteuerung.",
        "job.unknown_op": "Unbekannte Aktion.",
        "job.logfile": "Die Protokolldatei muss ein absoluter Pfad sein.",
        "run.not_monitored": "„Jetzt ausführen“ geht nur mit eingeschalteter Ergebnisüberwachung.",
        "run.unavailable": "Der Runner-Ordner ist nicht eingebunden (/var/lib/ucron in docker-compose.yml).",
        "label.schedule": "Zeitplan", "label.command": "Befehl", "label.name": "Name",
        "label.logfile": "Protokolldatei",
        "user.unknown": "Diesen NAS-Benutzer gibt es nicht.",
        "crontab.too_big": "Die Crontab ist zu groß, um sie hier zu bearbeiten.",
        "crontab.changed": "Die Crontab wurde inzwischen geändert. Bitte neu laden.",
        "backup.unknown": "Diese Sicherung gibt es nicht.",
        "warn.percent": "cron liest ein % als Zeilenumbruch; für ein echtes % schreibe \\%.",
        # server.py
        "http.not_signed_in": "Nicht angemeldet.",
        "http.not_found": "Nicht gefunden.",
        "http.foreign": "Fremde Herkunft.",
        "http.too_big": "Anfrage zu groß.",
        "http.json": "JSON erwartet.",
        "http.no_write": "Keine Schreibrechte für die Crontab. Siehe Container-Protokoll.",
        "pw.wrong": "Das bisherige Passwort stimmt nicht.",
        "pw.short": "Das neue Passwort braucht mindestens {min} Zeichen.",
        "pw.too_many": "Zu viele Versuche. Versuche es in 5 Minuten noch einmal.",
        # describe()
        "d.reboot": "Beim Systemstart",
        "d.every_minute": "jede Minute",
        "d.every_minute_in": "jede Minute {hours}",
        "d.every_n_minutes": "alle {n} Minuten",
        "d.every_n_minutes_from": "alle {n} Minuten ab :{first:02d}",
        "d.every_n_minutes_in": "alle {n} Minuten {hours}",
        "d.hourly_at": "stündlich um {minutes}",
        "d.every_n_hours": "alle {n} Stunden um :{minute:02d}",
        "d.at": "um {times}",
        "d.daily_at": "Täglich um {times}",
        "d.hours_range": "von {a:02d}:00 bis {b:02d}:59",
        "d.hours_list": "in den Stunden {list} Uhr",
        "d.mon_fri": "Montag bis Freitag",
        "d.weekend": "am Wochenende",
        "d.every_nth_day": "jeden {n}. Tag des Monats ab dem 1.",
        "d.on_days": "an den Tagen {list}",
        "d.on_dom": "am {list}",
        "d.monthly_on": "monatlich am {list}",
        "d.or": "{a} oder {b}",
        "d.in_months": "im {list}",
        "d.and": " und ", "d.to": " bis ",
        "d.days": ("Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"),
        "d.days_adverb": ("sonntags", "montags", "dienstags", "mittwochs", "donnerstags", "freitags", "samstags"),
        "d.months": ("Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September",
                     "Oktober", "November", "Dezember"),
        "d.ordinal": "{n}.",
    },
    "en": {
        "field.minute": "Minute", "field.hour": "Hour", "field.dom": "Day of month",
        "field.month": "Month", "field.dow": "Day of week",
        "sched.empty": "No schedule given.",
        "sched.not_number": "{field}: “{text}” is not a number.",
        "sched.range": "{field}: {value} is not between {low} and {high}.",
        "sched.empty_item": "{field}: empty item in the list.",
        "sched.bad_step": "{field}: step “{step}” is not valid.",
        "sched.backwards": "{field}: range {text} runs backwards.",
        "sched.single_step": "{field}: cron rejects “{text}”; you probably mean “{hint}”.",
        "sched.unknown_special": "cron does not know “{text}”.",
        "sched.five_fields": "A schedule has five fields: minute hour day month weekday.",
        "job.no_command": "The command is missing.",
        "job.gone": "This task no longer exists. Please reload.",
        "job.invalid_line": "cron would reject this line.",
        "job.bad_request": "Invalid request.",
        "job.newline": "{field}: line breaks are not allowed.",
        "job.too_long": "The command is too long (at most {max} bytes). Put it into a script.",
        "job.name_too_long": "The name is too long (at most {max} characters).",
        "job.name_prefix": "The name must not start with “ucron:”.",
        "job.ugos_power": "UGOS deletes every line with /sbin/shutdown or /sbin/TimedShutdown from root's "
                          "crontab. Set up a scheduled power-off in the UGOS control panel instead.",
        "job.ugos_managed": "UGOS manages this task itself (scheduled power on/off). Change it in the "
                            "control panel.",
        "job.unknown_op": "Unknown action.",
        "job.logfile": "The log file must be an absolute path.",
        "run.not_monitored": "“Run now” needs result monitoring switched on.",
        "run.unavailable": "The runner folder is not mounted (/var/lib/ucron in docker-compose.yml).",
        "label.schedule": "Schedule", "label.command": "Command", "label.name": "Name",
        "label.logfile": "Log file",
        "user.unknown": "There is no such NAS user.",
        "crontab.too_big": "This crontab is too big to edit here.",
        "crontab.changed": "The crontab was changed in the meantime. Please reload.",
        "backup.unknown": "There is no such backup.",
        "warn.percent": "cron reads a % as a line break; write \\% for a real %.",
        "http.not_signed_in": "Not signed in.",
        "http.not_found": "Not found.",
        "http.foreign": "Foreign origin.",
        "http.too_big": "Request too large.",
        "http.json": "JSON expected.",
        "http.no_write": "No permission to write the crontab. See the container log.",
        "pw.wrong": "The current password is not correct.",
        "pw.short": "The new password needs at least {min} characters.",
        "pw.too_many": "Too many attempts. Try again in 5 minutes.",
        "d.reboot": "At system start",
        "d.every_minute": "every minute",
        "d.every_minute_in": "every minute {hours}",
        "d.every_n_minutes": "every {n} minutes",
        "d.every_n_minutes_from": "every {n} minutes from :{first:02d}",
        "d.every_n_minutes_in": "every {n} minutes {hours}",
        "d.hourly_at": "hourly at {minutes}",
        "d.every_n_hours": "every {n} hours at :{minute:02d}",
        "d.at": "at {times}",
        "d.daily_at": "Daily at {times}",
        "d.hours_range": "from {a:02d}:00 to {b:02d}:59",
        "d.hours_list": "in the hours {list}",
        "d.mon_fri": "Monday to Friday",
        "d.weekend": "on weekends",
        "d.every_nth_day": "every {n} days of the month from the 1st",
        "d.on_days": "on days {list}",
        "d.on_dom": "on the {list}",
        "d.monthly_on": "monthly on the {list}",
        "d.or": "{a} or {b}",
        "d.in_months": "in {list}",
        "d.and": " and ", "d.to": " to ",
        "d.days": ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"),
        "d.days_adverb": ("Sundays", "Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays"),
        "d.months": ("January", "February", "March", "April", "May", "June", "July", "August", "September",
                     "October", "November", "December"),
        "d.ordinal": "{n}{suffix}",
    },
}


class Message(Exception):
    """An error for the user: a key of MESSAGES plus its parameters.

    Parameters that are themselves keys (e.g. a field name) are given as
    Key("field.minute") and translated as well.
    """

    def __init__(self, key, **params):
        super().__init__(key)
        self.key = key
        self.params = params

    def text(self, lang):
        return t(lang, self.key, **self.params)


class Key(str):
    """A parameter of a Message that is a key itself."""


def t(lang, key, **params):
    table = MESSAGES.get(lang) or MESSAGES["en"]
    text = table.get(key, MESSAGES["en"].get(key, key))
    if isinstance(text, tuple):
        return text
    params = {k: (t(lang, v) if isinstance(v, Key) else v) for k, v in params.items()}
    return text.format(**params) if params else text


def ordinal(lang, n):
    if lang == "de":
        return "%d." % n
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return "%d%s" % (n, suffix)


def pick(accept_language):
    """The language for a request: UCRON_LANG, else the browser's first choice."""
    fixed = (os.environ.get("UCRON_LANG") or "").lower()[:2]
    if fixed in LANGS:
        return fixed
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()
        if code:
            return "de" if code.startswith("de") else "en"
    return "en"
