import json
import math
import os
import re
import subprocess
import time
from pathlib import Path

import gi

from phoneos import U, log, style
from gi.repository import Gio, GLib, Gtk

gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gtk4LayerShell as Layer

STEP, SHOW_S, HOLD_S, DOUBLE_S, SUMMON_S, COMBO_S = 0.05, 1.5, 0.25, 0.3, 0.5, 0.6
SLOW, FAST, RAMP_S, TICK_MS = 0.30, 0.75, 1.0, 40
SINK = "@DEFAULT_AUDIO_SINK@"
CSS = "window.volume { background: none; } window.flash { background: white; }"
SHOTS = Path.home() / "Pictures"


def wpctl(*args):
    return subprocess.run(["wpctl", *args], capture_output=True, text=True).stdout


def volume():
    found = re.search(r"([\d.]+)", wpctl("get-volume", SINK))
    return float(found.group(1)) if found else 0.0


class Buttons:
    def __init__(self):
        style(CSS)
        os.environ.pop("LD_PRELOAD", None)
        self.level, self.asleep, self.hider, self.ramp, self.held = volume(), False, 0, 0, {}
        self.power_at, self.power_timer, self.presses, self.summon_timer, self.summoning = None, 0, 0, 0, False
        self.powered, self.shot_at, self.before = False, 0.0, None
        self.flash = Gtk.Window(css_classes=["flash"])
        Layer.init_for_window(self.flash)
        Layer.set_layer(self.flash, Layer.Layer.OVERLAY)
        for edge in (Layer.Edge.LEFT, Layer.Edge.RIGHT, Layer.Edge.TOP, Layer.Edge.BOTTOM):
            Layer.set_anchor(self.flash, edge, True)
        Layer.set_exclusive_zone(self.flash, -1)
        self.bar = Gtk.DrawingArea()
        self.bar.set_draw_func(self.draw)
        self.win = Gtk.Window(child=self.bar, css_classes=["volume"], default_width=int(12 * U), default_height=int(256 * U))
        Layer.init_for_window(self.win)
        Layer.set_layer(self.win, Layer.Layer.OVERLAY)
        Layer.set_anchor(self.win, Layer.Edge.LEFT, True)
        Layer.set_anchor(self.win, Layer.Edge.TOP, True)
        Layer.set_margin(self.win, Layer.Edge.TOP, int(144 * U))
        Layer.set_exclusive_zone(self.win, -1)
        events = Gio.Subprocess.new(["swaymsg", "-m", "-t", "subscribe", '["binding"]'], Gio.SubprocessFlags.STDOUT_PIPE)
        self.events = Gio.DataInputStream.new(events.get_stdout_pipe())
        self.read()

    def read(self):
        self.events.read_line_async(GLib.PRIORITY_HIGH, None, self.event)

    def event(self, stream, result):
        line, _ = stream.read_line_finish_utf8(result)
        if line is None:
            return
        words = json.loads(line).get("binding", {}).get("command", "").split()
        if words[:1] == ["nop"] and len(words) == 3:
            getattr(self, words[1], lambda _: None)(words[2])
        self.read()

    def volume(self, what):
        direction = 1 if what.startswith("up") else -1
        if what.endswith("-end"):
            self.held.pop(direction, None)
            if not self.held and self.ramp:
                GLib.source_remove(self.ramp)
                self.ramp = 0
            return
        if self.asleep:
            self.asleep = not self.lit()
        if direction > 0 and self.powered and time.monotonic() - self.power_at < COMBO_S and not self.summoning:
            self.held[direction] = time.monotonic()
            return self.screenshot()
        if not self.held and not self.hider:
            self.level = volume()
        self.before = self.level
        self.held[direction] = time.monotonic()
        self.set(self.level + direction * STEP)
        if not self.ramp:
            self.last = time.monotonic()
            self.ramp = GLib.timeout_add(TICK_MS, self.slide)

    def slide(self):
        now = time.monotonic()
        dt, self.last = now - self.last, now
        for direction, since in self.held.items():
            held = now - since
            if held > HOLD_S:
                speed = SLOW + (FAST - SLOW) * min((held - HOLD_S) / RAMP_S, 1)
                self.set(self.level + direction * speed * dt)
        return True

    def set(self, level):
        self.level = min(max(level, 0.0), 1.0)
        subprocess.Popen(["wpctl", "set-volume", SINK, f"{self.level:.3f}"])
        if self.asleep:
            return
        self.bar.queue_draw()
        self.win.set_visible(True)
        if self.hider:
            GLib.source_remove(self.hider)
        self.hider = GLib.timeout_add(int(SHOW_S * 1000), self.hide)

    def hide(self):
        self.hider = 0
        self.win.set_visible(False)
        return False

    def draw(self, area, cr, w, h):
        r = 8 * U
        cr.set_source_rgb(0, 0, 0)
        cr.move_to(0, 0)
        cr.arc(w - r, r, r, -math.pi / 2, 0)
        cr.arc(w - r, h - r, r, 0, math.pi / 2)
        cr.line_to(0, h)
        cr.close_path()
        cr.fill()
        inset, fill = 2 * U, (h - 4 * U) * self.level
        cr.set_source_rgb(1, 1, 1)
        cr.rectangle(0, h - inset - fill, w - inset, fill)
        cr.fill()

    def power(self, what):
        if what == "down":
            self.power_at, self.summoning, self.powered = time.monotonic(), False, True
            self.action("Videos", "pad", GLib.Variant("s", "windowed"))
            if time.monotonic() - self.held.get(1, 0) < COMBO_S:
                self.set(self.before)
                return self.screenshot()
            self.summon_timer = GLib.timeout_add(int(SUMMON_S * 1000), self.summon)
            return
        self.powered = False
        if time.monotonic() - self.shot_at < 3:
            return
        if self.summon_timer:
            GLib.source_remove(self.summon_timer)
            self.summon_timer = 0
        if self.summoning:
            self.summoning = False
            return self.alfred("end")
        self.presses += 1
        if self.power_timer:
            GLib.source_remove(self.power_timer)
        self.power_timer = GLib.timeout_add(int(DOUBLE_S * 1000), self.pressed)

    def screenshot(self):
        if time.monotonic() - self.shot_at < 1:
            return
        self.shot_at = time.monotonic()
        if self.summon_timer:
            GLib.source_remove(self.summon_timer)
            self.summon_timer = 0
        if self.ramp:
            GLib.source_remove(self.ramp)
            self.ramp = 0
        self.hide()
        GLib.timeout_add(120, self.capture)

    def capture(self):
        SHOTS.mkdir(exist_ok=True)
        path = SHOTS / f"Screenshot-{time.strftime('%Y%m%d-%H%M%S')}.png"
        subprocess.run(["grim", str(path)])
        log(f"screenshot {path.name}")
        self.flash.set_visible(True)
        GLib.timeout_add(150, lambda: self.flash.set_visible(False) or False)
        return False

    def summon(self):
        self.summon_timer, self.summoning = 0, True
        log("power hold: summon Alfred")
        if not self.lit():
            self.sleep(False)
        self.alfred("start")
        return False

    def alfred(self, what):
        self.action("Alfred", "summon", GLib.Variant("s", what))

    def action(self, app, name, *values):
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        bus.call(f"org.phoneos.{app}", f"/org/phoneos/{app}", "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", (name, list(values), {})), None, Gio.DBusCallFlags.NO_AUTO_START, -1, None, self.called, f"{app} {name}")

    def called(self, bus, result, what):
        try:
            bus.call_finish(result)
        except GLib.Error as e:
            if "ServiceUnknown" not in e.message and "NameHasNoOwner" not in e.message:
                log(f"{what} failed: {e.message}")

    def pressed(self):
        self.power_timer, presses, self.presses = 0, self.presses, 0
        if presses >= 2:
            log("power double: play or pause")
            self.action("Music", "play-pause")
        else:
            self.sleep(self.lit())
        return False

    def lit(self):
        out = subprocess.run(["swaymsg", "-t", "get_outputs"], capture_output=True, text=True).stdout
        return any(o.get("power") for o in json.loads(out)) if out else not self.asleep

    def sleep(self, asleep):
        self.asleep = asleep
        log("sleep" if asleep else "wake")
        if asleep:
            self.hide()
        state = ("off", "disabled") if asleep else ("on", "enabled")
        subprocess.Popen(["swaymsg", f"output * power {state[0]}; input type:touch events {state[1]}"])
        self.action("Camera", "sleep", GLib.Variant("b", asleep))


Buttons()
GLib.MainLoop().run()
