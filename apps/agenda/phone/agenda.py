import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import uuid
from datetime import date, datetime, timedelta, timezone
from datetime import time as clocktime
from pathlib import Path

import icalendar
from dateutil.rrule import rruleset, rrulestr
from phoneos import U, App, background, call_tool, label, log, open_app
from gi.repository import GLib, Gtk

CAL = Path.home() / "Calendar"
TRASH = CAL / ".trash"
BOOK = Path.home() / "Contacts"
DAV = Path.home() / ".config/phoneos/dav.json"
CONF = Path.home() / ".config/phoneos/vdirsyncer/calendar"
STATUS = Path.home() / ".local/state/phoneos/vdirsyncer/calendar"
CACHE = Path.home() / ".cache/phoneos/agenda"
BAR = Path.home() / ".cache/phoneos/bar/Calendar"
CHIME = "/usr/share/sounds/freedesktop/stereo/message-new-instant.oga"
UNDO_S, LATER_S, STALE_S, EVERY_S, BACK_D, AHEAD_D, ROWS = 6, 8, 300, 900, 7, 400, 300
REMIND = [None, 0, 5, 10, 15, 30, 60, 120, 1440]
COLOURS = ["#3b82f6", "#22c55e", "#f97316", "#a855f7", "#14b8a6", "#eab308", "#64748b"]
WEEK = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
TURN = ("day", "time", "length", "reminder", "calendar")
VDIR = """[general]
status_path = {status}

[pair calendar]
a = "calendar_phone"
b = "calendar_server"
collections = ["from b"]
metadata = ["displayname", "color"]
conflict_resolution = "a wins"

[storage calendar_phone]
type = "filesystem"
path = {cal}
fileext = ".ics"

[storage calendar_server]
type = "caldav"
url = {url}
username = {user}
password.fetch = ["command", "python3", "-c", "import json,os;print(json.load(open(os.path.expanduser('~/.config/phoneos/dav.json')))['password'])"]
"""
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {4 * U}px; }}
.side {{ color: #9a9aa8; font-size: {13 * U}px; margin: 0 {24 * U}px {8 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ outline: none; border-radius: {12 * U}px; padding: {6 * U}px {12 * U}px; min-height: {40 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.section {{ color: #7a7a8c; font-size: {12 * U}px; letter-spacing: 0.06em; margin: {14 * U}px {12 * U}px {4 * U}px; }}
.free {{ color: #5a5a6a; font-size: {12 * U}px; margin: {4 * U}px {12 * U}px; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.kind {{ color: #9a9aa8; font-size: {13 * U}px; }}
.times {{ min-width: {48 * U}px; }}
.time {{ color: #e8e8ee; font-size: {15 * U}px; }}
.now {{ color: #3b82f6; font-weight: 700; }}
.stripe {{ font-size: {28 * U}px; }}
.mark {{ color: #7a7a8c; }}
.ended {{ opacity: 0.5; }}
.go {{ color: #3b82f6; }}
.bad {{ color: #f87171; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
list entry {{ background: none; border: none; box-shadow: none; outline: none; padding: 0; min-height: 0; color: #ffffff; font-size: {17 * U}px; caret-color: #3b82f6; }}
"""


def read(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def calendars():
    found = {}
    for p in CAL.iterdir() if CAL.is_dir() else []:
        if p.is_dir() and not p.name.startswith("."):
            c = text(p / "color")[:7]
            found[p] = (text(p / "displayname") or p.name, c if re.fullmatch(r"#[0-9a-fA-F]{6}", c) else COLOURS[sum(map(ord, p.name)) % len(COLOURS)])
    return dict(sorted(found.items(), key=lambda kv: kv[1][0].casefold()))


def dates(prop):
    return [d.dt for p in (prop if isinstance(prop, list) else [prop] if prop else []) for d in p.dts]


def norm(x):
    return x.astimezone(timezone.utc) if isinstance(x, datetime) and x.tzinfo else x


def put(comp, key, value):
    comp.pop(key, None)
    if value not in ("", None):
        comp.add(key, value)


def moment(o, end=False):
    x = o.end if end else o.start
    return x if isinstance(x, datetime) else datetime.combine(x, clocktime()).astimezone()


def occurrence(path, comp, start, end, rid, rule):
    o = type("Occ", (), {})()
    local = lambda x: x.astimezone() if isinstance(x, datetime) else x
    o.path, o.cal, o.rid, o.repeats, o.birthday, o.override = path, path.parent, rid, rule, False, "recurrence-id" in comp
    o.start, o.end, o.allday = local(start), local(end), not isinstance(start, datetime)
    o.day = o.start if o.allday else o.start.date()
    o.uid, o.title = str(comp.get("uid", path.stem)), str(comp.get("summary", "")).strip() or "No title"
    o.place, o.notes = str(comp.get("location", "")).strip(), str(comp.get("description", "")).strip()
    o.alarms = [(a["trigger"].dt, a["trigger"].params.get("RELATED", "START")) for a in comp.walk("VALARM") if "trigger" in a]
    o.reminder = next((int(-t.total_seconds() // 60) for t, rel in o.alarms if isinstance(t, timedelta) and rel == "START" and t <= timedelta(0)), None)
    return o


def expand(path, raw, lo, hi):
    events = icalendar.Calendar.from_ical(raw).walk("VEVENT")
    moved = {norm(e.decoded("recurrence-id")): e for e in events if "recurrence-id" in e}
    found = []
    for e in events:
        if "recurrence-id" in e:
            continue
        s = e.decoded("dtstart")
        allday = not isinstance(s, datetime)
        end = e.decoded("dtend") if "dtend" in e else s + e.decoded("duration") if "duration" in e else s + timedelta(days=allday)
        span, rule, starts = end - s, "", [s]
        if "rrule" in e:
            rule = e["rrule"].to_ical().decode()
            base = lambda x: datetime(x.year, x.month, x.day) if allday else x
            fixed = re.sub(r"(UNTIL=\d{8}T\d{6})Z", r"\1", rule) if allday else re.sub(r"(UNTIL=\d{8})(?=;|$)", r"\1T235959Z", rule) if s.tzinfo else rule
            try:
                rules = rruleset()
                rules.rrule(rrulestr(fixed, dtstart=base(s)))
                for x in dates(e.get("exdate")):
                    rules.exdate(base(x))
                for x in dates(e.get("rdate")):
                    rules.rdate(base(x))
                edge = lambda d: base(d) if allday else datetime.combine(d, clocktime()).astimezone(s.tzinfo) if s.tzinfo else datetime.combine(d, clocktime())
                starts = [x.date() if allday else x for x in rules.between(edge(lo) - span, edge(hi), inc=True)]
            except Exception as err:
                log(f"agenda bad rule {path.name} {err}")
        for x in starts:
            o = moved.get(norm(x))
            if o is None:
                found.append(occurrence(path, e, x, x + span, x, rule))
            elif str(o.get("status", "")).upper() != "CANCELLED":
                os_ = o.decoded("dtstart")
                oe = o.decoded("dtend") if "dtend" in o else os_ + o.decoded("duration") if "duration" in o else os_ + span
                found.append(occurrence(path, o, os_, oe, x, rule))
    return [o for o in found if lo <= o.day <= hi]


def birthdays(path, lo, hi):
    text = path.read_text(errors="replace")
    b = re.search(r"^BDAY[^:\n]*:(?:(\d{4})|--)-?(\d\d)-?(\d\d)", text, re.M | re.I)
    name = re.search(r"^FN[^:\n]*:(.+)$", text, re.M | re.I)
    found = []
    for year in range(lo.year, hi.year + 1) if b and name else []:
        try:
            day = date(year, int(b[2]), int(b[3]))
        except ValueError:
            continue
        if lo <= day <= hi:
            o = type("Occ", (), {})()
            age = b[1] and int(b[1]) > 1604 and year - int(b[1])
            o.path, o.cal, o.rid, o.repeats, o.birthday, o.override, o.allday, o.alarms, o.reminder = path, None, day, "FREQ=YEARLY", True, False, True, [], None
            o.start, o.end, o.day, o.uid = day, day + timedelta(1), day, f"bday-{path.stem}"
            o.title, o.place, o.notes = f"{name[1].strip()}'s birthday" + (f" ({age})" if age else ""), "", ""
            found.append(o)
    return found


def when(text, today):
    t = " ".join(re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", (text or "").casefold().replace(",", " ")).split())
    t = re.sub(r"^(on|this|the) ", "", t)
    if re.match(r"\d{4}-\d\d-\d\d", t):
        t = t[:10]
    if t in ("", "today", "tonight"):
        return today
    if t in ("tomorrow", "yesterday"):
        return today + timedelta(1 if t == "tomorrow" else -1)
    word = t.removeprefix("next ")
    if word[:3] in WEEK and len(word) <= 9 and word.isalpha():
        return today + timedelta((WEEK.index(word[:3]) - today.weekday()) % 7 + 7 * (word != t))
    for fmt in ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in ("%d %B", "%d %b", "%B %d", "%b %d", "%d/%m"):
        try:
            d = datetime.strptime(f"{t} {today.year}", f"{fmt} %Y").date()
            return d if d >= today else d.replace(year=d.year + 1)
        except ValueError:
            pass
    return None


def at(text):
    t = (text or "").casefold().strip()
    t = t.split("t")[-1] if re.match(r"\d{4}-\d\d-\d\dt", t) else t
    if t in ("noon", "midday", "12 noon"):
        return 720
    if t == "midnight":
        return 0
    m = re.search(r"(\d{1,2})(?:[:.h](\d\d))?\s*([ap])?", t)
    if not m:
        return None
    h, mi = int(m[1]), int(m[2] or 0)
    h = h % 12 + 12 if m[3] == "p" else h % 12 if m[3] == "a" else h + 12 if 1 <= h <= 6 else h
    return h * 60 + mi if h < 24 and mi < 60 else None


def span(minutes, allday=False):
    if allday:
        days = max(minutes // 1440, 1)
        return f"{days} day{'s' * (days > 1)}"
    h, m = divmod(minutes, 60)
    return " ".join(filter(None, (f"{h} h" if h else "", f"{m} min" if m else ""))) or "0 min"


def reminded(m):
    return "None" if m is None else "At start" if m == 0 else "1 day before" if m == 1440 else f"{m // 60} h before" if m % 60 == 0 else f"{m} min before"


def spoken(m):
    return "at the start" if m == 0 else f"{m} minutes before" if m < 60 else "a day before" if m == 1440 else f"{m // 60} hour{'s' * (m >= 120)} before"


def repeat_text(rule):
    parts = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    days = parts.get("BYDAY", "")
    if set(parts) - {"FREQ", "BYDAY", "UNTIL", "COUNT", "WKST", "INTERVAL"} or parts.get("INTERVAL", "1") != "1":
        return "Custom"
    if parts.get("FREQ") == "WEEKLY" and days == "MO,TU,WE,TH,FR":
        return "Every weekday"
    if parts.get("FREQ") == "WEEKLY" and re.fullmatch(r"[A-Z]{2}", days):
        return f"Every week on {WEEK[['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'].index(days)].title()}"
    return {"DAILY": "Every day", "WEEKLY": "Every week", "MONTHLY": "Every month", "YEARLY": "Every year"}.get(parts.get("FREQ"), "Custom") if not days or parts.get("FREQ") == "WEEKLY" else "Custom"


def short(d):
    today = date.today()
    n = (d - today).days
    return "today" if n == 0 else "tomorrow" if n == 1 else "yesterday" if n == -1 else f"{d:%A}" if 0 < n < 7 else f"{d:%A} {d.day} {d:%B}"


def until(delta):
    m = int(delta.total_seconds() // 60)
    if m < 60:
        return f"in {m} minute{'s' * (m != 1)}" if m else "in under a minute"
    if m < 1440:
        h, m = divmod(m, 60)
        return f"in {h} hour{'s' * (h != 1)}" + (f" {m} minutes" if m else "")
    return f"in {round(m / 1440)} days"


class Agenda(App):
    name = "Agenda"
    css = CSS

    def build(self):
        TRASH.mkdir(parents=True, exist_ok=True)
        for old in TRASH.glob("*.ics"):
            if time.time() - old.stat().st_mtime > 30 * 86400:
                old.unlink()
        self.result, self.fired, self.calendars = read(CACHE / "sync.json", {}), set(read(CACHE / "fired.json", [])), {}
        self.cache, self.window, self.occs, self.by_day, self.bad, self.alarms, self.last_cal = {}, None, [], {}, 0, [], None
        self.items, self.at, self.lists, self.scrolls = {}, {}, {}, {}
        self.undo, self.undo_message, self.banner_id, self.flash, self.flash_id = None, "", 0, "", 0
        self.running, self.again, self.waiting, self.later_id, self.left_at = False, False, [], 0, time.time()
        self.moves, self.rung, self.barred, self.day, self.came, self.event, self.draft, self.original, self.problem = [], None, None, date.today(), "agenda", None, None, None, ""
        self.account()
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150, vexpand=True)
        self.side, self.day_title, self.day_side, self.ev_title, self.ev_side = label("", "side", wrap=True), label("", "heading"), label("", "side"), label("", "heading"), label("", "side", use_markup=True)
        self.pages.add_named(self.page("agenda", label("Calendar", "heading"), self.side, None), "agenda")
        self.pages.add_named(self.page("day", self.day_title, self.day_side, None), "day")
        self.pages.add_named(self.page("event", self.ev_title, self.ev_side, None), "event")
        self.lists["agenda"].set_header_func(self.day_header)
        self.lists["day"].set_header_func(self.gap_header)
        self.undo_text = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.undo_bar = Gtk.Button(child=self.undo_text, css_classes=["undo"], visible=False)
        self.undo_bar.connect("clicked", lambda _: self.restore())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.pages)
        box.append(self.undo_bar)
        self.load()
        self.fill_agenda()
        self.highlight_now()
        GLib.timeout_add_seconds(30, self.tick)
        GLib.idle_add(lambda: self.tick() and False)
        if self.acct:
            self.sync()
        return box

    def page(self, name, *widgets):
        self.lists[name] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[name].connect("row-activated", lambda _, row: self.highlight(name, row.get_index()) or self.gesture("tap"))
        self.scrolls[name] = Gtk.ScrolledWindow(child=self.lists[name], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.items[name], self.at[name] = [], None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in widgets:
            box.append(widget or self.scrolls[name])
        return box

    def account(self):
        self.acct = read(DAV, None)
        locks = read(CACHE / "readonly.json", {})
        self.locks = locks.get("cals", {}) if isinstance(locks, dict) and locks.get("account") == self.who() else {}

    def who(self):
        return f"{self.acct.get('username')}@{self.acct.get('caldav') or self.acct.get('url')}" if self.acct else ""

    @property
    def readonly(self):
        return {name for name, t in self.locks.items() if time.time() - t < 86400}

    def cals(self):
        return list(self.calendars)

    def cal_name(self, folder):
        return "Birthdays" if folder is None else self.calendars.get(folder, (folder.name,))[0]

    def colour(self, folder):
        return "#ec4899" if folder is None else self.calendars[folder][1] if folder in self.calendars else COLOURS[sum(map(ord, folder.name)) % len(COLOURS)]

    def writable(self):
        return [p for p in self.cals() if p.name not in self.readonly] or [CAL / "Personal"]

    def can_edit(self, o):
        return o is None or not o.birthday and o.cal.name not in self.readonly

    def load(self):
        today = date.today()
        if today != self.window:
            self.cache, self.window = {}, today
        lo, hi = today - timedelta(BACK_D), today + timedelta(AHEAD_D)
        occs, bad, seen, self.calendars = [], 0, set(), calendars()
        files = [p for p in CAL.glob("*/*.ics") if not p.parent.name.startswith(".")] if CAL.is_dir() else []
        cards = [p for p in BOOK.rglob("*.vcf") if not any(x.startswith(".") for x in p.relative_to(BOOK).parts)] if BOOK.is_dir() else []
        for path in files + cards:
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            seen.add(path)
            if self.cache.get(path, (None,))[0] != mtime:
                try:
                    self.cache[path] = (mtime, expand(path, path.read_bytes(), lo, hi) if path.suffix == ".ics" else birthdays(path, lo, hi))
                except Exception as e:
                    log(f"agenda bad {path.name} {e}")
                    self.cache[path] = (mtime, None)
            bad += self.cache[path][1] is None
            occs += self.cache[path][1] or []
        self.cache = {p: v for p, v in self.cache.items() if p in seen}
        self.bad, self.occs, self.by_day = bad, sorted(occs, key=lambda o: (o.day, not o.allday, moment(o), o.title)), {}
        for o in self.occs:
            last = o.end - timedelta(1) if o.allday else (o.end - timedelta(seconds=1)).date()
            d = o.day
            while d <= min(max(last, o.day), o.day + timedelta(60)):
                self.by_day.setdefault(d, []).append(o)
                d += timedelta(1)
        now = datetime.now().astimezone()
        self.alarms = []
        for o in self.occs:
            if now - timedelta(2) < moment(o) < now + timedelta(2):
                for trigger, related in o.alarms:
                    fire = trigger if isinstance(trigger, datetime) else moment(o, related == "END") + trigger
                    self.alarms.append((fire.astimezone(), f"{o.uid}|{moment(o).isoformat()}|{trigger}", o))

    def get(self, path, day=None):
        hits = [o for o in self.occs if o.path == path]
        return next((o for o in hits if o.day == day), hits[0] if hits else None)

    def row(self, title, value, *classes, lines=1):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        if title:
            box.append(label(title, "kind"))
        box.append(value if isinstance(value, Gtk.Widget) else label(value, "name", *classes, lines=lines, wrap=lines > 1))
        return box

    def event_row(self, o, d, now):
        box = Gtk.Box(spacing=int(10 * U))
        box.append(label(f'<span foreground="{self.colour(o.cal)}">┃</span>', "stripe", use_markup=True))
        times = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, css_classes=["times"])
        live = not o.allday and o.start <= now < o.end
        times.append(label("All day" if o.allday else "Now" if live else f"{o.start:%H:%M}" if o.day == d else "…", "kind" if o.allday else "time", "now" if live else ""))
        if not o.allday:
            times.append(label(f"{o.end:%H:%M}", "kind"))
        box.append(times)
        mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True)
        mid.append(label(o.title, "name"))
        days = (o.end - o.start).days if o.allday else 0
        sub = " · ".join(filter(None, (o.place, self.cal_name(o.cal) if len(self.calendars) > 1 or o.birthday else "", f"Day {(d - o.start).days + 1} of {days}" if days > 1 else "")))
        if sub:
            mid.append(label(sub, "kind"))
        box.append(mid)
        for icon, on in (("alarm-symbolic", o.reminder is not None), ("media-playlist-repeat-symbolic", o.repeats and not o.birthday)):
            if on:
                box.append(Gtk.Image(icon_name=icon, pixel_size=int(14 * U), css_classes=["mark"]))
        if o.end <= (now.date() if o.allday else now):
            box.add_css_class("ended")
        return box

    def fill(self, page, rows, keep=None):
        self.lists[page].remove_all()
        self.items[page], self.at[page] = [item for item, _ in rows], None
        for _, widget in rows:
            self.lists[page].append(widget)
        hit = next((i for i, item in enumerate(self.items[page]) if keep is not None and self.same(item, keep)), None)
        if hit is not None:
            self.highlight(page, hit)
        self.hints()

    def same(self, item, keep):
        if isinstance(keep, tuple) and isinstance(item, tuple):
            return item[1] == keep[1] and (keep[2] is None or item[2] is not None and (item[2].path, item[2].rid) == (keep[2].path, keep[2].rid))
        return item == keep

    def fill_agenda(self, keep=None):
        today, now = date.today(), datetime.now().astimezone()
        rows, count = [("new", self.row(None, "+ New event", "go")), ("account", self.row(None, "Sync now" if self.acct else "Set up in Contacts", "go"))], 0
        for d in sorted({today} | {k for k in self.by_day if k >= today}):
            if count > ROWS:
                break
            evs = self.by_day.get(d, [])
            rows += [(("ev", d, o), self.event_row(o, d, now)) for o in evs]
            count += len(evs)
            if d == today and not any(o.end > (today if o.allday else now) for o in evs):
                rows.append((("none", d, None), label("Nothing else today", "kind")))
        self.fill("agenda", rows, keep if keep is not None else self.current("agenda"))
        self.refresh_side()

    def fill_day(self, day, keep=None):
        self.day, today = day, date.today()
        n = (day - today).days
        self.day_title.set_label(f"{day:%A} {day.day} {day:%B}" + (f" {day.year}" if day.year != today.year else ""))
        self.day_side.set_label("Today" if n == 0 else "Tomorrow" if n == 1 else "Yesterday" if n == -1 else f"in {n} days" if n > 0 else f"{-n} days ago")
        now = datetime.now().astimezone()
        rows = [("new", self.row(None, "+ New event", "go"))] + [(("ev", day, o), self.event_row(o, day, now)) for o in self.by_day.get(day, [])]
        if len(rows) == 1:
            rows.append((("none", day, None), label("Nothing on", "kind")))
        self.fill("day", rows, keep)
        if self.at["day"] is None:
            self.highlight("day", 1 if len(rows) > 1 and rows[1][0][0] == "ev" else 0)

    def day_header(self, row, before):
        items, i = self.items["agenda"], row.get_index()
        item, prev = items[i] if i < len(items) else None, items[i - 1] if 0 < i <= len(items) else None
        if isinstance(item, tuple) and not (isinstance(prev, tuple) and prev[1] == item[1]):
            d, today = item[1], date.today()
            word = "TODAY · " if d == today else "TOMORROW · " if d == today + timedelta(1) else ""
            row.set_header(label(f"{word}{d:%a} {d.day} {d:%b}".upper() + (f" {d.year}" if d.year != today.year else ""), "section"))
        else:
            row.set_header(None)

    def gap_header(self, row, before):
        items, i = self.items["day"], row.get_index()
        item = items[i] if i < len(items) else None
        o = isinstance(item, tuple) and item[2]
        ends = [x[2].end for x in items[:i] if isinstance(x, tuple) and x[2] and not x[2].allday and x[2].day == self.day]
        free = o and not o.allday and o.day == self.day and ends and o.start - max(ends) >= timedelta(hours=1)
        row.set_header(label(f"Free {max(ends):%H:%M}–{o.start:%H:%M}", "free") if free else None)

    def current(self, page):
        at = self.at[page]
        return self.items[page][at] if at is not None and at < len(self.items[page]) else None

    def highlight(self, page, at):
        if self.at[page] is not None and (old := self.lists[page].get_row_at_index(self.at[page])):
            old.remove_css_class("highlight")
        self.at[page] = at
        if row := self.lists[page].get_row_at_index(at):
            row.add_css_class("highlight")
            GLib.idle_add(self.reveal, page, row)
        self.hints()

    def reveal(self, page, row):
        ok, bounds = row.compute_bounds(self.lists[page])
        if ok:
            self.scrolls[page].get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def highlight_now(self):
        today, now, items = date.today(), datetime.now().astimezone(), self.items["agenda"]
        at = next((i for i, it in enumerate(items) if isinstance(it, tuple) and it[0] == "ev" and (it[1] > today or not it[2].allday and it[2].end > now)), None)
        self.highlight("agenda", at if at is not None else next((i for i, it in enumerate(items) if isinstance(it, tuple) and it[0] == "none"), 0))

    def show(self, page):
        self.unfocus()
        self.pages.set_visible_child_name(page)
        self.hints()

    def unfocus(self):
        if self.win and self.win.get_focus():
            self.win.set_focus(None)
            self.keyboard(False)

    def failed(self):
        return bool(self.acct and self.result and not self.result.get("ok") and not self.running)

    def refresh_side(self):
        r = self.result
        text = "On this phone only" if not self.acct else "Syncing…" if self.running else "Not synced yet" if not r else f"Synced {datetime.fromtimestamp(r['at']):%H:%M} · {len(self.calendars)} calendar{'s' * (len(self.calendars) != 1)}" + (f" · {r['note']}" if r.get("note") else "") if r.get("ok") else f"Not synced: {r.get('error', '')}"
        self.side.set_label(text + (f" · {self.bad} event{'s' * (self.bad > 1)} unreadable" if self.bad else ""))
        self.side.set_css_classes(["side", "bad"] if self.failed() else ["side"])
        self.hints()

    def hints(self):
        if not self.win:
            return
        page, item = self.pages.get_visible_child_name(), self.current(self.pages.get_visible_child_name())
        if page == "event":
            edit = self.can_edit(self.event)
            tap = {"title": "input-keyboard-symbolic", "place": "input-keyboard-symbolic", "time": "preferences-system-time-symbolic", "reminder": "alarm-symbolic", "delete": "user-trash-symbolic"}.get(item, "") if edit else ""
            turn = edit and item in TURN and not self.locked(item)
            return self.hint(navigate="1", wheel="1", tap=tap, left="go-previous-symbolic" if turn else "", right="go-next-symbolic" if turn else "", label=self.flash)
        o = isinstance(item, tuple) and item[2]
        tap = "appointment-new-symbolic" if item == "new" else ("view-refresh-symbolic" if self.acct else "go-next-symbolic") if item == "account" else "go-next-symbolic" if o else ""
        self.hint(navigate="1", wheel="1", tap=tap, down="x-office-calendar-symbolic", left="user-trash-symbolic" if o and self.can_edit(o) else "", right="edit-undo-symbolic" if self.undo and self.banner_id else "", label=self.flash or ("Not synced" if self.failed() else ""), **{"class": "loading" if self.running else ""})

    def say(self, text, seconds=0):
        self.flash = text
        if self.flash_id:
            GLib.source_remove(self.flash_id)
        self.flash_id = seconds and GLib.timeout_add(int(seconds * 1000), self.say, "")
        self.hints()
        return False

    def type(self, widget):
        widget.grab_focus()
        self.keyboard(True)

    def gesture(self, gesture):
        page, moves = self.pages.get_visible_child_name(), self.moves
        self.moves = moves + [(gesture, time.monotonic(), self.at[page])] if gesture.startswith("drag-") and gesture != "drag-end" else []
        if gesture == "drag-end" and len(moves) == 1 and time.monotonic() - moves[0][1] < 0.05 and (page != "event" or moves[0][0] == "drag-up"):
            if moves[0][2] is not None:
                self.highlight(page, moves[0][2])
            gesture = {"up": "back"}.get(moves[0][0][5:], moves[0][0][5:])
        item = self.current(page)
        if gesture == "drag-end" and self.flash and not self.flash_id:
            self.say(self.flash, 1)
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            self.unfocus()
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif page == "event":
            self.event_gesture(gesture, item)
        elif gesture.startswith("wheel-"):
            n = int(gesture.split(":")[1]) * (1 if gesture.startswith("wheel-next") else -1)
            if page == "agenda":
                self.jump(n)
            else:
                today = date.today()
                self.fill_day(min(max(self.day + timedelta(n), today - timedelta(BACK_D)), today + timedelta(AHEAD_D)))
                self.flash = f"{self.day:%a} {self.day.day} {self.day:%b}"
                self.hints()
        elif gesture == "right" and self.undo and self.banner_id:
            self.restore()
        elif gesture == "left" and isinstance(item, tuple) and item[2]:
            self.delete(item[2]) if self.can_edit(item[2]) else self.say("From Contacts" if item[2].birthday else "Read only", 2)
        elif gesture == "down" and page == "agenda":
            self.fill_day(item[1] if isinstance(item, tuple) else date.today())
            self.show("day")
        elif gesture in ("down", "back") and page == "day":
            self.fill_agenda()
            self.highlight("agenda", next((i for i, it in enumerate(self.items["agenda"]) if isinstance(it, tuple) and it[1] >= self.day), self.at["agenda"] or 0))
            self.show("agenda")
        elif gesture == "back":
            open_app("org.phoneos.Home")
        elif gesture == "tap" and item == "new":
            self.open_event(None, self.day if page == "day" else item[1] if isinstance(item, tuple) else date.today())
        elif gesture == "tap" and item == "account":
            self.account_tap()
        elif gesture == "tap" and isinstance(item, tuple) and item[2]:
            self.open_event(item[2])

    def jump(self, n):
        items, today = self.items["agenda"], date.today()
        item = self.current("agenda")
        days = [it[1] for it in items if isinstance(it, tuple)]
        if not days:
            return
        target = min(max((item[1] if isinstance(item, tuple) else today) + timedelta(n), today), days[-1])
        at = next(i for i, it in enumerate(items) if isinstance(it, tuple) and it[1] >= target)
        d = items[at][1]
        self.flash = f"{d:%a} {d.day} {d:%b}"
        self.highlight("agenda", at)

    def account_tap(self, tries=10):
        if self.acct:
            return self.sync()
        try:
            call_tool("Contacts", "sync_contacts")
        except GLib.Error:
            open_app("org.phoneos.Contacts")
            if tries:
                GLib.timeout_add(1000, self.account_tap, tries - 1)
            else:
                self.say("Set up in Contacts", 2)
        return False

    def draft_of(self, o):
        minutes = lambda x: x.hour * 60 + x.minute
        return {"title": o.title if o.title != "No title" else "", "place": o.place, "day": o.day, "time": None if o.allday else minutes(o.start),
                "length": max((o.end - o.start).days, 1) * 1440 if o.allday else int((o.end - o.start).total_seconds() // 60), "reminder": o.reminder, "cal": o.cal}

    def open_event(self, o, day=None):
        if self.pages.get_visible_child_name() != "event":
            self.came = self.pages.get_visible_child_name()
        self.event, self.problem = o, ""
        if o:
            self.draft = self.draft_of(o)
        else:
            hour = datetime.now().hour + 1 if day == date.today() else 9
            cals = self.writable()
            self.draft = {"title": "", "place": "", "day": day, "time": min(hour, 23) * 60, "length": 60, "reminder": 15, "cal": self.last_cal if self.last_cal in cals else cals[0]}
        self.original, edit = dict(self.draft), self.can_edit(o)
        self.entries = {k: Gtk.Entry(text=self.draft[k], placeholder_text=k.title(), editable=edit) for k in ("title", "place")}
        for entry in self.entries.values():
            entry.connect("activate", lambda _: self.unfocus())
            entry.connect("changed", lambda _: self.show_values())
        self.values = {k: label("", "name") for k in TURN}
        rows = [("title", self.row("Title", self.entries["title"]))] + [(k, self.row(k.title(), self.values[k])) for k in TURN] + [("place", self.row("Place", self.entries["place"]))]
        if o and o.repeats and not o.birthday:
            rows.append(("repeats", self.row("Repeats", repeat_text(o.repeats))))
        if o and o.notes:
            rows.append(("notes", self.row("Notes", "\n".join(o.notes.splitlines()[:4]), lines=4)))
        if o and edit:
            rows.append(("delete", self.row(None, "Delete this one" if o.repeats else "Delete event", "bad")))
        self.fill("event", rows, "title" if not o else "day")
        self.show_values()
        self.show("event")
        if not o:
            self.type(self.entries["title"])

    def show_values(self):
        d, o = self.draft, self.event
        day = d["day"]
        texts = {"day": f"{day:%a} {day.day} {day:%b %Y}", "time": "All day" if d["time"] is None else f"{d['time'] // 60:02d}:{d['time'] % 60:02d}",
                 "length": span(d["length"], d["time"] is None), "reminder": reminded(d["reminder"]), "calendar": self.cal_name(d["cal"])}
        for k, text in texts.items():
            self.values[k].set_label(text)
        self.ev_title.set_label(self.entries["title"].get_text().strip() or (o.title if o else "New event"))
        ro = "Birthdays come from Contacts" if o and o.birthday else "Read only" if not self.can_edit(o) else "This day only" if o and o.override else "All repeats" if o and o.repeats else ""
        side = " · ".join(filter(None, (f'<span foreground="{self.colour(d["cal"])}">●</span> {GLib.markup_escape_text(self.cal_name(d["cal"]))}', ro, f'<span foreground="#f87171">{GLib.markup_escape_text(self.problem)}</span>' if self.problem else "")))
        self.ev_side.set_markup(side)

    def locked(self, key):
        o = self.event
        if o and o.birthday:
            return "From Contacts"
        if not self.can_edit(o):
            return "Read only"
        if o and o.repeats and key in ("day", "time", "length", "calendar"):
            return "Repeating event"
        return ""

    def event_gesture(self, gesture, item):
        if gesture == "back":
            self.close_event()
        elif gesture == "tap":
            self.event_tap(item)
        elif gesture in ("drag-left", "drag-right"):
            self.turn(item, 1 if gesture == "drag-right" else -1, True)
        elif gesture.startswith("wheel-"):
            self.turn(item, int(gesture.split(":")[1]) * (1 if gesture.startswith("wheel-next") else -1), False)

    def event_tap(self, item):
        d = self.draft
        if item in ("title", "place"):
            return self.say(why, 2) if (why := self.locked(item)) else self.type(self.entries[item])
        if item in TURN and (why := self.locked(item)) and item != "reminder":
            return self.say(why, 2)
        if item == "time":
            d["time"], d["length"] = (self.original["time"] or 540, 60) if d["time"] is None else (None, 1440)
            d["reminder"] = d["reminder"] if d["time"] is not None or d["reminder"] is None else None
        elif item == "reminder" and not self.locked(item):
            d["reminder"] = 15 if d["reminder"] is None else None
        elif item == "delete":
            return self.delete(self.event)
        self.show_values()

    def turn(self, key, n, coarse):
        if key not in TURN:
            return
        if why := self.locked(key):
            return self.say(why, 2)
        d = self.draft
        if key == "day":
            d["day"] += timedelta(n)
        elif key == "time" and d["time"] is not None:
            d["time"] = min(max(d["time"] + n * (60 if coarse else 5), 0), 1435)
        elif key == "length":
            d["length"] = max(1440, d["length"] + n * 1440) if d["time"] is None else max(5, d["length"] + n * (15 if coarse else 5))
        elif key == "reminder":
            i = REMIND.index(d["reminder"]) if d["reminder"] in REMIND else 4
            d["reminder"] = REMIND[min(max(i + n, 0), len(REMIND) - 1)]
        elif key == "calendar":
            cals = self.writable()
            i = cals.index(d["cal"]) if d["cal"] in cals else 0
            d["cal"] = cals[min(max(i + n, 0), len(cals) - 1)]
        if key in ("time", "length") and d["time"] is not None:
            end = d["time"] + d["length"]
            self.say(f"until {end // 60 % 24:02d}:{end % 60:02d}" + (" next day" if end >= 1440 else ""), 2)
        self.show_values()

    def close_event(self):
        d, o = self.draft, self.event
        d["title"], d["place"] = (self.entries[k].get_text().strip() for k in ("title", "place"))
        self.unfocus()
        if (o and not self.can_edit(o)) or d == self.original or (not o and not d["title"]):
            return self.leave(o)
        moved = o and (d["day"], d["time"]) != (self.original["day"], self.original["time"])
        title = d["title"] or "No title"
        try:
            saved = self.write(o, d, f"Moved “{title}” to {d['day']:%a} {d['day'].day} {d['day']:%b}" + (f" {d['time'] // 60:02d}:{d['time'] % 60:02d}" if d["time"] is not None else "") if moved else f"Saved “{title}”" if o else f"Added “{title}”")
        except OSError as e:
            self.problem = f"Not saved: {e.strerror}"
            return self.show_values()
        self.leave(saved)

    def leave(self, o):
        page = self.came
        keep = ("ev", o.day, o) if o else None
        if page == "day":
            self.fill_day(o.day if o else self.day, keep)
        else:
            self.fill_agenda(keep)
        self.show(page)

    def write(self, o, d, message):
        old = o.path.read_bytes() if o else None
        if o:
            ics = icalendar.Calendar.from_ical(old)
            ev = next(e for e in ics.walk("VEVENT") if (norm(e.decoded("recurrence-id")) if "recurrence-id" in e else None) == (norm(o.rid) if o.override else None))
        else:
            ics, ev = icalendar.Calendar(), icalendar.Event()
            ics.add("version", "2.0")
            ics.add("prodid", "-//PhoneOS//Calendar//EN")
            ev.add("uid", str(uuid.uuid4()))
            ics.add_component(ev)
        base = self.draft_of(o) if o else {}
        changed = lambda *keys: any(d[k] != base.get(k, object()) for k in keys)
        if changed("title"):
            put(ev, "summary", d["title"])
        if changed("place"):
            put(ev, "location", d["place"])
        if changed("day", "time", "length") and not (o and o.repeats):
            before = ev.decoded("dtstart") if o else None
            if d["time"] is None:
                start, end = d["day"], d["day"] + timedelta(days=max(d["length"] // 1440, 1))
            else:
                start = datetime.combine(d["day"], clocktime(d["time"] // 60, d["time"] % 60)).astimezone()
                tz = (before.tzinfo if before.tzinfo else None) if isinstance(before, datetime) else timezone.utc
                start = start.astimezone(tz) if tz else start.replace(tzinfo=None)
                end = start + timedelta(minutes=d["length"])
            for k in ("dtstart", "dtend", "duration"):
                ev.pop(k, None)
            ev.add("dtstart", start)
            ev.add("dtend", end)
        if changed("reminder"):
            alarms = [c for c in ev.subcomponents if c.name == "VALARM"]
            if d["reminder"] is None:
                ev.subcomponents = [c for c in ev.subcomponents if c.name != "VALARM"]
            else:
                alarm = alarms[0] if alarms else icalendar.Alarm()
                if not alarms:
                    alarm.add("action", "DISPLAY")
                    alarm.add("description", d["title"] or "Reminder")
                    ev.add_component(alarm)
                put(alarm, "trigger", timedelta(minutes=-d["reminder"]))
        stamp = datetime.now(timezone.utc).replace(microsecond=0)
        put(ev, "dtstamp", stamp)
        if o:
            put(ev, "last-modified", stamp)
            put(ev, "sequence", int(ev.get("sequence", 0)) + 1)
        folder = d["cal"] if not (o and o.repeats) else o.cal
        path = folder / (o.path.name if o else f"{ev['uid']}.ics")
        atomic(path, ics.to_ical())
        files = [(path, old if path == (o and o.path) else None)]
        if o and path != o.path:
            o.path.unlink()
            files.append((o.path, old))
        if not o:
            self.last_cal = folder
        log(f"agenda saved {path.name}")
        self.remember(message, *files)
        self.load()
        return self.get(path, d["day"])

    def delete(self, o):
        if o.repeats:
            old = o.path.read_bytes()
            ics = icalendar.Calendar.from_ical(old)
            ev = next(e for e in ics.walk("VEVENT") if "recurrence-id" not in e)
            ev.add("exdate", o.rid)
            put(ev, "dtstamp", datetime.now(timezone.utc).replace(microsecond=0))
            put(ev, "sequence", int(ev.get("sequence", 0)) + 1)
            atomic(o.path, ics.to_ical())
            self.remember(f"Deleted “{o.title}” on {o.day:%a} {o.day.day} {o.day:%b}", (o.path, old))
        else:
            target = TRASH / f"{o.cal.name}__{o.path.name}"
            o.path.replace(target)
            os.utime(target)
            self.remember(f"Deleted “{o.title}”", (o.path, target))
        log(f"agenda deleted {o.path.name} {o.day}")
        self.load()
        if self.pages.get_visible_child_name() == "event":
            self.leave(None)
        else:
            self.relist()

    def relist(self):
        page = self.pages.get_visible_child_name()
        at = self.at.get(page)
        if page == "day":
            self.fill_day(self.day, self.current("day"))
        elif page == "agenda":
            self.fill_agenda(self.current("agenda"))
        else:
            return
        if self.at[page] is None and self.items[page]:
            self.highlight(page, min(at or 0, len(self.items[page]) - 1))

    def remember(self, message, *files):
        self.undo, self.undo_message = files, message
        self.undo_text.set_label(f"{message}  ·  Pad › to undo")
        self.undo_bar.set_visible(True)
        if self.banner_id:
            GLib.source_remove(self.banner_id)
        self.banner_id = GLib.timeout_add_seconds(UNDO_S, self.hide_banner)
        self.soon()

    def hide_banner(self):
        self.banner_id = 0
        self.undo_bar.set_visible(False)
        self.hints()
        return False

    def settle(self):
        if self.pages.get_visible_child_name() == "event":
            self.close_event()

    def refill(self, o):
        keep = ("ev", o.day, o) if o else None
        self.fill_day(self.day, keep) if self.pages.get_visible_child_name() == "day" else self.fill_agenda(keep)

    def restore(self):
        undo, message = self.undo, self.undo_message
        self.settle()
        for path, data in undo:
            if isinstance(data, Path):
                path.parent.mkdir(parents=True, exist_ok=True)
                data.replace(path)
            elif data is None:
                if path.exists():
                    path.replace(TRASH / f"{path.parent.name}__{path.name}")
            else:
                atomic(path, data)
        first = undo[0][0]
        log(f"agenda undo {first.name}")
        if self.banner_id:
            GLib.source_remove(self.banner_id)
        self.undo = None
        self.hide_banner()
        self.load()
        self.soon()
        o = self.get(first)
        self.refill(o)
        return o, message

    def soon(self):
        if self.later_id:
            GLib.source_remove(self.later_id)
        self.later_id = GLib.timeout_add_seconds(LATER_S, lambda: setattr(self, "later_id", 0) or self.sync() or False)

    def host(self):
        url = (self.acct or {}).get("caldav") or (self.acct or {}).get("url", "")
        return urllib.parse.urlparse(url).hostname or url

    def sync(self, call_id=None):
        if call_id:
            self.waiting.append(call_id)
        if not self.acct:
            return
        if self.running:
            self.again = True
            return
        self.running = True
        CONF.parent.mkdir(parents=True, exist_ok=True)
        q = json.dumps
        CONF.write_text(VDIR.format(status=q(f"{STATUS}/"), cal=q(f"{CAL}/"), url=q(self.acct.get("caldav") or self.acct["url"]), user=q(self.acct["username"])))
        log("agenda sync start")
        self.relist()
        self.refresh_side()
        background(self.vdirsyncer, self.synced)

    def vdirsyncer(self):
        host = self.host()

        def run(action):
            try:
                done = subprocess.run(["vdirsyncer", "-c", str(CONF), action, "calendar"], input="y\n" * 50, capture_output=True, text=True, timeout=300)
            except FileNotFoundError:
                raise RuntimeError("Sync isn't installed (vdirsyncer); run deploy") from None
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Can't reach {host}; will retry in 15 min") from None
            log(f"vdirsyncer {action} {done.returncode} {done.stderr.strip()[-300:]!r}")
            err = done.stderr
            if emptied := re.findall(r'^error: calendar/(\S+): Storage "calendar_', err, re.M):
                for name in emptied:
                    (STATUS / "calendar" / f"{name}.items").unlink(missing_ok=True)
                return run(action)
            if any(re.search(r"\b40[13]\b|Unauthorized|Forbidden", line) and (action == "discover" or ".ics" not in line) for line in err.splitlines()):
                raise RuntimeError("The server refused the username or password")
            if re.search(r"connect|resolve|Name or service|timed out|unreachable|Connection refused", err, re.I):
                raise RuntimeError(f"Can't reach {host}; will retry in 15 min")
            refused = set(re.findall(r"calendar/([^:\s]+):.*\b403\b", err))
            if done.returncode and not refused and not re.search(r"^error: .*\b400\b", err, re.M):
                lines = [line for line in err.splitlines() if line.startswith(("error:", "critical:"))] or err.splitlines() or ["Sync failed"]
                raise RuntimeError(lines[0].removeprefix("error: ")[:60])
            return refused

        run("discover")
        server = [name for name, _ in read(STATUS / "calendar.collections", {}).get("collections", [])]
        folders = [CAL / name for name in server if (CAL / name).is_dir()]
        if not folders:
            raise RuntimeError(f"No calendars at {self.acct.get('caldav') or self.acct['url']}; check the server address")
        known = set(read(CACHE / "server.json", []))
        atomic(CACHE / "server.json", json.dumps(sorted(known | set(server))).encode())
        run("metasync")
        found = calendars()
        for mine in [p for p in found if p.name not in server]:
            to = next((f for f in folders if found.get(f, ("",))[0].casefold() == found[mine][0].casefold()), folders[0])
            for loose in mine.glob("*.ics"):
                if mine.name in known:
                    loose.replace(TRASH / f"{mine.name}__{loose.name}")
                elif self.cache.get(loose, (0, None))[1] is not None:
                    loose.replace(to / loose.name)
            if not any(mine.glob("*.ics")):
                shutil.rmtree(mine)
        return len(folders), run("sync")

    def synced(self, result):
        self.running, now, ok = False, time.time(), not isinstance(result, Exception)
        refused = ok and result[1]
        if refused:
            self.locks = {k: t for k, t in self.locks.items() if k in self.readonly} | dict.fromkeys(refused, now)
            atomic(CACHE / "readonly.json", json.dumps({"account": self.who(), "cals": self.locks}).encode())
            if self.undo and any(p.parent.name in refused for p, _ in self.undo):
                self.restore()
        note = ", ".join(f"{self.cal_name(CAL / r)} is read only on the server" for r in sorted(refused)) if refused else ""
        since = None if ok else self.result.get("since") or now if self.result and not self.result.get("ok") else now
        self.result = {"at": now, "ok": ok, "error": "" if ok else str(result)[:80], "ok_at": now if ok else self.result.get("ok_at"), "since": since, "note": note}
        atomic(CACHE / "sync.json", json.dumps(self.result).encode())
        log(f"agenda sync {'ok ' + str(result[0]) if ok else 'failed ' + str(result)}")
        for call_id in self.waiting:
            self.answer(call_id, (f"Synced {result[0]} calendar{'s' * (result[0] != 1)} with {self.host()}." + (f" {note}." if note else "")) if ok else str(result))
        self.waiting = []
        self.load()
        self.relist()
        self.refresh_side()
        self.mark(datetime.now().astimezone())
        if self.again:
            self.again = False
            self.sync()
        return False

    def tick(self):
        now = datetime.now().astimezone()
        if now.date() != self.window:
            self.load()
            self.relist()
        if self.acct and not self.running and time.time() - self.result.get("at", 0) > EVERY_S:
            self.sync()
        before = set(self.fired)
        for fire, key, o in self.alarms:
            if key in self.fired or fire > now:
                continue
            self.fired.add(key)
            if now - fire < timedelta(hours=1):
                self.ring(o)
            else:
                log(f"agenda late {o.title}")
        if self.fired != before:
            self.fired &= {k for _, k, _ in self.alarms}
            atomic(CACHE / "fired.json", json.dumps(sorted(self.fired)).encode())
        self.mark(now)
        nxt = next((o for o in self.occs if not o.allday and o.start > now), None)
        self.state_text(f"Calendar: today is {now:%A} {now.day} {now:%B %Y}, {now:%H:%M}" + (f"; next: {o_text(nxt)}" if nxt else ""))
        return True

    def ring(self, o):
        log(f"agenda ring {o.title}")
        self.rung = o
        try:
            subprocess.Popen(["pw-play", CHIME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass

    def mark(self, now):
        o, text = self.rung, ""
        if o and now < moment(o):
            text = o.title if o.allday else f"{o.title} {o.start:%H:%M}"
        elif o and now < moment(o) + timedelta(minutes=10):
            text = f"{o.title} now"
        else:
            self.rung = None
        if not text and self.failed() and time.time() - (self.result.get("since") or time.time()) > 3600:
            text = "!"
        if text != self.barred:
            BAR.parent.mkdir(parents=True, exist_ok=True)
            BAR.write_text(text)
            self.barred = text

    def shown(self, active):
        if not active:
            self.left_at = time.time()
            return self.unfocus()
        self.rung = None
        self.mark(datetime.now().astimezone())
        self.account()
        self.load()
        away = time.time() - self.left_at > STALE_S
        self.relist()
        if away and self.pages.get_visible_child_name() == "agenda":
            self.highlight_now()
        self.refresh_side()
        if self.acct and time.time() - self.result.get("at", 0) > STALE_S:
            self.sync()

    def called(self, call):
        if self.win:
            self.account()
            self.load()
        super().called(call)

    def find(self, words, on=""):
        today = date.today()
        pool = [o for o in self.occs if today <= o.day <= today + timedelta(60)] + [o for o in reversed(self.occs) if today - timedelta(30) <= o.day < today]
        if on:
            day = when(on, today)
            pool = [o for o in pool if o.day == day]
        want = " ".join(w for w in (words or "").casefold().split() if w not in ("the", "my", "a"))
        tests = (lambda t: t == want, lambda t: all(w in re.findall(r"\w+", t) for w in want.split()), lambda t: want in t)
        hits = next((h for test in tests if (h := [o for o in pool if test(o.title.casefold())])), None)
        if not hits:
            close = difflib.get_close_matches(want, {o.title.casefold() for o in pool}, n=3, cutoff=0.6)
            hits = [o for o in pool if o.title.casefold() in close]
        found = {}
        for o in hits:
            found.setdefault(o.uid, o)
        return list(found.values())

    def pick(self, words, on=""):
        hits = self.find(words, on)
        if len(hits) == 1:
            return hits[0], None
        if hits:
            return None, "Did you mean " + " or ".join(f"{o.title} on {short(o.day)}" for o in hits[:3]) + "?"
        return None, f"I couldn't find {words} in the calendar" + (f" on {on}" if on else "") + "."

    def stale(self):
        r = self.result
        return f"The calendar hasn't synced since {datetime.fromtimestamp(r['ok_at']):%H:%M}, so this may be out of date. " if self.failed() and r.get("ok_at") and time.time() - r["ok_at"] > 3600 else ""

    def tool_agenda(self, call_id, day="", days=1):
        today = date.today()
        start = when(day, today)
        if not start:
            return "Which day?"
        lines, total = [], 0
        for i in range(min(max(int(days or 1), 1), 31)):
            d = start + timedelta(i)
            evs = self.by_day.get(d, [])
            if total >= 12:
                total += len(evs)
                continue
            said = [o_text(o, d) for o in evs[:12 - total]]
            total += len(evs)
            if said or int(days or 1) == 1:
                lines.append(f"{short(d)[0].upper()}{short(d)[1:]}: " + ", then ".join(said) + "." if said else f"Nothing on {short(d)}.")
        if total > 12:
            lines.append(f"And {total - 12} more.")
        return self.stale() + (" ".join(lines) or f"Nothing in the {int(days)} days from {short(start)}.")

    def tool_next_event(self, call_id, event=""):
        now, today = datetime.now().astimezone(), date.today()
        pool = [o for o in self.occs if (o.day > today if o.allday else o.start > now) and o.day <= today + timedelta(60)]
        if event:
            uids = {o.uid for o in self.find(event)}
            pool = [o for o in pool if o.uid in uids]
        if not pool:
            return self.stale() + (f"No {event} in the next 60 days." if event else "Nothing in the next 60 days.")
        o = pool[0]
        if o.allday:
            return self.stale() + f"{o.title} {short(o.day) if short(o.day) in ('today', 'tomorrow') else 'on ' + short(o.day)}, all day."
        return self.stale() + f"{o.title} at {o.start:%H:%M} {short(o.day) if o.day - today < timedelta(2) else 'on ' + short(o.day)}, {until(o.start - now)}" + (f", at {o.place}." if o.place else ".")

    def tool_add_event(self, call_id, title, day="", time="", minutes=None, place="", reminder=None, calendar=""):
        today, now = date.today(), datetime.now()
        d = when(day, today)
        if not d:
            return "Which day?"
        start = at(time) if time else None
        if time and start is None:
            return "What time?"
        moved = ""
        if start is not None and d == today and start < now.hour * 60 + now.minute and (day or "").casefold().strip()[:3] in WEEK:
            d, moved = d + timedelta(7), " That time has passed today, so I put it on next week's."
        cals = self.writable()
        cal = next((c for c in cals if self.cal_name(c).casefold() == calendar.casefold().strip()), None) if calendar else None
        cal = cal or (self.last_cal if self.last_cal in cals else cals[0])
        rem = None if reminder in (-1, "-1") else int(reminder) if reminder not in (None, "") else (15 if start is not None else None)
        length = (int(minutes) if minutes else 60) if start is not None else 1440 * max(int(minutes or 0) // 1440, 1)
        draft = {"title": title.strip(), "place": place.strip(), "day": d, "time": start, "length": length, "reminder": rem, "cal": cal}
        self.settle()
        o = self.write(None, draft, f"Added “{draft['title']}”")
        self.open_event(o) if o else self.refill(None)
        clash = [x.title for x in self.by_day.get(d, []) if x is not o and o and not x.allday and not o.allday and x.start < o.end and o.start < x.end]
        when_text = f"{d:%A} {d.day} {d:%B}" + (f" {d.year}" if d.year != today.year else "") + (f" at {start // 60:02d}:{start % 60:02d}" if start is not None else ", all day")
        return f"Added {draft['title']} on {when_text}" + (f", reminder {spoken(rem)}" if rem is not None else "") + "." + moved + (f" It overlaps {' and '.join(clash)}." if clash else "")

    def tool_move_event(self, call_id, event, on="", day="", time="", minutes=None, title="", place="", reminder=None, calendar=""):
        o, problem = self.pick(event, on)
        if problem:
            return problem
        if o.birthday:
            return "Birthdays come from Contacts."
        if o.cal.name in self.readonly:
            return f"{self.cal_name(o.cal)} is read only."
        if o.repeats and (day or time or minutes or calendar):
            return f"{o.title} repeats; I can only change its title, place or reminder for now."
        d, said = self.draft_of(o), []
        if day:
            if not (got := when(day, date.today())):
                return "Which day?"
            d["day"] = got
        if time:
            if (t := at(time)) is None:
                return "What time?"
            d["time"], d["length"] = t, d["length"] if d["time"] is not None else 60
        if minutes:
            d["length"] = int(minutes)
            said.append(f"{d['title'] or o.title} now lasts {span(int(minutes), d['time'] is None)}.")
        if day or time:
            said.insert(0, f"Moved {o.title} to {d['day']:%A} {d['day'].day} {d['day']:%B}" + (f" at {d['time'] // 60:02d}:{d['time'] % 60:02d}." if d["time"] is not None else "."))
        if title.strip():
            d["title"] = title.strip()
            said.append(f"Renamed {o.title} to {d['title']}.")
        if place.strip():
            d["place"] = place.strip()
            said.append(f"{d['title']} is now at {d['place']}.")
        if reminder not in (None, ""):
            d["reminder"] = None if int(reminder) < 0 else int(reminder)
            said.append(f"{d['title']} now has {'no reminder' if d['reminder'] is None else 'a reminder ' + spoken(d['reminder'])}.")
        if calendar:
            if not (cal := next((c for c in self.writable() if self.cal_name(c).casefold() == calendar.casefold().strip()), None)):
                return f"There's no {calendar} calendar I can write to."
            d["cal"] = cal
            said.append(f"Moved {d['title'] or o.title} to {self.cal_name(cal)}.")
        if d == self.draft_of(o):
            return f"What should I change about {o.title}?"
        self.settle()
        saved = self.write(o, d, f"Changed “{d['title'] or o.title}”")
        self.refill(saved)
        return " ".join(said)

    def tool_delete_event(self, call_id, event, on=""):
        o, problem = self.pick(event, on)
        if problem:
            return problem
        if o.birthday:
            return "Birthdays come from Contacts."
        if o.cal.name in self.readonly:
            return f"{self.cal_name(o.cal)} is read only."
        self.settle()
        self.delete(o)
        return f"Deleted {o.title} on {short(o.day)}. Say undo to bring it back."

    def tool_undo_calendar(self, call_id):
        if not self.undo:
            return "There's nothing to undo."
        o, message = self.restore()
        return f"Undone: {message}." + (f" {o.title} is on {short(o.day)}" + (f" at {o.start:%H:%M}." if not o.allday else ".") if o and not o.repeats else "")

    def tool_sync_calendar(self, call_id):
        if not self.acct:
            self.account_tap()
            return "There's no account; set one up in Contacts."
        self.sync(call_id)


def o_text(o, d=None):
    when = "all day" if o.allday else f"at {o.start:%H:%M}" + (f" {short(o.day)}" if d is None and o.day != date.today() else "")
    return f"{o.title} {when}" + (f" at {o.place}" if o.place else "")


Agenda().run(sys.argv)
