import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from phoneos import U, App, clock, label, length, log, open_app, pause_others, sway
from gi.repository import GLib, Gst, Gtk

DATA = Path.home() / ".local/share/phoneos/clock.json"
BAR = Path.home() / ".cache/phoneos/bar"
NEXT = Path.home() / ".cache/phoneos/clock-next"
SOUND = Path("/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga")
SPEAKER = "alsa_output.platform-sound.HiFi__Speaker__sink"
UNDO_S, SNOOZE_S, SILENCE_S, CATCH_S, FADE_S = 6, 540, 600, 1800, 20
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
CSS = f"""
.heading {{ font-size: {28 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {8 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {6 * U}px {12 * U}px; min-height: {42 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.section {{ color: #7a7a8c; font-size: {12 * U}px; letter-spacing: 0.06em; margin: {14 * U}px {12 * U}px {4 * U}px; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.missed {{ color: #f87171; font-size: {17 * U}px; }}
.big {{ color: #ffffff; font-size: {48 * U}px; font-weight: 300; }}
.sub {{ color: #9a9aa8; font-size: {13 * U}px; }}
.off .big, .off .sub, .big.paused {{ color: #5a5a6a; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; margin: {40 * U}px {12 * U}px; }}
.undo {{ color: #3b82f6; font-size: {17 * U}px; }}
.edit {{ font-size: {96 * U}px; font-weight: 200; border-bottom: {3 * U}px solid transparent; }}
.edit.sel {{ border-color: #3b82f6; }}
.chip.sel {{ border-color: #ffffff; }}
.chips {{ margin: {24 * U}px {24 * U}px {16 * U}px; }}
.chip {{ font-size: {15 * U}px; min-width: {36 * U}px; min-height: {36 * U}px; border-radius: 999px; background: #1c1c28; color: #9a9aa8; border: {2 * U}px solid transparent; }}
.chip.on {{ background: #3b82f6; color: #ffffff; }}
entry {{ background: #1c1c26; color: #ffffff; border: {2 * U}px solid transparent; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {6 * U}px {24 * U}px; font-size: {18 * U}px; caret-color: #3b82f6; }}
entry.sel {{ border-color: #3b82f6; }}
.when {{ color: #9a9aa8; font-size: {15 * U}px; margin-top: {16 * U}px; }}
.ringtime {{ font-size: {112 * U}px; font-weight: 200; margin-top: {60 * U}px; }}
.ringname {{ font-size: {24 * U}px; }}
"""


def norm(text):
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.h ](\d{1,2}))?\s*([ap]\.?m\.?)?\s*", re.sub(r"o'?clock", "", str(text or ""), flags=re.I), re.I)
    if not m:
        return None
    h, mi = int(m[1]), int(m[2] or 0)
    if m[3]:
        h = h % 12 + (12 if m[3][0].lower() == "p" else 0)
    return f"{h:02d}:{mi:02d}" if h < 24 and mi < 60 else None


def parse_days(text):
    text = str(text or "").lower().strip()
    if text in ("", "once", "none", "one time"):
        return []
    if "weekday" in text:
        return [0, 1, 2, 3, 4]
    if "weekend" in text:
        return [5, 6]
    if re.search(r"every ?day|daily|all", text):
        return list(range(7))
    return sorted({DAYS.index(w[:3].title()) for w in re.findall(r"[a-z]+", text) if w[:3].title() in DAYS})


def days_text(a):
    d = a["days"]
    return {(): "Once", (0, 1, 2, 3, 4): "Weekdays", (5, 6): "Weekends", tuple(range(7)): "Every day"}.get(tuple(d)) or ", ".join(DAYS[i] for i in d)


def moments(a, now, back):
    h, m = map(int, a["time"].split(":"))
    base = datetime.fromtimestamp(now).replace(hour=h, minute=m, second=0, microsecond=0)
    for k in range(8):
        when = base - timedelta(days=k) if back else base + timedelta(days=k)
        if not a["days"] or when.weekday() in a["days"]:
            yield when.timestamp()


def due(a, now):
    past = [t for t in moments(a, now, True) if t <= now] + ([a["snoozed"]] if a.get("snoozed") and a["snoozed"] <= now else [])
    return max(past, default=0)


def upcoming(a, now):
    if a.get("snoozed") and a["snoozed"] > now:
        return a["snoozed"]
    return min((t for t in moments(a, now, False) if t > now), default=None)


