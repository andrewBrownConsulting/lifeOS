import difflib
import json
import os
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, datetime
from pathlib import Path

from phoneos import U, App, call_tool, log, open_app
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango

CONFIG = Path.home() / ".config/phoneos/matrix.json"
CACHE = Path.home() / ".cache/phoneos/texts"
HIDDEN = CACHE / "hidden.json"
BAR = Path.home() / ".cache/phoneos/bar/Texts"
PICTURES = Path.home() / "Pictures"
BRIDGE = "http://127.0.0.1:29318/_matrix/provision"
FILTER = urllib.parse.quote(json.dumps({"presence": {"not_types": ["*"]}}))
BOTS = ("@conduit", "@whatsappbot")
KINDS = {"m.image": "Photo", "m.audio": "Voice message", "m.video": "Video", "m.file": "File", "m.location": "Location"}
FINE = ("", "CONNECTED", "CONNECTING", "BACKFILLING")
UNDO_S, HOLD_S, CHECK_S, GAP_MS = 6, 5, 60, 900000
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {12 * U}px; }}
.side {{ color: #9a9aa8; font-size: {12 * U}px; margin: 0 {24 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {8 * U}px {12 * U}px; min-height: {44 * U}px; margin-bottom: {2 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.name {{ color: #ffffff; font-size: {17 * U}px; }}
.name.unread {{ font-weight: 700; }}
.when, .preview {{ color: #9a9aa8; font-size: {13 * U}px; }}
.when.unread {{ color: #3b82f6; font-weight: 700; }}
.bad, .sub.bad {{ color: #f87171; }}
.count {{ background: #3b82f6; color: #ffffff; font-size: {12 * U}px; font-weight: 700; border-radius: 999px; min-width: {20 * U}px; min-height: {20 * U}px; padding: 0 {6 * U}px; margin-left: {8 * U}px; }}
.empty {{ color: #7a7a8c; font-size: {15 * U}px; margin-top: {80 * U}px; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
.title {{ font-size: {20 * U}px; font-weight: 700; margin: {12 * U}px {24 * U}px 0; }}
.sub {{ color: #66667a; font-size: {12 * U}px; margin: {2 * U}px {24 * U}px {8 * U}px; }}
.bubble {{ border-radius: {16 * U}px; padding: {8 * U}px {12 * U}px; font-size: {16 * U}px; margin: {4 * U}px {24 * U}px; }}
.mine {{ background: #3b82f6; color: #ffffff; border-bottom-right-radius: {4 * U}px; }}
.theirs {{ background: #1c1c26; color: #e8e8f0; border-bottom-left-radius: {4 * U}px; }}
.chip {{ color: #9a9aa8; font-size: {13 * U}px; }}
.mine.chip {{ color: #dbe8ff; }}
.sending {{ opacity: 0.6; }}
.failed {{ border: {U}px solid #f87171; }}
.notsent {{ color: #f87171; font-size: {12 * U}px; margin: 0 {24 * U}px {4 * U}px; }}
.who {{ color: #b4b4c4; font-size: {12 * U}px; margin: {8 * U}px {36 * U}px 0; }}
.divider {{ color: #7a7a8c; font-size: {12 * U}px; margin: {12 * U}px 0 {4 * U}px; }}
.thumb {{ border-radius: {8 * U}px; background: #1c1c26; margin-right: {12 * U}px; }}
.photo {{ border-radius: {16 * U}px; margin: {4 * U}px {24 * U}px; background: #1c1c26; }}
entry {{ background: #1c1c26; color: #ffffff; border: {U}px solid #2a2a38; border-radius: 999px; min-height: {48 * U}px; padding: 0 {16 * U}px; margin: {8 * U}px {24 * U}px {12 * U}px; font-size: {16 * U}px; caret-color: #3b82f6; }}
.code {{ background: #1c1c26; border-radius: {16 * U}px; padding: {16 * U}px; margin: {16 * U}px {24 * U}px {8 * U}px; font-size: {28 * U}px; font-weight: 700; letter-spacing: 0.1em; font-feature-settings: "tnum"; }}
.note {{ color: #9a9aa8; font-size: {13 * U}px; margin: {4 * U}px {24 * U}px; }}
.card {{ background: #1c1c26; border-radius: {16 * U}px; padding: {16 * U}px; margin: {8 * U}px {24 * U}px; }}
.big {{ font-size: {20 * U}px; }}
.ok {{ color: #4ade80; font-size: {13 * U}px; }}
"""


def load():
    try:
        return json.loads(CONFIG.read_text())
    except (OSError, ValueError):
        return None


CONF = load()
ME = CONF and CONF["user_id"]


def q(text):
    return urllib.parse.quote(text, safe="")


def api(method, path, body=None, raw=False, timeout=60, kind="application/json"):
    url = f"{BRIDGE}{path}{'&' if '?' in path else '?'}user_id={q(ME)}" if path.startswith("/v3") else CONF["homeserver"] + path
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Authorization": f"Bearer {CONF['access_token']}", "Content-Type": kind}, method=method)
    try:
        data = urllib.request.urlopen(request, timeout=timeout).read()
    except urllib.error.HTTPError as e:
        try:
            message = json.loads(e.read()).get("error")
        except ValueError:
            message = None
        raise RuntimeError(message or e.reason) from None
    return data if raw else json.loads(data)


def background(work, done):
    def run():
        try:
            result = work()
        except Exception as e:
            result = e
        GLib.idle_add(lambda: done(result) and False)

    threading.Thread(target=run, daemon=True).start()


def when(ms, full=False):
    moment = datetime.fromtimestamp(ms / 1000)
    days = (date.today() - moment.date()).days
    day = "Today" if days == 0 else "Yesterday" if days == 1 else f"{moment:%a}" if days < 7 else f"{moment.day} {moment:%b}"
    return f"{day} {moment:%H:%M}" if full else moment.strftime("%H:%M") if days == 0 else day


def label(text="", *classes, **props):
    return Gtk.Label(**{"label": text, "xalign": 0, "css_classes": [c for c in classes if c], "ellipsize": Pango.EllipsizeMode.END, **props})


def human(uid):
    return uid != ME and uid.split(":")[0] not in BOTS


def summary(event):
    content = event["content"]
    return content.get("body", "") if content.get("msgtype") in ("m.text", "m.notice", "m.emote") else KINDS.get(content.get("msgtype"), "Message")


def pictures():
    return sorted((p for p in PICTURES.glob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png")), key=lambda p: p.stat().st_mtime, reverse=True)


def dial(text):
    return re.fullmatch(r"\+?[\d\s()-]{6,}", text.strip()) and "+" + re.sub(r"\D", "", text)


def match(want, named):
    want = want.casefold().strip()
    if want in named:
        return [named[want]]
    return [v for n, v in named.items() if want in re.findall(r"\w+", n)] or [named[n] for n in difflib.get_close_matches(want, named, n=3, cutoff=0.6)]


class Texts(App):
    name = "Texts"
    css = CSS

    def build(self):
        CACHE.mkdir(parents=True, exist_ok=True)
        try:
            self.hidden = json.loads(HIDDEN.read_text())
        except (OSError, ValueError):
            self.hidden = {}
        self.rooms, self.room, self.drawn, self.ready, self.offline, self.bridge = {}, None, None, False, False, None
        self.items, self.at, self.lists, self.scrolls = {"list": [], "new": [], "send": [], "photos": []}, {"list": None, "new": None, "send": None, "photos": None}, {}, {}
        self.hid, self.undo_timer, self.contacts, self.linking, self.barred, self.queued, self.problem = None, 0, [], None, None, [], ""
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        self.side = label("", "side", hexpand=True, xalign=1)
        top = Gtk.Box()
        top.append(label("Texts", "heading"))
        top.append(self.side)
        self.empty = Gtk.Label(label="No conversations yet" if CONF else "Not set up", css_classes=["empty"], visible=False)
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.unhide())
        self.pages.add_named(self.page("list", top, self.empty, None, self.undo), "list")

        self.to = Gtk.Entry(placeholder_text="Name or number")
        self.to.connect("changed", lambda _: self.fill_new())
        self.to.connect("activate", lambda _: self.items["new"] and self.items["new"][0][2]())
        self.pages.add_named(self.page("new", label("New message", "heading"), self.to, None), "new")

        self.title = label("", "title")
        self.sub = label("", "sub")
        self.bubbles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.END, vexpand=True)
        self.messages = Gtk.ScrolledWindow(child=self.bubbles, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.messages.get_vadjustment().connect("changed", lambda adj: GLib.idle_add(lambda: adj.set_value(adj.get_upper())))
        self.entry = Gtk.Entry(placeholder_text="Message")
        self.entry.connect("activate", lambda _: self.typed())
        self.pages.add_named(self.column(self.title, self.sub, self.messages, self.entry), "thread")
        self.pages.add_named(self.page("send", label("Send a photo", "heading"), None), "send")
        self.pages.add_named(self.page("photos", label("Photos", "heading"), None), "photos")

        self.number = Gtk.Entry(placeholder_text="Phone number, +44…", input_purpose=Gtk.InputPurpose.PHONE)
        self.number.connect("activate", lambda _: self.link(self.number.get_text()))
        self.code = Gtk.Label(css_classes=["code"], visible=False)
        self.link_note = label("", "note", wrap=True, ellipsize=Pango.EllipsizeMode.NONE)
        self.pages.add_named(self.column(label("Link WhatsApp", "heading"), self.number, self.code, self.link_note), "link")

        self.account = label("", "big")
        self.account_state = label("", "ok")
        card = self.column(self.account, self.account_state)
        card.add_css_class("card")
        self.pages.add_named(self.column(label("WhatsApp", "heading"), card), "account")

        self.pages.set_visible_child_name("list")
        if CONF:
            threading.Thread(target=self.syncing, daemon=True).start()
            GLib.timeout_add_seconds(CHECK_S, self.check)
            self.check()
        self.refresh()
        return self.pages

    def column(self, *widgets):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in widgets:
            box.append(widget)
        return box

    def page(self, name, *widgets):
        self.lists[name] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[name].connect("row-activated", lambda _, row: self.choose(name, row.get_index()))
        self.scrolls[name] = Gtk.ScrolledWindow(child=self.lists[name], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        return self.column(*(w or self.scrolls[name] for w in widgets))

    def syncing(self):
        since = ""
        while True:
            try:
                data = api("GET", f"/_matrix/client/v3/sync?timeout=30000&filter={FILTER}" + (f"&since={since}" if since else ""), timeout=60)
                since = data["next_batch"]
                GLib.idle_add(self.synced, data)
            except Exception as e:
                log(f"sync failed {e}")
                GLib.idle_add(self.synced, None)
                time.sleep(5)

    def synced(self, data):
        if self.offline and data is not None:
            self.check()
        self.offline = data is None
        rooms = (data or {}).get("rooms", {})
        for rid in rooms.get("invite", {}):
            background(lambda rid=rid: api("POST", f"/_matrix/client/v3/join/{q(rid)}", {}), lambda _: None)
        for rid in rooms.get("leave", {}):
            self.rooms.pop(rid, None)
        for rid, joined in rooms.get("join", {}).items():
            room = self.get(rid)
            for event in joined.get("state", {}).get("events", []) + joined.get("timeline", {}).get("events", []):
                self.fold(room, event)
            room["unread"] = joined.get("unread_notifications", {}).get("notification_count", room["unread"])
        if data is not None and not self.ready:
            self.ready = True
            log(f"synced {len(self.rooms)} rooms")
        self.refresh()
        queued, self.queued = self.queued, []
        for call in queued:
            self.called(call)
        return False

    def get(self, rid):
        return self.rooms.setdefault(rid, {"id": rid, "name": "", "members": {}, "events": [], "ids": set(), "unread": 0, "pending": [], "v": 0, "read": None})

    def fold(self, room, event):
        kind, content = event.get("type"), event.get("content", {})
        if kind == "m.room.name":
            room["name"] = content.get("name", "")
        elif kind == "m.room.member":
            if content.get("membership") == "join":
                room["members"][event["state_key"]] = content.get("displayname") or event["state_key"][1:].split(":")[0]
            else:
                room["members"].pop(event["state_key"], None)
        elif kind == "m.room.redaction":
            room["events"] = [e for e in room["events"] if e["event_id"] != event.get("redacts", content.get("redacts"))]
        elif kind == "m.room.message" and content.get("msgtype") and event["event_id"] not in room["ids"]:
            relation = content.get("m.relates_to", {})
            if relation.get("rel_type") == "m.replace":
                for old in room["events"]:
                    if old["event_id"] == relation.get("event_id"):
                        old["content"] = content.get("m.new_content", content)
            else:
                room["ids"].add(event["event_id"])
                room["events"].append(event)
                room["events"].sort(key=lambda e: e["origin_server_ts"])
        else:
            return
        room["v"] += 1

    def named(self, room):
        return room["name"] or ", ".join(n for u, n in room["members"].items() if human(u)) or "Empty"

    def last(self, room):
        return room["events"][-1]["origin_server_ts"] if room["events"] else 0

    def conversations(self, everything=False):
        rooms = [r for r in self.rooms.values() if any(map(human, r["members"])) and (everything or self.last(r) > self.hidden.get(r["id"], -1))]
        return sorted(rooms, key=self.last, reverse=True)

    def linked(self):
        return self.bridge and self.bridge != "down" and (self.bridge.get("logins") or [None])[0]

    def status(self):
        if not CONF:
            return "Not set up"
        if self.offline or self.bridge == "down":
            return "Offline"
        if not self.bridge:
            return ""
        login = self.linked()
        state = login and login.get("state", {}).get("state_event", "")
        return "Not linked" if not login else "" if state in FINE else "Signed out" if state in ("BAD_CREDENTIALS", "LOGGED_OUT") else "Offline"

    def alarm(self):
        return "" if self.status() == "Not linked" else self.status()

    def check(self):
        def done(result):
            self.bridge = "down" if isinstance(result, Exception) else result
            self.refresh()

        background(lambda: api("GET", "/v3/whoami", timeout=10), done)
        return True

    def refresh(self):
        page, rooms, status = self.pages.get_visible_child_name(), self.conversations(), self.status()
        for room in self.rooms.values():
            room["pending"] = [p for p in room["pending"] if p.get("event_id") not in room["ids"]]
        if page == "list":
            self.fill("list", ["new", *rooms, "account"] if CONF else [])
            self.empty.set_visible(not rooms)
        if page == "thread" and self.room:
            self.draw()
            if self.win and self.win.is_active():
                self.seen(self.room)
        if page == "account":
            login = self.linked()
            self.account.set_label(login.get("name") or login.get("id", "") if login else "Not linked")
            self.account_state.set_label(status or "Connected")
            self.account_state.set_css_classes(["bad" if status else "ok"])
        self.side.set_label(status or "WhatsApp")
        self.side.set_css_classes(["side", "bad" if status in ("Offline", "Signed out", "Not set up") else ""])
        unread = [r for r in rooms if r["unread"]]
        failed = any(p["state"] == "failed" for r in self.rooms.values() for p in r["pending"])
        mark = "!" if failed or status in ("Offline", "Signed out") else str(sum(r["unread"] for r in unread)) if unread else ""
        if mark != self.barred:
            BAR.parent.mkdir(parents=True, exist_ok=True)
            BAR.write_text(mark)
            self.barred = mark
        who = ", ".join(f"{self.named(r)} ({r['unread']})" if r["unread"] > 1 else self.named(r) for r in unread)
        self.state_text(f"Texts: {sum(r['unread'] for r in unread)} unread, from {who}" if unread else "Texts: nothing unread")
        self.context("Andy's conversations in Texts: " + ", ".join(self.named(r) for r in rooms[:30]) + ".")
        self.hints()

    def fill(self, page, items):
        keep = self.items[page][self.at[page]] if self.at[page] is not None and self.at[page] < len(self.items[page]) else None
        keep = keep["id"] if isinstance(keep, dict) else keep
        self.items[page], self.at[page] = items, None
        self.lists[page].remove_all()
        for item in items:
            self.lists[page].append(self.row(item))
        ids = [i["id"] if isinstance(i, dict) else i for i in items]
        if keep in ids:
            self.highlight(page, ids.index(keep))

    def row(self, item):
        if isinstance(item, tuple):
            box = self.column(label(item[0], "name"))
            if item[1]:
                box.append(label(item[1], "preview"))
            if len(item) < 4:
                return box
            picture = Gtk.Image(pixel_size=int(64 * U), css_classes=["thumb"])
            self.thumb(picture, item[3])
            line = Gtk.Box()
            line.append(picture)
            box.set_valign(Gtk.Align.CENTER)
            line.append(box)
            return line
        if item == "new":
            return label("+ New message", "name")
        if item == "account":
            login = self.linked()
            return label(f"WhatsApp · {login.get('name', '')}" if login else "Link WhatsApp", "name")
        unread = "unread" if item["unread"] else ""
        top = Gtk.Box()
        top.append(label(self.named(item), "name", unread, hexpand=True))
        top.append(label(when(self.last(item)) if item["events"] else "", "when", unread))
        bottom = Gtk.Box()
        failed = any(p["state"] == "failed" for p in item["pending"])
        last = item["events"][-1] if item["events"] else None
        text = "! Not sent" if failed else (("You: " if last["sender"] == ME else "") + summary(last)) if last else ""
        bottom.append(label(text, "preview", "bad" if failed else "", hexpand=True))
        if item["unread"]:
            bottom.append(Gtk.Label(label=str(item["unread"]), css_classes=["count"]))
        return self.column(top, bottom)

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

    def choose(self, page, at):
        item = self.items[page][at]
        if page in ("new", "send", "photos"):
            return item[2]()
        if item == "new":
            self.show("new")
            self.to.set_text("")
            self.fill_new()
            self.type(self.to)
            if self.linked():
                background(lambda: api("GET", "/v3/contacts").get("contacts") or [], lambda r: isinstance(r, list) and setattr(self, "contacts", r) or self.fill_new())
        elif item == "account":
            self.show("account" if self.live() else "link")
        else:
            self.open(item)

    def fill_new(self):
        want = self.to.get_text().strip().casefold()
        self.problem = ""
        items = [(f"Message {dial(want)}", "", lambda: self.start(dial(want))) if self.linked() else ("Link WhatsApp", f"To message {dial(want)}", lambda: self.show("link"))] if dial(want) else []
        items += [(self.named(r), "", lambda r=r: self.open(r, True)) for r in self.conversations(True) if want in self.named(r).casefold()]
        items += [(c.get("name") or c.get("id", ""), ", ".join(c.get("identifiers", [])), lambda c=c: self.start(c["id"])) for c in self.contacts if want in (c.get("name") or "").casefold()]
        self.fill("new", items[:50])
        self.hints()

    def start(self, identifier, then=None):
        def done(result):
            if isinstance(result, Exception) or not result.get("dm_room_mxid"):
                log(f"create dm failed {result}")
                self.problem = "" if then else "Not found"
                return then(None) if then else self.hints()
            room = self.get(result["dm_room_mxid"])
            self.open(room, not then)
            then and then(room)

        background(lambda: api("POST", f"/v3/create_dm/{q(identifier)}", {}), done)

    def show(self, page):
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name(page)
        self.refresh()

    def type(self, entry):
        entry.grab_focus()
        self.keyboard(True)

    def open(self, room, keyboard=False, then=None):
        self.room, self.drawn = room, None
        self.title.set_label(self.named(room))
        self.entry.set_text("")
        self.show("thread")
        if keyboard:
            self.type(self.entry)

        def got(result):
            if isinstance(result, Exception):
                log(f"history failed {result}")
            else:
                for event in reversed(result.get("chunk", [])):
                    "state_key" in event or self.fold(room, event)
                self.refresh()
            then and then()

        background(lambda: api("GET", f"/_matrix/client/v3/rooms/{q(room['id'])}/messages?dir=b&limit=50"), got)

    def draw(self):
        room = self.room
        status = self.status()
        self.sub.set_label(status or ("WhatsApp" if self.linked() else f"{len(room['members'])} people" if len(room["members"]) > 2 else "Texts"))
        self.sub.set_css_classes(["sub", "bad" if status in ("Offline", "Signed out") else ""])
        if self.drawn == (room["id"], room["v"]):
            return
        self.drawn = (room["id"], room["v"])
        while child := self.bubbles.get_first_child():
            self.bubbles.remove(child)
        group, before, sender = sum(map(human, room["members"])) > 1, 0, None
        for event in room["events"] + [{"sender": ME, "origin_server_ts": time.time() * 1000, "content": p["content"], "pending": p} for p in room["pending"]]:
            ts = event["origin_server_ts"]
            if ts - before > GAP_MS:
                self.bubbles.append(Gtk.Label(label=when(ts, True), css_classes=["divider"]))
                sender = None
            mine = event["sender"] == ME
            if group and not mine and event["sender"] != sender:
                self.bubbles.append(label(room["members"].get(event["sender"], event["sender"]), "who"))
            before, sender = ts, event["sender"]
            self.bubble(event, mine)

    def bubble(self, event, mine):
        content, state = event["content"], event.get("pending", {}).get("state", "")
        side = Gtk.Align.END if mine else Gtk.Align.START
        if content.get("msgtype") == "m.image" and content.get("url", "").startswith("mxc://"):
            info = content.get("info", {})
            picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, halign=side, css_classes=["photo"], overflow=Gtk.Overflow.HIDDEN)
            picture.set_size_request(int(200 * U), int(200 * U * info.get("h", 3) / max(info.get("w", 4), 1)))
            click = Gtk.GestureClick()
            click.connect("released", lambda *_: self.view(event))
            picture.add_controller(click)
            self.bubbles.append(picture)
            return self.image(picture, content["url"][6:])
        text = summary(event)
        chip = content.get("msgtype") not in ("m.text", "m.notice", "m.emote")
        self.bubbles.append(Gtk.Label(label=f"[{text}]" if chip else text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, max_width_chars=26 if mine else 30, halign=side,
                                      css_classes=["bubble", "mine" if mine else "theirs", "chip" if chip else "", "sending" if state in ("held", "sending") else "", state]))
        if state == "failed":
            self.bubbles.append(Gtk.Label(label="Not sent", halign=side, css_classes=["notsent"]))

    def image(self, picture, media):
        path = CACHE / (media.replace("/", "_") + ".img")
        if path.exists():
            try:
                texture = Gdk.Texture.new_from_filename(str(path))
                return picture.set_paintable(texture) if isinstance(picture, Gtk.Picture) else picture.set_from_paintable(texture)
            except GLib.Error as e:
                log(f"image unreadable {e}")
                return path.unlink(missing_ok=True)
        background(lambda: path.write_bytes(api("GET", f"/_matrix/client/v1/media/thumbnail/{media}?width=480&height=480&method=scale", raw=True)),
                   lambda r: log(f"image failed {r}") if isinstance(r, Exception) else self.image(picture, media))

    def thumb(self, picture, source):
        if isinstance(source, str):
            return self.image(picture, source)
        background(lambda: GdkPixbuf.Pixbuf.new_from_file_at_scale(str(source), 192, 192, True).apply_embedded_orientation(),
                   lambda pixbuf: isinstance(pixbuf, GdkPixbuf.Pixbuf) and picture.set_from_paintable(Gdk.MemoryTexture.new(pixbuf.get_width(), pixbuf.get_height(), Gdk.MemoryFormat.R8G8B8A8 if pixbuf.get_has_alpha() else Gdk.MemoryFormat.R8G8B8, pixbuf.read_pixel_bytes(), pixbuf.get_rowstride())))

    def photos(self, room):
        return [e for e in reversed(room["events"]) if e["content"].get("msgtype") == "m.image" and e["content"].get("url", "").startswith("mxc://")]

    def view(self, event, call_id=None):
        content, ts = event["content"], event["origin_server_ts"] / 1000
        path = PICTURES / f"Texts {datetime.fromtimestamp(ts):%Y-%m-%d %H.%M.%S}{'.png' if content.get('info', {}).get('mimetype') == 'image/png' else '.jpg'}"

        def fetch():
            if not path.exists():
                PICTURES.mkdir(exist_ok=True)
                tmp = path.with_name(f".{path.name}.part")
                tmp.write_bytes(api("GET", f"/_matrix/client/v1/media/download/{content['url'][6:]}", raw=True, timeout=120))
                os.utime(tmp, (ts, ts))
                tmp.replace(path)

        def done(result):
            log(f"photo {'failed ' + str(result) if isinstance(result, Exception) else 'saved ' + path.name}")
            if isinstance(result, Exception):
                self.problem = "Couldn't load the photo"
                self.hints()
            else:
                self.gallery(path)
            if call_id:
                self.answer(call_id, "I couldn't load the photo" if isinstance(result, Exception) else "Here's the photo; it's saved in Gallery")

        self.problem = "Loading photo"
        self.hints()
        background(fetch, done)

    def gallery(self, path, tries=10):
        self.problem = ""
        self.hints()
        try:
            call_tool("Gallery", "open_file", path=str(path), back="org.phoneos.Texts")
            open_app("org.phoneos.Gallery")
        except GLib.Error:
            open_app("org.phoneos.Gallery")
            if tries:
                GLib.timeout_add(1000, self.gallery, path, tries - 1)
        return False

    def fill_send(self):
        self.fill("send", [(f"{datetime.fromtimestamp(p.stat().st_mtime):%-d %b %H:%M}", "", lambda p=p: self.send_photo(self.room, p), p) for p in pictures()[:20]] or [("No pictures yet", "", lambda: None)])
        if self.items["send"]:
            self.highlight("send", 0)

    def fill_photos(self):
        self.fill("photos", [("+ Send a photo", "", lambda: self.show("send") or self.fill_send())] + [(when(e["origin_server_ts"], True), "You" if e["sender"] == ME else self.room["members"].get(e["sender"], ""), lambda e=e: self.view(e), e["content"]["url"][6:]) for e in self.photos(self.room)])
        if self.items["photos"]:
            self.highlight("photos", 0)

    def send_photo(self, room, path, held=False):
        found = GdkPixbuf.Pixbuf.get_file_info(str(path))
        kind, w, h = (found[0].get_mime_types()[0], found[1], found[2]) if found and found[0] else ("image/jpeg", 0, 0)
        content = {"msgtype": "m.image", "body": path.name, "info": {"mimetype": kind, "size": path.stat().st_size, "w": w, "h": h}}
        self.send(room, path.name, held, content, path)
        self.show("thread")

    def seen(self, room):
        if room["events"] and room["read"] != room["events"][-1]["event_id"]:
            eid = room["read"] = room["events"][-1]["event_id"]
            room["unread"] = 0
            background(lambda: api("POST", f"/_matrix/client/v3/rooms/{q(room['id'])}/read_markers", {"m.fully_read": eid, "m.read": eid}), lambda _: None)

    def typed(self):
        text = self.entry.get_text().strip()
        if text and self.room:
            self.entry.set_text("")
            self.send(self.room, text)

    def send(self, room, text, held=False, content=None, file=None):
        item = {"txn": uuid.uuid4().hex, "body": text, "state": "held", "content": content or {"msgtype": "m.text", "body": text}, "file": file}
        room["pending"].append(item)
        room["v"] += 1
        item["left"] = HOLD_S
        item["timer"] = GLib.timeout_add(1000, self.wait, room, item) if held else self.post(room, item)
        self.refresh()

    def wait(self, room, item):
        item["left"] = HOLD_S if self.summoned() else item["left"] - 1
        return item["left"] > 0 or self.post(room, item)

    def summoned(self):
        try:
            return bool(self.get_dbus_connection().call_sync("org.phoneos.Alfred", "/org/phoneos/Alfred", "org.gtk.Actions", "Describe", GLib.Variant("(s)", ("summon-state",)), None, 0, 500, None).unpack()[0][2][0])
        except GLib.Error:
            return False

    def cancel(self, room, item):
        GLib.source_remove(item["timer"])
        room["pending"].remove(item)
        room["v"] += 1
        self.refresh()

    def post(self, room, item):
        item["state"], item["timer"] = "sending", 0

        def done(result):
            item["state"] = "failed" if isinstance(result, Exception) else "sent"
            item["event_id"] = None if isinstance(result, Exception) else result.get("event_id")
            log(f"send {item['state']} {result}")
            room["v"] += 1
            self.refresh()

        def work():
            content = item["content"]
            if item["file"]:
                uri = api("POST", f"/_matrix/media/v3/upload?filename={q(item['file'].name)}", item["file"].read_bytes(), timeout=300, kind=content["info"]["mimetype"])["content_uri"]
                content = {**content, "url": uri}
            return api("PUT", f"/_matrix/client/v3/rooms/{q(room['id'])}/send/m.room.message/{item['txn']}", content)

        background(work, done)
        room["v"] += 1
        self.refresh()
        return 0

    def held(self):
        return self.room and next((p for p in self.room["pending"] if p["state"] == "held"), None)

    def failed(self):
        return self.room and self.room["pending"] and self.room["pending"][-1]["state"] == "failed" and self.room["pending"][-1]

    def neighbour(self, step):
        rooms = self.conversations()
        at = next((i for i, r in enumerate(rooms) if r is self.room), None)
        return rooms[at + step] if at is not None and 0 <= at + step < len(rooms) else None

    def hide(self, room):
        self.hidden[room["id"]] = self.last(room)
        HIDDEN.write_text(json.dumps(self.hidden))
        self.hid = room
        self.undo.set_label(f"Hid “{self.named(room)}”  ·  Pad › to undo")
        self.undo.set_visible(True)
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.undo_timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        at = self.at["list"]
        self.refresh()
        self.highlight("list", min(at, len(self.items["list"]) - 1))

    def unhide(self):
        if self.hid:
            self.hidden.pop(self.hid["id"], None)
            HIDDEN.write_text(json.dumps(self.hidden))
            room = self.hid
            self.forget()
            self.at["list"] = None
            self.refresh()
            self.highlight("list", self.items["list"].index(room))

    def forget(self):
        self.hid, self.undo_timer = None, 0
        self.undo.set_visible(False)
        self.hints()
        return False

    def link(self, number, call_id=None):
        number = dial(number) or number.strip()
        self.show("link")
        self.number.set_text(number)
        self.code.set_visible(False)
        self.link_note.set_label("Asking WhatsApp for a code…")
        attempt = self.linking = {"phone": number, "call": call_id, "error": ""}
        log(f"link start {number}")

        def flow():
            start = api("POST", "/v3/login/start/phone", {})
            step = api("POST", f"/v3/login/step/{start['login_id']}/{start['step_id']}/user_input", {"phone_number": number})
            code = step.get("display_and_wait", {}).get("data")
            if not code:
                raise RuntimeError(step.get("instructions") or "WhatsApp gave no code")
            GLib.idle_add(self.coded, attempt, code)
            return api("POST", f"/v3/login/step/{start['login_id']}/{step['step_id']}/display_and_wait", {}, timeout=600)

        background(flow, lambda result: self.linked_up(attempt, result))
        self.hints()

    def coded(self, attempt, code):
        if attempt is self.linking:
            attempt["code"] = code
            self.code.set_label(code)
            self.code.set_visible(True)
            self.link_note.set_label("On your other phone: WhatsApp › Linked devices › Link with phone number")
            if attempt.get("call"):
                self.answer(attempt.pop("call"), "Your WhatsApp code is " + ", ".join(" ".join(part) for part in code.split("-")))
            self.hints()

    def linked_up(self, attempt, result):
        log(f"link result {result}")
        if attempt is not self.linking:
            return
        if isinstance(result, Exception) or result.get("type") != "complete":
            attempt["error"] = str(result) if isinstance(result, Exception) else "Linking stopped"
            self.code.set_visible(False)
            self.link_note.set_label(f"Couldn't link: {attempt['error']}")
            if attempt.get("call"):
                self.answer(attempt.pop("call"), f"I couldn't link WhatsApp: {attempt['error']}")
        else:
            self.linking = None
            self.show("list")
        self.check()
        self.hints()

    def unlink(self):
        if login := self.linked():
            background(lambda: api("POST", f"/v3/logout/{q(login['id'])}", {}), lambda result: log(f"unlink {result}") or self.check())

    def live(self):
        return self.linked() and self.status() != "Signed out"

    def scroll(self, pixels):
        adj = self.messages.get_vadjustment()
        adj.set_value(min(max(adj.get_value() + pixels, 0), adj.get_upper() - adj.get_page_size()))

    def hints(self):
        page, status = self.pages.get_visible_child_name(), self.status()
        if page == "thread":
            held, failed = self.held(), self.failed()
            sending = any(p["state"] == "sending" for p in self.room["pending"])
            return self.hint(tap="view-refresh-symbolic" if failed else "input-keyboard-symbolic", down="image-x-generic-symbolic", wheel="1",
                             left="go-previous-symbolic" if self.neighbour(-1) else "", right="edit-undo-symbolic" if held else "go-next-symbolic" if self.neighbour(1) else "",
                             label="Sending" if held else "Not sent" if failed else self.problem or self.alarm(), **{"class": "loading" if sending or held or self.problem == "Loading photo" else ""})
        if page == "link":
            attempt = self.linking or {}
            waiting = attempt and not attempt["error"]
            return self.hint(tap="view-refresh-symbolic" if attempt else "input-keyboard-symbolic", down="input-keyboard-symbolic",
                             label="Link failed" if attempt.get("error") else "Waiting" if waiting else "", **{"class": "loading" if waiting else ""})
        if page == "account":
            linked = self.linked()
            return self.hint(tap="view-refresh-symbolic" if self.live() else "phone-symbolic", hold="user-trash-symbolic" if linked else "", confirm="1" if linked else "", label=status)
        item = self.items[page][self.at[page]] if self.at[page] is not None and self.at[page] < len(self.items[page]) else None
        if page == "new":
            return self.hint(navigate="1", tap="mail-send-symbolic" if item else "input-keyboard-symbolic", down="input-keyboard-symbolic", label=self.problem)
        if page in ("send", "photos"):
            return self.hint(navigate="1", tap="mail-send-symbolic" if page == "send" or self.at[page] == 0 else "zoom-in-symbolic", label=self.problem, **{"class": "loading" if self.problem == "Loading photo" else ""})
        room = isinstance(item, dict)
        tap = "chat-message-new-symbolic" if item == "new" else "go-next-symbolic" if room else "phone-symbolic" if item else ""
        self.hint(navigate="1", tap=tap, left="user-trash-symbolic" if room else "", right="edit-undo-symbolic" if self.hid else "", label=self.alarm(), **{"class": "" if self.ready or not CONF else "loading"})

    def gesture(self, gesture):
        page, self.problem = self.pages.get_visible_child_name(), ""
        if page == "thread":
            if gesture == "back":
                room = self.room
                self.room = None
                self.show("list")
                if room in self.items["list"]:
                    self.highlight("list", self.items["list"].index(room))
            elif gesture == "tap" and self.failed():
                self.post(self.room, self.failed())
            elif gesture == "tap":
                self.type(self.entry)
            elif gesture == "down":
                self.show("photos")
                self.fill_photos()
            elif gesture == "right" and self.held():
                self.cancel(self.room, self.held())
            elif gesture in ("left", "right") and (room := self.neighbour(-1 if gesture == "left" else 1)):
                self.open(room)
            elif gesture in ("drag-up", "drag-down"):
                self.scroll(48 * U * (-1 if gesture == "drag-up" else 1))
            elif gesture.startswith("wheel-"):
                self.scroll(16 * U * min(int(gesture.split(":")[1]), 20) * (1 if gesture.startswith("wheel-next") else -1))
        elif page == "link":
            if gesture == "back":
                self.linking = None
                self.show("list")
            elif gesture == "tap" and self.linking:
                self.link(self.linking["phone"])
            elif gesture in ("tap", "down"):
                self.type(self.number)
        elif page == "account":
            if gesture == "back":
                self.show("list")
            elif gesture == "tap":
                self.check() if self.live() else self.show("link")
            elif gesture == "hold":
                self.unlink()
        elif gesture == "back":
            self.show("thread") if page in ("send", "photos") else self.show("list") if page == "new" else open_app("org.phoneos.Home")
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif gesture == "tap" and self.at[page] is not None:
            self.choose(page, self.at[page])
        elif page == "new" and gesture in ("tap", "down"):
            self.type(self.to)
        elif gesture == "left" and self.at[page] is not None and isinstance(self.items[page][self.at[page]], dict):
            self.hide(self.items[page][self.at[page]])
        elif gesture == "right" and self.hid and page == "list":
            self.unhide()

    def shown(self, active):
        if active and CONF:
            self.check()
        elif not active and self.win.get_focus():
            self.keyboard(False)

    def called(self, call):
        if not self.win:
            self.activate()
        if CONF and not self.ready and not self.offline:
            return self.queued.append(call)
        super().called(call) if CONF else self.answer(call["id"], "Texts isn't set up")

    def stale(self):
        return "Texts is offline, so this may be out of date. " if self.status() == "Offline" else ""

    def find(self, contact):
        return match(contact, {self.named(r).casefold(): r for r in self.conversations(True)})

    def pick(self, contact, wrote=False):
        rooms = self.find(contact) if contact else [r for r in self.conversations() if not wrote or r["events"] and r["events"][-1]["sender"] != ME][:1]
        if len(rooms) == 1:
            return rooms[0], None
        if rooms:
            return None, "Did you mean " + " or ".join(self.named(r) for r in rooms) + "?"
        return None, f"I couldn't find a conversation with {contact}" if contact else "Nobody's waiting for a reply; who should I send it to?" if wrote else "There are no conversations"

    def recite(self, room, count):
        return " ".join(f"{'You' if e['sender'] == ME else room['members'].get(e['sender'], 'Someone')}: {summary(e)}{'' if summary(e)[-1:] in '.!?' else '.'}" for e in room["events"][-count:]) or "No messages yet"

    def tool_unread_texts(self, call_id):
        unread = [r for r in self.conversations() if r["unread"]]
        if not unread:
            return self.stale() + "No unread texts"
        return self.stale() + " ".join(f"{self.named(r)}: " + " ".join(summary(e) for e in [e for e in r["events"] if e["sender"] != ME][-min(r["unread"], 3):]) for r in unread)

    def tool_read_texts(self, call_id, contact="", count=5):
        room, problem = self.pick(contact)
        if problem:
            return problem
        self.open(room, then=lambda: self.answer(call_id, f"{self.stale()}{self.named(room)}. {self.recite(room, max(int(count), 1))}"))

    def tool_send_text(self, call_id, text, contact=""):
        if contact and not self.find(contact):
            if dial(contact):
                return self.reach(call_id, dial(contact), contact, text)
            if self.linked():
                return background(lambda: api("GET", "/v3/contacts").get("contacts") or [], lambda found: self.met(call_id, found, contact, text))
        room, problem = self.pick(contact, True)
        if problem:
            return problem
        self.open(room)
        self.send(room, text, True)
        return f"Sending to {self.named(room)}: {text}"

    def reach(self, call_id, identifier, who, text):
        self.start(identifier, lambda room: self.answer(call_id, f"I couldn't start a chat with {who}") if not room else self.send(room, text, True) or self.answer(call_id, f"Sending to {who}: {text}"))

    def met(self, call_id, contacts, contact, text):
        self.contacts = contacts if isinstance(contacts, list) else self.contacts
        found = match(contact, {c["name"].casefold(): c for c in self.contacts if c.get("name")})
        if len(found) == 1:
            return self.reach(call_id, found[0]["id"], found[0]["name"], text)
        self.answer(call_id, "Did you mean " + " or ".join(c["name"] for c in found) + "?" if found else f"I couldn't find a conversation with {contact}")

    def tool_send_photo(self, call_id, contact=""):
        found = pictures()
        if not found:
            return "There are no pictures to send"
        room, problem = (self.room, None) if self.room and not contact else self.pick(contact, True)
        if problem:
            return problem
        self.open(room)
        self.send_photo(room, found[0], True)
        return f"Sending your latest picture to {self.named(room)}"

    def tool_show_photo(self, call_id, contact=""):
        room, problem = self.pick(contact) if contact else (self.room, None) if self.room else self.pick("")
        if problem:
            return problem
        self.open(room, then=lambda: self.view(self.photos(room)[0], call_id) if self.photos(room) else self.answer(call_id, f"There are no photos in the chat with {self.named(room)}"))

    def tool_cancel_text(self, call_id):
        held = [(r, p) for r in self.rooms.values() for p in r["pending"] if p["state"] == "held"]
        for room, item in held:
            self.cancel(room, item)
        return "Cancelled, it wasn't sent" if held else "There's nothing waiting to send"

    def tool_mark_texts_read(self, call_id, contact=""):
        room, problem = self.pick(contact) if contact else (None, None)
        if problem:
            return problem
        rooms = [room] if room else [r for r in self.conversations(True) if r["unread"]]
        for room in rooms:
            self.seen(room)
        self.refresh()
        return f"Marked {self.named(rooms[0])} as read" if len(rooms) == 1 else f"Marked {len(rooms)} conversations as read" if rooms else "Nothing to mark"

    def tool_whatsapp_status(self, call_id):
        status, login = self.status(), self.linked()
        if login and not status:
            return f"WhatsApp is linked as {login.get('name') or login.get('id')} and connected"
        return {"Not linked": "WhatsApp isn't linked", "Signed out": "WhatsApp is signed out; link it again", "Not set up": "Texts isn't set up"}.get(status, "Texts can't reach WhatsApp right now")

    def tool_link_whatsapp(self, call_id, phone=""):
        if not dial(phone):
            return "I need the WhatsApp phone number with its country code"
        self.link(phone, call_id)

    def tool_unlink_whatsapp(self, call_id):
        if not self.linked():
            return "WhatsApp isn't linked"
        self.show("account")
        return "Close this, then hold the Pad to unlink WhatsApp"


Texts().run(sys.argv)
