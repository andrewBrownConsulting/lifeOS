import sys

from phoneos import U, App, log, open_app
from gi.repository import Gio, GLib, Gtk, Pango

DEVICE, ADAPTER, BATTERY = "org.bluez.Device1", "org.bluez.Adapter1", "org.bluez.Battery1"
KINDS = {"audio-headphones", "audio-headset"}
AGENT_PATH = "/org/phoneos/agent"
AGENT = """<node><interface name="org.bluez.Agent1"><method name="Release"/>
<method name="RequestAuthorization"><arg type="o" direction="in"/></method>
<method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
<method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
<method name="Cancel"/></interface></node>"""
UNDO_S = 6
ARM_S = 4
ERRORS = (("timeout", "Not found"), ("host is down", "Not found"), ("not available", "Not found"), ("authentication", "Pairing failed"), ("rejected", "Pairing failed"))
CSS = f"""
.heading {{ font-size: {28 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {12 * U}px; }}
.hero {{ background: #1c1c26; border-radius: {24 * U}px; margin: 0 {24 * U}px {16 * U}px; padding: {20 * U}px {16 * U}px; }}
.art {{ color: #f4f4f7; -gtk-icon-size: {72 * U}px; }}
.name {{ font-size: {24 * U}px; font-weight: 700; margin-top: {8 * U}px; }}
.state {{ color: #9a9aa8; font-size: {13 * U}px; }}
.state.good {{ color: #4ade80; }}
.state.bad, .sub.bad {{ color: #f87171; }}
.battery {{ font-size: {16 * U}px; font-feature-settings: "tnum"; margin-top: {8 * U}px; }}
levelbar {{ min-width: {120 * U}px; }}
levelbar trough {{ background: #2a2a38; border: none; border-radius: 999px; min-height: {6 * U}px; }}
levelbar block.filled {{ background: #ffffff; border-radius: 999px; }}
levelbar block.empty {{ background: none; }}
.searching {{ color: #b4b4c4; font-size: {16 * U}px; margin: 0 {24 * U}px {12 * U}px; }}
list {{ background: none; margin: 0 {24 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: 0 {16 * U}px; min-height: {56 * U}px; border: {2 * U}px solid transparent; }}
list > row.highlight {{ background: #3b82f6; }}
list > row.failed {{ border-color: #f87171; }}
.title {{ color: #ffffff; font-size: {20 * U}px; }}
.sub {{ color: #9a9aa8; font-size: {12 * U}px; }}
.highlight .sub, .highlight .side {{ color: #dbe8ff; }}
.side {{ color: #9a9aa8; font-size: {12 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; border-radius: {12 * U}px; padding: {10 * U}px; margin: {8 * U}px {24 * U}px; font-size: {14 * U}px; font-weight: 400; }}
"""


def value(proxy, name, default=None):
    v = proxy.get_cached_property(name) if proxy else None
    return v.unpack() if v is not None else default


def short(error):
    text = error.message.lower()
    return next((word for key, word in ERRORS if key in text), "Failed")


def strength(rssi):
    return "" if rssi is None else "strong" if rssi > -60 else "good" if rssi > -75 else "weak"


def label(text, *classes, **props):
    return Gtk.Label(label=text, xalign=0, css_classes=list(classes), ellipsize=Pango.EllipsizeMode.END, **props)


