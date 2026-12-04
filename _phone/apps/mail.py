import difflib
import email
import imaplib
import json
import os
import re
import shutil
import smtplib
import ssl
import subprocess
import sys
import time
import uuid
from datetime import date, datetime
from email.message import EmailMessage
from email.policy import default
from email.utils import formataddr, formatdate, getaddresses, make_msgid, parseaddr
from pathlib import Path

from phoneos import U, App, background, column, label, log, open_app
from gi.repository import Gio, GLib, Graphene, Gtk, Pango

HOME = Path.home()
CONFIG = HOME / ".config/phoneos/mail.json"
GEN = HOME / ".config/phoneos/mail"
MAIL = HOME / "Mail"
OUTBOX = HOME / ".local/share/phoneos/mail-outbox"
SYNC = HOME / ".cache/phoneos/mail/sync.json"
BAR = HOME / ".cache/phoneos/bar/Mail"
ENV = dict(os.environ, NOTMUCH_CONFIG=str(GEN / "notmuch"))
UNDO_S, HOLD_S = 6, 5
LISTS = ("setup", "form", "list", "to", "search")
PRESETS = {
    "Gmail": ("imap.gmail.com:993", "smtp.gmail.com:465", "[Gmail]/Sent Mail", "", "[Gmail]/Trash", False, "Make an app password at myaccount.google.com/apppasswords (needs 2-Step Verification)"),
    "Fastmail": ("imap.fastmail.com:993", "smtp.fastmail.com:465", "Sent", "Archive", "Trash", True, "Settings › Privacy & Security › App passwords"),
    "iCloud": ("imap.mail.me.com:993", "smtp.mail.me.com:587", "Sent Messages", "Archive", "Deleted Messages", False, "account.apple.com › Sign-In and Security › App-Specific Passwords"),
    "Other": ("", "", "Sent", "Archive", "Trash", True, "Use an app password if your provider offers them. Ports 993 and 465 are assumed; add :587 for STARTTLS."),
}
OUTLOOK = "Outlook needs a sign-in PhoneOS can't do yet"
MOVES = {"drag-left": (Gtk.MovementStep.LOGICAL_POSITIONS, -1), "drag-right": (Gtk.MovementStep.LOGICAL_POSITIONS, 1), "drag-up": (Gtk.MovementStep.DISPLAY_LINES, -1), "drag-down": (Gtk.MovementStep.DISPLAY_LINES, 1)}
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {12 * U}px; }}
.side {{ color: #9a9aa8; font-size: {12 * U}px; margin: 0 {24 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {8 * U}px {12 * U}px; min-height: {44 * U}px; margin-bottom: {2 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.name.unread {{ font-weight: 700; }}
.when, .preview, .folder {{ color: #9a9aa8; font-size: {13 * U}px; }}
.folder {{ margin-left: {8 * U}px; }}
.when.unread {{ color: #3b82f6; font-weight: 700; }}
.bad, .note.bad {{ color: #f87171; }}
.count {{ background: #2a2a38; color: #c4c4d4; font-size: {12 * U}px; font-weight: 700; border-radius: 999px; min-width: {20 * U}px; min-height: {20 * U}px; padding: 0 {6 * U}px; margin-left: {8 * U}px; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; margin-top: {80 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
.title {{ font-size: {20 * U}px; font-weight: 700; margin: {12 * U}px {24 * U}px {4 * U}px; }}
.who {{ color: #ffffff; font-size: {15 * U}px; font-weight: 700; margin: {14 * U}px {24 * U}px 0; }}
.sub, .quoted, .chip {{ color: #7a7a8c; font-size: {13 * U}px; margin: {2 * U}px {24 * U}px 0; }}
.body {{ color: #e8e8ee; font-size: {16 * U}px; margin: {6 * U}px {24 * U}px 0; }}
.collapsed {{ color: #9a9aa8; }}
.rule {{ background: #22222e; min-height: {U}px; margin: {12 * U}px {24 * U}px 0; }}
entry {{ background: #1c1c26; color: #ffffff; border: {U}px solid #2a2a38; border-radius: {12 * U}px; min-height: {44 * U}px; padding: 0 {14 * U}px; font-size: {16 * U}px; caret-color: #3b82f6; margin: {4 * U}px {24 * U}px {8 * U}px; }}
list entry {{ margin: 0; }}
.note {{ color: #9a9aa8; font-size: {13 * U}px; margin: {4 * U}px {24 * U}px; }}
.card label {{ margin: {2 * U}px 0; }}
.card {{ background: #1c1c26; border-radius: {16 * U}px; padding: {16 * U}px; margin: {8 * U}px {24 * U}px; }}
.big {{ font-size: {20 * U}px; }}
.ok {{ color: #4ade80; font-size: {13 * U}px; }}
.link {{ color: #3b82f6; }}
textview, textview text {{ background: none; color: #e8e8ee; caret-color: #3b82f6; font-size: {17 * U}px; }}
textview {{ margin: {8 * U}px {24 * U}px; }}
"""


def load():
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return None


CONF = load()


def generate(c):
    GEN.mkdir(parents=True, exist_ok=True)
    GEN.chmod(0o700)
    tls = {"ssl": "IMAPS", "starttls": "STARTTLS", "none": "None"}[c["imap_tls"]]
    channels = [("inbox", "INBOX", "INBOX", "All\nMaxMessages 1000"), ("sent", c["sent"], "Sent", ("All" if c["copy_sent"] else "Pull") + "\nMaxMessages 300"), ("trash", c["trash"], "Trash", "Push")]
    channels += [("archive", c["archive"], "Archive", "Push")] if c["archive"] else []
    mbsync = (f'IMAPAccount mail\nHost {c["imap"]}\nPort {c["imap_port"]}\nUser {c["email"]}\nPassCmd "mail-sync password"\nTLSType {tls}\n' + ("AuthMechs LOGIN\n" if tls == "None" else "")
              + f"\nIMAPStore far\nAccount mail\n\nMaildirStore near\nPath {MAIL}/\nInbox {MAIL}/INBOX\nSubFolders Verbatim\n"
              + "".join(f'\nChannel {n}\nFar ":far:{far}"\nNear :near:{near}\nSync {sync}\nCreate Both\nExpunge Both\nSyncState *\nCopyArrivalDate yes\n' for n, far, near, sync in channels))
    plain = c["smtp_tls"] == "none"
    msmtp = (f'account default\nhost {c["smtp"]}\nport {c["smtp_port"]}\nfrom {c["email"]}\nuser {c["email"]}\nauth {"off" if plain else "on"}\ntls {"off" if plain else "on"}\n'
             f'tls_starttls {"on" if c["smtp_tls"] == "starttls" else "off"}\npasswordeval "mail-sync password"\n')
    notmuch = (f"[database]\npath={MAIL}\n[user]\nname={c.get('name', '')}\nprimary_email={c['email']}\n[new]\ntags=unread;inbox;\n"
               "ignore=.account;.mbsyncstate;.uidvalidity;.mbsyncstate.journal;.mbsyncstate.new;.mbsyncstate.lock\n[maildir]\nsynchronize_flags=true\n")
    for name, text in (("mbsyncrc", mbsync), ("msmtprc", msmtp), ("notmuch", notmuch)):
        (GEN / name).write_text(text)
        (GEN / name).chmod(0o600)
    for folder in ("INBOX", "Sent", "Archive", "Trash"):
        for sub in ("cur", "new", "tmp"):
            (MAIL / folder / sub).mkdir(parents=True, exist_ok=True)
    (MAIL / ".account").write_text(c["email"])


def nm(*args, write=False):
    if not (MAIL / ".notmuch").exists() and args[0] != "new":
        return [] if "--format=json" in args else ""
    for _ in range(20 if write else 1):
        run = subprocess.run(["notmuch", *args], capture_output=True, text=True, env=ENV)
        if run.returncode == 0:
            return json.loads(run.stdout or "[]") if "--format=json" in args else run.stdout
        time.sleep(0.25)
    log(f"notmuch {args[0]} failed {run.stderr.strip()[-200:]}")
    return [] if "--format=json" in args else ""


def threads(query, limit=200):
    return nm("search", "--format=json", "--output=summary", "--sort=newest-first", f"--limit={limit}", query)


def move(paths, folder):
    pairs = []
    for path in map(Path, paths):
        target = MAIL / folder / ("new" if path.parent.name == "new" else "cur") / re.sub(r",U=\d+", "", path.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        path.rename(target)
        pairs.append((target, path))
    nm("new", "--quiet", write=True)
    return pairs


def flat(tree):
    for message, replies in tree:
        if message:
            yield message
        yield from flat(replies)


def located(m):
    files = m["filename"] if isinstance(m["filename"], list) else [m["filename"]]
    return next((f for f in files if os.path.exists(f)), None) or next((f for f in nm("search", "--output=files", f"id:{m['id']}").splitlines() if os.path.exists(f)), None)


def size(n):
    return f"{n / 1e6:.1f} MB" if n >= 1e6 else f"{max(n // 1000, 1)} kB"


def parse(path):
    with open(path, "rb") as f:
        msg = email.message_from_binary_file(f, policy=default)
    part = msg.get_body(("plain", "html"))
    try:
        text = part.get_content() if part else ""
    except (LookupError, ValueError):
        text = part.get_payload(decode=True).decode("utf-8", "replace")
    if part and part.get_content_type() == "text/html":
        try:
            text = subprocess.run(["w3m", "-dump", "-T", "text/html", "-cols", "60", "-O", "UTF-8"], input=text, capture_output=True, text=True, timeout=10).stdout
        except OSError:
            text = "This email has no text version"
    files = [f"[Attachment: {a.get_filename() or 'file'} · {size(len(a.get_payload(decode=True) or b''))}]" for a in msg.iter_attachments()]
    return msg, text, files


def fold(text):
    lines, kept, folded = text.replace("\r", "").split("\n"), [], False
    for i, line in enumerate(lines):
        if line.rstrip() == "--":
            folded = folded or any(rest.strip() for rest in lines[i:])
            break
        if line.startswith(">") or re.fullmatch(r"On .+ wrote:\s*", line) and i + 1 < len(lines) and lines[i + 1].startswith(">"):
            folded = True
            continue
        kept.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip(), folded


def when(ts, full=False):
    moment = datetime.fromtimestamp(ts)
    days = (date.today() - moment.date()).days
    day = "Today" if days == 0 else "Yesterday" if days == 1 else f"{moment:%a}" if days < 7 else f"{moment.day} {moment:%b}"
    return f"{day} {moment:%H:%M}" if full else moment.strftime("%H:%M") if days == 0 else day


def spoken(ts):
    moment = datetime.fromtimestamp(ts)
    days = (date.today() - moment.date()).days
    return ("today" if days == 0 else "yesterday" if days == 1 else f"on {moment:%A}" if days < 7 else f"on {moment.day} {moment:%B}") + f" at {moment:%H:%M}"


def who(thread):
    return thread["authors"].split("|")[0].split(",")[0].strip() or "Someone"


def listed(words):
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def server(text, port):
    host, _, given = text.strip().partition(":")
    port = int(given) if given.isdigit() else port
    return host, port, "none" if host in ("127.0.0.1", "localhost") else "starttls" if port in (143, 587) else "ssl"


def check(c):
    ctx = ssl.create_default_context()
    try:
        imap = imaplib.IMAP4_SSL(c["imap"], c["imap_port"], ssl_context=ctx, timeout=20) if c["imap_tls"] == "ssl" else imaplib.IMAP4(c["imap"], c["imap_port"], timeout=20)
        if c["imap_tls"] == "starttls":
            imap.starttls(ssl_context=ctx)
        imap.login(c["email"], c["password"])
        imap.logout()
    except imaplib.IMAP4.error:
        raise RuntimeError("Wrong email or app password") from None
    except OSError:
        raise RuntimeError(f"Can't reach {c['imap']}") from None
    try:
        smtp = smtplib.SMTP_SSL(c["smtp"], c["smtp_port"], context=ctx, timeout=20) if c["smtp_tls"] == "ssl" else smtplib.SMTP(c["smtp"], c["smtp_port"], timeout=20)
        if c["smtp_tls"] == "starttls":
            smtp.starttls(context=ctx)
        if c["smtp_tls"] != "none":
            smtp.login(c["email"], c["password"])
        smtp.quit()
    except smtplib.SMTPAuthenticationError:
        raise RuntimeError("Mail can be read but not sent: the server refused the password") from None
    except (OSError, smtplib.SMTPException):
        raise RuntimeError(f"Can't reach {c['smtp']}") from None


def match(want, people):
    want = want.casefold().strip()
    if "@" in want:
        return [p for p in people if p[1].casefold() == want] or [("", want)]
    names = {}
    for name, address in people:
        names.setdefault(name.casefold(), []).append((name, address))
    if want in names:
        return names[want]
    return [p for n, ps in names.items() if want in re.findall(r"\w+", n) for p in ps] or [p for n in difflib.get_close_matches(want, names, n=3, cutoff=0.7) for p in names[n]]


class Mail(App):
    name = "Mail"
    css = CSS

    def build(self):
        self.items, self.at, self.lists, self.scrolls = {p: [] for p in LISTS}, {p: None for p in LISTS}, {}, {}
        self.preset, self.problem, self.signing, self.syncer, self.sending, self.send_error = "Gmail", "", False, None, 0, ""
        self.held, self.moved, self.draft, self.strip_action, self.strip_timer, self.dirty = None, None, None, None, 0, False
        self.thread, self.origin, self.waiters, self.people_cache, self.unread_count, self.moves = None, "list", [], None, 0, []
        self.strip_expire, self.posting, self.listed = None, set(), None
        if CONF and (not (GEN / "mbsyncrc").exists() or CONFIG.stat().st_mtime > (GEN / "mbsyncrc").stat().st_mtime):
            generate(CONF)
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        self.errors = [label("", "note", "bad", wrap=True, ellipsize=Pango.EllipsizeMode.NONE) for _ in range(2)]
        self.pages.add_named(self.page("setup", label("Mail", "heading"), self.errors[0], None, label("Choose where your email is. You'll need an app password.", "note", wrap=True)), "setup")

        self.form_title = label("", "heading")
        self.f_email = Gtk.Entry(placeholder_text="Email address", input_purpose=Gtk.InputPurpose.EMAIL)
        self.f_password = Gtk.Entry(placeholder_text="App password", visibility=False, input_purpose=Gtk.InputPurpose.PASSWORD)
        self.f_imap = Gtk.Entry(placeholder_text="IMAP server, e.g. imap.example.com", input_purpose=Gtk.InputPurpose.URL)
        self.f_smtp = Gtk.Entry(placeholder_text="SMTP server, e.g. smtp.example.com", input_purpose=Gtk.InputPurpose.URL)
        for entry in (self.f_email, self.f_password, self.f_imap, self.f_smtp):
            entry.connect("activate", lambda _: self.sign_in())
        self.form_note = label("", "note", wrap=True, ellipsize=Pango.EllipsizeMode.NONE)
        self.pages.add_named(self.page("form", self.form_title, self.form_note, None, self.errors[1]), "form")

        self.side = label("", "side", hexpand=True, xalign=1)
        top = Gtk.Box()
        top.append(label("Inbox", "heading"))
        top.append(self.side)
        self.empty = Gtk.Label(label="Inbox zero", css_classes=["empty"], visible=False)
        self.pages.add_named(self.page("list", top, self.empty, None), "list")

        self.title = label("", "title", wrap=True, ellipsize=Pango.EllipsizeMode.NONE)
        self.messages = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.reader = Gtk.ScrolledWindow(child=self.messages, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.pages.add_named(column(self.title, self.reader), "thread")

        self.to_entry = Gtk.Entry(placeholder_text="Name or address", input_purpose=Gtk.InputPurpose.EMAIL)
        self.to_entry.connect("changed", lambda _: self.fill_to())
        self.to_entry.connect("activate", lambda _: self.items["to"] and self.choose("to", 0))
        self.pages.add_named(self.page("to", label("New email", "heading"), self.to_entry, None), "to")

        self.to_line = label("", "note")
        self.subject = Gtk.Entry(placeholder_text="Subject")
        self.body = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, vexpand=True)
        self.quote_note = label("", "note")
        compose = column(label("New email", "heading"), self.to_line, self.subject, Gtk.ScrolledWindow(child=self.body, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER), self.quote_note)
        compose.add_css_class("compose")
        self.compose_title = compose.get_first_child()
        self.pages.add_named(compose, "compose")

        self.search_entry = Gtk.Entry(placeholder_text="Search mail", input_purpose=Gtk.InputPurpose.FREE_FORM)
        self.search_entry.connect("activate", lambda _: self.search())
        self.search_empty = Gtk.Label(label="", css_classes=["empty"], visible=False)
        self.pages.add_named(self.page("search", label("Search", "heading"), self.search_entry, self.search_empty, None), "search")

        self.card = column(*(label("", c, wrap=True, ellipsize=Pango.EllipsizeMode.NONE) for c in ("big", "note", "ok", "note", "note", "link")))
        self.card.add_css_class("card")
        self.pages.add_named(column(label("Account", "heading"), self.card), "account")

        self.strip = Gtk.Button(css_classes=["undo"], visible=False)
        self.strip.connect("clicked", lambda _: self.strip_action and self.undo())
        SYNC.parent.mkdir(parents=True, exist_ok=True)
        self.monitor = Gio.File.new_for_path(str(SYNC)).monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
        self.monitor.connect("changed", lambda *_: self.syncer or self.reload())
        self.pages.set_visible_child_name("list" if CONF else "setup")
        self.reload()
        self.tell()
        return column(self.pages, self.strip)

    def page(self, name, *widgets):
        self.lists[name] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[name].connect("row-activated", lambda _, row: self.choose(name, row.get_index()))
        self.scrolls[name] = Gtk.ScrolledWindow(child=self.lists[name], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        return column(*(w or self.scrolls[name] for w in widgets))

    def current(self):
        return self.pages.get_visible_child_name()

    def status(self):
        try:
            return json.loads(SYNC.read_text())
        except (OSError, ValueError):
            return {}

    def side_text(self):
        s = self.status()
        return "Checking…" if self.syncer or CONF and not s else "" if not s else "Sign-in failed" if s.get("auth") else "Offline" if not s.get("ok") else f"Updated {datetime.fromtimestamp(s['at']):%H:%M}"

    def alarm(self):
        text = self.side_text()
        return text if text in ("Sign-in failed", "Offline") else ""

    def outbox(self):
        return sorted(OUTBOX.glob("*.eml"), key=lambda p: p.stat().st_mtime)

    def reload(self, keep=None):
        page, s = self.current(), self.status()
        if CONF:
            self.unread_count = int(nm("count", "folder:INBOX and tag:unread").strip() or 0)
            if page == "list":
                inbox = threads("folder:INBOX")
                items = ["new", "search", *self.outbox(), *inbox, "account"]
                if (items, s.get("auth"), CONF["email"]) != self.listed or keep:
                    self.listed = (items, s.get("auth"), CONF["email"])
                    self.fill("list", items, keep)
                self.empty.set_visible(not inbox)
            if page == "search" and self.search_entry.get_text().strip():
                self.search(keep)
        if page == "setup":
            self.fill("setup", [*PRESETS, "outlook"], keep)
        mark = "!" if CONF and (s.get("auth") or self.outbox()) else str(self.unread_count) if CONF and self.unread_count else ""
        BAR.parent.mkdir(parents=True, exist_ok=True)
        if not BAR.exists() or BAR.read_text() != mark:
            BAR.write_text(mark)
        self.side.set_label(self.side_text())
        self.side.set_css_classes(["side", "bad" if s.get("auth") else ""])
        if page == "account":
            self.fill_account()
        self.hints()

    def tell(self):
        if CONF:
            unread = threads("folder:INBOX and tag:unread", 50)
            names = list(dict.fromkeys(who(t) for t in unread))
            self.state_text(f"Mail: {self.unread_count} unread, from {', '.join(names)}" if unread else "Mail: nothing unread")
            self.context("Andy's recent email correspondents: " + ", ".join(dict.fromkeys(a.strip() for t in threads("*", 30) for a in t["authors"].replace("|", ",").split(",") if a.strip())) + ".")

    def key(self, item):
        return item["thread"] if isinstance(item, dict) else item

    def fill(self, page, items, keep=None):
        at = self.at[page]
        keep = keep or (self.key(self.items[page][at]) if at is not None and at < len(self.items[page]) else None)
        self.items[page], self.at[page] = items, None
        self.lists[page].remove_all()
        for item in items:
            self.lists[page].append(self.row(item))
        keys = [self.key(i) for i in items]
        if keep in keys:
            self.highlight(page, keys.index(keep))

    def row(self, item):
        if isinstance(item, Gtk.Entry):
            return item
        if isinstance(item, tuple):
            return column(label(item[0] or f"To {item[1]}", "name"), *([label(item[1], "preview")] if item[0] else []))
        if isinstance(item, Path):
            msg = email.message_from_bytes(item.read_bytes(), policy=default)
            return column(label(f"Not sent: {msg['Subject'] or '(no subject)'}", "name", "bad"), label(f"To {msg['To']}  ·  tap to try again", "preview"))
        if isinstance(item, dict):
            unread = "unread" if "unread" in item["tags"] else ""
            top, bottom = Gtk.Box(), Gtk.Box()
            top.append(label(", ".join(a.strip() for a in re.split(r"[,|]", item["authors"]) if a.strip()), "name", unread, hexpand=True))
            top.append(label(when(item["timestamp"]), "when", unread))
            bottom.append(label(item["subject"] or "(no subject)", "preview", hexpand=True))
            if item.get("folder"):
                bottom.append(label(item["folder"], "folder"))
            if item["total"] > 1:
                bottom.append(Gtk.Label(label=str(item["total"]), css_classes=["count"]))
            return column(top, bottom)
        if item == "account":
            bad = self.status().get("auth")
            return label(f"Account · {'Sign-in failed' if bad else CONF['email']}", "name", "bad" if bad else "")
        if item == "outlook":
            return label(OUTLOOK, "preview", wrap=True, ellipsize=Pango.EllipsizeMode.NONE)
        return label({"new": "+ New email", "search": "Search", "signin": "Sign in", "Other": "Other server"}.get(item, item), "name", "link" if item == "signin" else "")

    def highlight(self, page, at):
        if self.at[page] is not None and (old := self.lists[page].get_row_at_index(self.at[page])):
            old.remove_css_class("highlight")
        self.at[page] = at
        if row := self.lists[page].get_row_at_index(at):
            row.add_css_class("highlight")
            GLib.idle_add(self.reveal, page, row)
        self.hints()

    def reveal(self, page, row):
        ok, bounds = row.compute_bounds(self.lists[page])
        if ok:
            self.scrolls[page].get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)

    def selected(self, page=None):
        page = page or self.current()
        at = self.at.get(page)
        return self.items[page][at] if at is not None and at < len(self.items[page]) else None

    def show(self, page):
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name(page)
        if page == "list":
            self.later()
        self.reload()

    def type(self, widget):
        widget.grab_focus()
        self.keyboard(True)

    def choose(self, page, at):
        item = self.items[page][at]
        if page == "setup" and item != "outlook":
            self.form(item)
        elif page == "form":
            self.sign_in() if item == "signin" else self.type(item)
        elif page == "to":
            self.compose({"to": [item], "subject": "", "body": "", "reply": None}, "list")
        elif item == "new":
            self.compose(self.draft, "list") if self.draft else self.new()
        elif item == "search":
            self.show("search")
            self.type(self.search_entry)
        elif item == "account":
            self.show("account")
        elif isinstance(item, Path):
            self.post(item.read_bytes(), item)
        elif isinstance(item, dict):
            self.open(item, page)

    def form(self, preset, address=""):
        self.preset, self.problem = preset, ""
        self.form_title.set_label("Other server" if preset == "Other" else preset)
        self.form_note.set_label(PRESETS[preset][6])
        self.f_email.set_text(address or self.f_email.get_text() or (CONF or {}).get("email", ""))
        self.f_password.set_text("")
        if CONF and preset == "Other":
            self.f_imap.set_text(f"{CONF['imap']}:{CONF['imap_port']}")
            self.f_smtp.set_text(f"{CONF['smtp']}:{CONF['smtp_port']}")
        self.show("form")
        self.fill("form", [self.f_email, self.f_password, *((self.f_imap, self.f_smtp) if preset == "Other" else ()), "signin"])
        self.highlight("form", 1 if self.f_email.get_text() else 0)

    def sign_in(self):
        if self.signing:
            return
        p = PRESETS[self.preset]
        imap, smtp = (self.f_imap.get_text(), self.f_smtp.get_text()) if self.preset == "Other" else p[:2]
        conf = {"email": self.f_email.get_text().strip(), "name": (CONF or {}).get("name", "Andy"), "password": self.f_password.get_text().strip(), "sent": p[2], "archive": p[3], "trash": p[4], "copy_sent": p[5]}
        if not conf["email"] or not conf["password"] or not imap.strip() or not smtp.strip():
            self.problem = "Fill in every field"
            return self.hints()
        conf["imap"], conf["imap_port"], conf["imap_tls"] = server(imap, 993)
        conf["smtp"], conf["smtp_port"], conf["smtp_tls"] = server(smtp, 465)
        self.signing, self.problem = True, ""
        self.win.set_focus(None)
        self.keyboard(False)
        log(f"sign in {conf['email']} {conf['imap']}")
        background(lambda: check(conf), lambda result: self.signed(conf, result))
        self.hints()

    def signed(self, conf, result):
        global CONF
        self.signing = False
        log(f"sign in result {result}")
        if isinstance(result, Exception):
            self.problem = str(result)
            return self.hints()
        owner = (MAIL / ".account").read_text().strip() if (MAIL / ".account").exists() else (CONF or {}).get("email", "")
        if owner and owner.casefold() != conf["email"].casefold() and MAIL.exists():
            aside = HOME / f"Mail-{owner}"
            MAIL.rename(aside.with_name(f"{aside.name}-{int(time.time())}") if aside.exists() else aside)
            log(f"moved the mail of {owner} aside")
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        with os.fdopen(os.open(CONFIG, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(conf, f)
        CONF = conf
        generate(conf)
        SYNC.unlink(missing_ok=True)
        self.show("list")
        self.sync()

    def remove_account(self):
        global CONF
        old, CONF, self.problem, self.listed = CONF, None, "Removed. Your mail stays in ~/Mail", None
        shutil.rmtree(GEN, ignore_errors=True)
        SYNC.unlink(missing_ok=True)
        log(f"account removed {old['email']}")
        self.show("setup")
        self.notice(f"Removed {old['email']}", lambda: self.restore_account(old), expire=lambda: CONF or CONFIG.unlink(missing_ok=True))
        return old["email"]

    def restore_account(self, old):
        global CONF
        CONF, self.problem = old, ""
        generate(old)
        log(f"account restored {old['email']}")
        self.unnotice()
        self.show("list")
        self.sync()

    def fill_account(self):
        s, rows = self.status(), []
        bad = s.get("auth")
        texts = [CONF["email"], f"{CONF['imap']} · {CONF['smtp']}",
                 "The server refused the app password (was it revoked?)" if bad else f"Couldn't check: {s.get('error') or 'no connection'}" if s and not s.get("ok") else self.side_text() or "Not checked yet",
                 f"{self.unread_count} unread · {nm('count', '*').strip() or 0} emails on the phone", f"Last send failed: {self.send_error}" if self.send_error else "", "Tap to sign in again" if bad else ""]
        child = self.card.get_first_child()
        for text in texts:
            child.set_label(text)
            child.set_visible(bool(text))
            child = child.get_next_sibling()
        self.card.get_first_child().get_next_sibling().get_next_sibling().set_css_classes(["bad" if bad or s and not s.get("ok") else "ok"])

    def sync(self):
        if self.syncer or not CONF:
            return
        try:
            self.syncer = Gio.Subprocess.new(["mail-sync"], Gio.SubprocessFlags.NONE)
        except GLib.Error as e:
            return log(f"mail-sync failed {e}")
        log("sync start")
        self.syncer.wait_async(None, self.synced)
        self.reload()

    def synced(self, proc, result):
        self.syncer = None
        log(f"sync done {self.status()}")
        self.reload()
        self.tell()
        if CONF and self.status().get("ok"):
            for path in self.outbox():
                self.post(path.read_bytes(), path)
        for waiter in list(self.waiters):
            self.unwait(waiter, True)

    def later(self):
        if self.dirty and not self.strip_action:
            self.dirty = False
            self.sync()

    def notice(self, text, action, undo=True, expire=None):
        if self.strip_action:
            self.unnotice()
        self.strip_action, self.strip_expire = action, expire
        self.strip.set_label(f"{text}  ·  Pad › to {'undo' if undo else 'reopen'}")
        self.strip.set_visible(True)
        self.strip_timer = GLib.timeout_add_seconds(UNDO_S, self.unnotice, True)

    def unnotice(self, expired=False):
        if self.strip_timer and not expired:
            GLib.source_remove(self.strip_timer)
        expire, self.strip_action, self.strip_expire, self.strip_timer = self.strip_expire, None, None, 0
        self.strip.set_visible(False)
        if expire:
            expire()
        self.later()
        self.hints()
        return False

    def undo(self):
        self.strip_expire = None
        self.strip_action()

    def remove(self, thread, folder):
        sources = "folder:INBOX" if folder == "Archive" else "(folder:INBOX or folder:Archive)"
        paths = [p for p in nm("search", "--output=files", f"thread:{thread['thread']} and {sources}").splitlines() if p]
        if not paths:
            return False
        page = self.current() if self.current() in ("list", "search") else self.origin
        at = self.at[page] or 0
        self.moved, self.dirty = (move(paths, folder), time.time(), thread), True
        log(f"moved {thread['thread']} to {folder} {len(paths)}")
        self.notice(f"{'Archived' if folder == 'Archive' else 'Deleted'} “{thread['subject']}”", self.restore)
        if self.current() == "thread":
            self.show(page)
        self.reload()
        self.tell()
        if self.items[page]:
            self.highlight(page, min(at, len(self.items[page]) - 1))
        return True

    def restore(self):
        pairs, at, thread = self.moved
        synced = self.status().get("at", 0) > at
        for target, path in pairs:
            base = re.split(r"[,:]", target.name)[0]
            found = next((p for d in ("cur", "new") for p in (target.parent.parent / d).glob(base + "*")), None)
            if found:
                found.rename(path.with_name(re.sub(r",U=\d+", "", found.name)) if synced else path)
        nm("new", "--quiet", write=True)
        self.moved = None
        log(f"restored {thread['thread']}")
        self.unnotice()
        self.reload(keep=thread["thread"])
        self.tell()

    def discard(self, path):
        target = OUTBOX / ".discarded" / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        path.rename(target)
        self.notice("Discarded the unsent email", lambda: (target.rename(path), self.unnotice(), self.reload(keep=path)), expire=lambda: target.unlink(missing_ok=True))
        self.reload()

    def open(self, thread, origin="list"):
        tid = thread["thread"]
        shown = nm("show", "--format=json", "--body=false", "--entire-thread=true", f"thread:{tid}")
        messages = sorted(flat(shown[0]), key=lambda m: m["timestamp"]) if shown else []
        if not messages:
            return False
        self.origin, self.thread = origin if origin in ("list", "search") else self.origin, {**thread, "messages": messages}
        self.title.set_label(thread["subject"] or "(no subject)")
        while child := self.messages.get_first_child():
            self.messages.remove(child)
        unread = [m for m in messages if "unread" in m["tags"]]
        expanded, focus = unread[0] if unread else messages[-1], None
        for m in messages:
            h = m["headers"]
            name, address = parseaddr(h.get("From", ""))
            if m is not messages[0]:
                self.messages.append(Gtk.Box(css_classes=["rule"]))
            self.messages.append(label(f"{name or address} · {when(m['timestamp'], True)}", "who"))
            path = located(m)
            if not path:
                continue
            msg, text, files = parse(path)
            main, folded = fold(text)
            if m is expanded or m is messages[-1] or m in unread:
                focus = focus or (self.messages.get_last_child() if m is expanded else None)
                to = [(n, a) for n, a in getaddresses([h.get("To", ""), h.get("Cc", "")]) if a]
                if any(a.casefold() != CONF["email"].casefold() for _, a in to):
                    self.messages.append(label("To " + ", ".join(n or a for n, a in to), "sub"))
                self.messages.append(Gtk.Label(label=main or "(no text)", xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=["body"]))
                if folded:
                    self.messages.append(label("Quoted text", "quoted"))
                for chip in files:
                    self.messages.append(label(chip, "chip"))
            else:
                self.messages.append(label(main.split("\n")[0] if main else "(no text)", "body", "collapsed"))
        if unread:
            nm("tag", "-unread", "--", f"thread:{tid}", write=True)
            self.dirty = True
        self.show("thread")
        if unread:
            self.tell()
        self.reader.get_vadjustment().set_value(0)
        GLib.timeout_add(150, self.scroll_to, focus)
        return True

    def scroll_to(self, widget):
        ok, point = widget.compute_point(self.messages, Graphene.Point()) if widget else (False, None)
        if ok:
            self.reader.get_vadjustment().set_value(point.y - 8 * U)
        return False

    def scroll(self, pixels):
        adj = self.reader.get_vadjustment()
        adj.set_value(min(max(adj.get_value() + pixels, 0), adj.get_upper() - adj.get_page_size()))

    def target(self):
        mine = CONF["email"].casefold()
        messages = self.thread["messages"]
        return next((m for m in reversed(messages) if parseaddr(m["headers"].get("From", ""))[1].casefold() != mine), messages[-1])

    def reply(self, everyone=False):
        m = self.target()
        h, mine = m["headers"], CONF["email"].casefold()
        msg, text, _ = parse(located(m))
        to = getaddresses([h.get("Reply-To") or h.get("From", "")] + ([h.get("To", ""), h.get("Cc", "")] if everyone else []))
        to = list({a.casefold(): (n, a) for n, a in reversed(to) if a and a.casefold() != mine}.values())[::-1] or getaddresses([h.get("To", "")])
        name = parseaddr(h.get("From", ""))
        subject = self.thread["subject"]
        quote = f"On {datetime.fromtimestamp(m['timestamp']):%-d %b %Y, at %H:%M}, {name[0] or name[1]} wrote:\n" + "\n".join("> " + line for line in fold(text)[0].split("\n"))
        return {"to": to, "subject": subject if subject.lower().startswith("re:") else f"Re: {subject}", "body": "", "quote": quote, "first": (name[0] or name[1]).split()[0],
                "reply": msg["Message-ID"], "refs": f"{msg['References'] or ''} {msg['Message-ID'] or ''}".strip(), "thread": self.thread}

    def new(self):
        self.to_entry.set_text("")
        self.people_cache = None
        self.show("to")
        self.fill_to()
        self.type(self.to_entry)

    def people(self):
        if self.people_cache is None:
            found = {}
            for path in (HOME / "Contacts").rglob("*.vcf"):
                if ".trash" not in path.parts:
                    text = path.read_text(errors="replace")
                    name = re.search(r"^FN[^:\n]*:(.*?)\r?$", text, re.M)
                    for address in re.findall(r"^EMAIL[^:\n]*:(\S+)", text, re.M):
                        found.setdefault(address.casefold(), (name[1].strip() if name else "", address))
            for a in nm("address", "--format=json", "--output=sender", "--output=recipients", "--deduplicate=address", "*"):
                found.setdefault(a["address"].casefold(), (a.get("name") or "", a["address"]))
            found.pop(CONF["email"].casefold(), None)
            self.people_cache = sorted(found.values(), key=lambda p: (p[0] or p[1]).casefold())
        return self.people_cache

    def fill_to(self):
        want = self.to_entry.get_text().strip()
        items = [("", want)] if re.fullmatch(r"[^@\s]+@[^@\s]+\.\w+", want) else []
        items += [p for p in self.people() if want.casefold() in f"{p[0]} {p[1]}".casefold() and p[1] != want] if want else []
        self.fill("to", items[:50])
        if items:
            self.highlight("to", 0)
        self.hints()

    def compose(self, draft, origin=None):
        self.draft, self.origin = draft, origin or self.origin
        if self.strip_action:
            self.unnotice()
        names = [n or a for n, a in draft["to"]]
        self.compose_title.set_label("Reply" if draft.get("reply") else "New email")
        self.to_line.set_label("To: " + names[0] + (f" and {len(names) - 1} other{'s' if len(names) > 2 else ''}" if len(names) > 1 else ""))
        self.subject.set_text(draft["subject"])
        self.body.get_buffer().set_text(draft["body"])
        self.quote_note.set_label(f"{draft['first']}'s message will be quoted below" if draft.get("reply") else "")
        self.show("compose")
        self.type(self.body)

    def keep_draft(self):
        self.draft["subject"] = self.subject.get_text()
        self.draft["body"] = self.body.get_buffer().get_text(*self.body.get_buffer().get_bounds(), False)

    def leave_compose(self):
        self.keep_draft()
        self.show(self.origin if self.draft.get("reply") is None else "thread")
        if self.draft["body"].strip():
            self.notice("Draft kept", lambda: self.compose(self.draft), undo=False)
        else:
            self.draft = None

    def build_message(self, draft):
        msg = EmailMessage()
        msg["From"] = formataddr((CONF.get("name", ""), CONF["email"]))
        msg["To"] = ", ".join(formataddr(p) for p in draft["to"])
        msg["Subject"] = draft["subject"] or " ".join(draft["body"].split()[:6])
        msg["Date"] = formatdate(localtime=True)
        msg["Message-ID"] = make_msgid(domain=CONF["email"].split("@")[-1])
        if draft.get("reply"):
            msg["In-Reply-To"] = draft["reply"]
            msg["References"] = draft["refs"]
        msg.set_content(draft["body"].rstrip() + ("\n\n" + draft["quote"] if draft.get("quote") else "") + "\n")
        return msg

    def send(self, draft):
        if self.held:
            GLib.source_remove(self.held["timer"])
            self.post(self.held["data"])
        self.draft = None
        self.held = {"draft": draft, "data": self.build_message(draft).as_bytes(), "left": HOLD_S}
        self.held["timer"] = GLib.timeout_add(1000, self.tick)
        log(f"send held to {draft['to']}")
        self.show(self.origin if not draft.get("reply") or self.current() != "compose" else "thread")
        if self.strip_action:
            self.unnotice()

    def tick(self):
        held = self.held
        held["left"] = HOLD_S if self.summoned() else held["left"] - 1
        if held["left"] > 0:
            return True
        self.held = None
        self.post(held["data"])
        return False

    def summoned(self):
        try:
            return bool(self.get_dbus_connection().call_sync("org.phoneos.Alfred", "/org/phoneos/Alfred", "org.gtk.Actions", "Describe", GLib.Variant("(s)", ("summon-state",)), None, 0, 500, None).unpack()[0][2][0])
        except GLib.Error:
            return False

    def unsend(self):
        GLib.source_remove(self.held["timer"])
        draft, self.held = self.held["draft"], None
        log("send cancelled")
        self.compose(draft)

    def post(self, data, path=None):
        if path and path in self.posting:
            return
        self.posting.add(path)
        self.sending += 1

        def work():
            run = subprocess.run(["msmtp", "-C", str(GEN / "msmtprc"), "-t"], input=data, capture_output=True, timeout=90)
            if run.returncode:
                lines = [line.removeprefix("msmtp: ") for line in run.stderr.decode(errors="replace").strip().splitlines() if "could not send mail" not in line]
                raise RuntimeError(lines[-1] if lines else "the server refused it")

        def done(result):
            self.sending -= 1
            self.posting.discard(path)
            log(f"send {'failed ' + str(result) if result else 'ok'}")
            if result:
                self.send_error = str(result)
                if not path:
                    OUTBOX.mkdir(parents=True, exist_ok=True)
                    (OUTBOX / f"{uuid.uuid4().hex}.eml").write_bytes(data)
            else:
                self.send_error = ""
                if path:
                    path.unlink(missing_ok=True)
                if CONF.get("copy_sent"):
                    (MAIL / "Sent/cur").mkdir(parents=True, exist_ok=True)
                    (MAIL / "Sent/cur" / f"{int(time.time())}.{uuid.uuid4().hex}.phoneos:2,S").write_bytes(data)
                self.dirty = True
                self.later()
            self.reload()

        background(work, done)
        self.reload()

    def search(self, keep=None):
        words = self.search_entry.get_text().strip()
        if not words:
            return []
        found = threads(words, 100)
        ids = " or ".join(f"thread:{t['thread']}" for t in found)
        homes = {f: set(nm("search", "--output=threads", f"({ids}) and folder:{f}").split()) if found else set() for f in ("INBOX", "Archive", "Trash", "Sent")}
        for t in found:
            t["folder"] = next((f for f in ("INBOX", "Archive", "Trash", "Sent") if f"thread:{t['thread']}" in homes[f]), "")
            t["folder"] = "" if t["folder"] == "INBOX" else t["folder"]
        self.fill("search", found, keep)
        if found and self.at["search"] is None:
            self.highlight("search", 0)
        self.search_empty.set_label("" if found else f"Nothing found for “{words}”")
        self.search_empty.set_visible(not found)
        if self.current() == "search":
            self.win.set_focus(None)
            self.keyboard(False)
        return found

    def hints(self):
        page, item = self.current(), self.selected()
        for error in self.errors:
            error.set_label(self.problem)
            error.set_visible(bool(self.problem))
        state = "Sending" if self.held else "Not sent" if CONF and self.outbox() else self.alarm() if CONF else ""
        busy = {"class": "loading" if self.held or self.sending or self.syncer or self.signing else ""}
        undo = "edit-undo-symbolic" if self.held or self.strip_action else ""
        if page == "setup":
            return self.hint(navigate="1", tap="go-next-symbolic" if item and item != "outlook" else "", right=undo)
        if page == "form":
            return self.hint(navigate="1", tap="emblem-ok-symbolic" if item == "signin" else "input-keyboard-symbolic", down="input-keyboard-symbolic" if isinstance(item, Gtk.Entry) else "",
                             label="Signing in" if self.signing else "Not signed in" if self.problem else "", **busy)
        if page == "thread":
            return self.hint(tap="mail-reply-sender-symbolic", hold="mail-reply-all-symbolic", left="mail-archive-symbolic", down="user-trash-symbolic",
                             right=undo or ("go-next-symbolic" if self.neighbour() else ""), label=state or (f"{len(self.thread['messages'])} messages" if len(self.thread["messages"]) > 1 else ""), **busy)
        if page == "compose":
            return self.hint(tap="input-keyboard-symbolic", down="input-keyboard-symbolic", left="go-up-symbolic", right="go-down-symbolic", hold="mail-send-symbolic", confirm="1", label=state, **busy)
        if page == "account":
            return self.hint(tap="dialog-password-symbolic" if self.status().get("auth") else "view-refresh-symbolic", hold="user-trash-symbolic", confirm="1", label=state, **busy)
        if page == "to":
            return self.hint(navigate="1", tap="mail-message-new-symbolic" if item else "input-keyboard-symbolic", down="input-keyboard-symbolic", label=state, **busy)
        thread, unsent = isinstance(item, dict), isinstance(item, Path)
        tap = {"new": "mail-message-new-symbolic", "search": "edit-find-symbolic", "account": "go-next-symbolic"}.get(item if isinstance(item, str) else "", "go-next-symbolic" if thread else "view-refresh-symbolic" if unsent else "")
        self.hint(navigate="1", tap=tap or ("input-keyboard-symbolic" if page == "search" else ""), left="mail-archive-symbolic" if thread else "user-trash-symbolic" if unsent else "",
                  down="user-trash-symbolic" if thread else "input-keyboard-symbolic" if page == "search" and not self.items["search"] else "", right=undo,
                  label=state, **busy)

    def neighbour(self):
        items = [i for i in self.items[self.origin] if isinstance(i, dict)]
        keys = [i["thread"] for i in items]
        at = keys.index(self.thread["thread"]) if self.thread and self.thread["thread"] in keys else None
        return items[at + 1] if at is not None and at + 1 < len(items) else None

    def back(self):
        page = self.current()
        if page in ("setup", "list"):
            open_app("org.phoneos.Home")
        elif page == "form":
            self.problem = ""
            self.show("setup")
        elif page == "compose":
            self.leave_compose()
        elif page == "thread":
            tid = self.thread["thread"]
            self.show(self.origin)
            keys = [self.key(i) for i in self.items[self.origin]]
            if tid in keys:
                self.highlight(self.origin, keys.index(tid))
        else:
            self.show("list")

    def gesture(self, gesture):
        page, moves = self.current(), self.moves
        self.moves = moves + [(gesture, time.monotonic(), self.at.get(page))] if gesture.startswith("drag-") and gesture != "drag-end" else []
        if gesture == "drag-end" and len(moves) == 1 and time.monotonic() - moves[0][1] < 0.05:
            if moves[0][2] is not None:
                self.highlight(page, moves[0][2])
            gesture = moves[0][0][5:]
        item = self.selected()
        if gesture == "right" and self.held:
            return self.unsend()
        if gesture == "right" and self.strip_action:
            return self.undo()
        if gesture in ("back", "up"):
            return self.back()
        if page == "thread":
            if gesture in ("drag-up", "drag-down"):
                self.scroll(48 * U * (-1 if gesture == "drag-up" else 1))
            elif gesture.startswith("wheel-"):
                self.scroll(16 * U * min(int(gesture.split(":")[1]), 20) * (1 if gesture.startswith("wheel-next") else -1))
            elif gesture in ("tap", "hold"):
                self.compose(self.reply(gesture == "hold"))
            elif gesture in ("left", "down"):
                self.remove(self.thread, "Archive" if gesture == "left" else "Trash")
            elif gesture == "right" and (after := self.neighbour()):
                self.open(after, self.origin)
        elif page == "compose":
            if gesture in MOVES:
                self.caret(*MOVES[gesture])
            elif gesture.startswith("wheel-"):
                self.caret(Gtk.MovementStep.WORDS, min(int(gesture.split(":")[1]), 20) * (1 if gesture.startswith("wheel-next") else -1))
            elif gesture in ("tap", "down"):
                self.type(self.win.get_focus() if isinstance(self.win.get_focus(), (Gtk.Text, Gtk.TextView)) else self.body)
            elif gesture in ("left", "right"):
                self.type(self.subject if gesture == "left" else self.body)
            elif gesture == "hold":
                self.keep_draft()
                self.send(self.draft)
        elif page == "account":
            if gesture == "tap":
                self.form(self.preset_of(), CONF["email"]) if self.status().get("auth") and not self.syncer else self.sync()
            elif gesture == "hold":
                self.remove_account()
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif gesture == "tap" and item is not None:
            self.choose(page, self.at[page])
        elif gesture in ("tap", "down") and page in ("to", "search", "form"):
            self.type(item if isinstance(item, Gtk.Entry) else self.to_entry if page == "to" else self.search_entry if page == "search" else self.f_email)
        elif gesture in ("left", "down") and isinstance(item, dict):
            self.remove(item, "Archive" if gesture == "left" else "Trash")
        elif gesture == "left" and isinstance(item, Path):
            self.discard(item)

    def preset_of(self):
        return next((n for n, p in PRESETS.items() if p[0].startswith(CONF["imap"] + ":")), "Other")

    def shown(self, active):
        if active and CONF:
            self.sync()
        elif not active and self.win.get_focus():
            self.keyboard(False)

    def called(self, call):
        if not CONF and call["name"] not in ("mail_status", "set_up_mail", "undo_mail"):
            if not self.win:
                self.activate()
            return self.answer(call["id"], "Mail isn't set up. Open Mail to add your account")
        super().called(call)

    def unwait(self, waiter, fresh):
        if waiter in self.waiters:
            self.waiters.remove(waiter)
            ok = fresh and self.status().get("ok") and time.time() - self.status().get("at", 0) < 60
            self.answer(waiter["call"], ("" if ok else "I couldn't check for new mail, so this may be out of date. ") + self.unread())
        return False

    def unread(self):
        found = threads("folder:INBOX and tag:unread", 50)
        if not found:
            return "No unread email"
        return f"{nm('count', 'folder:INBOX and tag:unread').strip()} unread: " + listed([f"{who(t)} about {t['subject']}" for t in found[:5]]) + (f", and {len(found) - 5} more" if len(found) > 5 else "") + "."

    def query(self, person="", about="", base=""):
        parts = [base] if base else []
        if person:
            person = re.sub(r'["()]', "", person)
            parts.append("(" + " or ".join([f'from:"{person}"'] + [f"from:{a}" for n, a in match(person, self.people()) if n]) + ")")
        if about:
            parts.append(f"({about})")
        return " and ".join(parts) or "*"

    def pick(self, person):
        if person:
            found = threads(self.query(person, base="folder:INBOX"), 1)
            return found[0] if found else None
        return self.thread

    def tool_unread_mail(self, call_id):
        if time.time() - self.status().get("at", 0) < 15:
            return self.unread()
        waiter = {"call": call_id}
        self.waiters.append(waiter)
        GLib.timeout_add_seconds(20, self.unwait, waiter, False)
        self.sync()

    def tool_read_mail(self, call_id, about="", **args):
        person = args.get("from", "")
        found = threads(self.query(person, about) if person or about else "folder:INBOX and tag:unread", 1)
        if not found:
            return f"I couldn't find an email from {person}" if person else f"I couldn't find an email about {about}" if about else "No unread email"
        unread = "unread" in found[0]["tags"]
        if not self.open(found[0]):
            return "I couldn't open that email"
        messages = self.thread["messages"]
        m = next((m for m in messages if "unread" in m["tags"]), messages[-1]) if unread else messages[-1]
        path = located(m)
        name = parseaddr(m["headers"].get("From", ""))
        text = fold(parse(path)[1])[0] if path else ""
        return f"From {name[0] or name[1]}, {spoken(m['timestamp'])}, about {found[0]['subject']}: {text[:600]}"

    def tool_search_mail(self, call_id, words):
        self.search_entry.set_text(words)
        self.show("search")
        found = self.search()
        if not found:
            return f"I couldn't find any email about {words}"
        return f"{len(found)} found. Newest: " + listed([f"{who(t)} about {t['subject']}, {spoken(t['timestamp'])}" for t in found[:3]]) + "."

    def tool_send_mail(self, call_id, to, text, subject=""):
        found = match(to, self.people())
        if not found:
            return f"I couldn't find an email address for {to}"
        if len(found) > 1:
            return "Did you mean " + " or ".join(f"{n or a} ({a})" for n, a in found[:4]) + "?"
        name, address = found[0]
        self.origin = "list"
        self.send({"to": found, "subject": subject, "body": text, "reply": None})
        return f"Sending to {name or address} ({address}): {text}"

    def tool_reply_mail(self, call_id, text, all=False, **args):
        person = args.get("from", "")
        thread = threads(self.query(person), 1) if person else [self.thread] if self.thread else []
        if not thread:
            return f"I couldn't find an email from {person}" if person else "Which email should I reply to? Say who it's from"
        if not self.open(thread[0], self.origin):
            return "I couldn't open that email"
        draft = self.reply(bool(all))
        draft["body"] = text
        self.send(draft)
        return f"Replying to {listed([n or a for n, a in draft['to']])}: {text}"

    def alfred_remove(self, folder, person):
        thread = self.pick(person)
        if not thread:
            return f"I couldn't find an email from {person} in your inbox" if person else "Which email? Say who it's from"
        if not self.remove(thread, folder):
            return "That email isn't in your inbox"
        return f"{'Archived' if folder == 'Archive' else 'Deleted'} {who(thread)}'s email about {thread['subject']}. Say undo to bring it back."

    def tool_archive_mail(self, call_id, **args):
        return self.alfred_remove("Archive", args.get("from", ""))

    def tool_delete_mail(self, call_id, **args):
        return self.alfred_remove("Trash", args.get("from", ""))

    def tool_undo_mail(self, call_id):
        if self.held:
            self.unsend()
            return "Stopped, it wasn't sent"
        if self.strip_expire:
            self.undo()
            return "Done, it's back"
        if self.moved:
            self.restore()
            return "It's back in your inbox"
        return "There's nothing to undo"

    def tool_remove_mail_account(self, call_id):
        return f"Removed {self.remove_account()} from the phone. Your mail stays on it. Say undo to bring the account back."

    def tool_mail_status(self, call_id):
        if not CONF:
            return "Mail isn't set up"
        s = self.status()
        if s.get("auth"):
            return f"Mail can't sign in to {CONF['imap']}: the app password was refused"
        if self.outbox():
            return f"An email couldn't be sent: {self.send_error or 'the server refused it'}. Mail tries it again each time it checks for mail"
        if s and not s.get("ok"):
            return f"Mail couldn't reach {CONF['imap']} at {datetime.fromtimestamp(s['at']):%H:%M}: {s.get('error') or 'no connection'}"
        return f"Mail is set up for {CONF['email']}" + (f" and checked at {datetime.fromtimestamp(s['at']):%H:%M}" if s else " and hasn't checked yet")

    def tool_set_up_mail(self, call_id, provider="", email=""):
        if "outlook" in provider.casefold() or "hotmail" in provider.casefold() or "microsoft" in provider.casefold():
            return OUTLOOK
        preset = next((n for n in PRESETS if n.casefold() == provider.casefold().strip()), "Other" if provider else None)
        if not preset:
            self.show("setup")
            return "Choose Gmail, Fastmail, iCloud or another server on the phone"
        self.form(preset, email)
        return f"Type your {'' if preset == 'Other' else preset + ' '}app password on the phone{', and the server names' if preset == 'Other' else ''}, then tap Sign in"


Mail().run(sys.argv)