def left(t, now):
    return t["left"] if t.get("left") is not None else max(t["ends"] - now, 0)


def secs(s):
    s = int(s)
    return length(s) if s >= 60 and s % 60 == 0 or s >= 600 else f"{s // 60} min {s % 60} s" if s >= 60 else f"{s} s"


def truth(value):
    return str(value).lower() in ("true", "1", "on", "yes")


class Clock(App):
    name = "Clock"
    css = CSS

    def build(self):
        self.load()
        self.items, self.at, self.ringing, self.removed, self.undo_until, self.marks, self.pipe = [], None, [], None, 0, {}, None
        self.editing, self.field, self.timer_len, self.seen, self.viewing = None, 0, 600, 0, None
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.list.connect("row-activated", lambda _, row: self.highlight(row.get_index()) or self.gesture("tap"))
        self.list.set_header_func(self.header)
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        browse = self.column(label("Clock", "heading"), self.scroll)

        self.hour, self.minute = self.tappable(Gtk.Label(css_classes=["edit"]), 0), self.tappable(Gtk.Label(css_classes=["edit"]), 1)
        face = Gtk.Box(halign=Gtk.Align.CENTER, margin_top=int(40 * U))
        for w in (self.hour, Gtk.Label(label=":", css_classes=["edit"]), self.minute):
            face.append(w)
        self.chips = [self.tappable(Gtk.Label(label=d[0], css_classes=["chip"], hexpand=True), i + 2) for i, d in enumerate(DAYS)]
        chips = Gtk.Box(spacing=int(6 * U), css_classes=["chips"], homogeneous=True)
        for chip in self.chips:
            chips.append(chip)
        self.alarm_name = Gtk.Entry(placeholder_text="Label")
        self.alarm_name.connect("activate", lambda _: self.keyboard(False))
        self.alarm_when = Gtk.Label(css_classes=["when"])
        alarm = self.column(label("Alarm", "heading"), face, chips, self.alarm_name, self.alarm_when)

        self.length = Gtk.Label(css_classes=["edit"], margin_top=int(40 * U))
        self.timer_name = Gtk.Entry(placeholder_text="Label")
        self.timer_name.connect("activate", lambda _: self.keyboard(False))
        self.timer_when = Gtk.Label(css_classes=["when"])
        timer = self.column(label("Timer", "heading"), self.length, self.timer_name, self.timer_when)

        self.ring_time, self.ring_name, self.ring_how = Gtk.Label(css_classes=["ringtime"]), label("", "ringname", xalign=0.5), Gtk.Label(css_classes=["when"])
        ring = self.column(self.ring_time, self.ring_name, self.ring_how)

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        for name, page in (("list", browse), ("alarm", alarm), ("timer", timer), ("ring", ring)):
            self.pages.add_named(page, name)
        self.refill()
        GLib.idle_add(lambda: self.tick() and False)
        GLib.timeout_add_seconds(1, self.tick)
        return self.pages

    def column(self, *widgets):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for w in widgets:
            box.append(w)
        return box

    def tappable(self, widget, field):
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.pick(field) or (self.field >= 2 and self.edit_tap()))
        widget.add_controller(click)
        return widget

    def load(self):
        self.problem = ""
        try:
            self.data = json.loads(DATA.read_text()) if DATA.exists() else {}
        except (ValueError, OSError):
            DATA.replace(DATA.with_suffix(".json.bad"))
            self.data, self.problem = {}, f"Couldn't read your alarms; started fresh. The old file is ~/{DATA.relative_to(Path.home())}.bad"
        self.data.setdefault("alarms", [])
        self.data.setdefault("timers", [])
        self.data.setdefault("timer_length", 600)
        for a in self.data["alarms"]:
            a.setdefault("rang", time.time())
            a.setdefault("snoozed", None)
            a.setdefault("label", "")

    def save(self):
        DATA.parent.mkdir(parents=True, exist_ok=True)
        tmp = DATA.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1))
        tmp.replace(DATA)

    def changed(self, keep=None):
        self.save()
        self.refill(keep)
        self.update()

    def alarm(self, aid):
        return next((a for a in self.data["alarms"] if a["id"] == aid), None)

    def timer(self, tid):
        return next((t for t in self.data["timers"] if t["id"] == tid), None)

    def refill(self, keep=None):
        alarms = sorted(self.data["alarms"], key=lambda a: a["time"])
        timers = sorted(self.data["timers"], key=lambda t: left(t, time.time()))
        self.items = ([("undo", None)] if self.removed and time.time() < self.undo_until else []) + ([("problem", None)] if self.problem else []) + ([("missed", None)] if self.data.get("missed") else []) + [("new-alarm", None), ("new-timer", None)]
        self.items += [("timer", t["id"]) for t in timers] + [("alarm", a["id"]) for a in alarms] + ([] if alarms else [("none", None)])
        self.list.remove_all()
        self.counts = {}
        for kind, iid in self.items:
            if kind in ("undo", "problem", "missed", "new-alarm", "new-timer", "none"):
                text = {"undo": f"{'Deleted' if self.removed and self.removed[0] == 'alarm' else 'Cancelled'} {self.removed and self.removed[2]} · tap to undo", "problem": self.problem, "missed": f"Missed {self.data.get('missed')}", "new-alarm": "+ Alarm", "new-timer": "+ Timer", "none": "No alarms"}[kind]
                self.list.append(label(text, "missed" if kind in ("missed", "problem") else "sub" if kind == "none" else "undo" if kind == "undo" else "name", wrap=kind == "problem", lines=3))
                continue
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            if kind == "timer":
                t = self.timer(iid)
                row.append(label(t["label"] or "Timer", "sub"))
                self.counts[iid] = label("", "big")
                row.append(self.counts[iid])
            else:
                a = self.alarm(iid)
                row.append(label(a["time"], "big"))
                row.append(label(" · ".join(filter(None, (self.when_words(a), a["label"]))), "sub"))
                if not a["on"]:
                    row.add_css_class("off")
            self.list.append(row)
        self.at = None
        keys = [i[1] or i[0] for i in self.items]
        self.highlight(keys.index(keep) if keep in keys else 0)

    def when_words(self, a):
        if a["days"] or not a["on"]:
            return days_text(a)
        nxt = upcoming(a, time.time())
        return "Today" if nxt and datetime.fromtimestamp(nxt).date() == datetime.now().date() else "Tomorrow"

    def header(self, row, before):
        kind = self.items[row.get_index()][0]
        prev = before and self.items[before.get_index()][0]
        title = {"timer": "TIMERS", "alarm": "ALARMS", "none": "ALARMS"}.get(kind)
        row.set_header(label(title, "section") if title and prev != kind else None)

    def highlight(self, at):
        if self.at is not None and (old := self.list.get_row_at_index(self.at)):
            old.remove_css_class("highlight")
        self.at = at
        if row := self.list.get_row_at_index(at):
            row.add_css_class("highlight")
            GLib.idle_add(self.reveal, row)
        self.hints()

    def reveal(self, row):
        ok, bounds = row.compute_bounds(self.list)
        if ok:
            self.scroll.get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def current(self):
        return self.items[self.at] if self.at is not None and self.at < len(self.items) else (None, None)

    def rings_in(self, a, now):
        if not a["on"]:
            return "Off"
        if a.get("snoozed") and a["snoozed"] > now:
            return f"Snoozed until {datetime.fromtimestamp(a['snoozed']):%H:%M}"
        nxt = upcoming(a, now)
        return f"Rings in {length(nxt - now)}" if nxt - now < 86400 else f"Rings {datetime.fromtimestamp(nxt):%A at %H:%M}"

    def hints(self):
        page, now = self.pages.get_visible_child_name(), time.time()
        if page == "ring" and self.ringing:
            r = self.ringing[0]
            snoozes = r["kind"] == "alarm" and (self.alarm(r["id"]) or {}).get("snoozes", 0)
            return self.hint(tap="alarm-symbolic", hold="process-stop-symbolic", confirm="1" if r["kind"] == "alarm" else "", label=f"Snoozed {snoozes}×" if snoozes else "")
        if page == "alarm":
            tap = "go-next-symbolic" if self.field < 2 else "object-select-symbolic" if self.field < 9 else "input-keyboard-symbolic"
            return self.hint(wheel="1", tap=tap, left="go-previous-symbolic", right="go-next-symbolic", down="alarm-symbolic", up="user-trash-symbolic", label=self.rings_in(self.draft(), now))
        if page == "timer" and self.timer(self.viewing):
            paused = self.timer(self.viewing).get("left") is not None
            return self.hint(tap="media-playback-start-symbolic" if paused else "media-playback-pause-symbolic", up="user-trash-symbolic")
        if page == "timer":
            return self.hint(wheel="1", tap="media-playback-start-symbolic", down="input-keyboard-symbolic")
        kind, iid = self.current()
        a = kind == "alarm" and self.alarm(iid)
        tap = {"undo": "edit-undo-symbolic", "new-alarm": "list-add-symbolic", "new-timer": "list-add-symbolic", "alarm": "go-next-symbolic", "timer": "go-next-symbolic", "missed": "object-select-symbolic", "problem": "object-select-symbolic"}.get(kind, "")
        self.hint(navigate="1", tap=tap, label=self.rings_in(a, now) if a else "")

    def gesture(self, g):
        page = self.pages.get_visible_child_name()
        if page == "ring":
            if g == "tap":
                self.snooze()
            elif g == "hold":
                self.stop()
            elif g == "back":
                open_app("org.phoneos.Home")
        elif page == "alarm":
            self.alarm_gesture(g)
        elif page == "timer" and self.timer(self.viewing):
            if g == "tap":
                self.pause(self.timer(self.viewing), self.timer(self.viewing).get("left") is not None)
            elif g == "up":
                self.show("list")
                self.remove("timer", self.viewing)
                self.banner()
            elif g == "back":
                self.show("list")
        elif page == "timer":
            if g.startswith("wheel-"):
                n = int(g.split(":")[1]) * (1 if g.startswith("wheel-next") else -1)
                self.timer_len = min(max(self.timer_len + 60 * n, 60), 86340)
                self.length.set_label(clock(self.timer_len))
            elif g == "tap":
                self.start_timer(self.timer_len, self.timer_name.get_text().strip())
            elif g == "down":
                self.type(self.timer_name)
            elif g == "back":
                self.show("list")
        elif g == "back":
            open_app("org.phoneos.Home")
        elif g in ("drag-up", "drag-down"):
            self.highlight(min(max((self.at or 0) + (1 if g == "drag-down" else -1), 0), len(self.items) - 1))
        elif g == "tap" and self.current()[0] == "undo":
            self.tool_restore_alarm("")
        else:
            self.list_gesture(g, *self.current())

    def list_gesture(self, g, kind, iid):
        if g == "tap" and kind == "new-alarm":
            self.open_alarm(None)
        elif g == "tap" and kind == "new-timer":
            self.open_timer(None)
        elif g == "tap" and kind == "missed":
            self.data.pop("missed", None)
            self.changed()
        elif g == "tap" and kind == "problem":
            self.problem = ""
            self.changed()
        elif g == "tap" and kind == "alarm":
            self.open_alarm(self.alarm(iid))
        elif g == "tap" and kind == "timer":
            self.open_timer(iid)

    def open_timer(self, tid):
        self.viewing, self.timer_len = tid, self.data["timer_length"]
        self.length.set_label(clock(self.timer_len))
        self.timer_name.set_text("")
        self.timer_name.set_visible(not tid)
        self.show("timer")
        self.update()

    def show(self, page):
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name(page)
        self.hints()

    def type(self, entry):
        entry.grab_focus()
        self.keyboard(True)

    def open_alarm(self, a):
        nxt = datetime.now().replace(minute=0, second=0) + timedelta(hours=1)
        self.editing = {**a, "on": True} if a else {"id": f"a{int(time.time())}", "time": f"{nxt:%H}:00", "days": [], "label": "", "on": True, "snoozed": None}
        self.alarm_name.set_text(self.editing["label"])
        self.original = self.draft()
        self.pick(0)
        self.show("alarm")

    def draft(self):
        return {**self.editing, "snoozed": None, "label": self.alarm_name.get_text().strip()}

    def pick(self, field):
        self.field = field
        h, m = self.editing["time"].split(":")
        self.hour.set_label(h)
        self.minute.set_label(m)
        for w, f in ((self.hour, 0), (self.minute, 1), (self.alarm_name, 9), *((c, i + 2) for i, c in enumerate(self.chips))):
            (w.add_css_class if f == field else w.remove_css_class)("sel")
        for i, c in enumerate(self.chips):
            (c.add_css_class if i in self.editing["days"] else c.remove_css_class)("on")
        self.alarm_when.set_label(self.rings_in(self.draft(), time.time()))
        self.hints()

    def edit_tap(self):
        if 2 <= self.field < 9:
            self.editing["days"] = sorted(set(self.editing["days"]) ^ {self.field - 2})
        self.pick(self.field)

    def alarm_gesture(self, g):
        if g.startswith("wheel-"):
            n = int(g.split(":")[1]) * (1 if g.startswith("wheel-next") else -1)
            h, m = map(int, self.editing["time"].split(":"))
            if self.field == 0:
                h = (h + n) % 24
            elif self.field == 1:
                m = (m + n) % 60
            else:
                return self.pick(min(max(self.field + (1 if n > 0 else -1), 0), 9))
            self.editing["time"] = f"{h:02d}:{m:02d}"
            self.pick(self.field)
        elif g in ("left", "right"):
            self.pick(min(max(self.field + (1 if g == "right" else -1), 0), 9))
        elif g == "tap":
            self.pick(self.field + 1) if self.field < 2 else self.edit_tap() if self.field < 9 else self.type(self.alarm_name)
        elif g == "down":
            self.editing["on"] = not self.editing["on"]
            self.pick(self.field)
        elif g == "up" and self.alarm(self.editing["id"]):
            self.show("list")
            self.remove("alarm", self.editing["id"])
            self.banner()
        elif g == "up" or g == "back" and self.draft() == self.original:
            self.show("list")
        elif g == "back":
            a = self.draft()
            a["rang"] = time.time()
            self.data["alarms"] = [x for x in self.data["alarms"] if x["id"] != a["id"]] + [a]
            log(f"clock alarm saved {a['time']} {a['days']}")
            self.show("list")
            self.changed(a["id"])

    def switch(self, a, on):
        a.update(on=on, snoozed=None, rang=time.time())
        self.changed(a["id"])
        return f"{a['time']} alarm {'on, ' + self.rings_in(a, time.time()).replace("Rings", "rings") if on else 'off'}"

    def remove(self, kind, iid):
        now = time.time()
        if kind == "alarm":
            item = self.alarm(iid)
            self.data["alarms"].remove(item)
            what = f"the {item['time']} alarm"
        else:
            item = self.timer(iid)
            self.data["timers"].remove(item)
            item = {**item, "left": left(item, now), "ends": None, "run": item.get("left") is None}
            what = f"the {item['label'] or secs(item['length'])} timer"
        self.removed = (kind, item, what)
        if any(r["id"] == iid for r in self.ringing):
            self.ringing = [r for r in self.ringing if r["id"] != iid]
            self.done()
        at = self.at
        self.changed()
        self.highlight(min(at or 0, len(self.items) - 1))
        return what

    def banner(self):
        self.undo_until = time.time() + UNDO_S
        self.refill("undo")
        GLib.timeout_add_seconds(UNDO_S, self.unbanner)

    def unbanner(self):
        if self.items[0][0] == "undo" and time.time() >= self.undo_until:
            self.refill(self.current()[1] or self.current()[0])
        return False

    def pause(self, t, resume):
        now = time.time()
        if resume and t.get("left") is not None:
            t.update(ends=now + t["left"], left=None)
        elif not resume and t.get("left") is None:
            t.update(left=max(t["ends"] - now, 0), ends=None)
        self.changed(t["id"])
        return f"{t['label'] or 'Timer'} {'running' if resume else 'paused'}, {clock(left(t, now))} left"

    def start_timer(self, total, label):
        now = time.time()
        t = {"id": f"t{int(now * 1000)}", "label": label, "length": total, "ends": now + total, "left": None}
        self.data["timers"].append(t)
        self.data["timer_length"] = total
        log(f"clock timer {total} {label}")
        if self.pages.get_visible_child_name() == "timer":
            self.show("list")
        self.changed(t["id"])
        return f"Timer {secs(total)}{' for ' + label if label else ''}, rings at {datetime.fromtimestamp(t['ends']):%H:%M}"

    def tick(self):
        now = time.time()
        for a in self.data["alarms"]:
            d = due(a, now)
            if not a["on"] or d <= a["rang"] or any(r["id"] == a["id"] for r in self.ringing):
                continue
            if d < now - CATCH_S:
                self.missed(a, d)
            else:
                self.ring("alarm", a["id"])
        for t in self.data["timers"]:
            if t.get("ends") and t["ends"] <= now and not any(r["id"] == t["id"] for r in self.ringing):
                self.ring("timer", t["id"])
        if self.ringing and now - self.ringing[0]["since"] > SILENCE_S:
            r = self.ringing[0]
            log(f"clock silenced {r['id']}")
            if r["kind"] == "alarm" and (a := self.alarm(r["id"])):
                self.missed(a, due(a, now))
            self.stop(silenced=True)
        return self.update(now)

    def update(self, now=None):
        now = now or time.time()
        if self.pipe:
            self.pipe.get_by_name("fade").set_property("volume", min(0.15 + 0.85 * (now - self.ringing[0]["since"]) / FADE_S, 1.0) if self.ringing else 0)
        for iid, w in self.counts.items():
            if t := self.timer(iid):
                w.set_label(clock(left(t, now)) + (" · paused" if t.get("left") is not None else ""))
                (w.add_css_class if t.get("left") is not None else w.remove_css_class)("paused")
        if self.ringing:
            r = self.ringing[0]
            a = self.alarm(r["id"]) if r["kind"] == "alarm" else None
            t = self.timer(r["id"]) if r["kind"] == "timer" else None
            self.ring_time.set_label(a["time"] if a else time.strftime("%H:%M"))
            self.ring_name.set_label((a["label"] or "Alarm") if a else f"Timer · {t['label']}" if t and t["label"] else "Timer")
            self.ring_how.set_label("Tap to snooze 9 min · hold to stop" if a else "Tap for one more minute · hold to stop")
        page = self.pages.get_visible_child_name()
        if page == "timer" and (t := self.timer(self.viewing)):
            self.length.set_label(clock(left(t, now)))
            self.timer_when.set_label(" · ".join(filter(None, (t["label"], "Paused" if t.get("left") is not None else f"rings at {datetime.fromtimestamp(t['ends']):%H:%M}"))))
        elif page == "timer":
            self.timer_when.set_label(f"Rings at {datetime.fromtimestamp(now + self.timer_len):%H:%M}")
        if page == "alarm":
            self.alarm_when.set_label(self.rings_in(self.draft(), now))
        self.publish(now)
        self.hints()
        return True

    def missed(self, a, d):
        log(f"clock missed {a['time']}")
        self.data["missed"] = " ".join(filter(None, (a["time"], a["label"])))
        a.update(rang=d, snoozed=None, snoozes=0, on=a["on"] and bool(a["days"]))
        self.save()
        self.refill()

    def publish(self, now):
        ons = [(upcoming(a, now), a) for a in self.data["alarms"] if a["on"]]
        ons = sorted((x for x in ons if x[0]), key=lambda x: x[0])
        running = sorted((t for t in self.data["timers"] if t.get("ends")), key=lambda t: t["ends"])
        paused = [t for t in self.data["timers"] if t.get("left") is not None]
        kinds = [r["kind"] for r in self.ringing]
        snoozed = [a for a in self.data["alarms"] if a.get("snoozed") and a["snoozed"] > now]
        alarm = "ringing" if "alarm" in kinds else f"missed {self.data['missed'].split()[0]}" if self.data.get("missed") else f"{datetime.fromtimestamp(snoozed[0]['snoozed']):%H:%M}" if snoozed else ons[0][1]["time"] if ons and ons[0][0] - now < 86400 else ""
        timer = "ringing" if "timer" in kinds else clock(running[0]["ends"] - now) if running else f"{clock(paused[0]['left'])} paused" if paused else ""
        self.write(BAR / "Alarm", alarm)
        self.write(BAR / "Timer", timer)
        soonest = min([x[0] for x in ons] + [t["ends"] for t in running], default=None)
        self.write(NEXT, str(int(soonest)) if soonest else "")
        parts = [f"ringing: {self.ring_name.get_label()}"] if self.ringing else []
        if ons:
            a = ons[0][1]
            parts.append(f"next alarm {a['time']} {a['label']}".rstrip() + (f", snoozed until {datetime.fromtimestamp(ons[0][0]):%H:%M}" if a.get("snoozed") else "") + f", in {length(ons[0][0] - now)}")
        parts += [f"timer {t['label'] or ''} {clock(left(t, now))} left{' (paused)' if t.get('left') is not None else ''}".replace("  ", " ") for t in running + paused]
        self.state_text("Clock: " + ("; ".join(parts) if parts else "no alarms on, no timers"))
        self.context("Andy's alarms: " + (", ".join(f"{a['time']} {days_text(a).lower()}{' ' + a['label'] if a['label'] else ''} ({'on' if a['on'] else 'off'})" for a in sorted(self.data["alarms"], key=lambda a: a["time"])) or "none") + ".")

    def write(self, path, text):
        if self.marks.get(path) != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            self.marks[path] = text

    def ring(self, kind, iid):
        log(f"clock ring {kind} {iid}")
        self.ringing.append({"kind": kind, "id": iid, "since": time.time()})
        if len(self.ringing) > 1:
            return
        for delay in (0, 1, 3):
            GLib.timeout_add_seconds(delay, self.wake)
        pause_others(self.name)
        self.sound(True)
        self.show("ring")

    def wake(self):
        if self.ringing:
            sway("output * power on; input type:touch events enabled")
            open_app("org.phoneos.Clock")
        return False

    def sound(self, on):
        if self.pipe:
            self.pipe.set_state(Gst.State.NULL)
            self.pipe = None
        if not on and self.data.get("volume"):
            sink, vol, mute = self.data.pop("volume")
            subprocess.run(["pactl", "set-sink-volume", sink, vol])
            subprocess.run(["pactl", "set-sink-mute", sink, mute])
            self.save()
        if not on:
            return
        sinks = subprocess.run(["pactl", "list", "short", "sinks"], capture_output=True, text=True).stdout
        sink = SPEAKER if SPEAKER in sinks else "@DEFAULT_SINK@"
        vol = re.search(r"(\d+)%", subprocess.run(["pactl", "get-sink-volume", sink], capture_output=True, text=True).stdout)
        mute = "1" if "yes" in subprocess.run(["pactl", "get-sink-mute", sink], capture_output=True, text=True).stdout else "0"
        if vol:
            self.data.setdefault("volume", [sink, f"{vol[1]}%", mute])
            self.save()
            subprocess.run(["pactl", "set-sink-volume", sink, f"{max(int(vol[1]), 70)}%"])
            subprocess.run(["pactl", "set-sink-mute", sink, "0"])
        src = f'filesrc location="{SOUND}" ! decodebin' if SOUND.exists() else "audiotestsrc wave=sine freq=880"
        if not SOUND.exists():
            log("clock sound fallback")
        log(f"clock ring sound {sink}")
        self.pipe = Gst.parse_launch(f"{src} ! audioconvert ! audioresample ! volume name=fade volume=0.15 ! pulsesink {'device=' + SPEAKER if sink == SPEAKER else ''}")
        bus = self.pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", lambda *_: self.pipe and self.pipe.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH, 0))
        bus.connect("message::error", lambda _, m: log(f"clock sound error {m.parse_error()[0].message}"))
        self.pipe.set_state(Gst.State.PLAYING)

    def done(self):
        if not self.ringing:
            self.sound(False)
            if self.pages.get_visible_child_name() == "ring":
                self.show("list")
        self.update()

    def snooze(self):
        r = self.ringing.pop(0)
        now = time.time()
        if r["kind"] == "alarm":
            a = self.alarm(r["id"])
            a.update(rang=now, snoozed=now + SNOOZE_S, snoozes=a.get("snoozes", 0) + 1)
            reply = f"Snoozed until {datetime.fromtimestamp(a['snoozed']):%H:%M}"
        else:
            t = self.timer(r["id"])
            t["ends"] = now + 60
            reply = "One more minute"
        log(f"clock snooze {r['id']}")
        self.save()
        self.refill(r["id"])
        self.done()
        return reply

    def stop(self, silenced=False):
        r = self.ringing.pop(0)
        if r["kind"] == "alarm" and (a := self.alarm(r["id"])):
            if not silenced:
                a.update(rang=time.time(), snoozed=None, snoozes=0, on=a["on"] and bool(a["days"]))
        elif t := self.timer(r["id"]):
            self.data["timers"].remove(t)
        log(f"clock stop {r['id']}")
        self.save()
        self.refill()
        self.done()
        return "Stopped"

    def shown(self, active):
        if not active:
            if self.win.get_focus():
                self.keyboard(False)
            if self.seen and time.time() - self.seen > 3 and self.data.pop("missed", None):
                self.changed()
            return
        self.seen = time.time() if self.data.get("missed") else 0
        if self.ringing and self.pages.get_visible_child_name() != "ring":
            self.show("ring")

    def find(self, text):
        t = norm(text)
        hits = [a for a in self.data["alarms"] if a["time"] == t or not t and str(text).strip() and str(text).lower().strip() in a["label"].lower()]
        if hits:
            return hits[0], None
        have = [a["time"] for a in sorted(self.data["alarms"], key=lambda a: a["time"])]
        have = ", ".join(have[:-1]) + " and " + have[-1] if len(have) > 1 else "".join(have)
        return None, f"There's no alarm at {t or text}." + (f" You have {have}." if have else " You have no alarms.")

    def tool_set_alarm(self, call_id, time="", days=None, label=None, move_from=""):
        t = norm(time)
        if not t:
            return "Say a time like 7:30 or 19:30"
        a, problem = self.find(move_from) if move_from else (next((x for x in self.data["alarms"] if x["time"] == t), None), None)
        if problem:
            return problem
        if not a:
            a = {"id": f"a{int(datetime.now().timestamp() * 1000)}", "days": [], "label": ""}
            self.data["alarms"].append(a)
        a.update(time=t, on=True, snoozed=None, snoozes=0, rang=datetime.now().timestamp())
        if days is not None and str(days).strip():
            a["days"] = parse_days(days)
        if label:
            a["label"] = str(label).strip()
        self.changed(a["id"])
        return f"Alarm set for {t} {days_text(a).lower()}{', ' + a['label'] if a['label'] else ''}, {self.rings_in(a, datetime.now().timestamp()).replace("Rings", "rings")}"

    def tool_list_alarms(self, call_id):
        now = time.time()
        if not self.data["alarms"]:
            return "No alarms"
        return "; ".join(f"{a['time']} {days_text(a).lower()}{' (' + a['label'] + ')' if a['label'] else ''}, " + (self.rings_in(a, now).replace("Rings", "next") if a["on"] else "off") for a in sorted(self.data["alarms"], key=lambda a: a["time"]))

    def tool_switch_alarm(self, call_id, time="", on=True):
        a, problem = self.find(time)
        return problem or self.switch(a, truth(on))

    def tool_delete_alarm(self, call_id, time=""):
        a, problem = self.find(time)
        if problem:
            return problem
        self.remove("alarm", a["id"])
        return f"Deleted the {a['time']} alarm. Say 'bring it back' to undo."

    def tool_restore_alarm(self, call_id):
        if not self.removed:
            return "There's nothing to bring back"
        kind, item, what = self.removed
        self.removed = None
        if kind == "alarm":
            item.update(rang=time.time(), snoozed=None)
            self.data["alarms"].append(item)
        else:
            if item.pop("run"):
                item.update(ends=time.time() + item["left"], left=None)
            self.data["timers"].append(item)
        self.undo_until = 0
        self.changed(item["id"])
        return f"Brought back {what}"

    def tool_set_timer(self, call_id, hours=0, minutes=0, seconds=0, label=""):
        total = int(hours or 0) * 3600 + int(minutes or 0) * 60 + int(seconds or 0)
        if not 0 < total < 86400:
            return "Say how long, up to 24 hours"
        return self.start_timer(total, str(label or "").strip())

    def pick_timer(self, label, running=None):
        now, label = time.time(), re.sub(r"\btimers?\b", "", str(label or "")).strip()
        timers = sorted((t for t in self.data["timers"] if running is None or (t.get("left") is None) == running), key=lambda t: left(t, now))
        if not label:
            return (timers or [None])[0], None
        named = [t for t in timers if label.lower() in t["label"].lower()]
        if not named and running is not None and any(label.lower() in t["label"].lower() for t in self.data["timers"]):
            return None, f"The {label} timer is already {'paused' if running else 'running'}"
        have = ", ".join(f"{t['label'] or 'a timer'} {clock(left(t, now))}" for t in timers)
        return (named or [None])[0], None if named else f"There's no {label} timer." + (f" You have {have}." if have else "")

    def tool_time_left(self, call_id):
        now = time.time()
        timers = sorted(self.data["timers"], key=lambda t: left(t, now))
        return "; ".join(f"{t['label'] or 'Timer'}: {secs(left(t, now))} left{' (paused)' if t.get('left') is not None else ''}" for t in timers) or "No timer is running"

    def tool_pause_timer(self, call_id, resume=False, label=""):
        t, problem = self.pick_timer(label, not truth(resume))
        return self.pause(t, truth(resume)) if t else problem or ("No timer is paused" if truth(resume) else "No timer is running")

    def tool_resume_timer(self, call_id, label=""):
        return self.tool_pause_timer(call_id, True, label)

    def tool_cancel_timer(self, call_id, label=""):
        t, problem = self.pick_timer(label)
        if not t:
            return problem or "No timer is running"
        return f"Cancelled {self.remove('timer', t['id'])}. Say 'bring it back' to undo."

    def tool_snooze_alarm(self, call_id):
        return self.snooze() if self.ringing else "Nothing is ringing"

    def tool_stop_alarm(self, call_id):
        return self.stop() if self.ringing else "Nothing is ringing"


Gst.init(None)
Clock().run(sys.argv)
