"""
Cron schedules as Debian's cron (vixie cron 3.0pl1, the one on UGOS) reads them.

- parse():     checks a schedule ("*/10 * * * *" or "@daily") and returns a
               Schedule, or raises ScheduleError (key + parameters, see i18n)
- next_runs(): the next times the schedule fires, in the NAS's time zone
- describe():  the schedule in words, German or English,
               e.g. "Täglich um 03:00" / "Daily at 03:00"

The parser accepts what Debian's cron accepts, nothing more: whatever it
accepts, cron runs as next_runs() says. A step on a single number ("5/10"),
which other cron versions read, is refused with a hint; Debian's cron rejects
it too, and with it the whole crontab (checked with cron 3.0pl1-162).
"""
import datetime
import re

from i18n import Key, Message, ordinal, t

# Field order of a crontab line and the range of each field
FIELDS = (
    ("minute", 0, 59),
    ("hour", 0, 23),
    ("dom", 1, 31),
    ("month", 1, 12),
    ("dow", 0, 7),  # 0 and 7 are both Sunday
)

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
NAMES = {"month": {n: i + 1 for i, n in enumerate(MONTHS)}, "dow": {n: i for i, n in enumerate(DAYS)}}

# The @-keywords of Debian cron and what they stand for
SPECIAL = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}
REBOOT = "@reboot"

class ScheduleError(Message, ValueError):
    """The schedule is not valid; Message.text(lang) is meant for the user."""


class Schedule:
    """A parsed schedule.

    `fields` maps every field name to the set of allowed values (Sunday is
    always 0). `dom_star`/`dow_star` follow cron's own rule: a field whose text
    starts with "*" counts as unrestricted when day of month and day of week
    are combined, even "*/2".
    """

    def __init__(self, text, fields=None, dom_star=True, dow_star=True, reboot=False, wildcard_time=False):
        self.text = text
        self.fields = fields or {}
        self.dom_star = dom_star
        self.dow_star = dow_star
        self.reboot = reboot
        # Minute or hour starts with "*": cron treats such jobs differently
        # when the clocks change (see next_runs)
        self.wildcard_time = wildcard_time

    def day_matches(self, day):
        """Whether the schedule fires on this date (time of day not checked)."""
        if day.month not in self.fields["month"]:
            return False
        dom = day.day in self.fields["dom"]
        dow = (day.isoweekday() % 7) in self.fields["dow"]
        # cron: both restricted -> either one is enough; otherwise both must
        # match, where the unrestricted one always does
        if not self.dom_star and not self.dow_star:
            return dom or dow
        return dom and dow


def _number(text, field):
    """One value of a field: a number or, for month and day of week, a name."""
    name, low, high = field
    key = text.lower()
    if key in NAMES.get(name, {}):
        return NAMES[name][key]
    if not re.fullmatch(r"\d{1,2}", text):
        raise ScheduleError("sched.not_number", field=Key("field." + name), text=text)
    value = int(text)
    if not low <= value <= high:
        raise ScheduleError("sched.range", field=Key("field." + name), value=value, low=low, high=high)
    return value


def _field(text, field):
    """All values a field allows, as a set."""
    name, low, high = field
    values = set()
    for part in text.split(","):
        if not part:
            raise ScheduleError("sched.empty_item", field=Key("field." + name))
        base, _, step = part.partition("/")
        if step:
            if not re.fullmatch(r"\d{1,2}", step) or int(step) == 0:
                raise ScheduleError("sched.bad_step", field=Key("field." + name), step=step)
            step = int(step)
        else:
            step = 1
        if base == "*":
            start, end = low, high
        elif "-" in base:
            a, _, b = base.partition("-")
            start, end = _number(a, field), _number(b, field)
            if start > end:
                raise ScheduleError("sched.backwards", field=Key("field." + name), text=base)
        else:
            start = end = _number(base, field)
            if "/" in part:
                # Debian's cron rejects "5/10" ("bad minute"); others read it
                raise ScheduleError("sched.single_step", field=Key("field." + name), text=part,
                                    hint="%s-%d/%d" % (base, high, step))
        values.update(range(start, end + 1, step))
    if name == "dow" and 7 in values:
        values.discard(7)
        values.add(0)
    return values


