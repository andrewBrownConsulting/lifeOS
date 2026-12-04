import faulthandler
import hashlib
import html
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango

faulthandler.register(signal.SIGUSR1, all_threads=True)
SCREEN = Gdk.Display.get_default().get_monitors()[0].get_geometry()
U = SCREEN.width / 400
Gtk.IconTheme.get_for_display(Gdk.Display.get_default()).add_search_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icons"))
HERE = os.path.dirname(os.path.abspath(__file__))
CONTEXT = os.path.expanduser("~/.cache/phoneos/context")
STATE = os.path.expanduser("~/.cache/phoneos/state")
CSS = 'window { background: #0f0f14; color: #ffffff; font-family: "Droid Sans"; }\n'
LONG, SHORT = re.compile(r"(\d{2}):(\d{2}):(\d{2})"), re.compile(r"(?<![\d:])(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?![\d:])")
SPONSOR = re.compile(r"\b(ads?|advert\w*|sponsor\w*|promo\w*|ad break)\b", re.I)


def log(event):
    print(f"{time.monotonic():.3f} {os.path.basename(sys.argv[0])} {event}", flush=True)


def key(text):
    return hashlib.sha1(text.encode()).hexdigest()


def clock(s):
    s = max(int(s), 0)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


def length(s):
    s = int(s)
    return f"{s // 3600} h {s % 3600 // 60} min" if s >= 3600 else f"{max(s // 60, 1)} min"


def label(text="", *classes, **props):
    return Gtk.Label(**{"label": text, "xalign": 0, "css_classes": [c for c in classes if c], "ellipsize": Pango.EllipsizeMode.END, **props})


def column(*widgets):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    for widget in widgets:
        box.append(widget)
    return box


def background(work, done):
    def run():
        try:
            result = work()
        except Exception as e:
            result = e
        GLib.idle_add(lambda: done(result) and False)

    threading.Thread(target=run, daemon=True).start()


def sections(notes):
    text = html.unescape(re.sub(r"<(br|/p|p|li|/li)[^>]*>", "\n", notes or "", flags=re.I))
    text, found = re.sub(r"<[^>]+>", "", text), []
    stamp = LONG if len(LONG.findall(text)) >= 3 and not SHORT.search(LONG.sub("", text)) else SHORT
    for line in text.splitlines():
        marks = list(stamp.finditer(line))
        for i, mark in enumerate(marks):
            title = line[mark.end():marks[i + 1].start() if i + 1 < len(marks) else None]
            title = re.split(r"(?<=[a-z])(?=[A-Z]{2})|https?://", title)[0].strip(" -–—:|·()[]\t")
            found.append((int(mark[1] or 0) * 3600 + int(mark[2]) * 60 + int(mark[3]), title[:80]))
    starts = [start for start, _ in found]
    return found if len(found) >= 3 and starts == sorted(starts) and starts[0] < 120 else []


def call_tool(app, name, **args):
    call = GLib.Variant("s", json.dumps({"id": "", "name": name, "args": args}))
    Gio.bus_get_sync(Gio.BusType.SESSION).call(f"org.phoneos.{app}", f"/org/phoneos/{app}", "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", ("tool", [call], {})), None, 0, -1, None, None)


def pause_others(me):
    for app, name, args in (("Music", "pause_music", {}), ("Podcasts", "pause_podcast", {}), ("Videos", "control_video", {"action": "pause"})):
        if app != me:
            try:
                call_tool(app, name, **args)
            except GLib.Error:
                pass


def style(css):
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS + css)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def sway(command):
    return subprocess.run(["swaymsg", command], capture_output=True).returncode == 0


def open_app(app_id):
    if not sway(f'[app_id="{app_id}"] focus'):
        name = app_id.split(".")[-1].lower()
        sway(f"workspace {name}; exec python3 {HERE}/{name}.py")


