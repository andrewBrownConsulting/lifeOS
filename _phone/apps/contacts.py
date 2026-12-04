import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

import vobject
from phoneos import HERE, U, App, background, call_tool, label, log, open_app
from gi.repository import Gdk, GLib, Gtk

BOOK = Path.home() / "Contacts"
TRASH = BOOK / ".trash"
DAV = Path.home() / ".config/phoneos/dav.json"
CONF = Path.home() / ".config/phoneos/vdirsyncer/contacts"
STATUS = Path.home() / ".local/state/phoneos/vdirsyncer/contacts"
RESULT = Path.home() / ".cache/phoneos/contacts/sync.json"
MATRIX = Path.home() / ".config/phoneos/matrix.json"
MESSAGE = "open_chat" in (Path(HERE) / "texts.tools.json").read_text()
UNDO_S, LATER_S, STALE_S, KEEP_S = 6, 8, 300, 30 * 86400
DAYS = ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d/%m/%Y", "%Y-%m-%d")
FIELDS = {"phone": "tel", "number": "tel", "email": "email", "address": "adr", "birthday": "bday", "note": "note"}
FREE = Gtk.InputHints.NO_SPELLCHECK | Gtk.InputHints.LOWERCASE
VDIR = """[general]
status_path = {status}

[pair contacts]
a = "contacts_phone"
b = "contacts_server"
collections = ["from b"]
conflict_resolution = "a wins"

[storage contacts_phone]
type = "filesystem"
path = {book}
fileext = ".vcf"

[storage contacts_server]
type = "carddav"
url = {url}
username = {user}
password.fetch = ["command", "python3", "-c", "import json,os;print(json.load(open(os.path.expanduser('~/.config/phoneos/dav.json')))['password'])"]
"""
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {4 * U}px; }}
.side {{ color: #9a9aa8; font-size: {13 * U}px; margin: 0 {24 * U}px {8 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ outline: none; border-radius: {12 * U}px; padding: {8 * U}px {12 * U}px; min-height: {40 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.letter {{ color: #7a7a8c; font-size: {12 * U}px; margin: {12 * U}px {12 * U}px {2 * U}px; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.kind, .sub {{ color: #9a9aa8; font-size: {13 * U}px; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; }}
.note {{ color: #9a9aa8; font-size: {13 * U}px; margin: {4 * U}px {24 * U}px {8 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
.bar {{ margin: {10 * U}px {24 * U}px 0; }}
.stamp {{ color: #7a7a8c; font-size: {13 * U}px; }}
entry.search {{ background: #1c1c26; border: {U}px solid #2a2a38; border-radius: 999px; min-height: {44 * U}px; padding: 0 {16 * U}px; margin: 0 {24 * U}px {8 * U}px; }}
list entry {{ background: none; border: none; box-shadow: none; outline: none; padding: 0; min-height: 0; color: #ffffff; }}
entry {{ color: #ffffff; font-size: {17 * U}px; caret-color: #3b82f6; }}
.bad {{ color: #f87171; }}
.go {{ color: #3b82f6; }}
.message {{ color: #4ade80; }}
"""


def folded(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()


def flat(value):
    return " ".join(flat(v) for v in value) if isinstance(value, list) else str(value or "").strip()


def digits(text):
    return re.sub(r"\D", "", text)


def kind(params, default):
    types = {t.strip().lower() for value in params.get("TYPE", []) for t in value.split(",")}
    return "mobile" if "cell" in types else "work" if "work" in types else "home" if "home" in types else default


def place(adr):
    return ", ".join(p for p in (flat(getattr(adr, k, "")) for k in ("box", "extended", "street", "city", "region", "code", "country")) if p) if hasattr(adr, "street") else flat(adr)


def born(value):
    if not (match := re.match(r"(\d{4}|-)-?-?(\d\d)-?(\d\d)", value or "")):
        return None
    try:
        date(2000, int(match[2]), int(match[3]))
    except ValueError:
        return None
    return None if match[1] == "-" or int(match[1]) <= 1604 else int(match[1]), int(match[2]), int(match[3])


def parse_day(text):
    text = " ".join(re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text.replace(",", " ")).split())
    if re.fullmatch(r"(\d{4}|--)-?\d\d-?\d\d", text) and born(text):
        return text
    for line, year in ((text, True), (text + ("/1904" if "/" in text else " 1904"), False)):
        for fmt in DAYS:
            try:
                return datetime.strptime(line, fmt).strftime("%Y-%m-%d" if year else "--%m-%d")
            except ValueError:
                pass
    return None


def day_text(value, full=False):
    if not (b := born(value)):
        return value
    year, month, day = b
    text = f"{day} {date(2000, month, 1):%B}"
    if full:
        return f"{text} {year}" if year else text
    today = date.today()

    def on(y):
        try:
            return date(y, month, day)
        except ValueError:
            return date(y, 3, 1)

    next_one = on(today.year) if on(today.year) >= today else on(today.year + 1)
    days = (next_one - today).days
    when = "today" if days == 0 else "tomorrow" if days == 1 else f"on {next_one:%A}" if days < 7 else ""
    return f"{text} ({next_one.year - year} {when})" if when and year else f"{text} ({when})" if when else text


def atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.chmod(tmp, 0o600)
    tmp.replace(path)


def compose(raw, changes):
    fresh = vobject.vCard()
    for key, items in changes.items():
        for params, value in items:
            if value:
                prop = fresh.add(key)
                prop.value, prop.params = value, dict(params)
    new = [line for line in fresh.serialize(validate=False).rstrip("\r\n").split("\r\n")[2:-1]]
    kept = [line for line in re.split(r"\r?\n(?![ \t])", raw.strip()) if line.strip() and line.strip().upper() != "END:VCARD" and re.match(r"[^;:]*", line)[0].split(".")[-1].lower() not in changes]
    return "\r\n".join(kept + new + ["END:VCARD", ""])


def whatsapp_contacts():
    conf = json.loads(MATRIX.read_text())
    request = urllib.request.Request(f"http://127.0.0.1:29318/_matrix/provision/v3/contacts?user_id={urllib.parse.quote(conf['user_id'])}", headers={"Authorization": f"Bearer {conf['access_token']}"})
    try:
        return json.load(urllib.request.urlopen(request, timeout=60))["contacts"]
    except urllib.error.HTTPError as e:
        raise RuntimeError("WhatsApp isn't connected; check Texts" if e.code in (401, 403) else f"WhatsApp refused: {e.reason}") from None
    except (OSError, ValueError, KeyError):
        raise RuntimeError("WhatsApp isn't running; try again in a minute") from None


def named(name):
    words = name.split()
    return vobject.vcard.Name(family=words[-1] if words else "", given=" ".join(words[:-1]))


class Card:
    def __init__(self, path):
        self.path, self.raw = path, path.read_text(errors="replace")
        v = vobject.readOne(self.raw)
        get = lambda key: [(dict(p.params), p.value) for p in v.contents.get(key, [])]
        self.phones, self.emails, self.adr = get("tel"), get("email"), get("adr")
        one = lambda key: flat(v.contents[key][0].value) if key in v.contents else ""
        n = v.contents.get("n")
        n = n and n[0].value
        self.name = one("fn") or (flat([n.given, n.family]) if hasattr(n, "given") else "") or one("org") or flat([x for _, x in self.phones + self.emails][:1])
        self.address, self.bday, self.note = place(self.adr[0][1]) if self.adr else "", one("bday"), one("note")
        self.matrix = next((flat(x) for _, x in get("impp") if flat(x).startswith("matrix:")), "")
        self.fold = folded(self.name)
        self.letter = self.fold[:1].upper() if "a" <= self.fold[:1] <= "z" else "#"

    def mobile(self):
        return next((x for p, x in self.phones if kind(p, "") == "mobile"), "")

    def spoken(self):
        parts = [f"{kind(p, 'phone')} {x}" for p, x in self.phones] + [f"email {x}" for _, x in self.emails]
        parts += [f"address {self.address}"] * bool(self.address) + [f"birthday {day_text(self.bday)}"] * bool(self.bday) + [f"note {self.note}"] * bool(self.note)
        return f"{self.name}: {', '.join(parts)}." if parts else f"{self.name} has no details saved."


class Contacts(App):
    name = "Contacts"
    css = CSS

    def build(self):
        TRASH.mkdir(parents=True, exist_ok=True)
        for old in TRASH.glob("*.vcf"):
            if time.time() - old.stat().st_mtime > KEEP_S:
                old.unlink()
        try:
            self.result = json.loads(RESULT.read_text())
        except (OSError, ValueError):
            self.result = {}
        self.cache, self.all, self.bad, self.card, self.editing, self.fields, self.flash = {}, [], 0, None, None, {}, ""
        self.items, self.at, self.lists, self.scrolls = {}, {}, {}, {}
        self.trashed, self.undo_message, self.moves = [], "", []
        self.undo, self.undo_timer, self.running, self.again, self.waiting, self.later_id, self.flash_id = None, 0, False, False, [], 0, 0
        self.acct = self.account()
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150, vexpand=True)
        self.side = Gtk.Label(xalign=0, wrap=True, css_classes=["side"])
        self.search = Gtk.Entry(placeholder_text="Name, number or email", visible=False, input_hints=FREE, css_classes=["search"])
        self.search.connect("changed", lambda _: self.fill_list())
        self.search.connect("activate", lambda _: self.done_typing())
        self.pages.add_named(self.page("list", label("Contacts", "heading"), self.side, self.search, None), "list")
        self.lists["list"].set_header_func(self.header)
        self.title, self.book = label("", "heading"), label("", "side")
        self.pages.add_named(self.page("detail", self.title, self.book, None), "detail")
        self.edit_state = label("", "stamp", hexpand=True, xalign=1)
        bar = Gtk.Box(css_classes=["bar"])
        bar.append(self.edit_state)
        self.edit_title = label("", "heading")
        self.pages.add_named(self.page("edit", bar, self.edit_title, None), "edit")
        self.account_side = Gtk.Label(xalign=0, wrap=True, css_classes=["side"])
        note = Gtk.Label(label="Contacts and Calendar sync with a CardDAV / CalDAV server. Use an app password where your provider has one. Google is not supported yet.", xalign=0, wrap=True, css_classes=["note"])
        self.pages.add_named(self.page("account", label("Account", "heading"), self.account_side, note, None), "account")
        self.undo_text = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER)
        self.undo_bar = Gtk.Button(child=self.undo_text, css_classes=["undo"], visible=False)
        self.undo_bar.connect("clicked", lambda _: self.restore())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.pages)
        box.append(self.undo_bar)
        self.load()
        self.fill_list()
        return box

    def page(self, name, *widgets):
        self.lists[name] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[name].connect("row-activated", lambda _, row: self.highlight(name, row.get_index()) or self.gesture("tap"))
        self.scrolls[name] = Gtk.ScrolledWindow(child=self.lists[name], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.items[name], self.at[name] = [], None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in widgets:
            box.append(widget or self.scrolls[name])
        return box

    def account(self):
        try:
            return json.loads(DAV.read_text())
        except (OSError, ValueError):
            return None

    def host(self):
        url = (self.acct or {}).get("carddav") or (self.acct or {}).get("url", "")
        return urllib.parse.urlparse(url).hostname or url

    def load(self):
        found = []
        for path in sorted(BOOK.rglob("*.vcf")):
            if any(part.startswith(".") for part in path.relative_to(BOOK).parts):
                continue
            mtime = path.stat().st_mtime
            if self.cache.get(path, (None,))[0] != mtime:
                try:
                    self.cache[path] = (mtime, Card(path))
                except Exception as e:
                    log(f"contacts bad {path.name} {e}")
                    self.cache[path] = (mtime, None)
            found.append(self.cache[path][1])
        self.bad = sum(c is None for c in found)
        self.all = sorted((c for c in found if c), key=lambda c: (c.letter == "#", c.fold))

    def get(self, path):
        return next((c for c in self.all if c.path == path), None)

    def row(self, title, value, *classes, lines=1):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        if title:
            box.append(label(title, "kind"))
        box.append(value if isinstance(value, Gtk.Widget) else label(value, "name", *classes, lines=lines, wrap=lines > 1))
        return box

    def fill(self, page, rows, keep=None):
        self.lists[page].remove_all()
        self.items[page], self.at[page] = [item for item, _ in rows], None
        for _, widget in rows:
            self.lists[page].append(widget)
        keys = [getattr(item, "path", item) for item in self.items[page]]
        if keep is not None and getattr(keep, "path", keep) in keys:
            self.highlight(page, keys.index(getattr(keep, "path", keep)))
        self.refresh()

    def fill_list(self, keep=None):
        q = folded(self.search.get_text().strip())
        number = digits(q)
        shown = [c for c in self.all if not q or q in c.fold or len(number) >= 3 and any(number in digits(x) for _, x in c.phones) or any(q in x.casefold() for _, x in c.emails)]
        state = "Not set up" if not self.acct else "Syncing…" if self.running else "Not synced" if self.failed() else f"Synced {self.result['at'] and datetime.fromtimestamp(self.result['at']):%H:%M}" if self.result.get("ok") else ""
        account = Gtk.Box()
        account.append(label("Account", "name", hexpand=True))
        account.append(label(state, "kind", "bad" if self.failed() else ""))
        rows = [] if self.search.get_visible() else [("search", self.row(None, "Search", "go")), ("new", self.row(None, "+ New contact", "go")), ("account", account)] + [("whatsapp", self.row(None, "Import from WhatsApp", "go"))] * MATRIX.exists()
        for c in shown:
            sub = c.mobile() or flat([x for _, x in c.phones + c.emails][:1])
            rows.append((c, self.row(None, c.name or "No name")))
            sub and rows[-1][1].append(label(sub, "sub"))
        rows += [("empty", label("No contacts yet", "empty"))] * (not self.all)
        self.fill("list", rows, keep if keep is not None else self.current("list"))

    def header(self, row, before):
        items, i = self.items["list"], row.get_index()
        item, prev = items[i] if i < len(items) else None, items[i - 1] if i and i - 1 < len(items) else None
        mark = isinstance(item, Card) and (not isinstance(prev, Card) or prev.letter != item.letter)
        row.set_header(Gtk.Label(label=item.letter, xalign=0, css_classes=["letter"]) if mark else None)

    def current(self, page):
        at = self.at[page]
        return self.items[page][at] if at is not None and at < len(self.items[page]) else None

    def highlight(self, page, at):
        if self.at[page] is not None and (old := self.lists[page].get_row_at_index(self.at[page])):
            old.remove_css_class("highlight")
        self.at[page] = at
        if row := self.lists[page].get_row_at_index(at):
            row.add_css_class("highlight")
            GLib.idle_add(self.reveal, page, row)
        self.refresh()

    def reveal(self, page, row):
        ok, bounds = row.compute_bounds(self.lists[page])
        if ok:
            self.scrolls[page].get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def show(self, page):
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name(page)
        self.refresh()

    def failed(self):
        return bool(self.acct and self.result and not self.result.get("ok") and not self.running)

    def refresh(self):
        r, at = self.result, lambda t: datetime.fromtimestamp(t).strftime("%H:%M")
        text = "On this phone only" if not self.acct else "Syncing…" if self.running else "Not synced yet" if not r else f"Synced {at(r['at'])} · {self.host()}" + (f" · {r['refused']} refused" if r.get("refused") else "") if r.get("ok") else f"Not synced since {at(r['ok_at'])}: {r['error']}" if r.get("ok_at") else f"Not synced: {r['error']}"
        text += f" · {self.bad} card{'s' * (self.bad > 1)} unreadable" if self.bad else ""
        for side in (self.side, self.account_side):
            side.set_label(text)
            side.set_css_classes(["side", "bad"] if self.failed() else ["side"])
        if not hasattr(self, "win") or not self.win:
            return
        page, item = self.pages.get_visible_child_name(), None
        item = self.current(page)
        icons = {"search": "system-search-symbolic", "new": "contact-new-symbolic", "account": "go-next-symbolic", "message": "chat-message-new-symbolic", "edit": "document-edit-symbolic", "delete": "user-trash-symbolic", "remove": "user-trash-symbolic", "save": "view-refresh-symbolic", "discard": "window-close-symbolic", "whatsapp": "list-add-symbolic", "empty": ""}
        tap = "go-next-symbolic" if isinstance(item, Card) else "input-keyboard-symbolic" if isinstance(item, Gtk.Widget) else icons.get(item[0] if isinstance(item, tuple) else item, "edit-copy-symbolic" if item else "")
        self.hint(navigate="1", wheel="1" if page == "list" else "", tap=tap, right="edit-undo-symbolic" if self.undo and page != "edit" else "", label=self.flash or ("Not synced" if self.failed() else ""), **{"class": "loading" if self.running else ""})

    def say(self, text, seconds=0):
        self.flash = text
        if self.flash_id:
            GLib.source_remove(self.flash_id)
        self.flash_id = seconds and GLib.timeout_add(int(seconds * 1000), self.say, "")
        self.refresh()
        return False

    def type(self, widget):
        widget.grab_focus()
        self.keyboard(True)

    def done_typing(self):
        self.win.set_focus(None)
        self.keyboard(False)
        cards = [i for i, item in enumerate(self.items["list"]) if isinstance(item, Card)]
        if cards:
            self.highlight("list", cards[0])

    def gesture(self, gesture):
        page, item = self.pages.get_visible_child_name(), self.current(self.pages.get_visible_child_name())
        swiped, self.moves = self.moves == ["drag-right"] and gesture == "drag-end", self.moves + [gesture] if gesture.startswith("drag") and gesture != "drag-end" else []
        if swiped and self.undo and page != "edit":
            self.restore()
        elif gesture == "drag-end" and self.flash and not self.flash_id:
            self.say(self.flash, 1)
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            if page in ("edit", "account"):
                self.win.set_focus(None)
                self.keyboard(False)
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif gesture.startswith("wheel-") and page == "list":
            self.jump(-(-int(gesture.split(":")[1]) // 4) * (1 if gesture.startswith("wheel-next") else -1))
        elif gesture == "right" and self.undo and page != "edit":
            self.restore()
        elif page == "list":
            if gesture == "back" and self.search.get_visible():
                self.search.set_text("")
                self.search.set_visible(False)
                self.show("list")
            elif gesture == "back":
                open_app("org.phoneos.Home")
            elif gesture == "tap" and item == "new":
                self.edit(None)
            elif gesture == "tap" and item == "account":
                self.show_account()
            elif gesture == "tap" and item == "whatsapp":
                self.import_whatsapp()
            elif gesture == "tap" and isinstance(item, Card):
                self.detail(item)
            elif gesture == "tap" and item == "search":
                self.search.set_visible(True)
                self.fill_list()
                self.type(self.search)
        elif page == "detail":
            if gesture == "back":
                self.fill_list(keep=self.card)
                self.show("list")
            elif gesture == "tap" and item and item[0] == "message":
                self.message(item[1])
            elif gesture == "tap" and item and item[0] == "edit":
                self.edit(self.card)
            elif gesture == "tap" and item and item[0] == "delete":
                self.delete(self.card)
            elif gesture == "tap" and item:
                Gdk.Display.get_default().get_clipboard().set_content(Gdk.ContentProvider.new_for_value(item[1]))
                self.say("Copied", 2)
        elif page == "edit":
            if gesture == "back":
                self.save()
            elif gesture == "tap" and item == "discard":
                self.cancel()
            elif gesture == "tap" and item:
                self.type(item)
        elif gesture == "back":
            self.fill_list(keep="account")
            self.show("list")
        elif gesture == "tap" and isinstance(item, Gtk.Widget):
            self.type(item)
        elif gesture == "tap" and item == "save":
            self.save_account()
        elif gesture == "tap" and item == "remove":
            self.remove_account()

    def jump(self, n):
        starts = {}
        for i, item in enumerate(self.items["list"]):
            if isinstance(item, Card):
                starts.setdefault(item.letter, i)
        if not starts:
            return
        letters, item = list(starts), self.current("list")
        at = letters.index(item.letter) + n if isinstance(item, Card) else max(n - 1, 0)
        letter = letters[min(max(at, 0), len(letters) - 1)]
        self.flash = letter
        self.highlight("list", starts[letter])

    def detail(self, card, keep=None):
        self.card = card
        self.title.set_label(card.name or "No name")
        self.book.set_label(card.path.parent.name if len({c.path.parent for c in self.all}) > 1 else "")
        self.book.set_visible(bool(self.book.get_label()))
        rows, target = [], card.mobile() or card.matrix
        if MESSAGE and MATRIX.exists() and target:
            rows.append((("message", target), self.row(None, "Message", "message")))
        rows += [(("tel", x), self.row(kind(p, "phone"), x)) for p, x in card.phones] + [(("email", x), self.row(kind(p, "email"), x)) for p, x in card.emails]
        rows += [(("adr", card.address), self.row("address", card.address, lines=3))] * bool(card.address)
        rows += [(("bday", day_text(card.bday)), self.row("birthday", day_text(card.bday)))] * bool(card.bday)
        rows += [(("note", card.note), self.row("note", card.note, lines=6))] * bool(card.note)
        rows += [(("edit", ""), self.row(None, "Edit", "go")), (("delete", ""), self.row(None, "Delete contact", "bad"))]
        self.fill("detail", rows, keep or (rows[0][0] if rows else None))
        self.show("detail")
        self.context(f"The contact on screen in Contacts: {card.spoken()}")

    def message(self, target, tries=10):
        try:
            call_tool("Texts", "open_chat", contact=target)
            open_app("org.phoneos.Texts")
        except GLib.Error:
            open_app("org.phoneos.Texts")
            if tries:
                GLib.timeout_add(1000, self.message, target, tries - 1)
        return False

    def edit(self, card):
        self.editing, self.fields, rows = card, {}, []

        def add(key, title, text, params=None, purpose=Gtk.InputPurpose.FREE_FORM, hints=Gtk.InputHints.NONE):
            widget = Gtk.Entry(text=text, input_purpose=purpose, input_hints=hints, placeholder_text="14 March 1990" if key == "bday" else "")
            widget.connect("activate", lambda _: self.step(widget))
            focus = Gtk.EventControllerFocus()
            focus.connect("enter", lambda *_: widget in self.items["edit"] and self.at["edit"] != self.items["edit"].index(widget) and self.highlight("edit", self.items["edit"].index(widget)))
            widget.add_controller(focus)
            self.fields[widget] = (key, params or {})
            rows.append((widget, self.row(title, widget)))

        add("fn", "Name", card.name if card else "", purpose=Gtk.InputPurpose.NAME)
        for p, x in card.phones if card else []:
            add("tel", kind(p, "phone"), x, p, Gtk.InputPurpose.PHONE)
        add("tel", "Add phone", "", {"TYPE": ["CELL"]}, Gtk.InputPurpose.PHONE)
        for p, x in card.emails if card else []:
            add("email", kind(p, "email"), x, p, Gtk.InputPurpose.EMAIL, FREE)
        add("email", "Add email", "", {"TYPE": ["INTERNET"]}, Gtk.InputPurpose.EMAIL, FREE)
        add("adr", "Address", card.address if card else "", card.adr[0][0] if card and card.adr else {"TYPE": ["HOME"]})
        add("bday", "Birthday", day_text(card.bday, True) if card else "")
        add("note", "Note", card.note if card else "")
        self.edit_title.set_label(card.name if card else "New contact")
        self.edit_state.set_label("Editing")
        self.edit_state.set_css_classes(["stamp"])
        rows.append(("discard", self.row(None, "Discard changes", "bad")))
        self.fill("edit", rows, rows[0][0])
        self.show("edit")
        if not card:
            self.type(rows[0][0])

    def step(self, widget):
        at = self.items["edit"].index(widget) + 1
        if isinstance(self.items["edit"][at], Gtk.Widget):
            self.highlight("edit", at)
            self.type(self.items["edit"][at])

    def save(self):
        card, got = self.editing, {}
        for widget, (key, params) in self.fields.items():
            got.setdefault(key, []).append((params, widget.get_text().strip()))
        name, address, day, note = (got[k][0][1] for k in ("fn", "adr", "bday", "note"))
        phones, emails = [(p, x) for p, x in got["tel"] if x], [(p, x) for p, x in got["email"] if x]
        bday = card.bday if card and day == day_text(card.bday, True) else parse_day(day) if day else ""
        if bday is None:
            self.edit_state.set_label("Birthday: write it like 14 March 1990")
            self.edit_state.set_css_classes(["stamp", "bad"])
            return self.highlight("edit", [k for k, _ in self.fields.values()].index("bday"))
        if not card and not any((name, phones, emails, address, day, note)):
            return self.show("list")
        changes = {}
        if not card or name != card.name:
            changes.update(fn=[({}, name)], n=[({}, named(name))])
        if not card or phones != card.phones:
            changes["tel"] = phones
        if not card or emails != card.emails:
            changes["email"] = emails
        if not card or address != card.address:
            changes["adr"] = [(got["adr"][0][0], vobject.vcard.Address(street=address))] * bool(address) + (card.adr[1:] if card else [])
        if not card or bday != card.bday and bday != parse_day(day_text(card.bday, True)):
            changes["bday"] = [({}, bday)]
        if not card or note != card.note:
            changes["note"] = [({}, note)]
        if not changes:
            return self.detail(card)
        try:
            saved = self.write(card, changes, f"Saved {name or 'the contact'}")
        except OSError as e:
            self.edit_state.set_label(f"Not saved: {e.strerror}")
            self.edit_state.set_css_classes(["stamp", "bad"])
            return
        self.detail(saved)

    def cancel(self):
        self.detail(self.editing) if self.editing else self.show("list")

    def home(self):
        books = sorted(p for p in BOOK.iterdir() if p.is_dir() and not p.name.startswith("."))
        return books[0] if self.acct and books else BOOK

    def write(self, card, changes, message):
        uid = str(uuid.uuid4())
        path = card.path if card else self.home() / f"{uid}.vcf"
        raw = card.raw if card else f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:{uid}\r\nEND:VCARD\r\n"
        changes["rev"] = [({}, datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))]
        if not re.search(r"^UID[;:]", raw, re.M | re.I):
            changes["uid"] = [({}, uid)]
        old = path.read_bytes() if card else None
        atomic(path, compose(raw, changes).encode())
        log(f"saved {path.name}")
        self.remember(message, (path, old))
        self.load()
        return self.get(path)

    def delete(self, card):
        target = TRASH / str(card.path.relative_to(BOOK)).replace("/", "%")
        card.path.replace(target)
        os.utime(target)
        log(f"deleted {card.path.name}")
        self.trashed.append(target)
        self.remember(f"Deleted {card.name}", (card.path, target))
        at = self.at["list"]
        self.load()
        self.fill_list(keep="")
        if at is not None and self.items["list"]:
            self.highlight("list", min(at, len(self.items["list"]) - 1))
        self.show("list")

    def import_whatsapp(self, call_id=None):
        if not MATRIX.exists():
            return "WhatsApp isn't linked; link it in Texts first"
        self.say("Importing from WhatsApp…")
        background(whatsapp_contacts, lambda found: self.imported(found, call_id))

    def imported(self, found, call_id):
        if isinstance(found, Exception):
            text = str(found)
        else:
            have, files, stamp = {digits(x)[-9:] for c in self.all for _, x in c.phones}, [], datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            for c in found:
                name, phone = (c.get("name") or "").strip(), next((i[4:] for i in c.get("identifiers") or [] if i.startswith("tel:")), "")
                if not name or not phone or digits(phone)[-9:] in have:
                    continue
                have.add(digits(phone)[-9:])
                uid = str(uuid.uuid4())
                path = self.home() / f"{uid}.vcf"
                atomic(path, compose(f"BEGIN:VCARD\r\nVERSION:3.0\r\nUID:{uid}\r\nEND:VCARD\r\n", {"fn": [({}, name)], "n": [({}, named(name))], "tel": [({"TYPE": ["CELL"]}, phone)], "rev": [({}, stamp)]}).encode())
                files.append((path, None))
            log(f"imported {len(files)} of {len(found)} from whatsapp")
            text = f"Imported {len(files)} contacts from WhatsApp" + (f"; {len(found) - len(files)} were already saved" if len(found) > len(files) else "") if files else "Every WhatsApp contact is already saved"
            if files:
                self.remember(f"Imported {len(files)} from WhatsApp", *files)
                self.load()
                self.fill_list()
        self.say(text, 3)
        if call_id:
            self.answer(call_id, text)
        return False

    def remember(self, message, *files):
        self.undo, self.undo_message = files, message
        self.undo_text.set_label(f"{message}  ·  Pad › to undo")
        self.undo_bar.set_visible(True)
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.undo_timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        self.soon()

    def forget(self):
        self.undo, self.undo_timer = None, 0
        self.undo_bar.set_visible(False)
        self.refresh()
        return False

    def restore(self):
        for path, data in self.undo:
            if isinstance(data, Path):
                path.parent.mkdir(parents=True, exist_ok=True)
                data.replace(path)
            elif data is None:
                path.unlink(missing_ok=True)
            else:
                atomic(path, data)
        first = self.undo[0][0]
        log(f"undo {first.name}")
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.forget()
        self.acct = self.account()
        self.load()
        self.soon()
        page = self.pages.get_visible_child_name()
        if page == "account":
            self.show_account()
        elif page == "detail" and self.card and self.get(self.card.path):
            self.detail(self.get(self.card.path))
        else:
            self.fill_list(keep=first)
            self.show("list")

    def show_account(self):
        a = self.acct or {}
        self.server = Gtk.Entry(text=a.get("url", ""), placeholder_text="https://cloud.example.org", input_purpose=Gtk.InputPurpose.URL, input_hints=FREE)
        self.user = Gtk.Entry(text=a.get("username", ""), input_hints=FREE)
        self.password = Gtk.Entry(text=a.get("password", ""), visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
        rows = [(w, self.row(t, w)) for w, t in ((self.server, "Server"), (self.user, "Username"), (self.password, "Password"))]
        for at, (w, _) in enumerate(rows):
            w.connect("activate", lambda _, at=at: self.highlight("account", at + 1) or (at < 2 and self.type(self.items["account"][at + 1])) or self.keyboard(False))
        rows.append(("save", self.row(None, "Save and sync", "go")))
        if self.acct:
            rows.append(("remove", self.row(None, "Remove account", "bad")))
        self.fill("account", rows, rows[0][0])
        self.show("account")

    def save_account(self):
        url, user, password = (w.get_text().strip() for w in (self.server, self.user, self.password))
        if not (url and user and password):
            return self.say("Fill in all three", 2)
        self.acct = {**(self.acct or {}), "url": url if "://" in url else f"https://{url}", "username": user, "password": password}
        atomic(DAV, json.dumps(self.acct).encode())
        log("account saved")
        self.result = {}
        self.show_account()
        self.highlight("account", 3)
        self.sync()

    def remove_account(self):
        self.remember("Account removed (Contacts and Calendar)", (DAV, DAV.read_bytes()), (CONF, CONF.read_bytes() if CONF.exists() else None))
        DAV.unlink()
        CONF.unlink(missing_ok=True)
        shutil.rmtree(STATUS, ignore_errors=True)
        log("account removed")
        self.acct = None
        self.show_account()

    def soon(self):
        if self.later_id:
            GLib.source_remove(self.later_id)
        self.later_id = GLib.timeout_add_seconds(LATER_S, lambda: setattr(self, "later_id", 0) or self.sync() or False)

    def sync(self, call_id=None):
        if call_id:
            self.waiting.append(call_id)
        if not self.acct:
            return
        if self.running:
            self.again = True
            return
        self.running = True
        CONF.parent.mkdir(parents=True, exist_ok=True)
        q = json.dumps
        CONF.write_text(VDIR.format(status=q(f"{STATUS}/"), book=q(f"{BOOK}/"), url=q(self.acct.get("carddav") or self.acct["url"]), user=q(self.acct["username"])))
        log("sync start")
        self.refresh_all()
        background(self.vdirsyncer, self.synced)

    def vdirsyncer(self):
        host = self.host()

        def run(action):
            try:
                done = subprocess.run(["vdirsyncer", "-c", str(CONF), action, "contacts"], input="y\n" * 50, capture_output=True, text=True, timeout=300)
            except FileNotFoundError:
                raise RuntimeError("Sync isn't installed (vdirsyncer); run deploy") from None
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"Can't reach {host}; will retry when you open Contacts") from None
            log(f"vdirsyncer {action} {done.returncode} {done.stderr.strip()[-300:]!r}")
            err = done.stderr
            if emptied := re.findall(r'^error: contacts/(\S+): Storage "contacts_', err, re.M):
                for name in emptied:
                    (STATUS / "contacts" / f"{name}.items").unlink(missing_ok=True)
                return run(action)
            if any(re.search(r"\b40[13]\b|Unauthorized|Forbidden", line) and (action == "discover" or ".vcf" not in line) for line in err.splitlines()):
                raise RuntimeError("The server refused the username or password")
            if re.search(r"connect|resolve|Name or service|timed out|unreachable|Connection refused", err, re.I):
                raise RuntimeError(f"Can't reach {host}; will retry when you open Contacts")
            refused = len(re.findall(r"^error: .*\b40[03]\b", err, re.M))
            if done.returncode and not refused:
                lines = [line for line in err.splitlines() if line.startswith(("error:", "critical:"))] or err.splitlines() or ["Sync failed"]
                raise RuntimeError(lines[0].removeprefix("error: ")[:60])
            return refused

        run("discover")
        server = [name for name, _ in json.loads((STATUS / "contacts.collections").read_text()).get("collections", [])]
        books = sorted(BOOK / name for name in server if (BOOK / name).is_dir())
        if not books:
            raise RuntimeError(f"No address books at {host}; check the server address")
        for loose in BOOK.glob("*.vcf"):
            loose.replace(books[0] / loose.name)
        refused = run("sync")
        return sum(1 for book in books for _ in book.glob("*.vcf")), refused

    def synced(self, result):
        self.running, now, ok = False, time.time(), not isinstance(result, Exception)
        self.result = {"at": now, "ok": ok, "error": "" if ok else str(result)[:80], "ok_at": now if ok else self.result.get("ok_at"), "refused": ok and result[1]}
        atomic(RESULT, json.dumps(self.result).encode())
        log(f"sync {'ok ' + str(result) if ok else 'failed ' + str(result)}")
        for call_id in self.waiting:
            self.answer(call_id, f"Synced {result[0]} contacts with {self.host()}" + (f"; it refused {result[1]} unreadable card{'s' * (result[1] > 1)}" if result[1] else "") if ok else str(result))
        self.waiting = []
        self.load()
        self.refresh_all()
        if self.again:
            self.again = False
            self.sync()
        return False

    def refresh_all(self):
        page = self.pages.get_visible_child_name()
        if page == "list":
            self.fill_list()
        elif page == "detail" and self.card and self.get(self.card.path):
            self.detail(self.get(self.card.path), keep=self.current("detail"))
        elif page == "detail":
            self.show("list")
        self.refresh()

    def shown(self, active):
        if active:
            self.acct, before = self.account(), self.all
            self.load()
            if self.pages.get_visible_child_name() == "list" and self.all != before:
                self.fill_list()
            self.refresh()
            if self.acct and time.time() - self.result.get("at", 0) > STALE_S:
                self.sync()
        elif self.win.get_focus():
            self.keyboard(False)

    def called(self, call):
        if self.win:
            self.acct = self.account()
            self.load()
        super().called(call)

    def find(self, want):
        want = want.strip()
        number, words = digits(want), folded(want).split()
        if len(number) >= 6:
            return [c for c in self.all if any(len(d := digits(x)[-9:]) >= 6 and (d.endswith(number[-9:]) or number.endswith(d)) for _, x in c.phones)], False
        if "@" in want:
            return [c for c in self.all if any(x.casefold() == want.casefold() for _, x in c.emails)], False
        names = {}
        for c in self.all:
            names.setdefault(c.fold, c)
        if " ".join(words) in names:
            return [names[" ".join(words)]], False
        sure = [c for c in self.all if words and all(w in re.findall(r"\w+", c.fold) for w in words)]
        return (sure, False) if sure else ([names[n] for n in difflib.get_close_matches(" ".join(words), names, n=3, cutoff=0.6)], True)

    def pick(self, want, strict=False):
        hits, fuzzy = self.find(want)
        if len(hits) == 1 and not (fuzzy and strict):
            return hits[0], None
        return None, "Did you mean " + " or ".join(c.name for c in hits[:3]) + "?" if hits else f"I couldn't find {want} in your contacts."

    def tool_find_contact(self, call_id, name):
        card, problem = self.pick(name)
        return problem or card.spoken()

    def tool_add_contact(self, call_id, name, phone="", email="", address="", birthday="", note=""):
        name = name.strip()
        if not name:
            return "I need at least a name"
        if same := next((c for c in self.all if c.fold == folded(name)), None):
            return f"{same.name} is already saved; say update to change them"
        bday = parse_day(birthday) if birthday else ""
        if bday is None:
            return f"I couldn't read the birthday {birthday}; say it like 14 March 1990"
        changes = {"fn": [({}, name)], "n": [({}, named(name))], "tel": [({"TYPE": ["CELL"]}, phone)], "email": [({"TYPE": ["INTERNET"]}, email)],
                   "adr": [({"TYPE": ["HOME"]}, vobject.vcard.Address(street=address))] if address else [], "bday": [({}, bday)], "note": [({}, note)]}
        self.detail(self.write(None, changes, f"Added {name}"))
        return f"Added {name}"

    def tool_update_contact(self, call_id, name, new_name="", phone="", email="", address="", birthday="", note="", add=False, remove=()):
        card, problem = self.pick(name, True)
        if problem:
            return problem
        changes, said = {}, []
        have = {"tel": card.phones, "email": card.emails, "adr": card.adr, "bday": card.bday, "note": card.note}
        for item in [remove] if isinstance(remove, str) else remove:
            what = item.strip().casefold()
            left = {k: [(p, x) for p, x in have[k] if not (x.casefold() == what or len(digits(what)) >= 6 and digits(x)[-9:] == digits(what)[-9:])] for k in ("tel", "email")}
            key = FIELDS.get(what) or next((k for k in left if left[k] != have[k]), None)
            if not key or not have[key]:
                return f"{card.name} has no {item.strip()} saved"
            if what in FIELDS and key in left and len(have[key]) > 1:
                return f"Which {what}: " + " or ".join(x for _, x in have[key]) + "?"
            have[key] = changes[key] = [] if what in FIELDS else left[key]
            said.append(f"removed {item.strip()}")
        if new_name.strip():
            changes.update(fn=[({}, new_name.strip())], n=[({}, named(new_name.strip()))])
            said.append(f"renamed to {new_name.strip()}")
        for key, value, old, params, what in (("tel", phone, have["tel"], {"TYPE": ["CELL"]}, "phone"), ("email", email, have["email"], {"TYPE": ["INTERNET"]}, "email")):
            if value and (add in (True, "true") or not old):
                changes[key] = old + [(params, value)]
                said.append(f"added {what} {value}")
            elif value:
                changes[key] = [(old[0][0], value)] + old[1:]
                said.append(f"{kind(old[0][0], what)} is now {value}")
        if address:
            changes["adr"] = [(card.adr[0][0] if card.adr else {"TYPE": ["HOME"]}, vobject.vcard.Address(street=address))] + have["adr"][1:]
            said.append(f"address is now {address}")
        if birthday:
            if not (bday := parse_day(birthday)):
                return f"I couldn't read the birthday {birthday}; say it like 14 March 1990"
            changes["bday"] = [({}, bday)]
            said.append(f"birthday is now {day_text(bday, True)}")
        if note:
            changes["note"] = [({}, note)]
            said.append("note changed")
        if not changes:
            return f"What should I change for {card.name}?"
        self.detail(self.write(card, changes, f"Changed {card.name}"))
        return f"{card.name}: " + ", ".join(said) + "."

    def tool_delete_contact(self, call_id, name):
        card, problem = self.pick(name, True)
        if problem:
            return problem
        self.delete(card)
        return f"Deleted {card.name}. Say undo to bring them back."

    def tool_restore_contact(self, call_id):
        if self.undo:
            message = self.undo_message
            self.restore()
            return f"Undone: {message}"
        trashed = [p for p in self.trashed if p.exists()]
        if not trashed:
            return "There's nothing to undo"
        path = BOOK / trashed[-1].name.replace("%", "/")
        path.parent.mkdir(parents=True, exist_ok=True)
        trashed[-1].replace(path)
        self.load()
        self.soon()
        card = self.get(path)
        self.fill_list(keep=card)
        self.show("list")
        return f"{card.name if card else 'The contact'} is back"

    def tool_import_whatsapp_contacts(self, call_id):
        return self.import_whatsapp(call_id)

    def tool_sync_contacts(self, call_id):
        if not self.acct:
            self.show_account()
            open_app("org.phoneos.Contacts")
            return "There's no account set up; I've opened the account screen"
        self.sync(call_id)


Contacts().run(sys.argv)