def parse(text):
    """Check a schedule and return a Schedule. Raises ScheduleError."""
    if not isinstance(text, str):
        raise ScheduleError("sched.empty")
    text = " ".join(text.split())
    if not text:
        raise ScheduleError("sched.empty")
    if text.startswith("@"):
        key = text.lower()
        if key == REBOOT:
            return Schedule(REBOOT, reboot=True)
        if key not in SPECIAL:
            raise ScheduleError("sched.unknown_special", text=text)
        inner = parse(SPECIAL[key])
        inner.text = key
        return inner
    parts = text.split(" ")
    if len(parts) != 5:
        raise ScheduleError("sched.five_fields")
    fields = {field[0]: _field(part, field) for part, field in zip(parts, FIELDS)}
    return Schedule(text, fields, dom_star=parts[2].startswith("*"), dow_star=parts[4].startswith("*"),
                    wildcard_time=parts[0].startswith("*") or parts[1].startswith("*"))


def next_runs(schedule, now, count=5, years=5):
    """The next `count` times after `now` (an aware datetime) as aware datetimes.

    Clock changes as Debian's cron handles them (man 8 cron): when the clocks
    go forward, a job at a fixed time in the skipped hour runs right after the
    change, a job with "*" in minute or hour does not run for the skipped
    times. When they go back, a fixed-time job runs once, a "*" job for both
    passes of the repeated hour.
    """
    if schedule.reboot:
        return []
    zone = now.tzinfo
    utc = datetime.timezone.utc
    out = []
    day = now.date()
    hours, minutes = sorted(schedule.fields["hour"]), sorted(schedule.fields["minute"])
    for _ in range(366 * years):
        if schedule.day_matches(day):
            today = []
            for hour in hours:
                for minute in minutes:
                    local = datetime.datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
                    moment = local.astimezone(utc)
                    if moment.astimezone(zone).replace(tzinfo=None) != local.replace(tzinfo=None):
                        # Does not exist: skipped by the clock change
                        if schedule.wildcard_time:
                            continue
                        moment = _after_gap(local, zone)
                    today.append(moment)
                    second = local.replace(fold=1).astimezone(utc)
                    if schedule.wildcard_time and second != moment:
                        today.append(second)  # the repeated hour, second pass
            for moment in sorted(set(today)):
                local = moment.astimezone(zone)
                if local > now:
                    out.append(local)
                    if len(out) == count:
                        return out
        day += datetime.timedelta(days=1)
    return out


def _after_gap(local, zone):
    """The first minute that exists after a wall time skipped by the clocks."""
    probe = local.replace(minute=0)
    while True:
        probe += datetime.timedelta(minutes=1)
        moment = probe.astimezone(datetime.timezone.utc)
        if moment.astimezone(zone).replace(tzinfo=None) == probe.replace(tzinfo=None):
            return moment


# --- in words ----------------------------------------------------------------

def _runs(values):
    """Sorted values as (start, end) runs of consecutive numbers."""
    runs = []
    for v in sorted(values):
        if runs and v == runs[-1][1] + 1:
            runs[-1][1] = v
        else:
            runs.append([v, v])
    return runs


