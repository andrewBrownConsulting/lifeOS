import base64
import hmac
import json
import math
import os
import re
import struct
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import gi

gi.require_version("Gst", "1.0")
from phoneos import U, App, background, label, log, open_app
from gi.repository import GLib, Gst, Gtk
from rapidfuzz import fuzz, process, utils

OTP = Path.home() / ".config/phoneos/otp.json"
PICTURES = Path.home() / "Pictures"
UNDO_S = 6
KEEP = timedelta(days=30)
ACTIONS = [("Scan a QR code", "camera-photo-symbolic"), ("Use the latest picture", "image-x-generic-symbolic"), ("Type a secret key", "input-keyboard-symbolic"), ("Recently deleted", "edit-undo-symbolic")]
BAD_KEY = "A key only has letters A to Z and digits 2 to 7"
NO_CAMERA = "No camera found: use the latest picture or type the key"
CSS = f"""
.heading {{ font-size: {28 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {8 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {9 * U}px {12 * U}px; min-height: {42 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.sub {{ color: #9a9aa8; font-size: {13 * U}px; }}
.code {{ color: #ffffff; font-size: {28 * U}px; font-feature-settings: "tnum"; margin-left: {8 * U}px; }}
.secs {{ color: #9a9aa8; font-size: {13 * U}px; min-width: {28 * U}px; margin-left: {8 * U}px; }}
.pill {{ background: #1e3a5f; color: #93c5fd; border-radius: {8 * U}px; padding: {2 * U}px {6 * U}px; font-size: {12 * U}px; margin-left: {8 * U}px; }}
.late .code, .late .secs {{ color: #f59e0b; }}
progressbar {{ margin-top: {6 * U}px; }}
progressbar trough {{ padding: 0; min-height: {2 * U}px; background: #262632; border: none; border-radius: 0; }}
progressbar progress {{ min-height: {2 * U}px; min-width: 0; margin: 0; background: #3b82f6; border: none; border-radius: 0; }}
.late progressbar progress {{ background: #f59e0b; }}
.mark {{ color: #3b82f6; margin-right: {12 * U}px; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; margin: {24 * U}px {28 * U}px {8 * U}px; }}
.error {{ color: #f59e0b; font-size: {14 * U}px; margin: 0 {28 * U}px {8 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
.preview {{ border-radius: {4 * U}px; margin: 0 {16 * U}px; background: #000000; }}
.caption {{ color: #9a9aa8; font-size: {15 * U}px; margin: {12 * U}px {24 * U}px; }}
.field {{ color: #7a7a8c; font-size: {12 * U}px; margin: {14 * U}px {28 * U}px {4 * U}px; }}
entry {{ background: #1c1c28; color: #e8e8ee; caret-color: #3b82f6; font-size: {17 * U}px; border: none; box-shadow: none; outline: none; border-radius: {12 * U}px; padding: {10 * U}px {12 * U}px; margin: 0 {16 * U}px; min-height: {24 * U}px; }}
"""


def parse(uri):
    url = urlparse(uri.strip())
    if url.scheme == "otpauth-migration":
        raise ValueError("Google Authenticator exports aren't supported yet: add each account from its own QR code")
    if url.scheme != "otpauth" or url.netloc not in ("totp", "hotp"):
        raise ValueError("That QR code isn't a 2FA code")
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    issuer, _, name = unquote(url.path.lstrip("/")).rpartition(":")
    issuer = (q.get("issuer") or issuer or name).strip()
    secret = re.sub(r"[\s=-]", "", q.get("secret", "")).upper()
    if not re.fullmatch(r"[A-Z2-7]+", secret):
        raise ValueError(BAD_KEY)
    account = {"uri": uri.strip(), "hotp": url.netloc == "hotp", "issuer": issuer, "name": "" if name.strip() == issuer else name.strip(),
               "key": base64.b32decode(secret + "=" * (-len(secret) % 8)), "algo": q.get("algorithm", "SHA1").lower(),
               "digits": int(q.get("digits", 6)), "period": int(q.get("period", 30)), "counter": int(q.get("counter", 0))}
    if account["algo"] not in ("sha1", "sha256", "sha512") or not 6 <= account["digits"] <= 10 or account["period"] <= 0 or account["counter"] < 0:
        raise ValueError("That QR code isn't a 2FA code")
    return account


