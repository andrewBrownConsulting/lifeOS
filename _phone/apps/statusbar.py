import time
from pathlib import Path

from phoneos import U, band, style
from gi.repository import Gio, GLib, Gtk

NM = "org.freedesktop.NetworkManager"
MARKS = Path.home() / ".cache/phoneos/bar"
CSS = f".bar {{ color: #9a9aa8; font-size: {12 * U}px; padding: 0 {24 * U}px; }} .charging {{ color: #22c55e; }}"


def proxy(path, interface):
    return Gio.DBusProxy.new_for_bus_sync(Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, None, NM, path, interface)


def battery():
    supplies = list(Path("/sys/class/power_supply").iterdir())
    plugged = any((s / "online").exists() and (s / "online").read_text().strip() == "1" for s in supplies)
    for supply in supplies:
        if (supply / "type").read_text().strip() == "Battery":
            return (supply / "capacity").read_text().strip() + "%", plugged
    return "", False


class Bar:
    def __init__(self):
        style(CSS)
        self.time, self.marks, self.net, self.level = Gtk.Label(), Gtk.Label(), Gtk.Label(), Gtk.Label()
        state = Gtk.Box(spacing=int(12 * U))
        state.append(self.marks)
        state.append(self.net)
        state.append(self.level)
        band(Gtk.CenterBox(css_classes=["bar"], start_widget=self.time, end_widget=state), "top", round(36 * U))
        self.nm, self.wifi = proxy("/org/freedesktop/NetworkManager", NM), None
        self.nm.connect("g-properties-changed", lambda _, changed, __: "Devices" in changed.unpack() and self.find())
        self.find()
        GLib.timeout_add_seconds(2, self.update)

    def find(self):
        devices = [proxy(path, NM + ".Device") for path in self.nm.get_cached_property("Devices") or []]
        self.wifi = next((d for d in devices if d.get_cached_property("DeviceType") == GLib.Variant("u", 2)), None)
        if self.wifi:
            self.wifi.connect("g-properties-changed", lambda *_: self.update())
        self.update()

    def update(self):
        online = self.wifi and self.wifi.get_cached_property("State") == GLib.Variant("u", 100)
        self.time.set_label(time.strftime("%H:%M"))
        self.marks.set_label("  ".join(f"{p.name} {t}" for p in sorted(MARKS.glob("*")) if (t := p.read_text())))
        self.net.set_label("Wi-Fi" if online else "No Wi-Fi")
        level, plugged = battery()
        self.level.set_label(level)
        self.level.set_css_classes(["charging"] if plugged else [])
        return True


Bar()
GLib.MainLoop().run()