def _join(lang, items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + t(lang, "d.and") + items[-1]


def _list(lang, values, word, span=None):
    """E.g. [1,2,3,5] -> "1 bis 3 und 5", with word() for every value."""
    span = t(lang, "d.to") if span is None else span
    parts = []
    for a, b in _runs(values):
        if b - a >= 2:
            parts.append(word(a) + span + word(b))
        else:
            parts.extend(word(v) for v in range(a, b + 1))
    return _join(lang, parts)


def _step(values, low, high, offset=False):
    """n if the values are every n-th from `low` on, else None. With offset,
    the first value may be later than `low` (but before the second step)."""
    values = sorted(values)
    if len(values) < 2 or (values[0] != low and not offset):
        return None
    step = values[1] - values[0]
    # "every n" only if the gaps stay n across the turn of the hour/day
    if values[0] - low >= step or (high - low + 1) % step:
        return None
    return step if values == list(range(values[0], high + 1, step)) else None


def _days(lang, fields, s):
    """The day part ("" for every day), or None if there is no short way."""
    dow, dom, month = fields["dow"], fields["dom"], fields["month"]
    names, adverbs = t(lang, "d.days"), t(lang, "d.days_adverb")
    weekday = monthday = None
    if dow != set(range(7)):
        order = sorted(dow, key=lambda d: (d + 6) % 7)  # Monday first
        if order == [1, 2, 3, 4, 5]:
            weekday = t(lang, "d.mon_fri")
        elif order == [6, 0]:
            weekday = t(lang, "d.weekend")
        else:
            shifted = {(d + 6) % 7 for d in dow}  # Monday = 0 for runs
            # "montags"/"Mondays" for one or two days, "Montag"/"Monday" in longer lists
            words = adverbs if len(dow) < 3 else names
            weekday = _list(lang, shifted, lambda d: words[(d + 1) % 7])
    if dom != set(range(1, 32)):
        values = sorted(dom)
        # Within the month only: after the 31st cron starts again at the 1st
        step = values[1] - values[0] if len(values) > 1 else None
        if s.dom_star and step and dom == set(range(1, 32, step)):
            monthday = t(lang, "d.every_nth_day", n=step)
        elif s.dom_star:
            monthday = t(lang, "d.on_days", list=_list(lang, dom, str))
        else:
            days = _list(lang, dom, lambda d: ordinal(lang, d))
            plain = weekday is None and month == set(range(1, 13))
            monthday = t(lang, "d.monthly_on" if plain else "d.on_dom", list=days)
    if weekday and monthday:
        if s.dom_star or s.dow_star:
            return None  # both must match: too long to say well
        text = t(lang, "d.or", a=monthday, b=weekday)
    else:
        text = weekday or monthday or ""
    if month != set(range(1, 13)):
        months = t(lang, "d.months")
        text += (" " if text else "") + t(lang, "d.in_months", list=_list(lang, month, lambda m: months[m - 1]))
    return text


def _hours(lang, hours):
    """E.g. {9..17} -> "von 9 bis 17 Uhr", {8, 20} -> "in den Stunden 8 und 20 Uhr"."""
    runs = _runs(hours)
    if len(runs) == 1 and runs[0][1] > runs[0][0]:
        return t(lang, "d.hours_range", a=runs[0][0], b=runs[0][1])
    return t(lang, "d.hours_list", list=_list(lang, hours, str))


def _times(lang, fields):
    """The time part, e.g. "um 03:00" or "alle 10 Minuten"."""
    minutes, hours = fields["minute"], fields["hour"]
    all_hours = hours == set(range(24))
    if minutes == set(range(60)):
        return t(lang, "d.every_minute") if all_hours else t(lang, "d.every_minute_in", hours=_hours(lang, hours))
    minute_step = _step(minutes, 0, 59)
    if minute_step and all_hours:
        return t(lang, "d.every_n_minutes", n=minute_step)
    shifted = _step(minutes, 0, 59, offset=True)
    if shifted and all_hours:
        return t(lang, "d.every_n_minutes_from", n=shifted, first=min(minutes))
    if all_hours:
        return t(lang, "d.hourly_at", minutes=_join(lang, (":%02d" % m for m in sorted(minutes))))
    hour_step = _step(hours, 0, 23)
    if len(minutes) == 1 and hour_step:
        return t(lang, "d.every_n_hours", n=hour_step, minute=next(iter(minutes)))
    if len(minutes) * len(hours) <= 6:
        return t(lang, "d.at", times=_join(lang, ("%02d:%02d" % (h, m) for h in sorted(hours) for m in sorted(minutes))))
    if minute_step:
        return t(lang, "d.every_n_minutes_in", n=minute_step, hours=_hours(lang, hours))
    return None


def describe(schedule, lang="de"):
    """The schedule in words, or None if there is no short way to say it."""
    if schedule.reboot:
        return t(lang, "d.reboot")
    times = _times(lang, schedule.fields)
    if times is None:
        return None
    days = _days(lang, schedule.fields, schedule)
    if days is None:
        return None
    at = t(lang, "d.at", times="").strip()  # "um" / "at"
    if days:
        text = days + (" " if times.startswith(at + " ") else ", ") + times
    elif times.startswith(at + " "):
        text = t(lang, "d.daily_at", times=times[len(at) + 1:])
    else:
        text = times
    return text[0].upper() + text[1:]