def otp(account, counter):
    mac = hmac.new(account["key"], struct.pack(">Q", counter), account["algo"]).digest()
    at = mac[-1] & 15
    code = str((struct.unpack(">I", mac[at:at + 4])[0] & 0x7FFFFFFF) % 10 ** account["digits"]).zfill(account["digits"])
    return f"{code[:len(code) // 2]} {code[len(code) // 2:]}"


def title(account):
    return f"{account['issuer']} ({account['name']})" if account["name"] else account["issuer"]


def latest():
    shots = [p for p in PICTURES.glob("*") if p.suffix.lower() in (".png", ".jpg", ".jpeg") and p.is_file()] if PICTURES.exists() else []
    return max(shots, key=lambda p: p.stat().st_mtime, default=None)


def described(path):
    return f"{'Screenshot' if 'screenshot' in path.name.lower() else 'Photo'} {datetime.fromtimestamp(path.stat().st_mtime):%H:%M}"


class Authenticator(App):
    name = "Authenticator"
    css = CSS

    def build(self):
        self.accounts, self.bad, self.deleted, self.rows, self.at, self.copied, self.undoing, self.status = [], [], [], [], None, None, None, ""
        self.timer = self.undo_timer = self.status_timer = self.error_timer = self.clear_timer = 0
        self.scan = self.picture = self.picture_sub = None
        self.reading = self.broken = False
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.list.connect("row-activated", lambda _, row: self.pick(row.get_index()))
        self.empty = label("No accounts yet", "empty")
        self.error = Gtk.Label(xalign=0, wrap=True, css_classes=["error"], visible=False)
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.restore())
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        codes = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (label("Authenticator", "heading"), self.error, self.empty, self.scroll, self.undo):
            codes.append(widget)

        self.view = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, overflow=Gtk.Overflow.HIDDEN, vexpand=True, css_classes=["preview"])
        scan = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scan.append(label("Scan", "heading"))
        scan.append(self.view)
        scan.append(Gtk.Label(label="Point at the QR code", css_classes=["caption"]))

        self.who = Gtk.Entry(placeholder_text="Name (e.g. GitHub)")
        self.secret = Gtk.Entry(placeholder_text="Secret key", input_purpose=Gtk.InputPurpose.PASSWORD, input_hints=Gtk.InputHints.NO_SPELLCHECK | Gtk.InputHints.NO_EMOJI)
        self.who.connect("activate", lambda _: self.secret.grab_focus())
        self.secret.connect("activate", lambda _: self.typed())
        for entry in (self.who, self.secret):
            entry.connect("changed", lambda _: self.hints())
        self.typing_error = Gtk.Label(xalign=0, wrap=True, css_classes=["error"], visible=False)
        typing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (label("Type a secret key", "heading"), label("NAME", "field"), self.who, label("SECRET KEY", "field"), self.secret, label("", "field"), self.typing_error):
            typing.append(widget)

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        for page, name in ((codes, "list"), (scan, "scan"), (typing, "type")):
            self.pages.add_named(page, name)
        self.load()
        return self.pages

    def page(self):
        return self.pages.get_visible_child_name()

    def load(self):
        now = datetime.now()
        try:
            data = json.loads(OTP.read_text()) if OTP.exists() else {}
            uris = data.get("accounts", [])
            deleted = [d for d in data.get("deleted", []) if now - datetime.fromisoformat(d["at"]) < KEEP and parse(d["uri"])]
            if not isinstance(uris, list) or not all(isinstance(uri, str) for uri in uris):
                raise ValueError("an account isn't text")
        except (OSError, ValueError, TypeError, AttributeError, KeyError) as e:
            aside = OTP.with_name(f"otp.json.bad-{int(time.time())}")
            try:
                OTP.rename(aside)
            except OSError:
                self.broken = True
                self.fill()
                return self.fail(f"Couldn't read the accounts: {e}")
            uris, deleted = [], []
            self.fail(f"Couldn't read the accounts, so the file was moved to {aside}: {e}")
        self.broken = False
        self.accounts, self.bad = [], []
        for uri in uris:
            try:
                self.accounts.append(parse(uri))
            except ValueError:
                self.bad.append(uri)
        self.deleted = deleted
        self.fill()

    def save(self):
        if self.broken:
            return self.fail("Couldn't save: the accounts file can't be read")
        try:
            OTP.parent.mkdir(parents=True, exist_ok=True)
            tmp = OTP.with_suffix(".tmp")
            tmp.unlink(missing_ok=True)
            with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                json.dump({"accounts": [a["uri"] for a in self.accounts] + self.bad, "deleted": self.deleted}, f, indent=1)
            os.replace(tmp, OTP)
        except OSError as e:
            self.fail(f"Couldn't save: {e}")

    def fill(self, keep=None):
        self.list.remove_all()
        self.rows = []
        for account in self.accounts:
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            text.append(label(account["issuer"] or "Account", "name"))
            if account["name"]:
                text.append(label(account["name"], "sub"))
            code = Gtk.Label(label=account.get("shown", "••• •••"), css_classes=["code"])
            left = Gtk.Label(xalign=1, css_classes=["secs"])
            top = Gtk.Box()
            for widget in (text, code, left):
                top.append(widget)
            bar = Gtk.ProgressBar(visible=not account["hotp"])
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.append(top)
            row.append(bar)
            self.list.append(row)
            self.rows.append({"row": row, "code": code, "left": left, "bar": bar, "step": None})
        for (name, icon), sub in zip(self.actions(), ("", self.pictured(), "", title(parse(self.deleted[-1]["uri"])) if self.deleted else "")):
            box = Gtk.Box()
            box.append(Gtk.Image(icon_name=icon, pixel_size=int(22 * U), css_classes=["mark"]))
            text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
            text.append(label(name, "name"))
            text.append(label(sub, "sub", visible=bool(sub)))
            if icon == ACTIONS[1][1]:
                self.picture_sub = text.get_last_child()
            box.append(text)
            self.list.append(box)
        background(lambda: (picture := latest()) and described(picture), self.found_picture)
        self.empty.set_visible(not self.accounts)
        self.at = None
        self.tick()
        if keep is not None:
            self.highlight(keep)
        self.hints()

    def actions(self):
        return ACTIONS if self.deleted else ACTIONS[:3]

    def pictured(self):
        return "Reading…" if self.reading else self.picture or "No pictures yet"

    def found_picture(self, text):
        self.picture = None if isinstance(text, Exception) else text
        self.picture_sub.set_label(self.pictured())

    def tick(self):
        now = time.time()
        for account, row in zip(self.accounts, self.rows):
            if account["hotp"]:
                row["left"].set_label("Copied" if self.copied == (account["uri"], None) else "" if "shown" in account else "Tap for a code")
                row["left"].set_css_classes(["pill"] if self.copied == (account["uri"], None) else ["secs"])
                continue
            step, left = int(now // account["period"]), account["period"] - now % account["period"]
            if step != row["step"]:
                row["step"] = step
                row["code"].set_label(otp(account, step))
            copied = self.copied == (account["uri"], step)
            row["left"].set_label("Copied" if copied else str(math.ceil(left)))
            row["left"].set_css_classes(["pill"] if copied else ["secs"])
            row["bar"].set_fraction(left / account["period"])
            (row["row"].add_css_class if left <= 5 else row["row"].remove_css_class)("late")
        return True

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
            self.scroll.get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def hints(self):
        if self.page() == "scan":
            return self.hint(label=self.status or "Scanning")
        if self.page() == "type":
            return self.hint(tap="document-save-symbolic" if self.secret.get_text().strip() else "go-next-symbolic", down="input-keyboard-symbolic", label=self.typing_error.get_label() if self.typing_error.get_visible() else "")
        account = self.at is not None and self.at < len(self.accounts)
        tap = "edit-copy-symbolic" if account else self.actions()[self.at - len(self.accounts)][1] if self.at is not None else ""
        self.hint(navigate="1", tap=tap, left="user-trash-symbolic" if account else "", right="edit-undo-symbolic" if self.undoing else "", label=self.status, **{"class": "loading" if self.reading else ""})

    def say(self, text):
        self.status = text
        if self.status_timer:
            GLib.source_remove(self.status_timer)
        self.status_timer = GLib.timeout_add_seconds(2, self.unsay)
        self.hints()

    def unsay(self):
        self.status, self.status_timer = "", 0
        self.hints()
        return False

    def fail(self, text):
        log(f"error {text.split(':')[0]}")
        if self.page() in ("scan", "type"):
            self.typing_error.set_label(text)
            self.typing_error.set_visible(self.page() == "type")
            if self.page() == "scan":
                self.stop()
                self.pages.set_visible_child_name("list")
            else:
                return self.hints()
        self.error.set_label(text)
        self.error.set_visible(True)
        if self.error_timer:
            GLib.source_remove(self.error_timer)
        self.error_timer = GLib.timeout_add_seconds(4, lambda: self.error.set_visible(False) or setattr(self, "error_timer", 0))
        self.hints()

    def gesture(self, gesture):
        if self.page() == "scan":
            if gesture == "back":
                self.stop()
                self.pages.set_visible_child_name("list")
                self.hints()
        elif self.page() == "type":
            if gesture == "back":
                self.close_typing()
            elif gesture == "down":
                self.keyboard(True)
            elif gesture == "tap":
                if self.secret.get_text().strip():
                    self.typed()
                else:
                    (self.secret if self.who.get_text().strip() else self.who).grab_focus()
                    self.keyboard(True)
        elif gesture == "back":
            open_app("org.phoneos.Home")
        elif gesture in ("drag-up", "drag-down"):
            self.highlight(0 if self.at is None else min(max(self.at + (1 if gesture == "drag-down" else -1), 0), len(self.accounts) + len(self.actions()) - 1))
        elif gesture == "tap" and self.at is not None:
            self.pick(self.at)
        elif gesture in ("left", "drag-left") and self.at is not None and self.at < len(self.accounts):
            self.delete(self.accounts[self.at])
        elif gesture in ("right", "drag-right") and self.undoing:
            self.restore()

    def pick(self, at):
        if at < len(self.accounts):
            return self.copy(self.accounts[at])
        [self.start_scan, self.from_picture, self.start_typing, lambda: self.restore(self.deleted[-1])][at - len(self.accounts)]()

    def code(self, account):
        if not account["hotp"]:
            return otp(account, int(time.time() // account["period"]))
        code = otp(account, account["counter"])
        account["counter"] += 1
        uri = account["uri"]
        account["uri"] = re.sub(r"([?&]counter=)\d+", rf"\g<1>{account['counter']}", uri) if re.search(r"[?&]counter=\d", uri) else f"{uri}&counter={account['counter']}"
        account["shown"] = code
        self.save()
        if account in self.accounts:
            self.rows[self.accounts.index(account)]["code"].set_label(code)
        return code

    def copy(self, account, code=None):
        code = code or self.code(account)
        subprocess.run(["wl-copy", "--paste-once"], input=code.replace(" ", "").encode())
        step = None if account["hotp"] else int(time.time() // account["period"])
        self.copied = (account["uri"], step)
        log("copied")
        if self.clear_timer:
            GLib.source_remove(self.clear_timer)
        self.clear_timer = GLib.timeout_add(30000 if step is None else int(((step + 1) * account["period"] - time.time()) * 1000) + 50, self.clear, code.replace(" ", ""))
        self.tick()
        self.say("Copied")

    def clear(self, code):
        held = subprocess.run(["wl-paste", "-n"], capture_output=True, text=True, timeout=2).stdout
        if held == code:
            subprocess.run(["wl-copy", "--clear"])
        self.copied, self.clear_timer = None, 0
        self.tick()
        return False

    def add(self, uri, name=""):
        try:
            account = parse(uri)
        except ValueError as e:
            self.fail(str(e))
            return str(e)
        account["issuer"] = account["issuer"] or name
        same = next((a for a in self.accounts if a["key"] == account["key"]), None)
        if same:
            self.fail(f"Already added: {title(same)}")
            return f"Already added: {title(same)}"
        self.accounts.append(account)
        self.save()
        log("added")
        self.stop()
        self.close_typing(keep=len(self.accounts) - 1)
        self.say(f"Added {account['issuer']}")
        return f"Added {title(account)}"

    def start_scan(self):
        self.stop()
        Gst.init(None)
        monitor = Gst.DeviceMonitor()
        monitor.add_filter("Video/Source", None)
        cameras = [d for d in monitor.get_devices() or [] if "libcamera" in (d.get_properties() and d.get_properties().to_string() or "")] if Gst.ElementFactory.find("libcamerasrc") and Gst.ElementFactory.find("zbar") else []
        if not cameras:
            return self.fail(NO_CAMERA)
        camera = next((d for d in cameras if d.get_properties().get_int("api.libcamera.Location") == (True, 0)), cameras[0])
        name = camera.create_element(None).props.camera_name
        try:
            self.scan = Gst.parse_launch(f'libcamerasrc camera-name="{name}" ! video/x-raw,width=640,height=480 ! videoconvert ! zbar ! videoconvert ! gtk4paintablesink name=sink')
        except GLib.Error:
            return self.fail(NO_CAMERA)
        self.view.set_paintable(self.scan.get_by_name("sink").props.paintable)
        bus = self.scan.get_bus()
        bus.add_signal_watch()
        bus.connect("message::element", self.scanned)
        bus.connect("message::error", lambda _, msg: self.fail("The camera is busy: close Camera and try again" if "busy" in str(msg.parse_error()[0]).lower() else NO_CAMERA))
        self.pages.set_visible_child_name("scan")
        self.hints()
        self.scan.set_state(Gst.State.PLAYING)
        log("scanning")

    def scanned(self, _, msg):
        found = msg.get_structure()
        if found and found.get_name() == "barcode":
            symbol = found.get_string("symbol") or ""
            if symbol.startswith("otpauth"):
                self.add(symbol)
            else:
                self.say("That QR code isn't a 2FA code")

    def stop(self):
        if self.scan:
            self.scan.get_bus().remove_signal_watch()
            self.scan.set_state(Gst.State.NULL)
            self.scan = None
            self.view.set_paintable(None)

    def from_picture(self, reply=None):
        if self.reading:
            return reply and reply("Still reading the latest picture")
        picture = latest()
        if not picture:
            text = "No pictures yet: take a screenshot of the QR code (volume up + power)"
            self.fail(text)
            return reply and reply(text)
        seen = described(picture)
        self.reading = True
        self.picture_sub.set_label(self.pictured())
        self.hints()

        def read():
            return subprocess.run(["zbarimg", "-q", "--raw", str(picture)], capture_output=True, text=True, timeout=20).stdout.splitlines()

        def done(found):
            self.reading = False
            self.picture_sub.set_label(self.pictured())
            self.hints()
            if isinstance(found, Exception) or not found:
                text = f"No QR code in the latest picture ({seen})"
                self.fail(text)
            else:
                text = self.add(next((s for s in found if s.startswith("otpauth:")), found[0]))
            if reply:
                reply(text)

        background(read, done)

    def start_typing(self):
        self.who.set_text("")
        self.secret.set_text("")
        self.typing_error.set_visible(False)
        self.pages.set_visible_child_name("type")
        self.who.grab_focus()
        self.keyboard(True)
        self.hints()

    def typed(self):
        key, name = self.secret.get_text().strip(), self.who.get_text().strip()
        if key.lower().startswith("otpauth"):
            return self.add(key, name)
        if not name:
            return self.fail("Give the account a name")
        key = re.sub(r"[\s-]", "", key).upper()
        self.add(f"otpauth://totp/{quote(name)}?secret={key}&issuer={quote(name)}")

    def close_typing(self, keep=None):
        if self.page() == "type":
            self.win.set_focus(None)
            self.keyboard(False)
        self.pages.set_visible_child_name("list")
        self.fill(keep)

    def delete(self, account):
        at = self.accounts.index(account)
        self.accounts.remove(account)
        self.deleted.append({"uri": account["uri"], "at": datetime.now().isoformat(timespec="seconds"), "index": at})
        self.save()
        log("deleted")
        self.undoing = self.deleted[-1]
        self.undo.set_label(f"Deleted “{account['issuer']}”  ·  Pad › to undo")
        self.undo.set_visible(True)
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.undo_timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        self.fill(min(at, len(self.accounts) + len(self.actions()) - 1))

    def restore(self, entry=None):
        entry = entry or self.undoing
        self.deleted = [d for d in self.deleted if d["uri"] != entry["uri"]]
        account = parse(entry["uri"])
        same = next((a for a in self.accounts if a["key"] == account["key"]), None)
        at = self.accounts.index(same) if same else min(entry.get("index", len(self.accounts)), len(self.accounts))
        if not same:
            self.accounts.insert(at, account)
        self.save()
        log("restored")
        if self.undoing and self.undoing["uri"] == entry["uri"]:
            self.forget()
        self.fill(at)
        return same or account

    def forget(self):
        self.undoing, self.undo_timer = None, 0
        self.undo.set_visible(False)
        self.hints()
        return False

    def find(self, words, accounts):
        labels = [f"{a['issuer']} {a['name']}" for a in accounts]
        hits = process.extract(words, labels, scorer=fuzz.WRatio, processor=utils.default_process, score_cutoff=60, limit=None)
        exact = [accounts[i] for _, _, i in hits if accounts[i]["issuer"].casefold() == words.strip().casefold()]
        return exact or [accounts[i] for _, score, i in hits if score >= hits[0][1] - 5] if hits else []

    def names(self):
        return ", ".join(title(a) for a in self.accounts)

    def answer(self, call_id, text):
        self.tool_result.set_state(GLib.Variant("s", json.dumps({"id": call_id, "text": text})))

    def tool_get_code(self, call_id, account=""):
        if not self.accounts:
            return "You haven't added any accounts: say add an account"
        found = self.find(account, self.accounts)
        if not found:
            return f"No account like {account}. You have {self.names()}"
        if len(found) > 1:
            return f"Which one? {', '.join(title(a) for a in found)}"
        hit = found[0]
        if hit["hotp"]:
            code = self.code(hit)
            self.copy(hit, code)
            return f"{title(hit)}: {code}"
        left = hit["period"] - time.time() % hit["period"]
        if left < 5:
            GLib.timeout_add(int(left * 1000) + 100, lambda: self.answer(call_id, self.tool_get_code(call_id, account)) and False)
            return None
        self.copy(hit)
        return f"{hit['issuer']}: {self.code(hit)}, {int(left)} seconds left"

    def tool_list_accounts(self, call_id):
        if not self.accounts:
            return "You haven't added any accounts yet"
        return f"{len(self.accounts)} account{'s' if len(self.accounts) > 1 else ''}: {self.names()}"

    def tool_add_account(self, call_id, source="camera"):
        if source == "picture":
            self.from_picture(lambda text: self.answer(call_id, text))
            return None
        if source == "typed":
            self.start_typing()
            return "Type the key on the screen"
        self.start_scan()
        return "Point the camera at the QR code" if self.page() == "scan" else NO_CAMERA

    def tool_delete_account(self, call_id, account=""):
        found = self.find(account, self.accounts)
        if len(found) != 1:
            return f"Which one? {', '.join(title(a) for a in found)}" if found else f"No account like {account}. You have {self.names() or 'none'}"
        self.delete(found[0])
        return f"Deleted {title(found[0])}. Say restore it to undo"

    def tool_restore_account(self, call_id, account=""):
        if not self.deleted:
            return "Nothing deleted to restore"
        entries = [(parse(d["uri"]), d) for d in self.deleted]
        hits = self.find(account, [a for a, _ in entries]) if account.strip() else [entries[-1][0]]
        if not hits:
            return f"No deleted account like {account}"
        entry = next(d for a, d in reversed(entries) if a["key"] == hits[0]["key"])
        already = any(a["key"] == hits[0]["key"] for a in self.accounts)
        return f"{'Already added: ' if already else 'Restored '}{title(self.restore(entry))}"

    def shown(self, active):
        if active and not self.timer:
            if self.page() == "list":
                self.load()
            self.timer = GLib.timeout_add(250, self.tick)
        elif not active:
            if self.timer:
                GLib.source_remove(self.timer)
                self.timer = 0
            if self.page() == "scan":
                self.stop()
                self.pages.set_visible_child_name("list")
            if self.page() == "type":
                self.keyboard(False)


Authenticator().run(sys.argv)