def band(child, edge, height, layer="TOP", show=True, exclusive=True):
    gi.require_version("Gtk4LayerShell", "1.0")
    from gi.repository import Gtk4LayerShell as Layer

    os.environ.pop("LD_PRELOAD", None)
    win = Gtk.Window(child=child, default_height=height)
    Layer.init_for_window(win)
    Layer.set_layer(win, getattr(Layer.Layer, layer))
    for side in (edge, "left", "right"):
        Layer.set_anchor(win, getattr(Layer.Edge, side.upper()), True)
    if exclusive:
        Layer.auto_exclusive_zone_enable(win)
    else:
        Layer.set_exclusive_zone(win, -1)
    if show:
        win.present()
    return win


class App(Gtk.Application):
    name = ""
    css = ""

    def __init__(self):
        super().__init__(application_id=f"org.phoneos.{self.name}")
        pad = Gio.SimpleAction(name="pad", parameter_type=GLib.VariantType("s"))
        pad.connect("activate", lambda _, gesture: self.received(gesture.get_string()))
        self.add_action(pad)
        self.state = Gio.SimpleAction.new_stateful("pad-state", None, GLib.Variant("a{ss}", {}))
        self.add_action(self.state)
        tool = Gio.SimpleAction(name="tool", parameter_type=GLib.VariantType("s"))
        tool.connect("activate", lambda _, call: self.called(json.loads(call.get_string())))
        self.add_action(tool)
        self.tool_result = Gio.SimpleAction.new_stateful("tool-result", None, GLib.Variant("s", ""))
        self.add_action(self.tool_result)
        self.win = None

    def called(self, call):
        log(f"tool {call['name']} {call.get('args', {})}")
        if not self.win:
            self.activate()
        handler = getattr(self, f"tool_{call['name']}", None)
        try:
            text = handler(call["id"], **call.get("args", {})) if handler else f"I can't {call['name']} yet"
        except Exception as e:
            text = f"That didn't work: {e}"
        if text is not None:
            self.answer(call["id"], text)

    def context(self, text):
        os.makedirs(CONTEXT, exist_ok=True)
        path = os.path.join(CONTEXT, f"{self.name}.txt")
        if not os.path.exists(path) or open(path).read() != text:
            with open(path, "w") as f:
                f.write(text)

    def state_text(self, text):
        if text != getattr(self, "stated", None):
            os.makedirs(STATE, exist_ok=True)
            with open(os.path.join(STATE, f"{self.name}.txt"), "w") as f:
                f.write(text)
            self.stated = text

    def answer(self, call_id, text):
        log(f"tool answer {text}")
        self.tool_result.set_state(GLib.Variant("s", json.dumps({"id": call_id, "text": text})))

    def keyboard(self, visible):
        self.wants_keyboard = visible
        GLib.idle_add(self.signal_keyboard)

    def signal_keyboard(self):
        subprocess.run(["pkill", "-USR2" if self.wants_keyboard else "-USR1", "-x", "wvkbd-phoneos"])

    def hint(self, **hints):
        self.state.set_state(GLib.Variant("a{ss}", hints))

    def received(self, gesture):
        log(f"pad {gesture}")
        if gesture.startswith("cursor:"):
            return self.caret(Gtk.MovementStep.LOGICAL_POSITIONS, int(gesture[7:]))
        self.gesture(gesture)

    def caret(self, step, count):
        focus = self.win and self.win.get_focus()
        if isinstance(focus, (Gtk.Text, Gtk.TextView)):
            focus.emit("move-cursor", step, count, False)

    def do_activate(self):
        if self.win:
            return self.win.present()
        style(self.css)
        self.win = Gtk.ApplicationWindow(application=self, title=self.name, child=self.build())
        self.win.connect("notify::is-active", lambda w, _: self.focused(w.is_active()))
        GObject.new(GObject.type_from_name("GtkIMContextWayland")).set_client_widget(self.win)
        self.win.present()

    def focused(self, active):
        if active:
            self.paint_id = self.win.get_frame_clock().connect("after-paint", self.paint)
        self.shown(active)

    def paint(self, clock):
        clock.disconnect(self.paint_id)
        log("shown")

    def build(self):
        return Gtk.Box()

    def gesture(self, gesture):
        pass

    def shown(self, active):
        pass
