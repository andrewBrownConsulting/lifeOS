import re
import subprocess
import sys
import time
from pathlib import Path

from phoneos import U, App, open_app, sway
from gi.repository import GLib, Gtk

COLUMNS = 4
APPS = [("Camera", "camera-photo-symbolic", "#64748b", "#334155"), ("Gallery", "image-x-generic-symbolic", "#ec4899", "#be185d"), ("Texts", "chat-message-new-symbolic", "#22c55e", "#15803d"), ("Mail", "mail-unread-symbolic", "#2563eb", "#1e3a8a"), ("Notes", "document-edit-symbolic", "#f59e0b", "#b45309"), ("Agenda", "x-office-calendar-symbolic", "#d946ef", "#a21caf"), ("Clock", "alarm-symbolic", "#f97316", "#c2410c"), ("Contacts", "x-office-address-book-symbolic", "#6366f1", "#4338ca"), ("Music", "audio-x-generic-symbolic", "#f43f5e", "#be123c"), ("Podcasts", "audio-input-microphone-symbolic", "#14b8a6", "#0f766e"), ("Videos", "video-x-generic-symbolic", "#ef4444", "#b91c1c"), ("Maps", "mark-location-symbolic", "#84cc16", "#4d7c0f"), ("Files", "folder-symbolic", "#06b6d4", "#0e7490"), ("Authenticator", "dialog-password-symbolic", "#8b5cf6", "#6d28d9"), ("Wifi", "network-wireless-symbolic", "#3b82f6", "#1d4ed8"), ("Headphones", "audio-headphones-symbolic", "#a855f7", "#7e22ce"), ("UsbStick", "drive-removable-media-symbolic", "#0ea5e9", "#0369a1"), ("Alfred", "avatar-default-symbolic", "#eab308", "#a16207"), ("Settings", "emblem-system-symbolic", "#71717a", "#3f3f46")]
MOVES = {"drag-left": (0, -1), "drag-right": (0, 1), "drag-up": (-1, 0), "drag-down": (1, 0)}
CSS = f"""
.clock {{ font-size: {56 * U}px; font-weight: 300; margin-top: {8 * U}px; }}
.date {{ color: #9a9aa8; font-size: {20 * U}px; }}
.grid {{ margin: {24 * U}px {24 * U}px 0; }}
.app {{ padding: {4 * U}px 0; border-radius: {16 * U}px; border: {U}px solid transparent; }}
.app.highlight {{ background: #2a2a38; border-color: #3b82f6; }}
.tile {{ min-width: {48 * U}px; min-height: {48 * U}px; border-radius: {12 * U}px; -gtk-icon-size: {24 * U}px; color: #ffffff; }}
.name {{ color: #b4b4c4; font-size: {12 * U}px; margin-top: {6 * U}px; }}
""" + "".join(f".{name} {{ background: linear-gradient(to bottom right, {a}, {b}); }}" for name, _, a, b in APPS)


class Home(App):
    name = "Home"
    css = CSS

    def build(self):
        self.clock = Gtk.Label(css_classes=["clock"])
        self.date = Gtk.Label(css_classes=["date"])
        grid = Gtk.Grid(column_homogeneous=True, css_classes=["grid"])
        self.cells, self.at = [], None
        for i, (name, icon, _, _) in enumerate(APPS):
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["app"])
            cell.append(Gtk.Image(icon_name=icon, halign=Gtk.Align.CENTER, css_classes=["tile", name]))
            cell.append(Gtk.Label(label={"Wifi": "Wi-Fi", "UsbStick": "USB Stick", "Agenda": "Calendar"}.get(name, name), css_classes=["name"]))
            click = Gtk.GestureClick()
            click.connect("released", lambda *_, n=name: self.launch(n))
            cell.add_controller(click)
            grid.attach(cell, i % COLUMNS, i // COLUMNS, 1, 1)
            self.cells.append(cell)
        for i in range(len(APPS), COLUMNS):
            grid.attach(Gtk.Box(), i, 0, 1, 1)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.clock, self.date, grid):
            box.append(widget)
        self.tick()
        GLib.timeout_add_seconds(1, self.tick)
        self.hint(navigate="1")
        return box

    def tick(self):
        now = time.localtime()
        self.clock.set_label(time.strftime("%H:%M", now))
        self.date.set_label(time.strftime(f"%A {now.tm_mday} %B", now))
        return True

    def launch(self, name):
        open_app(f"org.phoneos.{name}")

    def tool_open_app(self, call_id, name):
        want = name.split("(")[0].replace("-", "").replace(" ", "").casefold()
        want = {"calendar": "agenda"}.get(want, want)
        hit = next((a[0] for a in APPS if a[0].casefold() == want), None)
        if not hit:
            return f"There's no {name} app"
        self.launch(hit)
        return f"Opened {name}"

    def tool_set_volume(self, call_id, percent):
        level = min(max(int(percent), 0), 100)
        subprocess.run(["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{level / 100:.2f}"])
        return f"Volume {level}%"

    def tool_change_volume(self, call_id, louder=True):
        found = re.search(r"([\d.]+)", subprocess.run(["wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True).stdout)
        return self.tool_set_volume(call_id, round((float(found.group(1)) if found else 0) * 100 + (15 if louder else -15)))

    def tool_battery_level(self, call_id):
        for supply in Path("/sys/class/power_supply").iterdir():
            if (supply / "type").read_text().strip() == "Battery":
                level = (supply / "capacity").read_text().strip()
                return f"Battery {level}%{', charging' if (supply / 'status').read_text().strip() == 'Charging' else ''}"
        return "I can't find the battery"

    def tool_what_time(self, call_id):
        now = time.localtime()
        return time.strftime(f"%H:%M, %A {now.tm_mday} %B", now)

    def gesture(self, gesture):
        if gesture in MOVES:
            self.move(*MOVES[gesture])
        elif gesture == "tap" and self.at is not None:
            self.launch(APPS[self.at][0])
        elif gesture == "back":
            sway("workspace back_and_forth")

    def move(self, dr, dc):
        if self.at is None:
            at = 0
        else:
            row, col = divmod(self.at, COLUMNS)
            at = min(max(row + dr, 0), (len(APPS) - 1) // COLUMNS) * COLUMNS + min(max(col + dc, 0), COLUMNS - 1)
            at = at if at < len(APPS) else self.at
        if self.at is not None:
            self.cells[self.at].remove_css_class("highlight")
        self.at = at
        self.cells[at].add_css_class("highlight")
        self.hint(tap="go-next-symbolic", navigate="1")


Home().run(sys.argv)
