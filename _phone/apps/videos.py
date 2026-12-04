import json
import math
import os
import re
import select
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from collections import Counter
from contextlib import nullcontext
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import gi

os.environ.setdefault("GST_PLUGIN_FEATURE_RANK", "v4l2vp9dec:NONE,v4l2h264dec:NONE")
gi.require_version("Gst", "1.0")
gi.require_version("Graphene", "1.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GstPbutils", "1.0")
from phoneos import SPONSOR, U, App, background, clock, label, length, log, open_app, pause_others, sections
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Graphene, Gst, GstPbutils, Gtk, Pango

DATA = Path.home() / ".config/phoneos/videos.json"
CACHE = Path.home() / ".cache/phoneos/videos"
BAR = Path.home() / ".cache/phoneos/bar/Videos"
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
FORMAT = "bv*[height<=720][vcodec^=vp9]+ba[acodec=opus]/18"
SKIP = ("sponsor", "selfpromo", "interaction", "intro", "outro", "preview")
LINK = re.compile(r"(?:v=|youtu\.be/|shorts/|embed/|live/)([\w-]{11})")
SPEEDS = (1.0, 1.2, 1.5, 1.8, 2.0)
SLEEPS = (None, 15, 30, 60, "chapter", "end")
BACK_S, FORWARD_S, SAVE_S, FRESH_S, UNDO_S, DONE_S, LAND_S, NEW_S, KEEP_S = 15, 30, 5, 1800, 6, 30, 5, 7 * 86400, 5
LISTS = ("home", "channel", "search", "sheet")
OPTIONS = {"theatre": "view-fullscreen-symbolic", "chapter": "media-playback-start-symbolic", "segment": "media-playback-start-symbolic", "speed": "power-profile-performance-symbolic",
           "sleep": "night-light-symbolic", "audio": "audio-x-generic-symbolic", "replay": "media-playlist-repeat-symbolic", "queue": "bookmark-new-symbolic", "owner": "system-users-symbolic",
           "video": "media-playback-start-symbolic", "channel": "go-next-symbolic", "find": "system-search-symbolic", "undo": "edit-undo-symbolic", "unsubscribe": "user-trash-symbolic", "subscribe": "list-add-symbolic"}