class Headphones(App):
    name = "Headphones"
    css = CSS

    def build(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        self.om = Gio.DBusObjectManagerClient.new_for_bus_sync(Gio.BusType.SYSTEM, Gio.DBusObjectManagerClientFlags.NONE, "org.bluez", "/", None, None, None)
        for signal in ("object-added", "object-removed", "interface-added", "interface-removed", "interface-proxy-properties-changed"):
            self.om.connect(signal, lambda *_: self.later())
        self.agent()
        self.rows, self.at, self.busy, self.errors, self.pending = [], None, {}, {}, 0
        self.forgetting, self.reconnect, self.timer, self.arming = None, None, 0, 0

        self.art = Gtk.Image(icon_name="audio-headphones-symbolic", css_classes=["art"])
        self.hero_name = Gtk.Label(css_classes=["name"], ellipsize=Pango.EllipsizeMode.END)
        self.hero_state = Gtk.Label(css_classes=["state"])
        self.level = Gtk.LevelBar(min_value=0, max_value=100, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.percent = Gtk.Label(css_classes=["battery"])
        battery = Gtk.Box(spacing=int(10 * U), halign=Gtk.Align.CENTER)
        battery.append(self.level)
        battery.append(self.percent)
        self.battery = battery
        self.hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["hero"])
        for widget in (self.art, self.hero_name, self.hero_state, battery):
            self.hero.append(widget)

        self.searching = Gtk.Label(label="Searching…", xalign=0, css_classes=["searching"])
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.list.connect("row-activated", lambda _, row: self.act(row.get_index()))
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.revert())
        self.heading = label("Headphones", "heading")
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.heading, self.hero, self.searching, self.scroll, self.undo):
            box.append(widget)
        self.search = False
        self.refresh()
        return box

    def agent(self):
        info = Gio.DBusNodeInfo.new_for_xml(AGENT).interfaces[0]
        self.bus.register_object(AGENT_PATH, info, lambda *call: call[-1].return_value(None), None, None)
        for method, args in (("RegisterAgent", (AGENT_PATH, "NoInputNoOutput")), ("RequestDefaultAgent", (AGENT_PATH,))):
            self.bus.call("org.bluez", "/org/bluez", "org.bluez.AgentManager1", method, GLib.Variant(f"({'os' if len(args) == 2 else 'o'})", args), None, 0, -1, None, None)

    def later(self):
        if not self.pending:
            self.pending = GLib.timeout_add(50, self.refresh)

    def devices(self):
        found = []
        for obj in self.om.get_objects():
            dev = obj.get_interface(DEVICE)
            if not dev or value(dev, "Icon") not in KINDS or not value(dev, "Name"):
                continue
            if value(dev, "Paired", False) != self.search and obj.get_object_path() != self.forgetting:
                found.append((obj.get_object_path(), dev, obj.get_interface(BATTERY)))
        return sorted(found, key=lambda d: (not value(d[1], "Connected", False), -(value(d[1], "RSSI", -200) or -200) if self.search else 0, value(d[1], "Name").casefold()))

    def refresh(self):
        self.pending = 0
        picked = self.rows[self.at][0] if self.at is not None and self.at < len(self.rows) else None
        self.rows = self.devices() + ([] if self.search else [("add", None, None)])
        self.list.remove_all()
        for path, dev, _ in self.rows:
            self.list.append(self.row(path, dev))
        paths = [r[0] for r in self.rows]
        self.at = None
        if picked in paths:
            self.highlight(paths.index(picked))
        self.heading.set_label("Add headphones" if self.search else "Headphones")
        self.searching.set_visible(self.search)
        self.show_hero()
        self.hints()
        self.state_text("Headphones: " + self.tool_headphones_status(None))
        return False

    def status(self, path, dev):
        if path in self.busy:
            return self.busy[path], ""
        if path in self.errors:
            return self.errors[path], "bad"
        if self.search:
            return "Found", ""
        if value(dev, "Connected", False):
            return "Connected", "good"
        return "Paired", ""

    def row(self, path, dev):
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        side = ""
        if path == "add":
            texts.append(label("+ Add headphones", "title"))
        else:
            text, cls = self.status(path, dev)
            texts.append(label(value(dev, "Name"), "title"))
            texts.append(label(text, "sub", *([cls] if cls == "bad" else [])))
            side = "↻" if path in self.errors else strength(value(dev, "RSSI")) if self.search else ""
        box = Gtk.Box()
        box.append(texts)
        box.append(Gtk.Label(label=side, css_classes=["side"]))
        row = Gtk.ListBoxRow(child=box)
        if path in self.errors:
            row.add_css_class("failed")
        return row

    def show_hero(self):
        devs = [r for r in self.rows if r[0] != "add"]
        pick = self.rows[self.at] if self.at is not None and self.rows[self.at][0] != "add" else devs[0] if devs else None
        self.hero.set_visible(bool(pick) and not self.search)
        if not pick:
            return
        path, dev, battery = pick
        text, cls = self.status(path, dev)
        self.hero_name.set_label(value(dev, "Name"))
        self.hero_state.set_label(("● " if cls == "good" else "") + (f"Couldn't connect · {text.lower()}" if cls == "bad" else text))
        self.hero_state.set_css_classes(["state", *([cls] if cls else [])])
        level = value(battery, "Percentage")
        self.battery.set_visible(level is not None and value(dev, "Connected", False))
        if level is not None:
            self.level.set_value(level)
            self.percent.set_label(f"{level}%")

    def highlight(self, at):
        if self.at is not None and (old := self.list.get_row_at_index(self.at)):
            old.remove_css_class("highlight")
        self.at = at
        row = self.list.get_row_at_index(at)
        row.add_css_class("highlight")
        GLib.idle_add(self.reveal, row)
        self.show_hero()
        self.hints()

    def reveal(self, row):
        ok, bounds = row.compute_bounds(self.list)
        if ok:
            self.scroll.get_vadjustment().clamp_page(bounds.get_y(), bounds.get_y() + bounds.get_height())

    def hints(self):
        if self.arming:
            return self.hint(label="Disconnect?", hold="bluetooth-disabled-symbolic", confirm="1")
        row = self.rows[self.at] if self.at is not None else None
        tap, hold, forget = "", "", False
        if row and row[0] == "add":
            tap = "list-add-symbolic"
        elif row:
            path, dev, _ = row
            connected = value(dev, "Connected", False)
            tap = "bluetooth-disabled-symbolic" if connected else "view-refresh-symbolic" if path in self.errors else "bluetooth-active-symbolic"
            forget = not self.search
        undo = self.forgetting or self.reconnect
        self.hint(tap=tap, navigate="1", left="user-trash-symbolic" if forget else "", right="edit-undo-symbolic" if undo else "")

    def gesture(self, gesture):
        if self.arming:
            at = self.armed_at
            self.disarm()
            if gesture == "hold" and at is not None and at < len(self.rows) and value(self.rows[at][1], "Connected", False):
                self.act(at)
            return
        if gesture == "back":
            if self.search:
                return self.find(False)
            return open_app("org.phoneos.Home")
        if gesture in ("drag-up", "drag-down") and self.rows:
            step = -1 if gesture == "drag-up" else 1
            self.highlight(0 if self.at is None else min(max(self.at + step, 0), len(self.rows) - 1))
        elif gesture == "tap" and self.at is not None and self.rows[self.at][0] != "add" and value(self.rows[self.at][1], "Connected", False):
            self.armed_at = self.at
            self.arming = GLib.timeout_add_seconds(ARM_S, self.disarm)
            self.hints()
        elif gesture == "tap" and self.at is not None:
            self.act(self.at)
        elif gesture == "left" and self.at is not None and not self.search and self.rows[self.at][0] != "add":
            self.forget(self.rows[self.at][0])
        elif gesture == "right":
            self.revert()

    def disarm(self):
        if self.arming:
            GLib.source_remove(self.arming)
        self.arming = 0
        self.hints()
        return False

    def act(self, at):
        path, dev, _ = self.rows[at]
        if path == "add":
            return self.find(True)
        self.errors.pop(path, None)
        if self.search:
            self.busy[path] = "Pairing…"
            log(f"pair {value(dev, 'Name')}")
            dev.call("Pair", None, 0, 60000, None, self.paired, path)
        elif value(dev, "Connected", False):
            self.busy[path] = "Disconnecting…"
            log(f"disconnect {value(dev, 'Name')}")
            dev.call("Disconnect", None, 0, 20000, None, self.done, (path, True))
        else:
            self.connect_to(path, dev)
        self.refresh()

    def connect_to(self, path, dev):
        self.busy[path] = "Connecting…"
        log(f"connect {value(dev, 'Name')}")
        dev.call("Connect", None, 0, 30000, None, self.done, (path, False))

    def paired(self, dev, result, path):
        try:
            dev.call_finish(result)
        except GLib.Error as e:
            if "AlreadyExists" not in e.message:
                return self.failed(path, e)
        self.bus.call("org.bluez", path, "org.freedesktop.DBus.Properties", "Set", GLib.Variant("(ssv)", (DEVICE, "Trusted", GLib.Variant("b", True))), None, 0, -1, None, None)
        self.find(False)
        self.connect_to(path, dev)

    def done(self, dev, result, task):
        path, disconnecting = task
        try:
            dev.call_finish(result)
        except GLib.Error as e:
            return self.failed(path, e)
        self.busy.pop(path, None)
        if disconnecting:
            self.offer(reconnect=path)
        self.later()

    def failed(self, path, error):
        log(f"bluetooth failed {path}: {error.message}")
        self.busy.pop(path, None)
        self.errors[path] = short(error)
        self.later()

    def find(self, on):
        adapter = next((o.get_interface(ADAPTER) for o in self.om.get_objects() if o.get_interface(ADAPTER)), None)
        if adapter and on != self.search:
            adapter.call("StartDiscovery" if on else "StopDiscovery", None, 0, -1, None, None)
        self.search, self.at = on, None
        self.refresh()

    def forget(self, path):
        self.commit()
        self.offer(forgetting=path)
        self.refresh()

    def offer(self, forgetting=None, reconnect=None):
        self.commit()
        self.forgetting, self.reconnect = forgetting, reconnect
        dev = self.om.get_interface(forgetting or reconnect, DEVICE)
        name = value(dev, "Name", "")
        self.undo.set_label(f"{'Forgot' if forgetting else 'Disconnected'} {name}  ·  Pad › to undo")
        self.undo.set_visible(True)
        self.timer = GLib.timeout_add_seconds(UNDO_S if forgetting else 5, self.commit)
        self.hints()

    def commit(self):
        if self.forgetting:
            adapter_path = self.forgetting.rsplit("/", 1)[0]
            log(f"forget {self.forgetting}")
            self.bus.call("org.bluez", adapter_path, ADAPTER, "RemoveDevice", GLib.Variant("(o)", (self.forgetting,)), None, 0, -1, None, None)
        self.clear()
        return False

    def revert(self):
        path = self.reconnect
        self.forgetting = self.reconnect = None
        self.clear()
        if path:
            self.connect_to(path, self.om.get_interface(path, DEVICE))
        self.refresh()

    def clear(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer, self.forgetting, self.reconnect = 0, None, None
        self.undo.set_visible(False)
        self.hints()

    def paired_devices(self):
        return [(o.get_object_path(), o.get_interface(DEVICE), o.get_interface(BATTERY)) for o in self.om.get_objects() if o.get_interface(DEVICE) and value(o.get_interface(DEVICE), "Icon") in KINDS and value(o.get_interface(DEVICE), "Paired", False)]

    def tool_connect_headphones(self, call_id, name=""):
        found = [d for d in self.paired_devices() if name.casefold() in value(d[1], "Name", "").casefold()]
        if not found:
            return f"No paired headphones called {name}" if name else "No paired headphones"
        path, dev, _ = found[0]
        if value(dev, "Connected", False):
            return f"{value(dev, 'Name')} is already connected"
        self.connect_to(path, dev)
        self.refresh()
        return f"Connecting {value(dev, 'Name')}"

    def tool_disconnect_headphones(self, call_id):
        on = [d for d in self.paired_devices() if value(d[1], "Connected", False)]
        for path, dev, _ in on:
            dev.call("Disconnect", None, 0, 20000, None, None)
        return f"Disconnected {value(on[0][1], 'Name')}" if on else "No headphones are connected"

    def tool_headphones_status(self, call_id):
        on = [d for d in self.paired_devices() if value(d[1], "Connected", False)]
        if not on:
            return "No headphones are connected"
        _, dev, battery = on[0]
        level = value(battery, "Percentage") if battery else None
        return f"{value(dev, 'Name')} connected" + (f", battery {level}%" if level is not None else "")

    def shown(self, active):
        if not active and self.search:
            self.find(False)


Headphones().run(sys.argv)
