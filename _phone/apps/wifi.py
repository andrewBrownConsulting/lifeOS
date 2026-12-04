import http.client
import sys
import threading
import time
import urllib.request

import gi

gi.require_version("NM", "1.0")
from phoneos import U, App, log, open_app
from gi.repository import GLib, Gtk, NM, Pango

UNDO_S = 6
ARM_S = 4
SPEED_HOST = "speed.cloudflare.com"
AGENT = {"User-Agent": "PhoneOS"}
TEST_S = 4
MOST = 25_000_000
CHUNK = bytes(65536)
SAE = 0x400
FAILED = {NM.DeviceStateReason.NO_SECRETS, NM.DeviceStateReason.SUPPLICANT_DISCONNECT, NM.DeviceStateReason.SUPPLICANT_TIMEOUT, NM.DeviceStateReason.SUPPLICANT_FAILED}
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; }}
.top {{ margin: {16 * U}px {24 * U}px {12 * U}px; }}
switch {{ background: #2a2a38; border: none; border-radius: 999px; min-height: {32 * U}px; }}
switch:checked {{ background: #22c55e; }}
switch slider {{ background: #ffffff; border-radius: 999px; min-width: {24 * U}px; min-height: {24 * U}px; margin: {4 * U}px; box-shadow: none; border: none; }}
list {{ background: none; margin: 0 {24 * U}px; }}
list > row {{ background: #1c1c26; border-radius: {16 * U}px; padding: 0 {16 * U}px; min-height: {64 * U}px; margin-bottom: {8 * U}px; border: {U}px solid transparent; }}
list > row.highlight {{ border-color: #3b82f6; background: #22222e; }}
list > row.current {{ min-height: {80 * U}px; }}
.ssid {{ color: #ffffff; font-size: {20 * U}px; }}
.current .ssid {{ font-size: {24 * U}px; font-weight: 700; }}
.status {{ color: #9a9aa8; font-size: {12 * U}px; }}
.current .status, .good {{ color: #4ade80; font-size: {16 * U}px; }}
.bad {{ color: #f87171; }}
.bars {{ color: #ffffff; -gtk-icon-size: {22 * U}px; }}
.current .bars {{ color: #4ade80; -gtk-icon-size: {32 * U}px; }}
.lock {{ color: #9a9aa8; -gtk-icon-size: {14 * U}px; }}
.off {{ color: #7a7a8c; font-size: {16 * U}px; margin-top: {80 * U}px; }}
.card {{ background: #1c1c26; border-radius: {16 * U}px; padding: 0 {16 * U}px; margin: {12 * U}px {24 * U}px; }}
.key, .value {{ font-size: {16 * U}px; min-height: {40 * U}px; }}
.key {{ color: #9a9aa8; }}
.undo, .action {{ background: #1c1c26; color: #e8e8ee; border: none; box-shadow: none; border-radius: {16 * U}px; padding: {12 * U}px; margin: {8 * U}px {24 * U}px; font-size: {16 * U}px; font-weight: 400; }}
.action {{ color: #f87171; }}
entry {{ background: #1c1c26; color: #ffffff; border: none; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {12 * U}px {24 * U}px; font-size: {18 * U}px; caret-color: #3b82f6; }}
.note {{ color: #9a9aa8; font-size: {14 * U}px; margin: 0 {24 * U}px; }}
.tiles {{ margin: 0 {24 * U}px; }}
.tile {{ background: #1c1c26; border-radius: {16 * U}px; padding: {16 * U}px; }}
.speed {{ font-size: {32 * U}px; font-weight: 700; }}
.unit {{ color: #9a9aa8; font-size: {16 * U}px; }}
.latency {{ color: #9a9aa8; font-size: {16 * U}px; margin: {12 * U}px {24 * U}px 0; }}
.retest {{ background: none; border: none; box-shadow: none; color: #3b82f6; font-size: {16 * U}px; font-weight: 400; padding: 0; min-height: 0; }}
"""


def quality(strength):
    return next((w, i) for limit, w, i in ((75, "Excellent", "excellent"), (50, "Good", "good"), (25, "Fair", "ok"), (0, "Weak", "weak")) if strength >= limit)


def bars(strength):
    return f"network-wireless-signal-{quality(strength)[1]}-symbolic"


def ssid_of(ap):
    raw = ap.get_ssid()
    return NM.utils_ssid_to_utf8(raw.get_data()) if raw else ""


def label(text, *classes, **props):
    return Gtk.Label(label=text, xalign=0, css_classes=list(classes), **props)


def latency():
    conn = http.client.HTTPSConnection(SPEED_HOST, timeout=5)
    times = []
    for _ in range(6):
        start = time.monotonic()
        conn.request("GET", "/__down?bytes=0", headers=AGENT)
        conn.getresponse().read()
        times.append(time.monotonic() - start)
    conn.close()
    return sorted(times[1:])[2] * 1000


def fetch(path, data=None):
    return urllib.request.urlopen(urllib.request.Request(f"https://{SPEED_HOST}/__{path}", data=data, headers=AGENT), timeout=5)


def download():
    with fetch(f"down?bytes={MOST}") as response:
        start, got = time.monotonic(), 0
        while time.monotonic() - start < TEST_S and (chunk := response.read(len(CHUNK))):
            got += len(chunk)
        return got * 8 / (time.monotonic() - start) / 1e6


def upload():
    start, sent = time.monotonic(), [0]

    def body():
        while time.monotonic() - start < TEST_S and sent[0] < MOST:
            sent[0] += len(CHUNK)
            yield CHUNK

    fetch("up", body()).read()
    return sent[0] * 8 / (time.monotonic() - start) / 1e6


def mbps(value):
    return f"{value:.0f}" if value >= 100 else f"{value:.1f}"


def tile(name):
    value = label("—", "speed", valign=Gtk.Align.BASELINE)
    row = Gtk.Box(spacing=int(4 * U))
    row.append(value)
    row.append(label("Mbps", "unit", valign=Gtk.Align.BASELINE))
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(4 * U), css_classes=["tile"], hexpand=True)
    box.append(label(name, "key"))
    box.append(row)
    return box, value


class Wifi(App):
    name = "Wifi"
    css = CSS

    def build(self):
        self.nm = NM.Client.new(None)
        self.dev = next(d for d in self.nm.get_devices() if d.get_device_type() == NM.DeviceType.WIFI)
        self.rows, self.at, self.joining, self.failed, self.forgetting, self.timer, self.pending = [], None, None, set(), None, 0, 0
        self.speed, self.testing, self.speed_calls, self.arming = None, False, [], 0
        self.switch = Gtk.Switch(valign=Gtk.Align.CENTER, active=self.nm.wireless_get_enabled())
        self.switch.connect("state-set", lambda _, on: self.radio(on) or True)
        top = Gtk.Box(css_classes=["top"])
        top.append(label("Wi-Fi", "heading", hexpand=True))
        top.append(self.switch)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.list.connect("row-activated", lambda _, row: self.pick(row.get_index()))
        self.off = Gtk.Label(label="Wi-Fi is off\nSwipe down on the Pad to turn it on", justify=Gtk.Justification.CENTER, css_classes=["off"])
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.keep())
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        browse = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (top, self.off, self.scroll, self.undo):
            browse.append(widget)

        self.title = label("", "heading")
        self.condition = label("", "good")
        self.facts = Gtk.Grid(css_classes=["card"], column_homogeneous=True)
        gone = Gtk.Button(label="Disconnect", css_classes=["action"])
        gone.connect("clicked", lambda _: self.disconnect())
        tiles = Gtk.Box(spacing=int(16 * U), homogeneous=True, css_classes=["tiles"])
        (down, self.down), (up, self.up) = tile("↓ Download"), tile("↑ Upload")
        tiles.append(down)
        tiles.append(up)
        self.latency = label("", "unit", hexpand=True)
        self.retest = Gtk.Button(css_classes=["retest"])
        self.retest.connect("clicked", lambda _: self.test())
        speed = Gtk.Box(css_classes=["latency"])
        speed.append(self.latency)
        speed.append(self.retest)
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["top"])
        head.append(self.title)
        head.append(self.condition)
        for widget in (head, tiles, speed, self.facts, gone):
            details.append(widget)

        self.join_title = label("", "heading", ellipsize=Pango.EllipsizeMode.END)
        self.password = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text="Password")
        self.password.connect("activate", lambda _: self.submit())
        self.note = label("", "note")
        sheet = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        head = Gtk.Box(css_classes=["top"])
        head.append(self.join_title)
        for widget in (head, self.password, self.note):
            sheet.append(widget)

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        for widget, name in ((browse, "list"), (details, "details"), (sheet, "join")):
            self.pages.add_named(widget, name)
        for signal in ("access-point-added", "access-point-removed", "notify::active-access-point", "notify::state"):
            self.dev.connect(signal, lambda *_: self.later())
        self.dev.connect("state-changed", self.changed)
        self.nm.connect("notify::wireless-enabled", lambda *_: self.later())
        self.nm.connect("connection-added", lambda *_: self.later())
        self.nm.connect("connection-removed", lambda *_: self.later())
        self.refresh()
        return self.pages

    def later(self):
        if not self.pending:
            self.pending = GLib.idle_add(self.refresh)

    def saved(self):
        return {c.get_setting_wireless().get_ssid().get_data().decode(errors="replace"): c for c in self.nm.get_connections() if c.get_setting_wireless() and c.get_setting_wireless().get_ssid()}

    def refresh(self):
        self.pending = 0
        on = self.nm.wireless_get_enabled()
        self.switch.set_state(on)
        self.switch.set_active(on)
        self.off.set_visible(not on)
        self.scroll.set_visible(on)
        current = self.dev.get_active_access_point()
        here = ssid_of(current) if current and self.dev.get_state() == NM.DeviceState.ACTIVATED else None
        self.state_text(f"Wi-Fi: connected to {here}" if here else "Wi-Fi: on, not connected" if on else "Wi-Fi: off")
        best = {}
        for ap in self.dev.get_access_points() if on else []:
            ssid = ssid_of(ap)
            if ssid and ssid != self.forgetting and (ssid not in best or ap.get_strength() > best[ssid].get_strength()):
                best[ssid] = ap
        saved = self.saved()
        others = sorted((ap for s, ap in best.items() if s != here), key=lambda ap: (ssid_of(ap) not in saved, ssid_of(ap).casefold()))
        picked = self.rows[self.at][0] if self.at is not None and self.at < len(self.rows) else None
        self.rows = ([(here, best.get(here) or current, True)] if here else []) + [(ssid_of(ap), ap, False) for ap in others]
        self.list.remove_all()
        for ssid, ap, live in self.rows:
            self.list.append(self.row(ssid, ap, live, ssid in saved))
        names = [r[0] for r in self.rows]
        self.at = None
        if picked in names:
            self.highlight(names.index(picked))
        if self.pages.get_visible_child_name() == "details":
            self.show_details()
        self.hints()
        return False

    def row(self, ssid, ap, live, saved):
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        texts.append(label(ssid, "ssid", ellipsize=Pango.EllipsizeMode.END))
        if live:
            status, cls = f"Connected · {quality(ap.get_strength())[0]}", "status"
        elif ssid == self.joining:
            status, cls = "Joining…", "status"
        elif ssid in self.failed:
            status, cls = "Wrong password", "bad"
        else:
            status, cls = "Saved" if saved else "", "status"
        if status:
            texts.append(label(status, "status", cls))
        box = Gtk.Box(spacing=int(12 * U))
        if live:
            box.append(Gtk.Image(icon_name=bars(ap.get_strength()), css_classes=["bars"]))
        box.append(texts)
        if not live and ap.get_rsn_flags() | ap.get_wpa_flags():
            box.append(Gtk.Image(icon_name="network-wireless-encrypted-symbolic", css_classes=["lock"]))
        if not live:
            box.append(Gtk.Image(icon_name=bars(ap.get_strength()), css_classes=["bars"]))
        row = Gtk.ListBoxRow(child=box)
        if live:
            row.add_css_class("current")
        return row

    def highlight(self, at):
        if self.at is not None and (old := self.list.get_row_at_index(self.at)):
            old.remove_css_class("highlight")
        self.at = at
        row = self.list.get_row_at_index(at)
        row.add_css_class("highlight")
        GLib.idle_add(self.reveal, row)
        self.hints()

    def reveal(self, row):
        ok, bounds = row.compute_bounds(self.list)
        if ok:
            self.scroll.get_vadjustment().clamp_page(bounds.get_y(), bounds.get_y() + bounds.get_height())

    def hints(self):
        page = self.pages.get_visible_child_name()
        if page == "details":
            return self.hint(tap="" if self.testing else "network-transmit-receive-symbolic", hold="network-wireless-offline-symbolic", confirm="1", **{"class": "loading" if self.testing else ""})
        if page == "join":
            return self.hint(tap="input-keyboard-symbolic", down="input-keyboard-symbolic")
        on = self.nm.wireless_get_enabled()
        if self.arming:
            return self.hint(label="Turn Wi-Fi off?", hold="network-wireless-disabled-symbolic", confirm="1")
        row = self.rows[self.at] if self.at is not None else None
        tap = row and ("go-next-symbolic" if row[2] else "network-wireless-symbolic")
        forget = row and row[0] in self.saved() and not row[2]
        self.hint(navigate="1", down="network-wireless-disabled-symbolic" if on else "network-wireless-symbolic", tap=tap or "", left="user-trash-symbolic" if forget else "", right="edit-undo-symbolic" if self.forgetting else "")

    def gesture(self, gesture):
        page = self.pages.get_visible_child_name()
        if gesture == "back":
            if page == "list":
                return open_app("org.phoneos.Home")
            return self.leave()
        if self.arming:
            self.disarm()
            if gesture == "hold":
                self.radio(False)
            return
        if page == "details":
            if gesture == "hold":
                self.disconnect()
            elif gesture == "tap":
                self.test()
        elif page == "join":
            if gesture in ("tap", "down"):
                self.password.grab_focus()
                self.keyboard(True)
        elif gesture in ("drag-up", "drag-down") and self.rows:
            step = -1 if gesture == "drag-up" else 1
            self.highlight(0 if self.at is None else min(max(self.at + step, 0), len(self.rows) - 1))
        elif gesture == "tap" and self.at is not None:
            self.pick(self.at)
        elif gesture == "down" and self.nm.wireless_get_enabled():
            self.arming = GLib.timeout_add_seconds(ARM_S, self.disarm)
            self.hints()
        elif gesture == "down":
            self.radio(True)
        elif gesture == "left" and self.at is not None:
            self.forget(self.rows[self.at][0])
        elif gesture == "right" and self.forgetting:
            self.keep()

    def disarm(self):
        if self.arming:
            GLib.source_remove(self.arming)
        self.arming = 0
        self.hints()
        return False

    def radio(self, on):
        if on == self.nm.wireless_get_enabled():
            return
        log(f"wifi {'on' if on else 'off'}")
        self.nm.dbus_set_property(NM.DBUS_PATH, NM.DBUS_INTERFACE, "WirelessEnabled", GLib.Variant("b", on), -1, None, None)

    def pick(self, at):
        ssid, ap, live = self.rows[at]
        if live:
            self.show_details()
            return self.go("details")
        saved = self.saved().get(ssid)
        if saved and ssid not in self.failed:
            self.join(ssid, saved, ap)
        elif ap.get_rsn_flags() | ap.get_wpa_flags():
            self.ask(ssid, ap)
        else:
            self.join(ssid, None, ap)

    def ask(self, ssid, ap):
        self.asking = ssid, ap
        self.join_title.set_label(f"Join “{ssid}”")
        self.note.set_label("Wrong password, try again" if ssid in self.failed else "Return joins")
        self.password.set_text("")
        self.go("join")
        self.password.grab_focus()
        self.keyboard(True)

    def submit(self):
        ssid, ap = self.asking
        conn = NM.SimpleConnection.new()
        security = NM.SettingWirelessSecurity.new()
        security.set_property("key-mgmt", "wpa-psk")
        security.set_property("psk", self.password.get_text())
        conn.add_setting(security)
        self.leave()
        self.join(ssid, conn, ap, new=True)

    def join(self, ssid, conn, ap, new=False):
        log(f"joining {ssid}")
        self.joining = ssid
        self.failed.discard(ssid)
        if new or conn is None:
            self.nm.add_and_activate_connection_async(conn, self.dev, ap.get_path(), None, None)
        else:
            self.nm.activate_connection_async(conn, self.dev, None, None, None)
        self.refresh()

    def changed(self, dev, new, old, reason):
        if new == NM.DeviceState.ACTIVATED:
            self.joining = None
        elif new == NM.DeviceState.FAILED and self.joining:
            log(f"join failed {self.joining} {reason}")
            if reason in FAILED:
                self.failed.add(self.joining)
                conn = self.saved().get(self.joining)
                if conn and not self.dev.get_active_connection():
                    conn.delete_async(None, None)
            self.joining = None
        self.later()

    def show_details(self):
        ap, conn = self.dev.get_active_access_point(), self.dev.get_active_connection()
        if not ap or not conn:
            return self.go("list")
        self.title.set_label(ssid_of(ap))
        self.condition.set_label(f"Connected · {quality(ap.get_strength())[0]}")
        ip4 = self.dev.get_ip4_config()
        address = ip4.get_addresses()[0].get_address() if ip4 and ip4.get_addresses() else "—"
        security = "WPA3" if ap.get_rsn_flags() & SAE else "WPA2" if ap.get_rsn_flags() else "WPA" if ap.get_wpa_flags() else "Open"
        facts = (("Band", "5 GHz" if ap.get_frequency() > 4000 else "2.4 GHz"), ("Signal", f"{ap.get_strength()}%"), ("Security", security), ("IP address", address))
        while child := self.facts.get_first_child():
            self.facts.remove(child)
        for i, (key, value) in enumerate(facts):
            self.facts.attach(label(key, "key"), 0, i, 1, 1)
            self.facts.attach(Gtk.Label(label=value, xalign=1, css_classes=["value"]), 1, i, 1, 1)
        result = self.speed if self.speed and self.speed[0] == ssid_of(ap) else None
        self.down.set_label(mbps(result[2]) if result else "—")
        self.up.set_label(mbps(result[3]) if result else "—")
        self.latency.set_label("Testing…" if self.testing else f"Latency {result[1]:.0f} ms" if result else "Tap the Pad to test speed")
        self.retest.set_label("Test again" if result else "Test speed")
        self.retest.set_visible(not self.testing)

    def connected(self):
        ap = self.dev.get_active_access_point()
        return ssid_of(ap) if ap and self.dev.get_state() == NM.DeviceState.ACTIVATED else None

    def test(self, call_id=None):
        if call_id:
            self.speed_calls.append(call_id)
        if self.testing or not self.connected():
            return
        self.testing = self.connected()
        log(f"speed test {self.testing}")
        threading.Thread(target=self.measure, daemon=True).start()
        self.show_details()
        self.hints()

    def measure(self):
        try:
            result = (latency(), download(), upload())
        except Exception as e:
            log(f"speed test failed {e}")
            result = None
        GLib.idle_add(self.measured, result)

    def measured(self, result):
        ssid, self.testing = self.testing, False
        if result:
            self.speed = (ssid, *result)
            log(f"speed {self.speed}")
        text = f"Download {mbps(result[1])} Mbps, upload {mbps(result[2])} Mbps, latency {result[0]:.0f} ms" if result else "The speed test couldn't reach the internet"
        for call_id in self.speed_calls:
            self.answer(call_id, text)
        self.speed_calls = []
        if self.pages.get_visible_child_name() == "details":
            self.show_details()
        self.hints()
        return False

    def tool_speed_test(self, call_id):
        if not self.connected():
            return "Not connected to Wi-Fi"
        self.show_details()
        self.go("details")
        self.test(call_id)

    def tool_wifi_status(self, call_id):
        if not self.nm.wireless_get_enabled():
            return "Wi-Fi is off"
        ap = self.dev.get_active_access_point()
        return f"On {ssid_of(ap)}" if ap and self.dev.get_state() == NM.DeviceState.ACTIVATED else "Wi-Fi is on but not connected"

    def tool_wifi_on(self, call_id):
        self.radio(True)
        return "Wi-Fi on"

    def tool_wifi_off(self, call_id):
        self.radio(False)
        return "Wi-Fi off"

    def tool_join_wifi(self, call_id, name):
        saved = self.saved()
        ssid = next((s for s in saved if s.casefold() == name.casefold()), None) or next((s for s in saved if name.casefold() in s.casefold()), None)
        if not ssid:
            return f"{name} isn't a saved network"
        self.radio(True)
        self.join(ssid, saved[ssid], None)
        return f"Joining {ssid}"

    def tool_disconnect_wifi(self, call_id):
        if not self.dev.get_active_connection():
            return "Not connected"
        self.disconnect()
        return "Disconnected"

    def disconnect(self):
        log("disconnect")
        self.dev.disconnect_async(None, None)
        self.go("list")

    def forget(self, ssid):
        if ssid not in self.saved():
            return
        if self.forgetting:
            self.drop()
        self.forgetting = ssid
        self.undo.set_label(f"Forgot “{ssid}”  ·  Pad › to undo")
        self.undo.set_visible(True)
        self.timer = GLib.timeout_add_seconds(UNDO_S, self.drop)
        self.refresh()

    def drop(self):
        conn = self.saved().get(self.forgetting)
        if conn:
            log(f"forget {self.forgetting}")
            conn.delete_async(None, None)
        self.end_undo()
        return False

    def keep(self):
        self.end_undo()
        self.refresh()

    def end_undo(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.forgetting, self.timer = None, 0
        self.undo.set_visible(False)
        self.hints()

    def go(self, page):
        self.pages.set_visible_child_name(page)
        self.hints()

    def leave(self):
        self.win.set_focus(None)
        self.keyboard(False)
        self.go("list")
        self.refresh()

    def shown(self, active):
        if active:
            self.dev.request_scan_async(None, None)
        elif self.pages.get_visible_child_name() == "join":
            self.keyboard(False)


Wifi().run(sys.argv)