CHUNK, MOST, FLOOR, AHEAD_S, BEHIND_S, PEEK_S = 10 << 20, 768 << 20, 1 << 30, 3600, 120, 3
LOCK = threading.Lock()
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {8 * U}px; }}
.heading.channel {{ font-size: {28 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px; }}
list > row {{ color: #ffffff; border-radius: {12 * U}px; padding: {9 * U}px {8 * U}px; min-height: {38 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.section {{ color: #7a7a8c; font-size: {12 * U}px; letter-spacing: 0.06em; margin: {12 * U}px {8 * U}px {4 * U}px; }}
.end {{ color: #66667a; font-size: {12 * U}px; min-height: {48 * U}px; }}
.name {{ font-size: {16 * U}px; }}
.bold {{ font-weight: 700; }}
.small {{ color: #9a9aa8; font-size: {12 * U}px; font-feature-settings: "tnum"; }}
.faded {{ opacity: 0.4; }}
.danger {{ color: #f87171; }}
.accent {{ color: #3b82f6; }}
.thumb {{ border-radius: {8 * U}px; background: #1c1c28; }}
.thumb progressbar trough, .thumb progressbar progress {{ min-height: {3 * U}px; border-radius: 0; border: none; }}
.thumb progressbar trough {{ background: none; }}
.thumb progressbar progress {{ background: #3b82f6; }}
.note {{ color: #9a9aa8; font-size: {15 * U}px; margin: {8 * U}px {24 * U}px; }}
entry {{ background: #1c1c26; color: #ffffff; border: none; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {16 * U}px {24 * U}px {8 * U}px; font-size: {18 * U}px; caret-color: #3b82f6; }}
.screen {{ background: #000000; }}
.veil {{ background: rgba(15, 15, 20, 0.6); }}
.big {{ font-size: {20 * U}px; font-weight: 700; }}
.second {{ color: #b4b4c4; font-size: {16 * U}px; }}
.muted {{ color: #9a9aa8; font-size: {13 * U}px; }}
.scrub {{ background: rgba(0, 0, 0, 0.5); border-radius: {16 * U}px; padding: {12 * U}px {20 * U}px; }}
.stime {{ font-size: {28 * U}px; font-weight: 700; font-feature-settings: "tnum"; }}
.title {{ font-size: {20 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px 0; }}
.owner {{ color: #b4b4c4; font-size: {16 * U}px; margin: {4 * U}px {24 * U}px {12 * U}px; }}
.bar {{ margin: 0 {24 * U}px; }}
.times {{ color: #9a9aa8; font-size: {12 * U}px; font-feature-settings: "tnum"; margin: {8 * U}px {24 * U}px 0; }}
.after {{ color: #9a9aa8; font-size: {13 * U}px; margin: {6 * U}px {24 * U}px 0; }}
.chips {{ margin: {16 * U}px {24 * U}px; }}
.chip {{ background: #1c1c28; border: {U}px solid #2a2a38; border-radius: 999px; font-size: {13 * U}px; font-weight: 700; padding: 0 {12 * U}px; min-height: {28 * U}px; }}
.theatre {{ color: #b4b4c4; font-size: {13 * U}px; }}
"""


def get(url):
    return urllib.request.urlopen(url, timeout=20).read()


def ytdlp(*args, idle=False):
    with LOCK if idle else nullcontext():
        run = subprocess.run(["yt-dlp", "--no-warnings", *args], capture_output=True, text=True, timeout=90)
    if run.returncode:
        raise RuntimeError((run.stderr.strip().splitlines() or ["yt-dlp failed"])[-1])
    return json.loads(run.stdout)


def meta(e):
    return {"id": e["id"], "title": e.get("title") or "", "channel": e.get("channel") or "", "channel_id": e.get("channel_id") or "", "published": e.get("timestamp") or 0, "length": e.get("duration") or 0}


def poll(cid, known):
    try:
        xml = get(f"https://www.youtube.com/feeds/videos.xml?playlist_id=UULF{cid[2:]}")
    except urllib.error.HTTPError:
        xml = get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}")
    root = ET.fromstring(xml)
    entries = [{"id": e.findtext("yt:videoId", "", NS), "title": e.findtext("a:title", "", NS), "channel": root.findtext("a:author/a:name", "", NS), "channel_id": cid,
                "published": datetime.fromisoformat(e.findtext("a:published", "", NS)).timestamp()} for e in root.findall("a:entry", NS) if "/shorts/" not in e.find("a:link", NS).get("href", "")]
    if any(e["id"] not in known for e in entries):
        flat = {f["id"]: f for f in ytdlp("--flat-playlist", "-I", "1:15", "-J", f"https://www.youtube.com/channel/{cid}/videos", idle=True)["entries"]}
        entries = [{**e, "length": flat[e["id"]].get("duration") or 0} if e["id"] in flat else e for e in entries if e["id"] in flat or e["id"] in known]
    return entries


def search(text):
    found = ytdlp("--flat-playlist", "-J", f"ytsearch12:{text}")["entries"]
    channels = [{"id": e["id"], "title": e.get("title") or e.get("channel") or ""} for e in found if e["id"].startswith("UC")][:10]
    videos = [meta(e) for e in found if e.get("duration") and "/shorts/" not in (e.get("url") or "") and e.get("live_status") not in ("is_live", "is_upcoming")]
    return channels, videos[:10 - len(channels)]


def find_channel(text):
    text = text.strip()
    if text.startswith("@") or "youtube.com/" in text:
        url = (text if "://" in text else f"https://www.youtube.com/{text.split('youtube.com/')[-1]}").rstrip("/")
        d = ytdlp("--flat-playlist", "-I", "1:1", "-J", url if url.endswith("/videos") else url + "/videos")
        return {"id": d["channel_id"], "title": d["channel"]}
    found = [e for e in ytdlp("--flat-playlist", "-J", f"ytsearch10:{text}")["entries"] if e.get("channel_id")]
    named = [e for e in found if text.casefold() in (e.get("channel") or "").casefold()] or found
    cid, title = Counter((e["channel_id"], e["channel"]) for e in named).most_common(1)[0][0]
    return {"id": cid, "title": title}


def cached(vid):
    path = CACHE / "info" / f"{vid}.json"
    return json.loads(path.read_text()) if path.exists() else None


def usable(info):
    return bool(info) and info["expire"] - 600 > time.time()


def resolve(vid, fresh=False, idle=False):
    info = cached(vid)
    if not fresh and usable(info):
        return info
    d = ytdlp("-j", "--js-runtimes", "node", "--js-runtimes", "quickjs", "--sponsorblock-mark", "all", "-f", FORMAT, "--", vid, idle=idle)
    formats = d.get("requested_formats") or [d]
    info = {**meta(d), "live": d.get("live_status") in ("is_live", "is_upcoming"), "video": formats[0]["url"], "audio": formats[-1]["url"],
            "chapters": [(c["start_time"], c["title"]) for c in d.get("chapters") or []] or sections(d.get("description")),
            "segments": [(c["start_time"], c["end_time"], c["category"]) for c in d.get("sponsorblock_chapters") or [] if c["category"] in SKIP],
            "expire": int(urllib.parse.parse_qs(urllib.parse.urlparse(formats[-1]["url"]).query).get("expire", ["0"])[0])}
    (CACHE / "info" / f"{vid}.json").write_text(json.dumps(info))
    return info


def ago(ts):
    hours = (time.time() - ts) / 3600
    return f"{max(int(hours), 1)} h" if hours < 24 else f"{int(hours / 24)} d" if hours < 24 * 30 else time.strftime("%-d %b", time.localtime(ts))


def colour(text):
    rgba = Gdk.RGBA()
    rgba.parse(text)
    return rgba


class Buffer:
    def __init__(self, root):
        self.root, self.vid, self.length, self.urls, self.sizes, self.reading, self.busy, self.failed, self.wifi, self.renewed = root, None, 1, {}, {}, {}, set(), {}, True, 0
        self.play(None, 1)
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        threading.Thread(target=self.fill, daemon=True).start()

    def play(self, vid, length, **urls):
        self.vid, self.length, self.urls, self.failed = vid, max(length, 1), {k: u for k, u in urls.items() if "clen=" in u}, {}
        self.sizes = {k: int(urllib.parse.parse_qs(urllib.parse.urlparse(u).query)["clen"][0]) for k, u in self.urls.items()}
        self.root.mkdir(parents=True, exist_ok=True)
        for old in self.root.iterdir():
            if not old.name.startswith(tuple(self.prefix(k) for k in self.sizes)):
                old.unlink(missing_ok=True)
        return {k: f"http://127.0.0.1:{self.port}/{k}" if k in self.sizes else u for k, u in urls.items()}

    def prefix(self, k):
        return f"{self.vid}.{k}{self.sizes[k]}."

    def path(self, k, i):
        return self.root / f"{self.prefix(k)}{i}"

    def ensure(self, k, i):
        path = self.path(k, i)
        if path not in self.busy and not path.exists():
            self.busy.add(path)
            self.failed.pop(path, None)
            threading.Thread(target=self.fetch, args=(self.urls[k], path, i * CHUNK, min((i + 1) * CHUNK, self.sizes[k])), daemon=True).start()
        return path

    def wanted(self, path):
        return path.name.startswith(f"{self.vid}.") and Path(f"{path}.part").exists() and (self.wifi or path in {self.path(k, j) for k, j in list(self.reading.values())})

    def fetch(self, url, path, start, end):
        part = Path(f"{path}.part")
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Range": f"bytes={start}-{end - 1}"}), timeout=20) as r, open(part, "wb") as f:
                while block := r.read(1 << 16):
                    if not self.wanted(path):
                        raise OSError("dropped")
                    f.write(block)
            if part.stat().st_size != end - start:
                raise OSError("short chunk")
            if self.wanted(path):
                part.rename(path)
        except Exception as e:
            if str(e) != "dropped" and path.name.startswith(f"{self.vid}."):
                self.failed[path] = (getattr(e, "code", 502), time.monotonic())
        part.unlink(missing_ok=True)
        self.busy.discard(path)

    def renew(self):
        expire = min(int(urllib.parse.parse_qs(urllib.parse.urlparse(u).query).get("expire", ["0"])[0]) for u in self.urls.values())
        if (expire - 300 > time.time() and 403 not in {c for c, _ in list(self.failed.values())}) or time.monotonic() - self.renewed < 60:
            return
        self.renewed, vid = time.monotonic(), self.vid
        info = resolve(vid, fresh=True)
        urls = {"v": info["video"], "a": info["audio"]}
        if vid == self.vid:
            self.urls = {k: urls[k] if f"clen={self.sizes[k]}&" in f"{urls[k]}&" else u for k, u in self.urls.items()}
            self.failed = {p: f for p, f in self.failed.items() if f[0] != 403}
            log("buffer: renewed urls")

    def read(self, path, at):
        for p in (path, Path(f"{path}.part")):
            try:
                with open(p, "rb") as f:
                    f.seek(at)
                    return f.read(1 << 16)
            except FileNotFoundError:
                pass
        return b""

    def ahead(self, at, keys):
        ends = []
        for k in keys:
            if k not in self.sizes:
                return at
            rate, i = self.sizes[k] / self.length, int(at * self.sizes[k] / self.length) // CHUNK
            while self.path(k, i).exists():
                i += 1
            ends.append(min(i * CHUNK / rate, self.length))
        return min(ends, default=at)

    def handler(self):
        buf = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                k, vid, sent, asked, tries = self.path[1:], buf.vid, False, None, 0
                if k not in buf.sizes:
                    return self.send_error(404)
                size = buf.sizes[k]
                start, _, end = self.headers.get("Range", "bytes=0-")[6:].partition("-")
                at, end = int(start), int(end) + 1 if end else size
                try:
                    while at < end and buf.vid == vid:
                        buf.reading[self] = (k, at // CHUNK)
                        if asked != at // CHUNK:
                            asked, path = at // CHUNK, buf.ensure(k, at // CHUNK)
                        data = buf.read(path, at % CHUNK)[:end - at]
                        if not data and select.select([self.rfile], [], [], 0)[0]:
                            return
                        if not data and path in buf.failed:
                            if buf.failed[path][0] == 403 or tries > 2:
                                return sent or self.send_error(buf.failed[path][0])
                            tries, asked = tries + 1, time.sleep(1)
                        if data and not sent:
                            sent = True
                            self.send_response(206)
                            self.send_header("Accept-Ranges", "bytes")
                            self.send_header("Content-Length", str(end - at))
                            self.send_header("Content-Range", f"bytes {at}-{end - 1}/{size}")
                            self.end_headers()
                        self.wfile.write(data) if data else time.sleep(0.02)
                        at += len(data)
                except OSError:
                    pass
                finally:
                    buf.reading.pop(self, None)

            def log_message(self, *_):
                pass

        return Handler

    def fill(self):
        while True:
            time.sleep(0.5)
            try:
                reading = list(self.reading.values())
                if self.sizes and (reading or self.failed):
                    self.renew()
                for k in {k for k, _ in reading if k in self.sizes}:
                    i, rate, prefix = min(j for kk, j in reading if kk == k), self.sizes[k] / self.length, self.prefix(k)
                    last = min(i + min(AHEAD_S * rate, MOST) // CHUNK, (self.sizes[k] - 1) // CHUNK)
                    for old in self.root.glob(f"{prefix}*"):
                        j = int(old.name[len(prefix):].split(".")[0])
                        if (j < i - 1 - BEHIND_S * rate // CHUNK or j > last) and (k, j) not in reading:
                            old.unlink(missing_ok=True)
                    todo = [j for j in range(i, int(last) + 1) if not self.path(k, j).exists() and time.monotonic() - self.failed.get(self.path(k, j), (0, -60))[1] > 10]
                    if self.wifi and todo and not self.busy and not any(c == 403 for c, _ in list(self.failed.values())) and shutil.disk_usage(self.root).free > FLOOR:
                        self.ensure(k, todo[0])
            except Exception as e:
                log(f"buffer: {e}")


class Theatre(Gtk.Widget):
    def __init__(self, app):
        super().__init__(hexpand=True, vexpand=True, css_classes=["theatre"])
        self.app, self.paintable = app, None
        click, swipe = Gtk.GestureClick(), Gtk.GestureSwipe()
        click.connect("pressed", lambda *_: setattr(app, "peek", time.monotonic()))
        click.connect("released", lambda g, n, x, y: app.full and n == 1 and app.toggle())
        swipe.connect("swipe", lambda g, vx, vy: app.full and math.hypot(vx, vy) > 500 and app.set_full(False))
        self.add_controller(click)
        self.add_controller(swipe)

    def show(self, paintable):
        self.paintable = paintable
        if paintable:
            paintable.connect("invalidate-contents", lambda p: p is self.paintable and self.queue_draw())
        self.queue_draw()

    def do_snapshot(self, s):
        w, h = self.get_width(), self.get_height()
        long = min(h, w * 16 / 9)
        short = long * 9 / 16
        top, bottom = max((w - short) / 2, 40 * U), min((w + short) / 2, w - 40 * U)
        s.translate(Graphene.Point().init(w, 0))
        s.rotate(90)
        s.append_color(colour("#000000"), Graphene.Rect().init(0, 0, h, w))
        if self.paintable:
            s.save()
            s.translate(Graphene.Point().init((h - long) / 2, (w - short) / 2))
            self.paintable.snapshot(s, long, short)
            s.restore()
        title, times, fraction, buffered = self.app.theatre_text()
        if title is None:
            return
        if top > (w - short) / 2:
            s.append_color(colour("rgba(0,0,0,0.6)"), Graphene.Rect().init(0, 0, h, top))
            s.append_color(colour("rgba(0,0,0,0.6)"), Graphene.Rect().init(0, bottom, h, w - bottom))
        for text, y in ((title, top - 24 * U), (times, bottom + 14 * U)):
            layout = self.create_pango_layout(text)
            layout.set_width(int((h - 48 * U) * Pango.SCALE))
            layout.set_ellipsize(Pango.EllipsizeMode.END)
            s.save()
            s.translate(Graphene.Point().init(24 * U, y))
            s.append_layout(layout, colour("#b4b4c4"))
            s.restore()
        for shade, upto in (("#2a2a38", 1), ("#66667a", buffered), ("#ffffff", fraction)):
            s.append_color(colour(shade), Graphene.Rect().init(24 * U, bottom + 8 * U, (h - 48 * U) * upto, 2 * U))


class Videos(App):
    name = "Videos"
    css = CSS

    def build(self):
        for folder in ("info", "thumbs"):
            (CACHE / folder).mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(DATA.read_text())
        except (OSError, ValueError):
            data = {}
        self.data = {"channels": [], "queue": [], "dismissed": [], "progress": {}, "videos": {}, "skipkeep": {}, "theatre": False, "speed": 1.0, "now": None, **data}
        self.items, self.at = {p: [] for p in LISTS}, {p: None for p in LISTS}
        self.lists, self.scrolls, self.notes, self.headings, self.names = {}, {}, {}, {}, {}
        self.channel, self.came_from, self.removed, self.undo_timer, self.results, self.asked = None, "home", None, 0, ([], []), None
        self.info, self.pipe, self.has_video, self.playing, self.ended, self.error, self.audio_only = None, None, False, False, False, None, False
        self.loading, self.loaded, self.seeking, self.target, self.scrub, self.scrub_from, self.chapters, self.segments = None, 0, False, None, None, None, [], []
        self.rate, self.sleep, self.sleep_at, self.sleep_chapter, self.retries = self.data["speed"], None, None, None, 0
        self.saved, self.refreshed, self.searching, self.updating, self.busy, self.resting, self.prefetched = 0, 0, 0, False, 0, 0, 0
        self.said, self.said_timer, self.skipped, self.moves, self.hinted, self.active, self.bar_at = None, 0, None, [], None, False, 0
        self.net = Gio.NetworkMonitor.get_default()
        self.buffer, self.streams, self.full, self.peek, self.buffered = Buffer(CACHE / "ahead"), (), False, 0, 0
        self.buffer.wifi = not self.net.get_network_metered()
        self.net.connect("notify::network-metered", lambda *_: setattr(self.buffer, "wifi", not self.net.get_network_metered()))
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150, vexpand=True)
        for page in LISTS:
            self.pages.add_named(self.list_page(page), page)
        self.pages.add_named(self.now_page(), "now")
        self.now = self.data["now"]
        if self.now:
            self.cue()
        self.fill_home()
        self.refresh()
        cont, queue, _ = self.sections()
        for i, vid in enumerate((queue + cont)[:1] + cont[:1]):
            GLib.timeout_add(2500 * i + 100, lambda v=vid: self.prefetch(v) and False)
        GLib.timeout_add(250, self.tick)
        self.show_page("home")
        self.mark()
        return self.pages

    def list_page(self, page):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if page in ("home", "channel"):
            self.headings[page] = label("Videos", "heading", page)
            box.append(self.headings[page])
        if page == "search":
            self.query = Gtk.Entry(placeholder_text="Search YouTube")
            self.query.connect("changed", lambda _: self.search_later())
            self.query.connect("activate", lambda _: self.searched())
            box.append(self.query)
        self.notes[page] = label("", "note", visible=False, wrap=True)
        box.append(self.notes[page])
        self.lists[page] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[page].connect("row-activated", lambda _, row, p=page: self.choose(p, row.get_index()))
        self.lists[page].set_header_func(lambda row, _, p=page: row.set_header(self.header(p, row.get_index())))
        self.scrolls[page] = Gtk.ScrolledWindow(child=self.lists[page], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        box.append(self.scrolls[page])
        return box

    def now_page(self):
        self.poster = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN)
        self.screen = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN)
        self.veil = Gtk.Box(css_classes=["veil"], visible=False)
        self.icon = Gtk.Image(icon_name="audio-x-generic-symbolic", pixel_size=int(48 * U))
        self.lines = [Gtk.Label(css_classes=[c], wrap=True, justify=Gtk.Justification.CENTER, lines=2, ellipsize=Pango.EllipsizeMode.END) for c in ("big", "second", "muted")]
        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=int(6 * U), valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, margin_start=int(24 * U), margin_end=int(24 * U))
        for widget in (self.icon, *self.lines):
            self.card.append(widget)
        self.scrubbed = [Gtk.Label(css_classes=["stime"]), Gtk.Label(css_classes=["second"], ellipsize=Pango.EllipsizeMode.END, max_width_chars=24)]
        scrub = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["scrub"], valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER, visible=False)
        for widget in self.scrubbed:
            scrub.append(widget)
        self.scrub_box = scrub
        area = Gtk.Overlay(child=self.poster, css_classes=["screen"], height_request=int(225 * U))
        for widget in (self.screen, self.veil, self.card, scrub):
            area.add_overlay(widget)
        self.np_title = Gtk.Label(wrap=True, lines=2, ellipsize=Pango.EllipsizeMode.END, xalign=0, css_classes=["title"])
        self.np_owner = label("", "owner")
        self.bar = Gtk.DrawingArea(content_height=int(8 * U), css_classes=["bar"])
        self.bar.set_draw_func(self.draw_bar)
        self.times, self.after = label("", "times"), label("", "after")
        self.chips = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, column_spacing=int(8 * U), row_spacing=int(8 * U), max_children_per_line=4, halign=Gtk.Align.START, css_classes=["chips"])
        self.chip_labels = [Gtk.Label(css_classes=["chip"]) for _ in range(4)]
        for chip in self.chip_labels:
            self.chips.append(chip)
        portrait = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (area, self.np_title, self.np_owner, self.bar, self.times, self.after, self.chips):
            portrait.append(widget)
        self.theatre = Theatre(self)
        self.view = Gtk.Stack()
        self.view.add_named(portrait, "portrait")
        self.view.add_named(self.theatre, "theatre")
        return self.view

    def video(self, vid):
        return self.data["videos"].get(vid, {})

    def remember(self, v):
        old = self.data["videos"].get(v["id"], {})
        self.data["videos"][v["id"]] = {k: v.get(k) or old.get(k) or (0 if k in ("published", "length") else "") for k in ("title", "channel", "channel_id", "published", "length")}
        if v.get("channel_id"):
            self.names.setdefault(v["channel_id"], v.get("channel"))

    def channel_title(self, cid):
        return next((c["title"] for c in self.data["channels"] if c["id"] == cid), None) or self.names.get(cid) or ""

    def followed(self, cid):
        return any(c["id"] == cid for c in self.data["channels"])

    def online(self):
        return self.net.get_network_available()

    def ready(self, vid):
        return usable(cached(vid))

    def sections(self):
        p, now, followed = self.data["progress"], time.time(), {c["id"] for c in self.data["channels"]}
        cont = sorted((v for v, q in p.items() if q.get("at", 0) > 5 and not q.get("played") and v in self.data["videos"]), key=lambda v: -p[v].get("when", 0))[:3]
        queue = [v for v in self.data["queue"] if v not in cont]
        new = sorted((v for v, m in self.data["videos"].items() if m.get("channel_id") in followed and now - m.get("published", 0) < NEW_S and v not in self.data["dismissed"]
                      and not p.get(v, {}).get("played") and v not in cont and v not in queue), key=lambda v: -self.video(v)["published"])
        return cont, queue, new

    def fill_home(self):
        cont, queue, new = self.sections()
        items = []
        for ids, where, head in ((cont, "cont", "CONTINUE"), (queue, "queue", f"UP NEXT · {len(queue)} · {length(sum(self.video(v).get('length', 0) for v in queue)).upper()}"), (new, "new", "NEW")):
            items += [{"kind": "video", "id": v, "in": where, "head": [(head, "section")] if not i else None} for i, v in enumerate(ids)]
        end = ("That's everything new" if items else "Nothing new. Search or ask Alfred.", "end")
        rest = [{"kind": "channel", "id": c["id"]} for c in self.data["channels"]] + [{"kind": "find"}]
        rest[0]["head"] = [end, ("CHANNELS", "section")] if self.data["channels"] else [end]
        self.note("home", "" if self.online() else f"Offline. Lists from {time.strftime('%H:%M', time.localtime(self.refreshed))}.")
        self.fill("home", items + rest)
        names = ", ".join(c["title"] for c in self.data["channels"])
        self.context(f"Andy follows these YouTube channels in Videos: {names}." if names else "Andy follows no YouTube channels yet.")

    def fill(self, page, items):
        if self.removed and self.removed["page"] == page:
            items.insert(min(self.removed["at"], len(items)), {"kind": "undo"})
        mark = lambda it: (it["kind"], it.get("id"), it.get("in"), it.get("start"))
        keep = self.at[page]
        if keep is not None and keep < len(self.items[page]):
            keep = next((i for i, it in enumerate(items) if mark(it) == mark(self.items[page][keep])), keep)
        self.items[page] = items
        self.lists[page].remove_all()
        for item in items:
            self.lists[page].append(self.row(page, item))
        self.at[page] = None
        if keep is not None and items:
            self.highlight(page, min(keep, len(items) - 1))
        self.hints()

    def header(self, page, at):
        heads = self.items[page][at].get("head") if at < len(self.items[page]) else None
        if not heads:
            return None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for text, kind in heads:
            box.append(Gtk.Label(label=text, xalign=0 if kind == "section" else 0.5, css_classes=[kind]))
        return box

    def thumb(self, vid, picture=None, width=96):
        picture = picture or Gtk.Picture(content_fit=Gtk.ContentFit.COVER)
        path = CACHE / "thumbs" / f"{vid}.jpg"
        if path.exists():
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), int(width * U), int(width * U * 9 / 16), False)
            picture.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        elif self.online() and not vid.startswith("file"):
            background(lambda: path.write_bytes(get(f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg")), lambda r: isinstance(r, Exception) or (picture is self.poster and vid != self.now) or self.thumb(vid, picture, width))
        return picture

    def row(self, page, item):
        kind = item["kind"]
        box = Gtk.Box(spacing=int(12 * U))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER, spacing=int(2 * U))
        if kind == "video":
            v, p = self.video(item["id"]), self.data["progress"].get(item["id"], {})
            frame = Gtk.Overlay(child=self.thumb(item["id"]), css_classes=["thumb"], overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER,
                                width_request=int(96 * U), height_request=int(54 * U))
            if p.get("at") and not p.get("played"):
                frame.add_overlay(Gtk.ProgressBar(fraction=min(p["at"] / (v.get("length") or p.get("length") or 1), 1), valign=Gtk.Align.END))
            box.append(frame)
            texts.append(label(v.get("title", item["id"]), "name", "bold", wrap=True, lines=2, max_width_chars=1))
            texts.append(label(" · ".join(x for x in (v.get("channel") if page != "channel" else "", length(v["length"]) if v.get("length") else "", ago(v["published"]) if v.get("published") else "",
                                                       "watched" if p.get("played") else "") if x), "small"))
            if not self.online() and not self.ready(item["id"]):
                box.add_css_class("faded")
        elif kind == "channel":
            cid = item["id"]
            texts.append(label(self.channel_title(cid), "name"))
            if page == "search":
                texts.append(label("Subscribed" if self.followed(cid) else "Subscribe", "small"))
            else:
                mine = [m for m in self.data["videos"].values() if m.get("channel_id") == cid]
                fresh = sum(1 for v in self.sections()[2] if self.video(v)["channel_id"] == cid)
                newest = max((m.get("published", 0) for m in mine), default=0)
                texts.append(label(" · ".join(x for x in (f"{fresh} new" if fresh else "", ago(newest) if newest else "") if x), "small"))
        elif kind == "undo":
            texts.append(label(f"Undo: removed {self.removed['title']}", "name", "accent"))
        elif kind in ("find", "unsubscribe", "subscribe"):
            box.append(Gtk.Image(icon_name=OPTIONS[kind]))
            texts.append(label({"find": "Find videos", "unsubscribe": "Unsubscribe", "subscribe": "Subscribe"}[kind], "name", *(["danger"] if kind == "unsubscribe" else [])))
        elif kind in ("chapter", "segment"):
            here = kind == "chapter" and self.chapter(self.position()) is not None and self.chapters[self.chapter(self.position())][0] == item["start"]
            box.append(label(clock(item["start"]), "small"))
            if kind == "chapter":
                texts.append(label(item["title"] or "Chapter", "name", *(["bold"] if here else [])))
            else:
                kept = item["start"] in self.data["skipkeep"].get(self.now, [])
                texts.append(label(f"{item['title'].capitalize()} · {'kept' if kept else 'skipped'} · {clock(item['end'] - item['start'])}", "name", "small"))
        else:
            name, value = self.option(kind)
            texts.append(label(name, "name"))
            box.append(texts)
            box.append(label(value, "small"))
            return box
        box.append(texts)
        return box

    def option(self, kind):
        owner = self.channel_title(self.video(self.now).get("channel_id")) or self.video(self.now).get("channel", "")
        return {"theatre": ("Theatre view", "On" if self.data["theatre"] else "Off"), "speed": ("Speed", f"{self.rate:g}×"), "sleep": ("Sleep timer", self.sleep_text() or "Off"),
                "audio": ("Audio only", "On" if self.audio_only else "Off"), "replay": ("Replay from start", ""),
                "queue": ("Remove from Up next" if self.now in self.data["queue"] else "Save to Up next", ""),
                "owner": (f"Open {owner}" if self.followed(self.video(self.now).get("channel_id")) else f"Subscribe to {owner}", "")}[kind]

    def note(self, page, text):
        self.notes[page].set_label(text)
        self.notes[page].set_visible(bool(text))

    def work(self, job, done):
        self.busy += 1
        self.hints()

        def finish(result):
            self.busy -= 1
            done(result)
            self.hints()

        background(job, finish)

    def refresh(self, force=False, only=None):
        if (self.updating and not only) or not self.data["channels"] or not self.online() or (not force and not only and time.time() - self.refreshed < FRESH_S):
            return
        if not only:
            self.updating, self.refreshed = True, time.time()
        channels, known = only or [c["id"] for c in self.data["channels"]], set(self.data["videos"])

        def job():
            got = {}
            for cid in channels:
                try:
                    got[cid] = poll(cid, known)
                except Exception as e:
                    log(f"feed {cid} failed: {e}")
            return got

        self.work(job, lambda got: self.polled(got, not only))

    def polled(self, got, everything):
        if everything:
            self.updating = False
        for cid, entries in got.items():
            for e in entries:
                self.remember(e)
            for c in self.data["channels"]:
                if c["id"] == cid and entries and entries[0]["channel"]:
                    c["title"] = entries[0]["channel"]
        self.save()
        self.redraw()

    def redraw(self):
        self.fill_home()
        if self.channel:
            self.fill_channel()
        if self.items["search"]:
            self.fill_search()

    def subscribe(self, cid, title):
        if not self.followed(cid):
            self.data["channels"].append({"id": cid, "title": title})
            self.save()
            self.refresh(only=[cid])
        self.redraw()

    def unsubscribe(self, cid):
        channel = next(c for c in self.data["channels"] if c["id"] == cid)
        at = self.data["channels"].index(channel)
        self.data["channels"].remove(channel)
        self.removing("channel", len(self.items["channel"]), channel["title"], lambda: self.data["channels"].insert(at, channel))
        return channel["title"]

    def removing(self, page, at, title, undo):
        self.removed = {"page": page, "at": at, "title": title, "undo": undo}
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.undo_timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        self.save()
        self.redraw()

    def forget(self):
        self.removed, self.undo_timer = None, 0
        self.redraw()
        return False

    def restore(self):
        self.removed["undo"]()
        GLib.source_remove(self.undo_timer)
        self.save()
        self.forget()

    def open_channel(self, cid):
        self.channel = cid
        self.at["channel"] = None
        self.fill_channel()
        self.show_page("channel")

    def fill_channel(self):
        cid = self.channel
        vids = sorted((v for v, m in self.data["videos"].items() if m.get("channel_id") == cid and v not in self.data["dismissed"]), key=lambda v: -self.video(v)["published"])[:15]
        self.headings["channel"].set_label(self.channel_title(cid))
        self.note("channel", "" if vids else "Fetching videos…")
        self.fill("channel", [{"kind": "video", "id": v, "in": "channel"} for v in vids] + [{"kind": "unsubscribe" if self.followed(cid) else "subscribe", "id": cid}])

    def open_search(self, text=""):
        self.query.set_text(text)
        self.results = ([], [])
        self.fill("search", [])
        self.show_page("search")

    def search_later(self):
        if self.searching:
            GLib.source_remove(self.searching)
        self.searching = GLib.timeout_add(400, self.search)

    def search(self):
        self.searching = 0
        text = self.query.get_text().strip()
        if text:
            self.work(lambda: search(text), lambda r: self.found(r, text))
        return False

    def found(self, result, text):
        if text != self.query.get_text().strip():
            return
        asked, self.asked = self.asked, None
        if isinstance(result, Exception):
            self.note("search", self.problem(result)[1])
            return asked and self.answer(asked[0], self.problem(result)[1])
        channels, videos = result
        if asked and asked[1]:
            videos = [v for v in videos if v["length"] <= asked[1] * 60]
        for v in videos:
            self.remember(v)
        for c in channels:
            self.names[c["id"]] = c["title"]
        self.results = (channels, [v["id"] for v in videos])
        self.note("search", f"{len(videos)} results. Refine the search for others." if videos else f"Nothing for “{text}”")
        self.fill_search()
        if self.win.get_focus() is None and self.items["search"]:
            self.highlight("search", 0)
        if asked:
            top = videos[0] if videos else None
            self.answer(asked[0], f"Top: “{top['title']}” by {top['channel']}, {length(top['length'])}. {len(videos) - 1} more on screen." if top else f"I found no videos for {text}")

    def fill_search(self):
        channels, videos = self.results
        self.fill("search", [{"kind": "channel", "id": c["id"]} for c in channels] + [{"kind": "video", "id": v, "in": "search"} for v in videos])

    def searched(self):
        self.win.set_focus(None)
        self.keyboard(False)
        if self.items["search"]:
            self.highlight("search", 0)

    def choose(self, page, at):
        item = self.items[page][at]
        kind = item["kind"]
        if kind == "video":
            if not self.online() and not self.ready(item["id"]):
                return self.flash("Needs network")
            self.play(item["id"])
        elif kind == "channel" and page == "search" and not self.followed(item["id"]):
            self.subscribe(item["id"], self.channel_title(item["id"]))
        elif kind == "channel":
            self.open_channel(item["id"])
        elif kind == "find":
            self.open_search()
        elif kind == "undo":
            self.restore()
        elif kind == "unsubscribe":
            self.unsubscribe(item["id"])
        elif kind == "subscribe":
            self.subscribe(item["id"], self.channel_title(item["id"]))
        elif kind == "chapter":
            self.seek(item["start"])
            self.show_page("now")
        elif kind == "segment":
            self.keep(item["start"], item["start"] not in self.data["skipkeep"].get(self.now, []))
            self.open_sheet(at)
        elif kind == "owner":
            cid = self.video(self.now).get("channel_id")
            if self.followed(cid):
                return self.open_channel(cid)
            self.subscribe(cid, self.video(self.now).get("channel", ""))
            self.open_sheet(at)
        else:
            {"theatre": lambda: self.set_theatre(not self.data["theatre"]), "speed": self.speed, "sleep": self.snooze, "audio": lambda: self.set_audio(not self.audio_only),
             "replay": lambda: self.replay(0), "queue": lambda: self.enqueue(self.now, self.now not in self.data["queue"])}[kind]()
            if kind != "replay":
                self.open_sheet(at)

    def side(self, page, item, right):
        vid, where = item.get("id"), item.get("in")
        if item["kind"] != "video":
            return
        if right:
            if vid not in self.data["queue"]:
                self.enqueue(vid, True)
                self.flash("Saved to Up next")
        elif where in ("new", "channel") and vid not in self.data["dismissed"]:
            self.data["dismissed"].append(vid)
            self.removing(page, self.at[page], self.video(vid).get("title", ""), lambda: self.data["dismissed"].remove(vid))
        elif where == "queue":
            at = self.data["queue"].index(vid)
            self.data["queue"].remove(vid)
            self.removing(page, self.at[page], self.video(vid).get("title", ""), lambda: self.data["queue"].insert(at, vid))
        elif where == "cont":
            p = self.data["progress"].pop(vid)
            self.removing(page, self.at[page], self.video(vid).get("title", ""), lambda: self.data["progress"].__setitem__(vid, p))

    def enqueue(self, vid, add):
        if add and vid not in self.data["queue"]:
            self.data["queue"].append(vid)
        elif not add and vid in self.data["queue"]:
            self.data["queue"].remove(vid)
        self.save()
        self.redraw()

    def open_sheet(self, at=None):
        marks = [(s, "chapter", t, 0) for s, t in self.chapters] + [(s, "segment", c, e) for s, e, c in self.segments]
        items = [{"kind": "theatre"}] + [{"kind": k, "start": s, "title": t, "end": e} for s, k, t, e in sorted(marks)] + [{"kind": k} for k in ("speed", "sleep", "audio", "replay", "queue", "owner")]
        self.fill("sheet", items)
        here = self.chapter(self.position())
        self.highlight("sheet", at if at is not None else next((i for i, it in enumerate(items) if it["kind"] == "chapter" and here is not None and it["start"] == self.chapters[here][0]), 0))
        self.show_page("sheet")

    def sleep_text(self):
        if self.sleep_at:
            return f"Sleep {max(int((self.sleep_at - time.monotonic()) / 60) + 1, 1)} min"
        return {"chapter": "Sleep at chapter end", "end": "Sleep at the end"}.get(self.sleep, "")

    def play(self, vid):
        if vid == self.now and (self.pipe or self.loading is not None) and not self.ended:
            self.toggle(True)
            return self.show_page("now")
        self.store()
        self.stop()
        p = self.data["progress"].get(vid, {})
        self.now = self.data["now"] = vid
        self.data["progress"][vid] = {**p, "at": 0 if p.get("played") else p.get("at", 0), "played": False, "when": time.time()}
        self.playing, self.ended, self.error, self.retries, self.skipped = True, False, None, 0, None
        self.cue()
        self.show_page("now")
        self.start(self.data["progress"][vid]["at"])
        pause_others(self.name)
        self.save()
        self.fill_home()

    def cue(self):
        self.info = cached(self.now) or {}
        v = self.video(self.now)
        self.np_title.set_label(v.get("title") or self.info.get("title", ""))
        self.np_owner.set_label(v.get("channel") or self.info.get("channel", ""))
        self.poster.set_paintable(None)
        self.thumb(self.now, self.poster, 400)
        self.chapters = [tuple(c) for c in self.info.get("chapters", [])]
        ads = [(start, self.chapters[i + 1][0], "sponsor") for i, (start, title) in enumerate(self.chapters[:-1]) if SPONSOR.search(title)]
        self.segments = sorted(tuple(s) for s in self.info.get("segments", [])) or ads

    def start(self, at, fresh=False):
        self.stop()
        self.error, self.loading, self.loaded = None, at, time.monotonic()
        vid = self.now
        background(lambda: resolve(vid, fresh), lambda r: self.resolved(vid, r))
        self.hints()

    def resolved(self, vid, info):
        if vid != self.now or self.loading is None:
            return
        if isinstance(info, Exception):
            return self.fail(self.problem(info))
        if info["live"]:
            return self.fail(("Live videos come later", "Live videos come later."))
        self.remember(info)
        self.cue()
        self.load(self.loading)

    def problem(self, error):
        text = str(error)
        log(f"videos problem: {text}")
        if not self.online() or "getaddrinfo" in text or "Temporary failure" in text:
            return "Needs network", "This needs the network."
        if isinstance(error, subprocess.TimeoutExpired):
            return "Too slow", "YouTube took too long to answer. Try again."
        if re.search(r"unavailable|private|removed|terminated|copyright|confirm your age|members", text, re.I):
            return "Unavailable", f"This video can't be watched: {text.split(': ')[-1]}"
        if "429" in text or "bot" in text:
            return "YouTube limiting", "YouTube is limiting this phone. Try again in a few minutes."
        return "YouTube changed", "YouTube changed and this video won't load. yt-dlp needs updating."

    def fail(self, error):
        self.stop()
        self.error, self.loading, self.playing = error, None, False
        self.mark()
        self.hints()

    def want_video(self):
        return self.active and not self.audio_only

    def load(self, at):
        self.stop()
        info, video = cached(self.now) or self.info, self.want_video()
        urls = self.buffer.play(self.now, self.total(), v=info["video"], a=info["audio"])
        if info["video"] == info["audio"] or not video:
            self.streams = ("a",)
            self.pipe = Gst.ElementFactory.make("playbin")
            self.pipe.set_property("uri", urls["a"])
            self.pipe.set_property("audio-filter", Gst.ElementFactory.make("scaletempo"))
            sink = Gst.ElementFactory.make("gtk4paintablesink" if video else "fakesink")
            self.pipe.set_property("video-sink", sink)
            if not video:
                self.pipe.set_property("flags", int(self.pipe.get_property("flags")) & ~1)
        else:
            self.pipe = Gst.parse_launch("uridecodebin3 name=v ! queue max-size-time=4000000000 ! gtk4paintablesink name=s "
                                         "uridecodebin3 name=a ! queue ! audioconvert ! scaletempo ! audioconvert ! audioresample ! autoaudiosink")
            self.streams = ("v", "a")
            self.pipe.get_by_name("v").set_property("uri", urls["v"])
            self.pipe.get_by_name("a").set_property("uri", urls["a"])
            sink = self.pipe.get_by_name("s")
        self.has_video = video
        paintable = sink.get_property("paintable") if video else None
        self.screen.set_paintable(paintable)
        self.theatre.show(paintable)
        bus, pipe = self.pipe.get_bus(), self.pipe
        bus.add_signal_watch()
        bus.connect("message::eos", lambda *_: pipe is self.pipe and self.finished())
        bus.connect("message::error", lambda _, m: pipe is self.pipe and self.failed(m))
        bus.connect("message::async-done", lambda *_: pipe is self.pipe and self.started())
        log(f"play {self.now} at {int(at)} {'video' if video else 'audio'}")
        self.loading, self.loaded = at, time.monotonic()
        self.pipe.set_state(Gst.State.PAUSED)

    def stop(self):
        if self.pipe:
            self.pipe.set_state(Gst.State.NULL)
            self.pipe.get_bus().remove_signal_watch()
            self.pipe, self.seeking = None, False
            self.screen.set_paintable(None)
            self.theatre.show(None)

    def started(self):
        self.seeking = False
        if self.loading is None:
            return self.hints()
        at, self.loading, self.retries = self.loading, None, 0
        if at > 0.5:
            self.seek(at)
        elif self.rate != 1.0:
            self.seek(0)
        self.pipe.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
        self.hints()

    def failed(self, message):
        error, debug = message.parse_error()
        text, at = f"{error.message} {debug}", self.position()
        log(f"playback failed: {text[:300]}")
        if ("403" in text or "Forbidden" in text) and self.retries < 4:
            self.retries += 1
            self.stop()
            self.loading = at
            if self.retries == 4:
                return self.start(at, fresh=True)
            self.flash("Retrying")
            vid = self.now
            return GLib.timeout_add(1000, lambda: vid == self.now and self.loading is not None and self.load(at) and False)
        self.fail(("Can't play", f"Couldn't play: {error.message}"))

    def swap(self):
        if self.ended and not self.active:
            return self.stop()
        if self.loading is not None or not self.pipe or self.ended or self.has_video == self.want_video():
            return
        if self.playing or self.want_video():
            self.load(self.position())
        else:
            self.store()
            self.stop()

    def position(self):
        if self.loading is not None:
            return self.loading
        ok, ns = self.pipe.query_position(Gst.Format.TIME) if self.pipe else (False, 0)
        now = ns / Gst.SECOND if ok else self.data["progress"].get(self.now, {}).get("at", 0)
        if self.target:
            at, since = self.target
            if abs(now - at) > 1 and time.monotonic() - since < LAND_S:
                return at
            self.target = None
        return now

    def total(self):
        return (self.info or {}).get("length") or self.video(self.now).get("length") or 1

    def seek(self, at):
        at = min(max(at, 0), self.total())
        if self.loading is not None:
            self.loading = at
        elif self.pipe and not self.ended:
            self.target, self.seeking, self.loaded = (at, time.monotonic()), True, time.monotonic()
            self.pipe.seek(self.rate, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, Gst.SeekType.SET, int(at * Gst.SECOND), Gst.SeekType.NONE, -1)
        elif self.now:
            self.data["progress"].setdefault(self.now, {})["at"] = at
        self.store()

    def jump(self, by):
        if self.now:
            self.seek(self.position() + by)

    def skip(self, way):
        if not self.chapters:
            return self.jump(FORWARD_S if way > 0 else -BACK_S)
        at = self.position()
        here = self.chapter(at) or 0
        target = here + 1 if way > 0 else here - 1 if at - self.chapters[here][0] < 3 else here
        if target >= len(self.chapters):
            return self.jump(FORWARD_S)
        self.seek(self.chapters[max(target, 0)][0])

    def replay(self, at):
        self.playing, self.ended = True, False
        self.show_page("now")
        self.start(at)

    def toggle(self, playing=None):
        if not self.now or self.ended:
            return
        self.playing = not self.playing if playing is None else playing
        if self.playing and (self.error or (not self.pipe and self.loading is None)):
            self.start(self.position(), bool(self.error))
        elif self.pipe and self.loading is None:
            self.pipe.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
        if self.playing:
            pause_others(self.name)
        log("resume" if self.playing else "pause")
        self.store()
        self.hints()

    def speed(self, rate=None):
        self.rate = self.data["speed"] = rate or (SPEEDS[(SPEEDS.index(self.rate) + 1) % len(SPEEDS)] if self.rate in SPEEDS else 1.0)
        self.seek(self.position())

    def snooze(self, value=False):
        self.sleep = (SLEEPS[(SLEEPS.index(self.sleep) + 1) % len(SLEEPS)] if self.sleep in SLEEPS else None) if value is False else value
        self.sleep_at = time.monotonic() + self.sleep * 60 if isinstance(self.sleep, int) else None
        self.sleep_chapter = self.chapter(self.position())
        self.flash(self.sleep_text() or "Sleep off")

    def set_theatre(self, on):
        self.data["theatre"] = on
        self.save()

    def set_audio(self, on):
        self.audio_only = on
        self.swap()

    def keep(self, start, kept):
        keep = self.data["skipkeep"].setdefault(self.now, [])
        if kept and start not in keep:
            keep.append(start)
            self.seek(start)
        elif not kept and start in keep:
            keep.remove(start)
        self.save()

    def undo_skip(self):
        segment, self.skipped = self.skipped[0], None
        self.said = None
        self.keep(segment[0], True)

    def finished(self):
        if self.now:
            self.data["progress"][self.now] = {**self.data["progress"].get(self.now, {}), "at": 0, "played": True, "when": time.time()}
            self.data["queue"] = [v for v in self.data["queue"] if v != self.now]
        self.playing, self.ended, self.sleep, self.sleep_at, self.said = False, True, None, None, None
        self.buffer.play(None, 1)
        log("finished")
        self.save()
        self.mark()
        self.redraw()
        self.hints()

    def next_up(self):
        return next((v for v in self.data["queue"] if v != self.now), None)

    def store(self):
        if self.now and self.loading is None and self.pipe and not self.ended:
            at, total = self.position(), self.total()
            played = total - at < DONE_S < total or any(c == "outro" and at >= s for s, e, c in self.segments)
            self.data["progress"][self.now] = {"at": at, "length": total, "played": played, "when": time.time()}
            if played and self.now in self.data["queue"]:
                self.data["queue"].remove(self.now)
                self.redraw()
            self.save()
        self.mark()

    def save(self):
        DATA.parent.mkdir(parents=True, exist_ok=True)
        part = DATA.with_suffix(".part")
        part.write_text(json.dumps(self.data))
        part.replace(DATA)
        self.saved = time.monotonic()

    def mark(self):
        text = "update needed" if self.error and self.error[0] == "YouTube changed" else f"▶ {length((self.total() - self.position()) / self.rate)} left" if self.playing and not self.active else ""
        if text:
            BAR.parent.mkdir(parents=True, exist_ok=True)
            BAR.write_text(text)
        else:
            BAR.unlink(missing_ok=True)

    def prefetch(self, vid):
        if not self.online() or self.ready(vid) or time.monotonic() - self.prefetched < 2:
            return
        self.prefetched = time.monotonic()
        background(lambda: resolve(vid, idle=True), lambda r: isinstance(r, dict) and self.remember(r))

    def draw_bar(self, area, cr, w, h):
        total = self.total()
        here = self.chapter(self.bar_at * total)
        starts = [s / total for s, _ in self.chapters if 0 < s < total]
        edges = [0, *starts, 1]
        kept = self.data["skipkeep"].get(self.now, [])
        for i in range(len(edges) - 1):
            tall = (6 if here is not None and i == here and starts else 4) * U
            x0, x1 = edges[i] * w + (U if i else 0), edges[i + 1] * w - (U if i + 1 < len(edges) - 1 else 0)
            for rgb, upto in (((0.165, 0.165, 0.220), 1), ((0.4, 0.4, 0.478), self.buffered), ((1, 1, 1), self.bar_at)):
                cr.set_source_rgb(*rgb)
                cr.rectangle(x0, (h - tall) / 2, max(min(x1, upto * w) - x0, 0), tall)
                cr.fill()
        for s, e, _ in self.segments:
            cr.set_source_rgb(*((0.4, 0.4, 0.478) if s in kept else (0.059, 0.059, 0.078)))
            cr.rectangle(s / total * w, 0 if s not in kept else (h - 4 * U) / 2, max((e - s) / total * w, 2 * U), h if s not in kept else 4 * U)
            cr.fill()

    def chapter(self, at):
        started = [i for i, (start, _) in enumerate(self.chapters) if start <= at]
        return started[-1] if started else None

    def theatre_text(self):
        at, total = self.position() if self.scrub is None else self.scrub, self.total()
        if self.full and self.playing and time.monotonic() - self.peek > PEEK_S:
            return None, "", 0, 0
        return self.np_title.get_label(), f"{clock(at)} / {clock(total)} · {time.strftime('%H:%M')}" if self.full else f"{clock(at)} / {clock(total)}", min(at / total, 1), self.buffered

    def set_full(self, on):
        if on and not (self.has_video and self.pipe):
            return self.flash("No picture")
        if on:
            self.show_page("now")
        if on != self.full:
            self.full, self.peek = on, time.monotonic()
            log(f"full screen {'on' if on else 'off'}")
            self.win.fullscreen() if on else self.win.unfullscreen()

    def tick(self):
        if not self.now:
            return True
        if self.full and (not self.active or self.ended or self.error or not self.has_video or self.pages.get_visible_child_name() != "now"):
            self.set_full(False)
        at, total = self.position() if self.scrub is None else self.scrub, self.total()
        here = self.chapter(at)
        self.bar_at = min(at / total, 1)
        self.buffered = min(self.buffer.ahead(at, self.streams) / total, 1) if self.pipe else 0
        self.bar.queue_draw()
        self.theatre.queue_draw()
        self.times.set_label(" · ".join([clock(at), *([f"Chapter {here + 1} of {len(self.chapters)}"] if here is not None else []), "−" + clock((total - at) / self.rate)]))
        upcoming = self.chapters[here + 1] if here is not None and here + 1 < len(self.chapters) else None
        self.after.set_label(f"Now: {self.chapters[here][1]}" + (f" → {upcoming[1]}" if upcoming else "") if here is not None else "")
        self.scrub_box.set_visible(self.scrub is not None)
        self.scrubbed[0].set_label(clock(at))
        self.scrubbed[1].set_label(self.chapters[here][1] if here is not None else "")
        queue = [v for v in self.data["queue"] if v != self.now]
        chips = [f"{self.rate:g}×" if self.rate != 1 else "", self.sleep_text(), "Audio only" if self.audio_only else "",
                 f"Up next {len(queue)} · {length(sum(self.video(v).get('length', 0) for v in queue))}" if queue else ""]
        for chip, text in zip(self.chip_labels, [c for c in chips if c] + [""] * 4):
            chip.set_label(text)
            chip.get_parent().set_visible(bool(text))
        self.cover(queue)
        if self.playing and self.scrub is None and self.loading is None and self.pipe:
            kept = self.data["skipkeep"].get(self.now, [])
            inside = lambda t: next((s for s in self.segments if s[0] <= t < s[1] - 1 and s[0] not in kept), None)
            if (segment := inside(at)) and not (self.undoable() and at <= self.skipped[2]):
                end = segment[1]
                while later := inside(end):
                    end = later[1]
                log(f"skipped {segment[2]} at {int(segment[0])} to {int(end)}")
                self.seek(end)
                self.skipped = segment, time.monotonic(), end
                self.flash(f"Skipped {segment[2]} {clock(end - segment[0])}", KEEP_S)
            if (self.sleep_at and time.monotonic() >= self.sleep_at) or (self.sleep == "chapter" and here != self.sleep_chapter):
                self.sleep = self.sleep_at = None
                self.toggle(False)
            if time.monotonic() - self.saved > SAVE_S:
                self.store()
        v = self.video(self.now)
        self.state_text(f"Videos: {'playing' if self.playing else 'finished' if self.ended else 'paused'} “{v.get('title', '')}” by {v.get('channel', '')}, {clock(at)} of {clock(total)}"
                        + (f", chapter “{self.chapters[here][1]}”" if here is not None else "") + (f", {self.rate:g}×" if self.rate != 1 else "") + (", audio only" if self.audio_only else "")
                        + (f"; Up next {len(queue)} ({length(sum(self.video(q).get('length', 0) for q in queue))})" if queue else ""))
        self.hints()
        return True

    def cover(self, queue):
        audio = bool(self.pipe) and not self.has_video and not self.ended
        nxt = self.video(queue[0]) if queue else None
        if self.error:
            lines = ("", self.error[1], "")
        elif self.ended:
            lines = ("Finished", f"Up next: {nxt.get('title', '')} · {length(nxt.get('length') or 60)}" if nxt else "That's your queue done.", f"{len(queue) - 1} more after it" if len(queue) > 1 else "")
        else:
            lines = ("", "", "")
        for widget, text in zip(self.lines, lines):
            widget.set_label(text)
            widget.set_visible(bool(text))
        self.icon.set_visible(audio and not self.error)
        self.veil.set_visible(audio or self.ended or bool(self.error))
        self.view.set_visible_child_name("theatre" if (self.data["theatre"] or self.full) and self.has_video and self.pipe and not self.ended and not self.error else "portrait")

    def flash(self, text, seconds=2):
        self.said = text
        if self.said_timer:
            GLib.source_remove(self.said_timer)
        self.said_timer = GLib.timeout_add(int(seconds * 1000), self.unflash)
        self.hints()

    def unflash(self):
        self.said, self.said_timer = None, 0
        self.hints()
        return False

    def undoable(self):
        return self.skipped and time.monotonic() - self.skipped[1] < KEEP_S

    def status(self):
        if self.error:
            return self.error[0]
        if self.scrub is not None:
            return f"{clock(self.scrub)} / {clock(self.total())}"
        if self.stalled():
            return "Buffering"
        if self.sleep_at and self.sleep_at - time.monotonic() < 300:
            return self.sleep_text()
        if not self.playing and self.loading is None:
            return f"Paused {clock(self.position())}"
        return ""

    def stalled(self):
        return (self.seeking or (self.loading is not None and self.pipe)) and time.monotonic() - self.loaded > 0.3

    def show_page(self, page):
        if page in ("now", "sheet") and not self.now:
            page = "home"
        if page == "now" and self.pages.get_visible_child_name() in ("home", "channel", "search"):
            self.came_from = self.pages.get_visible_child_name()
        self.pages.set_visible_child_name(page)
        self.query.set_can_focus(page == "search")
        if page == "search" and not self.query.get_text() and not self.asked:
            self.query.grab_focus()
            self.keyboard(True)
        elif self.win:
            self.win.set_focus(None)
        self.swap()
        self.hints()

    def highlight(self, page, at):
        rows = self.lists[page]
        if self.at[page] is not None and (old := rows.get_row_at_index(self.at[page])):
            old.remove_css_class("highlight")
        self.at[page] = at
        row = rows.get_row_at_index(at)
        row.add_css_class("highlight")
        GLib.idle_add(lambda: self.reveal(page, row))
        if self.resting:
            GLib.source_remove(self.resting)
            self.resting = 0
        if self.items[page][at]["kind"] == "video":
            self.resting = GLib.timeout_add(800, lambda v=self.items[page][at]["id"]: setattr(self, "resting", 0) or self.prefetch(v) or False)
        self.hints()

    def reveal(self, page, row):
        ok, bounds = row.compute_bounds(self.lists[page])
        if ok:
            self.scrolls[page].get_vadjustment().clamp_page(bounds.get_y() - 40 * U, bounds.get_y() + bounds.get_height())
        return False

    def hints(self):
        if not hasattr(self, "view"):
            return
        page = self.pages.get_visible_child_name()
        busy = "loading" if self.busy or (page == "now" and (self.loading is not None or self.stalled())) else ""
        if page == "now" and self.ended:
            hints = {"tap": "media-skip-forward-symbolic" if self.next_up() else "", "left": "media-skip-backward-symbolic", "down": "view-list-symbolic", "label": self.said or "Finished"}
        elif page == "now":
            seek = "skip" if self.chapters else "seek"
            hints = {"tap": "view-refresh-symbolic" if self.error else "media-playback-pause-symbolic" if self.playing else "media-playback-start-symbolic",
                     "left": "edit-undo-symbolic" if self.undoable() else f"media-{seek}-backward-symbolic", "right": f"media-{seek}-forward-symbolic", "down": "view-fullscreen-symbolic",
                     "hold": "view-list-symbolic", "slide": "slow", "class": busy, "label": self.said or self.status()}
        else:
            at = self.at[page]
            item = self.items[page][at] if at is not None else {}
            kind, where = item.get("kind"), item.get("in")
            tap = "list-add-symbolic" if kind == "channel" and page == "search" and not self.followed(item["id"]) else "user-trash-symbolic" if kind == "queue" and self.now in self.data["queue"] else OPTIONS.get(kind, "input-keyboard-symbolic" if page == "search" else "")
            hints = {"tap": tap, "navigate": "1", "class": busy, "label": self.said or ("Offline" if not self.online() else "Updating channels" if self.updating else "")}
            if kind == "video":
                hints["right"] = "" if item["id"] in self.data["queue"] else "bookmark-new-symbolic"
                hints["left"] = "window-close-symbolic" if where in ("new", "channel") else "list-remove-symbolic" if where in ("queue", "cont") else ""
        if hints != self.hinted:
            self.hinted = hints
            self.hint(**hints)

    def gesture(self, gesture):
        page = self.pages.get_visible_child_name()
        moves, self.moves = self.moves, self.moves + [(gesture, time.monotonic())] if gesture.startswith("drag-") and gesture != "drag-end" else []
        if gesture == "drag-end" and len(moves) == 1 and time.monotonic() - moves[0][1] < 0.05:
            gesture = moves[0][0][5:]
        if gesture == "drag-end":
            return
        if gesture == "windowed" or (gesture == "back" and self.full):
            return self.set_full(False)
        if gesture == "back":
            if page == "home":
                return open_app("org.phoneos.Home")
            self.win.set_focus(None)
            self.keyboard(False)
            return self.show_page(("home" if self.ended and not self.next_up() else self.came_from) if page == "now" else "now" if page == "sheet" else "home")
        if page == "now":
            self.player_gesture(gesture)
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif gesture in ("left", "right") and self.at[page] is not None:
            self.side(page, self.items[page][self.at[page]], gesture.endswith("right"))
        elif gesture == "tap" and self.at[page] is not None:
            self.choose(page, self.at[page])
        elif gesture == "tap" and page == "search":
            self.query.grab_focus()
            self.keyboard(True)

    def player_gesture(self, gesture):
        if self.ended:
            if gesture == "tap" and self.next_up():
                self.play(self.next_up())
            elif gesture == "left":
                self.replay(self.chapters[-1][0] if self.chapters else max(self.total() - BACK_S, 0))
            elif gesture == "down":
                self.open_sheet()
        elif gesture == "tap":
            self.toggle(True if self.error else None)
        elif gesture == "left" and self.undoable():
            self.undo_skip()
        elif gesture in ("left", "right"):
            self.skip(1 if gesture == "right" else -1)
        elif gesture == "down":
            self.set_full(True)
        elif gesture == "hold":
            self.open_sheet()
        elif gesture.startswith("slide"):
            parts = gesture.split(":")
            if self.scrub_from is None:
                self.scrub_from = self.position()
            self.scrub = min(max(self.scrub_from + float(parts[1]) * min(self.total(), 600), 0), self.total())
            if parts[0] == "slide-end":
                self.seek(self.scrub)
                self.scrub = self.scrub_from = None
            self.tick()

    def shown(self, active):
        self.active = active
        if active:
            self.refresh()
        self.swap()
        self.mark()

    def lookup(self, text):
        if found := LINK.search(text):
            return found[1]
        words = set(re.findall(r"\w+", text.casefold())) - {"the", "a", "an", "video", "videos", "of", "about", "on", "latest", "new", "newest", "play", "from", "by"}
        cont, queue, new = self.sections()
        known = list(dict.fromkeys(queue + cont + new + list(self.data["videos"])))
        score = lambda v: len(words & set(re.findall(r"\w+", self.video(v).get("title", "").casefold())))
        best = max(known, key=score, default=None)
        if best and words and score(best) >= max(1, math.ceil(len(words) * 0.6)):
            return best
        channel = next((c for c in self.data["channels"] if c["title"].casefold() in text.casefold() or (words and words <= set(re.findall(r"\w+", c["title"].casefold())))), None)
        mine = sorted((v for v, m in self.data["videos"].items() if channel and m.get("channel_id") == channel["id"]), key=lambda v: -self.video(v)["published"])
        return mine[0] if mine else None

    def title(self, vid):
        return f"“{self.video(vid).get('title') or vid}”"

    def tool_find_videos(self, call_id, query, max_minutes=0):
        self.asked = (call_id, int(max_minutes or 0))
        self.open_search(query)

    def tool_play_video(self, call_id, video=""):
        if not video:
            if self.now and not self.ended:
                self.toggle(True)
                self.show_page("now")
                return f"Playing {self.title(self.now)}"
            if not self.next_up():
                return "There's nothing to resume and Up next is empty"
        vid = self.lookup(video) if video else self.next_up()
        if vid:
            self.play(vid)
            return f"Playing {self.title(vid)}"

        def done(result):
            if isinstance(result, Exception) or not result:
                return self.answer(call_id, f"I couldn't find a video for {video}")
            self.remember(result[0])
            self.play(result[0]["id"])
            self.answer(call_id, f"Playing {self.title(result[0]['id'])} by {result[0]['channel']}")

        self.work(lambda: [meta(e) for e in ytdlp("--flat-playlist", "-J", f"ytsearch1:{video}")["entries"]], done)

    def tool_open_file(self, call_id, path):
        p = Path(path)
        uri, vid = p.as_uri(), f"file{zlib.crc32(str(p).encode())}"
        info = {"id": vid, "title": p.stem, "channel": "", "channel_id": "", "published": int(p.stat().st_mtime), "length": GstPbutils.Discoverer.new(10 * Gst.SECOND).discover_uri(uri).get_duration() / Gst.SECOND,
                "live": False, "video": uri, "audio": uri, "chapters": [], "segments": [], "expire": 1 << 40}
        (CACHE / "info" / f"{vid}.json").write_text(json.dumps(info))
        self.remember(info)
        self.play(vid)
        return f"Playing {p.name}"

    def tool_control_video(self, call_id, action, amount=None):
        if action in ("theatre_on", "theatre_off"):
            self.set_theatre(action == "theatre_on")
            return f"Theatre view {'on' if self.data['theatre'] else 'off'}"
        if not self.now:
            return "Nothing is playing"
        if action == "resume" and self.ended:
            return f"{self.title(self.now)} has finished"
        if action in ("pause", "resume"):
            self.toggle(action == "resume")
            return "Paused" if action == "pause" else f"Playing {self.title(self.now)}"
        if action == "skip":
            self.jump(float(amount or FORWARD_S))
            return f"Skipped {'forward' if float(amount or 1) > 0 else 'back'} {abs(int(float(amount or FORWARD_S)))} seconds"
        if action == "speed":
            self.speed(min(max(float(amount), 0.5), 3.0) if amount else None)
            return f"Playing at {self.rate:g}×"
        if action == "sleep":
            minutes = int(float(amount or 0))
            self.snooze(None if minutes < 0 else minutes or "end")
            return "Sleep timer off" if minutes < 0 else f"Stopping in {minutes} minutes" if minutes else "Stopping at the end of this video"
        if action == "sleep_chapter":
            self.snooze("chapter")
            return "Stopping at the end of this chapter"
        if action == "keep_segment":
            if not self.skipped:
                return "Nothing was skipped"
            self.undo_skip()
            return "Playing the part I skipped"
        if action in ("fullscreen_on", "fullscreen_off"):
            self.set_full(action == "fullscreen_on")
            return "Full screen" if self.full else "There's no picture to show" if action == "fullscreen_on" else "Full screen off"
        if action in ("audio_only", "picture"):
            self.set_audio(action == "audio_only")
            return "Audio only" if self.audio_only else "Showing the picture"
        return f"I can't {action} a video"

    def tool_video_chapter(self, call_id, chapter):
        if not self.now or not self.chapters:
            return "This video has no chapters"
        if chapter.strip().casefold() == "list":
            return "; ".join(f"{i + 1}. {title} at {clock(start)}" for i, (start, title) in enumerate(self.chapters))
        here, wanted = self.chapter(self.position()) or 0, chapter.casefold().strip()
        if wanted in ("next", "previous", "back", "last", "start", "again"):
            at = here + 1 if wanted == "next" else here if wanted in ("start", "again") else here - 1
        elif wanted.isdigit():
            at = int(wanted) - 1
        else:
            words = set(re.findall(r"\w+", wanted))
            at = next((i for i, (_, title) in enumerate(self.chapters) if wanted in title.casefold()), None)
            at = at if at is not None else max(range(len(self.chapters)), key=lambda i: len(words & set(re.findall(r"\w+", self.chapters[i][1].casefold()))))
        at = min(max(at, 0), len(self.chapters) - 1)
        self.seek(self.chapters[at][0])
        self.toggle(True)
        return f"Chapter {at + 1}: {self.chapters[at][1]}"

    def tool_save_video(self, call_id, action, video=""):
        vid = self.lookup(video) if video else self.now
        if not vid:
            return f"I couldn't find {video}" if video else "Nothing is playing"
        if action == "dismiss":
            if vid not in self.data["dismissed"]:
                self.data["dismissed"].append(vid)
            self.enqueue(vid, False)
            return f"Dismissed {self.title(vid)}"
        if action == "remove" and vid in self.sections()[0]:
            self.data["progress"].pop(vid)
        self.enqueue(vid, action == "add")
        return f"Added {self.title(vid)} to Up next" if action == "add" else f"Took {self.title(vid)} off your lists"

    def tool_up_next(self, call_id):
        queue = self.data["queue"]
        if not queue:
            return "Up next is empty"
        return f"Up next: {len(queue)} {'video' if len(queue) == 1 else 'videos'}, {length(sum(self.video(v).get('length', 0) for v in queue))}: " + ", ".join(self.title(v) for v in queue[:5])

    def tool_new_videos(self, call_id, channel=""):
        new = [v for v in self.sections()[2] if channel.casefold() in self.video(v).get("channel", "").casefold()]
        if not new:
            return f"Nothing new from {channel} this week" if channel else "Nothing new this week"
        return f"{len(new)} new: " + "; ".join(f"{self.title(v)} by {self.video(v)['channel']}" for v in new[:6])

    def tool_follow_channel(self, call_id, channel, follow=True):
        if str(follow).lower() == "false":
            mine = next((c for c in self.data["channels"] if channel.casefold() in c["title"].casefold()), None)
            if not mine:
                return f"You don't follow {channel}"
            self.channel = mine["id"]
            self.fill_channel()
            return f"Stopped following {self.unsubscribe(mine['id'])}"

        def done(result):
            if isinstance(result, Exception):
                return self.answer(call_id, f"I couldn't find a channel called {channel}")
            self.subscribe(result["id"], result["title"])
            self.open_channel(result["id"])
            self.answer(call_id, f"Following {result['title']}")

        self.work(lambda: find_channel(channel), done)


Gst.init(None)
Videos().run(sys.argv)
