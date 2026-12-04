import json
import math
from pathlib import Path
import re
import signal
import subprocess
import threading
import time

from glide import Glide, Words
from phoneos import SCREEN, U, band, log, open_app, style

from gi.repository import Gio, GLib, Gtk, Pango

STILL, MOVE, EDGE, NOTCH = 3 * U, 12 * U, 52 * U, 26 * U
TUNING = Path.home() / ".config/phoneos/gestures.json"
REPORT = Path.home() / ".cache/phoneos/last-gesture"
TUNE = {"flick_speed": 1.0, "swipe_speed": 0.35, "decide": 30, "wheel_arm_ms": 250, "hold_ms": 400, "wheel_step": 30, "deadzone": 20}
DECAY, STOP_SPEED, TRAIL = 0.998, 0.05 * U, 0.1
BAR = int(36 * U)
CARET = 8 * U
CONFIRM_S = 1.0
SPIN_S, TAIL, SEGMENTS = 1.2, 0.35, 24
TAP_WAIT_MS = 250
WHEEL_FAST, SEGMENT = math.radians(360), 6 * U
WHEEL_PAUSE, WHEEL_RAMP_S, WHEEL_MOST, WHEEL_DRAGS, SHARP, SMOOTH = 0.35, 5, 250, 6, math.radians(90), 0.35
DEFAULT = {}
WORDS = Path(__file__).with_name("words-en-gb.txt")
LEARNED = Path.home() / ".local/share/phoneos/words.txt"
ENDS = " .,?!;:"
HINTS = ("up", "down", "left", "right", "tap", "hold")
CSS = f"""
.pad {{ background: #16161e; border: 1px solid #23232e; border-radius: {32 * U}px; margin: {8 * U}px; }}
.side {{ margin: {8 * U}px; }}
.key {{ background: #20202c; border: 1px solid #2a2a38; border-radius: {24 * U}px; min-width: {70 * U}px; padding: 0; -gtk-icon-size: {24 * U}px; color: #8a8aa0; box-shadow: none; }}
.key:active {{ background: #2a2a38; }}
.pad.joined {{ border-top-left-radius: 0; border-top-right-radius: 0; border-top-color: #2a2a38; }}
.sheet {{ background: #1c1c28; border: 1px solid #2a2a38; border-bottom: none; border-radius: {32 * U}px {32 * U}px 0 0; padding: {8 * U}px {24 * U}px {14 * U}px; }}
.grip {{ margin-bottom: {12 * U}px; }}
.head {{ margin-bottom: {10 * U}px; }}
.voice {{ color: #3b82f6; -gtk-icon-size: {16 * U}px; }}
.who {{ color: #b4b4c4; font-weight: 700; letter-spacing: 0.06em; font-size: {12 * U}px; }}
.asked {{ color: #9a9aa8; font-size: {12 * U}px; }}
.sheet scrolledwindow {{ background: none; }}
.reply {{ color: #e8e8ee; font-size: {17 * U}px; line-height: 1.4; }}
window.floating {{ background: none; }}
.pad.glide {{ border-color: #34344a; }}
.pad.rec {{ background: #2a1216; border-color: #ef4444; }}
.pad.listen {{ background: #2a2010; border-color: #f59e0b; }}
.pad.loading {{ background: #0f2418; border-color: #14532d; }}
.loading .dot {{ background: #22c55e; }}
.loading .ring {{ border-color: #14532d; }}
.listen .dot {{ background: #f59e0b; min-width: {16 * U}px; min-height: {16 * U}px; }}
.listen .ring {{ border-color: transparent; }}
.hint {{ color: #5a5a70; -gtk-icon-size: {20 * U}px; margin: {12 * U}px {18 * U}px; }}
.ring {{ border: {U}px solid #23232e; border-radius: 999px; padding: {12 * U}px; margin: {4 * U}px; }}
.ring .hint {{ color: #8a8aa0; -gtk-icon-size: {22 * U}px; margin: 0; }}
.held {{ border: {U}px dashed #34344a; border-radius: 999px; padding: {7 * U}px; margin-top: {10 * U}px; }}
.held .hint {{ -gtk-icon-size: {16 * U}px; margin: 0; }}
.dot {{ background: #34344a; border-radius: 999px; min-width: {10 * U}px; min-height: {10 * U}px; }}
.rec .dot {{ background: #ef4444; min-width: {16 * U}px; min-height: {16 * U}px; }}
.rec .ring {{ border-color: transparent; }}

.keybar {{ background: #2b2b2d; }}
.pick {{ color: #ffffff; font-size: {18 * U}px; border-radius: 8px; margin: {6 * U}px {4 * U}px; }}
.pick.divided {{ background-image: linear-gradient(#48484a, #48484a); background-size: 1px 50%; background-position: left center; background-repeat: no-repeat; }}
.pick.auto {{ background-color: #5a5a5e; }}
.handle {{ background: #5a5a5e; border-radius: 999px; min-width: {36 * U}px; min-height: {4 * U}px; }}
.text {{ color: #e8e8ee; font-size: {16 * U}px; margin: {8 * U}px {24 * U}px 0; }}
.label {{ font-size: {28 * U}px; font-weight: 700; font-feature-settings: "tnum"; }}
"""


