import os
import subprocess
import sys
import time
from pathlib import Path

from phoneos import U, App, background, label, log, open_app
from gi.repository import GLib, Gtk

HELPER = "/usr/local/sbin/usb-stick"
IMG = Path("/var/lib/usb-stick/stick.img")
MNT = Path("/media/usb-stick")
LINK = Path.home() / "USB Stick"
STATE = Path("/var/lib/usb-stick/state")
MARK = Path.home() / ".cache/phoneos/bar/USB"
ERROR = Path("/run/usb-stick.error")
GB = 1 << 30
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px 0; }}
.line {{ color: #9a9aa8; font-size: {16 * U}px; margin: {6 * U}px {24 * U}px {12 * U}px; }}
.line.bad {{ color: #f87171; }}
.card {{ background: #1c1c26; border-radius: {16 * U}px; padding: 0 {16 * U}px; margin: {12 * U}px {24 * U}px; }}
.key, .value {{ font-size: {16 * U}px; min-height: {44 * U}px; }}
.key {{ color: #9a9aa8; }}
.drive {{ -gtk-icon-size: {96 * U}px; color: #3a3a4c; margin-top: {40 * U}px; }}
.drive.live {{ color: #0ea5e9; }}
.big {{ font-size: {72 * U}px; font-weight: 300; margin-top: {60 * U}px; }}
"""


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def gb(n):
    return f"{n / GB:.1f}".removesuffix(".0") + " GB" if n >= GB / 10 else f"{n >> 20} MB"


def files_text(n):
    return f"{n} file" + ("" if n == 1 else "s")


def connected():
    return any(read(p / "state") == "configured" for p in Path("/sys/class/udc").glob("*"))


def files():
    return sum(len(names) for _, _, names in os.walk(MNT)) if MNT.is_mount() else 0


class UsbStick(App):
    name = "UsbStick"
    css = CSS

    def build(self):
        self.busy, self.error, self.arming, self.pick, self.timer, self.asked = "", "", False, 0, 0, None
        if not LINK.is_symlink() and not LINK.exists():
            LINK.symlink_to(MNT)
        self.title = label("", "heading")
        self.line = Gtk.Label(xalign=0, wrap=True, css_classes=["line"])
        self.drive = Gtk.Image(icon_name="drive-removable-media-symbolic", css_classes=["drive"])
        self.facts = Gtk.Grid(css_classes=["card"], column_homogeneous=True)
        self.values = []
        for i, key in enumerate(("Size", "Phone free", "Computer")):
            self.facts.attach(label(key, "key"), 0, i, 1, 1)
            self.values.append(Gtk.Label(xalign=1, css_classes=["value"]))
            self.facts.attach(self.values[-1], 1, i, 1, 1)
        main = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.title, self.line, self.facts, self.drive):
            main.append(widget)
        self.big = Gtk.Label(css_classes=["big"])
        self.note = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, css_classes=["line"])
        size = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        size.append(label("Size", "heading"))
        size.append(self.big)
        size.append(self.note)
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_UP_DOWN, transition_duration=150)
        self.pages.add_named(main, "main")
        self.pages.add_named(size, "size")
        self.refresh()
        return self.pages

    def facts_now(self):
        img = IMG.stat().st_size if IMG.exists() else 0
        disk = os.statvfs("/var/lib")
        free = disk.f_bavail * disk.f_frsize
        used = None
        if MNT.is_mount():
            stick = os.statvfs(MNT)
            used = (stick.f_blocks - stick.f_bfree) * stick.f_frsize
        room = int(free // GB) + img // GB - 2
        return {"on": read(STATE) == "on", "mark": read(MARK), "img": img, "free": free, "used": used, "room": room, "computer": connected()}

    def default(self, s):
        return min(max(s["room"] // 2, 1), 32) if not s["img"] else s["img"] // GB

    def describe(self, s):
        if self.busy:
            return self.busy, ""
        if s["on"]:
            return {"!": ("Not working", read(ERROR) or self.error or "The phone couldn't become a USB stick"), "in use": ("On a computer", "Eject it on the computer before you stop it"),
                    "ejected": ("Ejected", "Safe to stop")}.get(s["mark"], ("On", "Plug the phone into a computer"))
        if self.error:
            return "Off", self.error
        if not s["img"]:
            return "Off", f"Turning it on makes a {self.default(s)} GB stick"
        if s["computer"]:
            return "Off", "A computer is connected. Tap to give it USB Stick"
        if s["used"] is None:
            return "Off", "Tap to give USB Stick to a computer"
        return "Off", f"Files are on the phone in USB Stick. {gb(s['used'])} of {gb(s['img'])} used"

    def refresh(self):
        s = self.facts_now()
        title, line = self.describe(s)
        self.title.set_label(title)
        self.line.set_label(line)
        bad = bool(self.error) or (s["on"] and s["mark"] == "!")
        self.line.set_css_classes(["line", "bad"] if bad and not self.busy else ["line"])
        self.drive.set_css_classes(["drive", "live"] if s["on"] and s["mark"] != "!" else ["drive"])
        for value, text in zip(self.values, (gb(s["img"]) if s["img"] else "None yet", gb(s["free"]), "Connected" if s["computer"] else "Not connected")):
            value.set_label(text)
        self.big.set_label(f"{self.pick} GB")
        self.note.set_label(f"Now {gb(s['img']) if s['img'] else 'none'}. Phone keeps 2 GB. At most {max(s['room'], 0)} GB")
        self.context(f"USB Stick: {title.lower()}. {line}. Size {gb(s['img'])}, phone free {gb(s['free'])}, computer {'connected' if s['computer'] else 'not connected'}.")
        self.hints(s)
        return True

    def hints(self, s):
        if self.busy:
            return self.hint(**{"class": "loading"})
        if self.pages.get_visible_child_name() == "size":
            if self.arming:
                return self.hint(label=f"Erase {files_text(self.arming)}?", hold="user-trash-symbolic", confirm="1")
            return self.hint(wheel="1", left="list-remove-symbolic", right="list-add-symbolic", tap="object-select-symbolic" if self.pick * GB != s["img"] else "")
        if not s["on"]:
            return self.hint(tap="drive-removable-media-symbolic", down="drive-harddisk-symbolic")
        if s["mark"] == "!":
            return self.hint(tap="view-refresh-symbolic", hold="media-eject-symbolic", confirm="1")
        if s["mark"] == "in use":
            return self.hint(label="Eject first", hold="media-eject-symbolic", confirm="1")
        self.hint(tap="media-eject-symbolic")

    def gesture(self, gesture):
        if self.busy:
            return
        s = self.facts_now()
        if self.pages.get_visible_child_name() == "size":
            return self.sizing(gesture, s)
        if gesture == "back":
            open_app("org.phoneos.Home")
        elif not s["on"] and gesture == "tap":
            self.helper("on", "Turning on" if s["img"] else f"Making a {self.default(s)} GB stick")
        elif not s["on"] and gesture == "down":
            self.pick = self.default(s)
            self.pages.set_visible_child_name("size")
            self.refresh()
        elif s["mark"] == "!" and gesture == "tap":
            self.helper("on", "Turning on")
        elif (gesture == "hold" and s["mark"] in ("!", "in use")) or (gesture == "tap" and s["mark"] not in ("!", "in use")):
            self.helper("off", "Stopping")

    def sizing(self, gesture, s):
        if self.arming:
            self.arming = False
            if gesture == "hold":
                return self.resize(self.pick)
        elif gesture == "back":
            self.pages.set_visible_child_name("main")
        elif gesture in ("left", "right") or gesture.startswith("wheel-"):
            step = -1 if gesture == "left" else 1 if gesture == "right" else int(gesture.split(":")[1]) * (1 if gesture.startswith("wheel-next") else -1)
            self.pick = min(max(self.pick + step, 1), max(s["room"], 1))
        elif gesture == "tap" and self.pick * GB != s["img"]:
            if count := files():
                self.arming = count
            else:
                return self.resize(self.pick)
        self.refresh()

    def resize(self, n):
        self.pages.set_visible_child_name("main")
        self.helper(f"size {n}", f"Making a {n} GB stick")

    def helper(self, command, busy, done=None):
        log(f"helper {command}")
        self.busy, self.error = busy, ""
        self.refresh()
        background(lambda: subprocess.run(["sudo", "-n", HELPER, *command.split()], capture_output=True, text=True, timeout=600), lambda r: self.finished(r, done))

    def finished(self, r, done):
        self.busy = ""
        if isinstance(r, Exception):
            self.error = f"USB Stick's helper failed: {r}"
        elif r.returncode:
            err = (r.stderr.strip().splitlines() or [""])[-1]
            self.error = err if err and not err.startswith("sudo") and os.path.exists(HELPER) else "USB Stick's helper isn't installed; run a deploy"
        if self.error:
            log(f"helper failed {self.error}")
        self.refresh()
        if done:
            done(self.error)

    def said(self, call_id, ok):
        return lambda error: self.answer(call_id, error or ok())

    def status(self):
        s = self.facts_now()
        if s["on"]:
            return {"!": f"USB Stick is on but not working: {read(ERROR) or self.error}", "in use": "USB Stick is on and a computer is using it.",
                    "ejected": "USB Stick is on; the computer has ejected it, so it is safe to stop."}.get(s["mark"], "USB Stick is on. Plug the phone into a computer.")
        if not s["img"]:
            return "USB Stick is off and has no storage yet."
        used = f"{gb(s['used'])} of {gb(s['img'])} used, files are in the USB Stick folder" if s["used"] is not None else f"it is {gb(s['img'])}"
        return f"USB Stick is off; {used}."

    def confirmed(self, what, said):
        ok = str(said).lower() == "true" and self.asked and self.asked[0] == what and time.monotonic() - self.asked[1] < 120
        self.asked = None if ok else (what, time.monotonic())
        return ok

    def tool_usb_stick_on(self, call_id):
        s = self.facts_now()
        if s["on"] and s["mark"] != "!":
            return self.status()
        self.helper("on", "Turning on", self.said(call_id, self.status))

    def tool_usb_stick_off(self, call_id, anyway=False):
        s = self.facts_now()
        if not s["on"]:
            return self.status()
        if s["mark"] == "in use" and not self.confirmed("off", anyway):
            return "The computer is still using USB Stick. Eject it on the computer first, or tell me to stop it anyway."
        self.helper("off", "Stopping", self.said(call_id, self.status))

    def tool_usb_stick_status(self, call_id):
        return self.status()

    def tool_usb_stick_size(self, call_id, size_gb, erase=False):
        s, n = self.facts_now(), int(size_gb)
        if s["on"]:
            return "Stop USB Stick before changing its size."
        if not 1 <= n <= s["room"]:
            return f"Not enough space: the phone can give USB Stick at most {max(s['room'], 0)} GB and keep 2 GB for itself."
        if (count := files()) and not self.confirmed(("size", n), erase):
            return f"USB Stick has {files_text(count)}. Changing it to {n} GB erases everything on it. To go ahead, say: erase USB Stick and make it {n} GB."
        self.helper(f"size {n}", f"Making a {n} GB stick", self.said(call_id, lambda: f"USB Stick is now {n} GB and empty."))

    def shown(self, active):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if active:
            self.refresh()
            self.timer = GLib.timeout_add_seconds(2, self.refresh)


UsbStick().run(sys.argv)