class Pad:
    def __init__(self):
        style(CSS)
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.summon, self.app_state = {}, {}
        self.hints = {key: Gtk.Image(css_classes=["hint"]) for key in HINTS}
        self.label = Gtk.Label(css_classes=["label"])
        self.text = Gtk.Label(css_classes=["text"], wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=30, lines=4, ellipsize=Pango.EllipsizeMode.END)
        ring = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["ring"])
        self.centre = ring
        self.dot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["dot"])
        ring.append(self.dot)
        ring.append(self.hints["tap"])
        self.holdring = Gtk.Box(halign=Gtk.Align.CENTER, css_classes=["held"])
        self.holdring.append(self.hints["hold"])
        self.below = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, can_target=False)
        for widget in (self.label, self.text, self.holdring):
            self.below.append(widget)
        row = Gtk.CenterBox(start_widget=self.hints["left"], center_widget=ring, end_widget=self.hints["right"])
        zones = Gtk.CenterBox(orientation=Gtk.Orientation.VERTICAL, css_classes=["zones"])
        zones.set_start_widget(self.hints["up"])
        zones.set_center_widget(row)
        zones.set_end_widget(self.hints["down"])
        overlay = Gtk.Overlay(child=zones, hexpand=True)
        overlay.add_overlay(self.below)
        overlay.connect("get-child-position", self.place)
        self.area = overlay
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(8 * U), css_classes=["side"])
        for icon, gesture in (("go-home-symbolic", "home"), ("go-previous-symbolic", "back")):
            key = Gtk.Button(icon_name=icon, vexpand=True, css_classes=["key"])
            key.connect("clicked", lambda _, g=gesture: self.send(g))
            side.append(key)
        self.pad = Gtk.Box(css_classes=["pad"])
        self.pad.append(side)
        self.pad.append(overlay)
        self.ring = Gtk.DrawingArea(can_target=False, hexpand=True, vexpand=True)
        self.ring.set_draw_func(self.draw)
        self.progress = 0
        shell = Gtk.Overlay(child=self.pad)
        shell.add_overlay(self.ring)
        self.win = band(shell, "bottom", SCREEN.height // 3)
        self.build_sheet()
        self.handle = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["handle"])
        self.picks = [Gtk.Label(visible=False, ellipsize=Pango.EllipsizeMode.END, css_classes=["pick"]) for i in range(3)]
        self.keybar = band(Gtk.Box(css_classes=["keybar"], homogeneous=True, hexpand=True, vexpand=True), "bottom", BAR, "BOTTOM", False)
        for widget in (self.handle, *self.picks):
            self.keybar.get_child().append(widget)
        pull = Gtk.GestureDrag()
        pull.connect("drag-begin", self.grabbed)
        pull.connect("drag-update", self.slid)
        pull.connect("drag-end", self.pulled)
        self.keybar.add_controller(pull)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.update)
        drag.connect("drag-end", self.end)
        overlay.add_controller(drag)
        self.group, self.timer, self.glider, self.filler, self.spinner, self.tapper = None, 0, 0, 0, 0, 0
        self.mode, self.turn, self.dial_turn, self.speed = None, 0.0, 0.0, 0.0
        self.flick, self.decoder, self.words, self.slots, self.idle, self.memo = None, None, None, [None] * 3, 0, {}
        self.before, self.surround, self.hint, self.purpose, self.shifted, self.typed_at, self.space_at, self.waiting, self.live = "", None, 0, 0, False, 0, 0, None, False
        self.size = (SCREEN.width, SCREEN.height // 3 - BAR)
        self.reset()
        threading.Thread(target=self.load, daemon=True).start()
        self.tune()
        self.tuning = Gio.File.new_for_path(str(TUNING)).monitor_file(Gio.FileMonitorFlags.NONE, None)
        self.tuning.connect("changed", self.tune)
        self.show({})
        events = Gio.Subprocess.new(["swaymsg", "-m", "-t", "subscribe", '["window"]'], Gio.SubprocessFlags.STDOUT_PIPE)
        self.events = Gio.DataInputStream.new(events.get_stdout_pipe())
        self.read()
        self.bus.signal_subscribe("org.phoneos.Alfred", "org.gtk.Actions", "Changed", "/org/phoneos/Alfred", None, 0, self.summoned)
        self.follow(focused())

    def load(self):
        words = WORDS.read_text().split()
        self.words = Words(words, LEARNED.read_text().split() if LEARNED.exists() else ())
        self.decoder = Glide(words, *self.size)

    def start_keyboard(self):
        subprocess.run(["pkill", "-x", "wvkbd-phoneos"])
        while not subprocess.run(["pgrep", "-x", "wvkbd-phoneos"], capture_output=True).returncode:
            time.sleep(0.02)
        kb, flick = SCREEN.height // 3 - BAR, TUNE["flick_speed"]
        self.board = Gio.Subprocess.new(["wvkbd-phoneos", "--auto", "--hidden", "-O", "--print-visibility", "--flick-hide", str(int(40 * U)), str(flick * U),
                                         "-H", str(kb), "-L", str(kb)], Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
        self.flick, self.shifted = flick, False
        self.listen(Gio.DataInputStream.new(self.board.get_stdout_pipe()), self.typed)

    def say(self, command):
        self.board.get_stdin_pipe().write_all(f"{command}\n".encode(), None)

    def replace(self, old, new, after=None):
        self.typed_at = time.monotonic()
        if after:
            self.waiting = (after, f"r{len(old.encode())}\t{new}")
            GLib.timeout_add(150, self.flush, self.waiting)
        else:
            self.say(f"r{len(old.encode())}\t{new}")

    def flush(self, waiting):
        if self.waiting is waiting:
            self.waiting = None
            self.typed_at = time.monotonic()
            self.say(waiting[1])
        return False

    def listen(self, stream, handle):
        def got(stream, result):
            line, _ = stream.read_line_finish_utf8(result)
            if line is not None:
                handle(line)
                self.listen(stream, handle)

        stream.read_line_async(GLib.PRIORITY_DEFAULT, None, got)

    def reset(self):
        self.points, self.glided, self.fixed, self.undo, self.exempt = [], None, None, None, None

    def smart(self):
        return self.live and self.purpose in (0, 1, 7) and not self.hint & 192

    def word(self):
        return re.search(r"[A-Za-z'’]*$", self.before).group().lstrip("'’")

    def typed(self, line):
        line, _, raw = line.partition("\x10")
        head, rest = line[:1], line[1:]
        if line in ("\x0e", "\x0f"):
            return self.keyboard(line == "\x0e")
        if head in ("\x11", "\x12"):
            self.live = True
        if head == "\x11":
            if self.waiting and rest.endswith(self.waiting[0]):
                self.flush(self.waiting)
            self.surround = rest
            return GLib.timeout_add(150, self.adopt)
        if head == "\x12":
            log(f"content {rest}")
            self.hint, self.purpose = map(int, rest.split())
            self.capitals()
            return self.later()
        self.typed_at = time.monotonic()
        nums = [*map(int, raw.split())]
        if nums:
            self.size = tuple(nums[:2])
        if head in ("\x13", "\x17"):
            self.before = re.sub(r"\S*\s*$", "", self.before) if head == "\x17" else self.before
            self.reset()
        elif line[:1].isalpha() and sum(map(str.isalpha, line)) > 1 and len(nums) > 5:
            self.guessed(line, nums)
        elif line == "\b":
            self.deleted()
        else:
            for c in line or "\n":
                self.key(c, nums[2:4])
        self.later()

    def adopt(self):
        if self.surround is not None and time.monotonic() - self.typed_at >= 0.149:
            if not (self.before.endswith(self.surround) if len(self.surround.encode()) > 76 else self.before == self.surround):
                self.before = self.surround
                self.reset()
            self.surround = None
            self.capitals()
            self.later()
        return False

    def key(self, c, point):
        word, before, now = self.word(), self.before, time.monotonic()
        self.glided, self.fixed, self.undo, self.shifted = None, None, None, False
        if c == " " and self.smart() and before.endswith(" ") and now - self.space_at < 0.6 and before[-2:-1].isalnum():
            self.replace("  ", ". ", " ")
            self.before, now = before[:-1] + ". ", 0
        elif c in ENDS and word and (fix := self.fix(word)) and fix != word:
            self.replace(word + c, fix + c, c)
            log(f"correct {word} {fix}")
            self.before, self.fixed = before[:-len(word)] + fix + c, (word, fix, c)
        elif c in "'\"" and self.smart():
            curly = ("‘’" if c == "'" else "“”")[re.search(r"[^\s(\[{“‘]$", before) is not None]
            self.replace(c, curly, c)
            self.before = before + curly
        else:
            self.before = "" if c == "\n" else before + c
        if c == " ":
            self.space_at = now
        self.points = self.points + [point] if c.isalpha() or c == "'" else []
        if c in ENDS or c == "\n":
            self.exempt = None
            self.capitals()

    def deleted(self):
        before, fixed, glided = self.before, self.fixed, self.glided
        self.reset()
        self.before = before[:-1]
        if glided and before.endswith(glided[0]):
            self.replace(glided[0][:-1], "")
            self.before = before[:-len(glided[0])]
        elif fixed and before.endswith(fixed[1] + fixed[2]):
            self.undo, self.exempt = fixed, fixed[1]
        self.capitals()

    def capitals(self):
        want = self.smart() and (not self.before.strip() or re.search(r"[.!?][\"')\]]?\s+$", self.before)) is not None
        if want != self.shifted:
            self.say("s1" if want else "s0")
            self.shifted = want

    def fit(self, word, typed):
        return word[0].upper() + word[1:] if typed[:1].isupper() else word

    def fix(self, word):
        token, prefix = re.search(r"\S*$", self.before).group(), self.before[:-len(word)]
        if not self.words or not self.smart() or word == self.exempt or re.search(r"[\d@/.:_]", token) or sum(map(str.isupper, word)) > 1:
            return None
        if word[0].isupper() and prefix.strip() and not re.search(r"[.!?][\"')\]]?\s+$", prefix):
            return None
        points = self.points if len(self.points) == len(word) and all(self.points) else ()
        memo = (word, tuple(map(tuple, points)))
        if memo not in self.memo:
            start = time.monotonic()
            self.memo = self.memo if len(self.memo) < 50 else {}
            self.memo[memo] = self.words.correct(word, points, self.size)
            log(f"correct {word} {self.memo[memo]} {(time.monotonic() - start) * 1000:.1f} ms")
        return self.memo[memo] and self.fit(self.memo[memo], word)

    def guessed(self, letters, nums):
        first = letters[0]
        if not self.smart() or not self.decoder:
            return self.key(first, nums[2:4])
        start = time.monotonic()
        words = self.decoder.guess(nums[0], nums[1], [*zip(nums[2::2], nums[3::2])])
        log(f"glide {letters} {(time.monotonic() - start) * 1000:.1f} ms")
        log(f"guess {' '.join(words)}")
        self.reset()
        self.shifted = False
        if not words:
            self.before += first
            return
        space = " " if self.before[-1:].strip() and self.before[-1] not in "([{\"'“‘" else ""
        words = [w.replace("'", "’") for w in words]
        word = self.fit(words[0], first)
        self.replace(first, space + word, first)
        self.before += space + word
        self.glided = (word, [self.fit(w, first) for w in words])

    def later(self):
        if not self.idle:
            self.idle = GLib.idle_add(self.refresh)

    def refresh(self):
        self.idle, slots, auto, word = 0, [None] * 3, False, self.word()
        if not self.smart() or not self.words:
            pass
        elif self.glided:
            words = self.glided[1]
            slots = [(w, ("glide", w)) if w else None for w in ((words + ["", ""])[i] for i in (1, 0, 2))]
        elif self.undo:
            original, fix, _ = self.undo
            slots = [(f"\u201c{original}\u201d", ("original", fix, original)), (fix, None), *[(w, ("replace", fix, w)) for w in self.words.completions(fix, 1)][:1]]
        elif len(word) > 1:
            fix = self.fix(word)
            auto = bool(fix and fix != word)
            extra = [self.fit(w, word) for w in self.words.completions(word, 3) if not auto or w.lower() != fix.lower()]
            slots = [(f"\u201c{word}\u201d", ("keep", word)), *[(w, ("replace", word, w)) for w in [fix] * auto + extra][:2]]
        self.slots = (slots + [None] * 3)[:3]
        for i, (pick, slot) in enumerate(zip(self.picks, self.slots)):
            pick.set_label(slot[0] if slot else "")
            pick.set_visible(any(self.slots))
            pick.set_css_classes(["pick", *["divided"] * (i > 0 and not auto), *["auto"] * (auto and i == 1)])
        self.handle.set_visible(not any(self.slots))
        return False

    def pick(self, x):
        slot = self.slots[min(int(x * 3 / self.keybar.get_width()), 2)]
        if not slot or not slot[1]:
            return
        kind, *args = slot[1]
        log(f"pick {kind} {args[-1]}")
        if kind == "keep":
            self.learn(args[0][0].lower() + args[0][1:] if args[0][1:].islower() else args[0])
            self.replace("", " ")
            self.before += " "
            self.reset()
        elif kind == "glide":
            old = self.glided[0]
            self.replace(old, args[0])
            self.before = self.before[:-len(old)] + args[0]
            self.glided = (args[0], self.glided[1])
        else:
            old, new = args[0], args[1] if kind == "original" else self.fit(args[1], args[0]) + " "
            if kind == "original":
                self.learn(new[0].lower() + new[1:] if new[1:].islower() else new)
            self.replace(old, new)
            self.before = self.before[:-len(old)] + new
            self.reset()
            self.exempt = new if kind == "original" else None
        self.capitals()
        self.later()

    def learn(self, word):
        if self.words and not self.words.known(word):
            self.words.learn(word)
            LEARNED.parent.mkdir(parents=True, exist_ok=True)
            with LEARNED.open("a") as f:
                f.write(word + "\n")

    def keyboard(self, shown):
        log(f"keyboard {shown}")
        self.win.set_visible(not shown)
        self.keybar.set_visible(shown)
        self.before, self.surround, self.shifted, self.live = "", None, False, False
        self.reset()
        if shown:
            self.capitals()
        else:
            self.hint = self.purpose = 0
        self.later()

    def place(self, overlay, widget, box):
        if widget is not self.below:
            return False
        width = overlay.get_width() - int(32 * U)
        height = widget.measure(Gtk.Orientation.VERTICAL, width)[1]
        top = (overlay.get_height() + self.centre.measure(Gtk.Orientation.VERTICAL, -1)[1]) // 2
        box.x, box.y, box.width, box.height = int(16 * U), top, width, max(min(height, overlay.get_height() - top), 0)
        return True

    def grabbed(self, gesture, x, y):
        self.pull_at, self.caret_x, self.grab_x = time.monotonic(), None, x

    def slid(self, gesture, dx, dy):
        if self.caret_x is None:
            if abs(dx) <= MOVE or abs(dx) <= abs(dy):
                return
            self.caret_x = dx
        steps = int((dx - self.caret_x) / CARET)
        if steps:
            self.caret_x += steps * CARET
            self.reset()
            self.typed_at = time.monotonic()
            self.later()
            self.send(f"cursor:{steps}")

    def pulled(self, gesture, dx, dy):
        if any(self.slots) and math.hypot(dx, dy) < MOVE:
            return self.pick(self.grab_x)
        if self.caret_x is not None or abs(dy) <= MOVE or abs(dy) <= abs(dx):
            return
        log("keyboard dismissed")
        self.board.send_signal(signal.SIGUSR1)
        quick = -dy / max((time.monotonic() - self.pull_at) * 1000, 1) / U > TUNE["swipe_speed"]
        if dy < 0 and (quick or -dy > SCREEN.height / 3):
            self.send("home" if -dy > SCREEN.height / 3 else "back")

    def read(self):
        self.events.read_line_async(GLib.PRIORITY_DEFAULT, None, self.event)

    def event(self, stream, result):
        line, _ = stream.read_line_finish_utf8(result)
        if line is None:
            return
        event = json.loads(line)
        if event["change"] == "focus":
            self.follow(event["container"].get("app_id"))
        self.read()

    def follow(self, app_id):
        log(f"focus {app_id}")
        self.group = app_id and Gio.DBusActionGroup.get(self.bus, app_id, "/" + app_id.replace(".", "/"))
        self.show({})
        if self.group:
            self.group.connect("action-added", lambda group, name: self.changed(group, name))
            self.group.connect("action-state-changed", lambda group, name, _: self.changed(group, name))
            self.group.list_actions()
        return self.group

    def build_sheet(self):
        from gi.repository import Gtk4LayerShell as Layer

        self.asked = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["asked"])
        head = Gtk.Box(spacing=int(8 * U), css_classes=["head"])
        head.append(Gtk.Image(icon_name="audio-volume-high-symbolic", css_classes=["voice"]))
        head.append(Gtk.Label(label="ALFRED", css_classes=["who"]))
        head.append(self.asked)
        self.reply = Gtk.Label(wrap=True, max_width_chars=10, xalign=0, yalign=0, css_classes=["reply"])
        room = SCREEN.height - SCREEN.height // 3 + 8 * U - 48 * U - 72 * U
        self.scroller = Gtk.ScrolledWindow(child=self.reply, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, max_content_height=int(room))
        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=int(SCREEN.width - 16 * U), css_classes=["sheet"])
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        top.append(Gtk.Box(halign=Gtk.Align.CENTER, css_classes=["handle", "grip"]))
        top.append(head)
        pull = Gtk.GestureDrag()
        pull.connect("drag-end", self.pulled_sheet)
        top.add_controller(pull)
        sheet.append(top)
        sheet.append(self.scroller)
        self.rim = Gtk.DrawingArea(can_target=False)
        self.rim.set_draw_func(self.draw_edge)
        framed = Gtk.Overlay(child=sheet)
        framed.add_overlay(self.rim)
        self.sheet = band(framed, "bottom", -1, show=False, exclusive=False)
        self.sheet.add_css_class("floating")
        Layer.set_margin(self.sheet, Layer.Edge.BOTTOM, SCREEN.height // 3 - int(8 * U))
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT):
            Layer.set_anchor(self.sheet, edge, False)
        self.draining, self.left = 0, 0

    def pulled_sheet(self, gesture, dx, dy):
        if dy > MOVE and dy > abs(dx) or math.hypot(dx, dy) < MOVE:
            self.alfred("dismiss")

    def summoned(self, *signal):
        changed = signal[-1].unpack()[2]
        if "summon-state" in changed:
            self.summon = changed["summon-state"]
            self.show()
            self.open_sheet()

    def open_sheet(self):
        shown = bool(self.summon.get("sheet"))
        if shown:
            if self.reply.get_label() != self.summon.get("text", ""):
                self.reply.set_label(self.summon.get("text", ""))
                self.scroller.get_vadjustment().set_value(0)
            asked = self.summon.get("asked", "")
            self.asked.set_label(f"· “{asked}”" if asked else "")
            self.drain_for(float(self.summon.get("close", 0)))
        else:
            self.drain_for(0)
        if shown != self.sheet.get_visible():
            self.sheet.set_visible(shown)
        (self.pad.add_css_class if shown else self.pad.remove_css_class)("joined")

    def drain_for(self, seconds):
        if self.draining:
            self.ring.remove_tick_callback(self.draining)
            self.draining = 0
        self.left = 1 if seconds > 0 else 0
        self.ring.queue_draw()
        self.rim.queue_draw()
        if seconds > 0:
            self.drain_end, self.drain_s = time.monotonic() + seconds, seconds
            self.draining = self.ring.add_tick_callback(self.drained)

    def drained(self, *_):
        self.left = max(self.drain_end - time.monotonic(), 0) / self.drain_s
        self.ring.queue_draw()
        self.rim.queue_draw()
        if self.left:
            return True
        self.draining = 0
        return False

    def scroll(self, gesture):
        adj = self.scroller.get_vadjustment()
        adj.set_value(adj.get_value() + (NOTCH if gesture == "drag-down" else -NOTCH))
        self.alfred("keep")
        if self.draining:
            self.drain_for(self.drain_s)

    def alfred(self, what):
        self.bus.call("org.phoneos.Alfred", "/org/phoneos/Alfred", "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", ("summon", [GLib.Variant("s", what)], {})), None, 0, -1, None, None)

    def changed(self, group, name):
        if group is self.group and name == "pad-state":
            self.show(group.get_action_state(name).unpack())

    def show(self, state=None):
        if state is not None:
            self.app_state = state
        self.state = {**DEFAULT, **(self.summon or self.app_state)}
        for key in HINTS:
            value = self.state.get(key, "")
            self.hints[key].set_from_icon_name(value or None)
            holder = self.holdring if key == "hold" else self.hints[key]
            holder.set_opacity(1 if value else 0)
            holder.set_visible(bool(value) or key != "tap")
        self.dot.set_visible(not self.state.get("tap"))
        self.label.set_label(self.state.get("label", ""))
        self.label.set_visible(bool(self.label.get_label()))
        self.text.set_label("" if self.state.get("sheet") else self.state.get("text", ""))
        self.text.set_visible(bool(self.text.get_label()))
        self.text.set_lines(3 if self.label.get_visible() else 4)
        self.pad.set_css_classes(["pad", *self.state.get("class", "").split(), *["glide"] * bool(self.glider)])
        loading = "loading" in self.state.get("class", "").split()
        if loading and not self.spinner:
            self.spinner = self.ring.add_tick_callback(lambda *_: self.ring.queue_draw() or True)
        elif not loading and self.spinner:
            self.ring.remove_tick_callback(self.spinner)
            self.spinner = 0
            self.ring.queue_draw()

    def send(self, gesture):
        log(f"send {gesture}")
        if self.state.get("test") and gesture != "home":
            if self.mode in (None, "hold") and not gesture.startswith(("drag", "wheel", "slide", "pan", "zoom")):
                self.report(f"{gesture} · drift {self.drift / U:.1f} units" if gesture in ("tap", "hold-end") else gesture)
            return
        if self.summon:
            if gesture.startswith(("drag", "wheel", "slide", "pan", "zoom")):
                return self.scroll(gesture) if self.summon.get("sheet") and gesture in ("drag-up", "drag-down") else None
            return self.alfred("cancel" if gesture == "back" else "dismiss")
        if gesture == "home":
            open_app("org.phoneos.Home")
        elif self.group or self.follow(focused()):
            self.group.activate_action("pad", GLib.Variant("s", gesture))

    def begin(self, gesture, x, y):
        self.stop_glide()
        self.x, self.y, self.rest, self.mode, self.trail = x, y, None, None, []
        self.turn, self.heading, self.anchor, self.sharp, self.path, self.drift = 0.0, None, (0.0, 0.0), False, 0.0, 0.0
        self.wheelable = bool(self.state.get("navigate") or self.state.get("wheel"))
        self.second = bool(self.tapper)
        if self.tapper:
            GLib.source_remove(self.tapper)
            self.tapper = 0
        wheel = self.state.get("navigate") or self.state.get("wheel")
        self.timer = GLib.timeout_add(TUNE["wheel_arm_ms"], self.start_wheel) if wheel else GLib.timeout_add(TUNE["hold_ms"], self.held)

    def held(self):
        self.timer, self.mode, self.inside = 0, "hold", True
        self.report(f"hold after {TUNE['hold_ms']} ms")
        if self.state.get("confirm"):
            self.mode, self.confirm_at = "confirm", time.monotonic()
            self.filler = self.win.add_tick_callback(lambda *_: self.fill())
        else:
            self.send("hold")
        return False

    def fill(self):
        self.progress = min((time.monotonic() - self.confirm_at) / CONFIRM_S, 1)
        self.ring.queue_draw()
        if self.progress < 1:
            return True
        self.mode, self.filler = "cancelled", 0
        self.send("hold")
        GLib.timeout_add(150, self.unfill)
        return False

    def unfill(self):
        if self.filler:
            self.win.remove_tick_callback(self.filler)
            self.filler = 0
        self.progress = 0
        self.ring.queue_draw()
        return False

    def draw(self, area, cr, w, h):
        if self.mode == "wheel":
            ok, zone = self.area.compute_bounds(area)
            x, y, w, h = (zone.get_x(), zone.get_y(), zone.get_width(), zone.get_height()) if ok else (0, 0, w, h)
            cx, cy, radius = x + w / 2, y + h / 2, min(w, h) * 0.36
            spin = self.turn - self.dial_turn
            cr.set_source_rgba(0.110, 0.110, 0.149, 0.9)
            cr.set_line_width(14 * U)
            cr.arc(cx, cy, radius, 0, 2 * math.pi)
            cr.stroke()
            step = math.radians(TUNE["wheel_step"])
            ticks = [(k * math.pi / 30, False) for k in range(60)] + [(k * step, True) for k in range(int(2 * math.pi / step))]
            for angle, major in ticks:
                a = spin + angle - math.pi / 2
                inner = radius - (9 if major else 6) * U
                cr.set_line_width((3 if major else 2) * U)
                cr.set_source_rgba(0.541, 0.541, 0.627, 0.9 if major else 0.5)
                cr.move_to(cx + inner * math.cos(a), cy + inner * math.sin(a))
                cr.line_to(cx + (radius + 6 * U) * math.cos(a), cy + (radius + 6 * U) * math.sin(a))
                cr.stroke()
            a = spin - math.pi / 2
            cr.set_source_rgb(0.231, 0.510, 0.965)
            tip, base = radius - 9 * U, radius + 7 * U
            cr.move_to(cx + tip * math.cos(a), cy + tip * math.sin(a))
            for side in (-0.09, 0.09):
                cr.line_to(cx + base * math.cos(a + side), cy + base * math.sin(a + side))
            cr.close_path()
            cr.fill()
            cr.set_source_rgb(0.910, 0.910, 0.933)
            cr.move_to(cx, cy - radius - 9 * U)
            cr.line_to(cx - 5 * U, cy - radius - 17 * U)
            cr.line_to(cx + 5 * U, cy - radius - 17 * U)
            cr.close_path()
            cr.fill()
            return
        if not self.progress and not self.spinner and not self.left:
            return
        perimeter = self.outline(cr, w, h)
        if self.left and not self.progress:
            return self.countdown(cr, perimeter)
        if self.progress:
            cr.set_source_rgb(0.973, 0.443, 0.443)
            cr.set_dash([self.progress * perimeter, perimeter])
            cr.stroke()
            return
        cr.set_line_cap(0)
        head = (time.monotonic() / SPIN_S % 1) * perimeter
        piece = TAIL * perimeter / SEGMENTS
        for i in range(SEGMENTS):
            cr.set_source_rgba(0.133, 0.773, 0.369, (1 - i / SEGMENTS) ** 2)
            cr.set_dash([piece, perimeter - piece], perimeter - (head - (i + 1) * piece) % perimeter)
            cr.stroke_preserve()
        cr.new_path()

    def outline(self, cr, w, h):
        m, r = 9.5 * U, 30.5 * U
        joined = self.pad.has_css_class("joined")
        l, t, rt, b = m, m - (self.rim.get_height() if joined else 0), w - m, h - m
        cr.move_to(w / 2, t)
        cr.arc(rt - r, t + r, r, -math.pi / 2, 0)
        cr.arc(rt - r, b - r, r, 0, math.pi / 2)
        cr.arc(l + r, b - r, r, math.pi / 2, math.pi)
        cr.arc(l + r, t + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.set_line_width(3 * U)
        cr.set_line_cap(1)
        return 2 * (rt - l) + 2 * (b - t) - 8 * r + 2 * math.pi * r

    def countdown(self, cr, perimeter):
        cr.set_source_rgb(0.231, 0.510, 0.965)
        cr.set_dash([self.left * perimeter, perimeter])
        cr.stroke()

    def draw_edge(self, area, cr, w, h):
        if not self.left:
            return
        cr.translate(-8 * U, h - 8 * U)
        self.countdown(cr, self.outline(cr, SCREEN.width, SCREEN.height // 3))

    def stop_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def update(self, gesture, dx, dy):
        self.drift = max(self.drift, math.hypot(dx, dy))
        if self.mode == "cancelled":
            return
        if self.mode == "wheel":
            return self.wheel(dx, dy)
        if self.mode in ("zoom", "pan"):
            w, h = self.area.get_width(), self.area.get_height()
            return self.send(f"zoom:{-dy / h:.4f}" if self.mode == "zoom" else f"pan:{dx:.1f}:{dy:.1f}")
        if self.mode == "confirm":
            x, y = self.x + dx, self.y + dy
            if not (0 <= x < self.area.get_width() and 0 <= y < self.area.get_height()):
                self.mode = "cancelled"
                self.unfill()
        elif self.mode == "slide":
            now = time.monotonic()
            self.trail = [s for s in self.trail if now - s[0] < TRAIL] + [(now, dx, dy)]
            self.send(f"slide:{dx / self.area.get_width():.4f}")
        elif self.mode == "hold":
            x, y = self.x + dx, self.y + dy
            inside = 0 <= x < self.area.get_width() and 0 <= y < self.area.get_height()
            if inside != self.inside:
                self.inside = inside
                self.send("hold-in" if inside else "hold-out")
        elif self.mode == "swipe":
            pass
        elif self.mode == "drag":
            now = time.monotonic()
            self.trail = [s for s in self.trail if now - s[0] < TRAIL] + [(now, dx, dy)]
            self.travel(dx, dy)
        elif self.wheelable and self.mode is None and math.hypot(dx, dy) <= TUNE["deadzone"] * U:
            if math.hypot(dx, dy) < STILL or not self.rest:
                self.rest = time.monotonic(), math.hypot(dx, dy)
            self.turning(dx, dy)
            if self.path > 1.5 * TUNE["deadzone"] * U:
                self.stop_timer()
                self.start_wheel()
        elif (moved := math.hypot(dx, dy)) > MOVE:
            self.stop_timer()
            if self.second:
                self.mode = "zoom"
                return
            if self.state.get("pan"):
                self.mode = "pan"
                return
            slide = self.state.get("slide")
            if slide == "1" and abs(dx) > abs(dy):
                self.mode = "slide"
                return
            if moved < TUNE["decide"] * U:
                return
            fast = self.fast(moved)
            if slide and abs(dx) > abs(dy) and not fast:
                self.mode = "slide"
                return
            self.mode, self.origin = "swipe" if fast else "drag", [0.0, 0.0]
            self.report(f"{'swipe ' + direction(dx, dy) if fast else 'scroll'} · {self.speed:.2f} units/ms (swipe above {TUNE['swipe_speed']:.2f})")
            if self.mode == "drag":
                self.travel(dx, dy)
        elif moved < STILL or not self.rest:
            self.rest = time.monotonic(), moved

    def end(self, gesture, dx, dy):
        self.stop_timer()
        if self.mode == "wheel":
            self.mode = None
            self.pad.remove_css_class("glide")
            self.ring.queue_draw()
            self.send("drag-end" if self.wheeled or math.hypot(dx, dy) > MOVE else "tap")
        elif self.mode in ("confirm", "cancelled"):
            self.unfill()
        elif self.mode == "hold":
            self.send("hold-end" if self.inside else "hold-cancel")
        elif self.mode == "slide":
            now, w = time.monotonic(), self.area.get_width()
            recent = [s for s in self.trail if now - s[0] < TRAIL]
            speed = (dx - recent[0][1]) / w / (now - recent[0][0]) if recent and now - recent[0][0] > 0.01 else 0
            flick = abs(speed) * w / 1000 / U > TUNE["swipe_speed"]
            self.send(f"slide-end:{dx / w:.4f}:{speed:.3f}:{int(flick)}")
        elif self.mode == "drag" and self.state.get("navigate"):
            self.send("drag-end")
        elif self.mode == "drag":
            self.fling(dx, dy)
        elif self.mode in ("zoom", "pan"):
            self.send(f"{self.mode}-end")
        elif self.mode is None and math.hypot(dx, dy) > MOVE and self.fast(math.hypot(dx, dy)):
            self.swipe(dx, dy)
            self.report(f"short swipe {direction(dx, dy)} · {self.speed:.2f} units/ms")
        elif self.mode == "swipe":
            self.swipe(dx, dy)
        elif self.mode is None and math.hypot(dx, dy) > MOVE:
            self.report(f"short scroll · {self.speed:.2f} units/ms")
            self.send("drag-end")
        elif self.edge() == "tap" and self.state.get("zoom") and not self.second:
            self.tapper = GLib.timeout_add(TAP_WAIT_MS, self.tapped)
        else:
            self.send(self.edge())

    def fast(self, moved):
        speed = (moved - self.rest[1]) / max((time.monotonic() - self.rest[0]) * 1000, 1) / U if self.rest else 99
        self.speed = speed
        return speed > TUNE["swipe_speed"]

    def report(self, text):
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(f"{time.monotonic():.3f} {text}")

    def tune(self, *_):
        try:
            TUNE.update(json.loads(TUNING.read_text()))
        except (OSError, ValueError):
            pass
        if self.flick is None:
            self.start_keyboard()
        elif self.flick != TUNE["flick_speed"]:
            self.flick = TUNE["flick_speed"]
            self.say(f"f{int(40 * U)} {self.flick * U}")

    def swipe(self, dx, dy):
        way = direction(dx, dy)
        if self.state.get("navigate"):
            self.send(f"drag-{way}")
            return self.send("drag-end")
        self.send(way)

    def tapped(self):
        self.tapper = 0
        self.send("tap")
        return False

    def turning(self, dx, dy):
        ax, ay = self.anchor
        if math.hypot(dx - ax, dy - ay) < SEGMENT:
            return False
        self.path += math.hypot(dx - ax, dy - ay)
        heading = math.atan2(dy - ay, dx - ax)
        change = (heading - self.heading + math.pi) % (2 * math.pi) - math.pi if self.heading is not None else 0.0
        self.sharp = abs(change) > SHARP
        if not self.sharp:
            self.turn += change
        self.heading, self.anchor = heading, (dx, dy)
        return True

    def start_wheel(self):
        log("wheel armed")
        self.report(f"wheel armed after {TUNE['wheel_arm_ms']} ms")
        self.timer, self.wheeled = 0, False
        self.mode, self.wheel_base, self.wheel_at, self.wheel_dir, self.wheel_rate = "wheel", self.turn, time.monotonic(), 0, 0.0
        self.dial_turn = self.turn
        self.pad.add_css_class("glide")
        self.ring.queue_draw()
        return False

    def wheel(self, dx, dy):
        if not self.turning(dx, dy):
            return
        if self.sharp:
            self.wheel_base, self.wheel_at, self.wheel_dir, self.wheel_rate = self.turn, time.monotonic(), 0, 0.0
            return
        step = math.radians(TUNE["wheel_step"])
        steps = int((self.turn - self.wheel_base) / step)
        if steps:
            now, way = time.monotonic(), 1 if steps > 0 else -1
            fresh = way != self.wheel_dir or now - self.wheel_at > WHEEL_PAUSE
            if fresh:
                self.wheel_dir, self.wheel_run, self.wheel_rate = way, now, 0.0
            rate = abs(steps) * step / max(now - self.wheel_at, 0.001)
            self.wheel_rate = rate if not self.wheel_rate else self.wheel_rate + SMOOTH * (rate - self.wheel_rate)
            self.wheel_base, self.wheel_at = self.wheel_base + steps * step, now
            boost = 1 if fresh else (1 + (self.wheel_rate / WHEEL_FAST) ** 2) * 2 ** min(now - self.wheel_run, WHEEL_RAMP_S)
            count = abs(steps) * int(min(boost, WHEEL_MOST))
            self.wheeled = True
            self.report(f"wheel {'forward' if way > 0 else 'back'} {count}")
            if self.state.get("wheel"):
                self.send(f"wheel-{'next' if way > 0 else 'prev'}:{count}")
            else:
                for _ in range(min(count, abs(steps) * WHEEL_DRAGS)):
                    self.send("drag-down" if way > 0 else "drag-up")
        self.ring.queue_draw()

    def travel(self, dx, dy):
        for axis, back, forth in ((0, "left", "right"), (1, "up", "down")):
            steps = int(((dx, dy)[axis] - self.origin[axis]) / NOTCH)
            self.origin[axis] += steps * NOTCH
            for _ in range(abs(steps)):
                self.send(f"drag-{back if steps < 0 else forth}")

    def fling(self, dx, dy):
        now = time.monotonic()
        recent = [s for s in self.trail if now - s[0] < TRAIL]
        if not recent or now - recent[0][0] < 0.01:
            return self.send("drag-end")
        ms = (now - recent[0][0]) * 1000
        v = [(dx - recent[0][1]) / ms, (dy - recent[0][2]) / ms]
        v[abs(v[0]) > abs(v[1])] = 0
        if math.hypot(*v) < 2 * STOP_SPEED:
            return self.send("drag-end")
        self.pos, self.v, self.last = [dx, dy], v, now
        self.glider = self.win.add_tick_callback(lambda *_: self.glide())
        self.pad.add_css_class("glide")

    def glide(self):
        now = time.monotonic()
        ms, self.last = (now - self.last) * 1000, now
        self.pos = [p + v * ms for p, v in zip(self.pos, self.v)]
        self.v = [v * DECAY**ms for v in self.v]
        self.travel(*self.pos)
        if math.hypot(*self.v) > STOP_SPEED:
            return True
        self.glider = 0
        self.pad.remove_css_class("glide")
        self.send("drag-end")
        return False

    def stop_glide(self):
        if self.glider:
            self.win.remove_tick_callback(self.glider)
            self.glider = 0
            self.pad.remove_css_class("glide")
            self.send("drag-end")

    def edge(self):
        w, h = self.area.get_width(), self.area.get_height()
        near = min((self.x, "left"), (w - self.x, "right"), (self.y, "up"), (h - self.y, "down"))
        if self.state.get("edges") == "0" or self.state.get("navigate") or near[0] >= EDGE:
            return "tap"
        return f"tap-{near[1]}" if self.state.get("edgetaps") and near[1] in ("left", "right") else near[1]


def focused(node=None):
    node = node or json.loads(subprocess.run(["swaymsg", "-r", "-t", "get_tree"], capture_output=True).stdout)
    if node.get("focused"):
        return node.get("app_id")
    return next(filter(None, map(focused, node["nodes"] + node["floating_nodes"])), None)


def direction(dx, dy):
    if abs(dx) > abs(dy):
        return "left" if dx < 0 else "right"
    return "up" if dy < 0 else "down"


Pad()
GLib.MainLoop().run()
