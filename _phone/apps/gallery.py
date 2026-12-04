import bisect
import hashlib
import json
import math
import queue
import re
import sys
import threading
import time
import urllib.request
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Gsk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from phoneos import SCREEN, U, App, log, open_app
from gi.repository import Gdk, GdkPixbuf, GLib, Graphene, Gsk, Gst, Gtk

PAD_ZOOM, MAX_ZOOM, SHARPEN, MAP = 3.0, 1000, 2.0, 96 * U
SIZES = ("thumbnail", "preview", "fullsize")
HOME = Path.home()
CACHE = HOME / ".cache/phoneos/gallery"
CACHE_CAP = 512 << 20
SERVERS = ["http://192.168.1.158:2283", "https://photos.andrewb.site"]
COLS, GAP = 3, 1
SCROLL_TAU = 0.06
CELL = (SCREEN.width - (COLS - 1) * GAP) // COLS
CARD = int(SCREEN.width - 24 * U)
ALBUM = int((SCREEN.width - 64 * U) / 2)
NONE = Gtk.INVALID_LIST_POSITION
SEGMENTS = ["Years", "Months", "All Photos"]
MOVES = {"drag-left": (0, -1), "drag-right": (0, 1), "drag-up": (-1, 0), "drag-down": (1, 0)}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
SPANS = {"day": 1, "week": 7, "month": 30, "year": 365}
FORMATS = ["%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d/%m/%Y", "%B %Y", "%b %Y"]
POSTER = 'filesrc location="{src}" ! decodebin ! videoconvert ! videoscale ! video/x-raw,width={w},pixel-aspect-ratio=1/1 ! jpegenc snapshot=true ! filesink location="{out}"'
CSS = f"""
gridview {{ background: #0f0f14; }}
gridview > child {{ padding: 0 {GAP}px {GAP}px 0; background: none; }}
gridview.cards > child, gridview.albums > child {{ padding: {6 * U}px; }}
gridview > child:selected .ring {{ border: {1.5 * U}px solid #3b82f6; }}
.cards .ring, .cover, .cover .ring {{ border-radius: {12 * U}px; }}
.bar {{ background: linear-gradient(to bottom, rgba(15,15,20,0.92), rgba(15,15,20,0)); padding: {8 * U}px {12 * U}px {24 * U}px; }}
.title {{ font-size: {24 * U}px; font-weight: 700; }}
.sub {{ color: #b4b4c4; font-size: {12 * U}px; }}
.seg {{ background: rgba(42,42,56,0.9); border-radius: 999px; padding: {3 * U}px; margin: {10 * U}px; }}
.tabs {{ margin: 0; }}
.seg button {{ background: none; border: none; box-shadow: none; color: #ffffff; font-size: {13 * U}px; font-weight: 600; padding: {5 * U}px {12 * U}px; border-radius: 999px; min-height: 0; }}
.seg button:checked {{ background: #44445a; }}
.dur, .fav {{ font-size: {11 * U}px; font-weight: 700; margin: {4 * U}px {6 * U}px; text-shadow: 0 0 {3 * U}px black; }}
.period {{ font-size: {26 * U}px; font-weight: 700; margin: {14 * U}px; text-shadow: 0 0 {6 * U}px black; }}
.name {{ font-size: {15 * U}px; margin-top: {6 * U}px; }}
.count {{ color: #9a9aa8; font-size: {13 * U}px; }}
.back {{ background: none; border: none; box-shadow: none; color: #3b82f6; font-size: {16 * U}px; }}
.photo {{ background: #000000; }}
.play {{ font-size: {48 * U}px; text-shadow: 0 0 {8 * U}px black; }}
"""


class Item:
    __slots__ = ("key", "when", "video", "seconds", "fav", "path")

    def __init__(self, key, when, video=False, seconds=None, fav=False, path=None):
        self.key, self.when, self.video, self.seconds, self.fav, self.path = key, when, video, seconds, fav, path


def box(children, **props):
    widget = Gtk.Box(**props)
    for child in children:
        widget.append(child)
    return widget


def clock(seconds):
    s = int(seconds or 0)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


NUMBERS = {w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split())}


def day_of(text):
    t = re.sub(r"^((on|last|this|the)\s+)+|,|\bof\b", " ", text.strip().casefold())
    t = " ".join(str(NUMBERS[w]) if w in NUMBERS else w for w in re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", t).split())
    today = date.today()
    if t in ("", "today", "now"):
        return today
    if t == "yesterday":
        return today - timedelta(days=1)
    if t == "day before yesterday":
        return today - timedelta(days=2)
    if t.isdigit() and 1 <= int(t) <= 31:
        month = today.replace(day=1) if int(t) <= today.day else (today.replace(day=1) - timedelta(days=1)).replace(day=1)
        try:
            return month.replace(day=int(t))
        except ValueError:
            return None
    if t in WEEKDAYS:
        return today - timedelta(days=(today.weekday() - WEEKDAYS.index(t) - 1) % 7 + 1)
    if m := re.fullmatch(r"(\d+|an?) (day|week|month|year)s? ago", t):
        return today - timedelta(days=(1 if m[1] in ("a", "an") else int(m[1])) * SPANS[m[2]])
    for fmt in FORMATS:
        try:
            return datetime.strptime(t, fmt).date()
        except ValueError:
            pass
    for fmt in ("%d %B", "%d %b", "%B %d", "%b %d"):
        try:
            day = datetime.strptime(f"{t} {today.year}", f"{fmt} %Y").date()
            return day if day <= today else day.replace(year=today.year - 1)
        except ValueError:
            pass
    return None


def immich_seconds(text):
    if not text:
        return None
    if not isinstance(text, str):
        return text / 1000
    h, m, s = text.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def local_item(path, video=False):
    return Item(str(path), datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"), video, path=path)


def local_items():
    out = []
    for folder, video, kinds in (("Pictures", False, (".jpg", ".jpeg", ".png")), ("Videos", True, (".mkv", ".mp4", ".webm"))):
        for path in (HOME / folder).glob("*"):
            if path.suffix.lower() in kinds:
                out.append(local_item(path, video))
    return out


class Immich:
    def __init__(self):
        token = HOME / ".config/PhoneOS/immich"
        self.token = token.read_text().strip() if token.exists() else None
        self.base = None

    def answers(self, base):
        try:
            return urllib.request.urlopen(f"{base}/api/server/ping", timeout=2).status == 200
        except OSError:
            return False

    def get(self, path, timeout=15):
        if not self.token:
            raise OSError("No Immich token")
        self.base = self.base or next((s for s in SERVERS if self.answers(s)), None)
        if not self.base:
            raise OSError("Immich offline")
        request = urllib.request.Request(f"{self.base}/api{path}", headers={"Authorization": f"Bearer {self.token}"})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:
                return reply.read()
        except OSError:
            self.base = None
            raise

    def json(self, path):
        return json.loads(self.get(path))

    def bucket(self, name):
        c = self.json(f"/timeline/bucket?size=MONTH&timeBucket={urllib.request.quote(name)}")
        out = []
        for i, key in enumerate(c["id"]):
            if not c["isTrashed"][i] and c["visibility"][i] == "timeline":
                when = datetime.fromisoformat(c["fileCreatedAt"][i][:19]) + timedelta(hours=c["localOffsetHours"][i] or 0)
                out.append([key, when.isoformat(), not c["isImage"][i], immich_seconds(c["duration"][i]), c["isFavorite"][i]])
        return out

    def library(self):
        names = [b["timeBucket"] for b in self.json("/timeline/buckets?size=MONTH")]
        with ThreadPoolExecutor(6) as pool:
            assets = [a for bucket in pool.map(self.bucket, names) for a in bucket]
        albums = {a["id"]: [a["id"], a["albumName"], a["assetCount"], a.get("albumThumbnailAssetId")] for a in self.json("/albums") + self.json("/albums?shared=true")}
        return {"assets": assets, "albums": sorted(albums.values(), key=lambda a: a[1].lower())}


class Loader:
    def __init__(self, immich):
        self.immich, self.jobs, self.mem, self.waiting = immich, queue.LifoQueue(), OrderedDict(), {}
        CACHE.mkdir(parents=True, exist_ok=True)
        for _ in range(4):
            threading.Thread(target=self.work, daemon=True).start()
        threading.Thread(target=self.trim, daemon=True).start()

    def cached(self, item, size):
        tex = self.mem.get((item.key, size))
        if tex:
            self.mem.move_to_end((item.key, size))
        return tex

    def get(self, item, size, done, alive):
        key = (item.key, size)
        if tex := self.cached(item, size):
            return done(tex)
        if key not in self.waiting:
            self.waiting[key] = []
            self.jobs.put((item, size))
        self.waiting[key].append((done, alive))

    def work(self):
        while True:
            item, size = self.jobs.get()
            tex = None
            if any(alive() for _, alive in self.waiting.get((item.key, size), [])):
                try:
                    tex = self.load(item, size)
                except Exception as e:
                    log(f"load {item.key} {size} failed: {e}")
            GLib.idle_add(self.finish, (item.key, size), tex)

    def finish(self, key, tex):
        if tex and key[1] != "fullsize":
            self.mem[key] = tex
            while len(self.mem) > 400:
                self.mem.popitem(last=False)
        for done, alive in self.waiting.pop(key, []):
            if tex and alive():
                done(tex)

    def load(self, item, size):
        if item.path and not item.video and size in ("preview", "fullsize"):
            return Gdk.Texture.new_from_filename(str(item.path))
        file = CACHE / f"{hashlib.md5(item.key.encode()).hexdigest()}.{size}"
        if item.video and item.path:
            dur = file.with_suffix(".dur")
            if dur.exists():
                item.seconds = float(dur.read_text())
        if file.exists():
            file.touch()
            return Gdk.Texture.new_from_filename(str(file))
        part = file.with_suffix(".part" + str(threading.get_ident()))
        if not item.path:
            part.write_bytes(self.immich.get(f"/assets/{item.key}/thumbnail?size={size}", timeout=60))
        elif item.video:
            item.seconds = poster(item.path, part, 360 if size == "thumbnail" else 1080)
            file.with_suffix(".dur").write_text(str(item.seconds))
        else:
            _, w, h = GdkPixbuf.Pixbuf.get_file_info(str(item.path))
            pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(item.path), 360 if w < h else -1, 360 if w >= h else -1, True)
            pix.apply_embedded_orientation().savev(str(part), "jpeg", ["quality"], ["85"])
        part.rename(file)
        return Gdk.Texture.new_from_filename(str(file))

    def trim(self):
        files = sorted((f.stat().st_mtime, f.stat().st_size, f) for f in CACHE.iterdir() if f.suffix in (".thumbnail", ".preview", ".fullsize"))
        total = sum(size for _, size, _ in files)
        for _, size, f in files:
            if total <= CACHE_CAP:
                break
            f.unlink(missing_ok=True)
            total -= size


def poster(src, out, width):
    pipe = Gst.parse_launch(POSTER.format(src=src, out=out, w=width))
    pipe.set_state(Gst.State.PLAYING)
    msg = pipe.get_bus().timed_pop_filtered(15 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    ok, duration = pipe.query_duration(Gst.Format.TIME)
    pipe.set_state(Gst.State.NULL)
    if not msg or msg.type != Gst.MessageType.EOS:
        raise OSError(f"no poster for {src}")
    return duration / Gst.SECOND if ok else 0


class Pager(Gtk.Widget):
    def __init__(self, app):
        super().__init__(hexpand=True, vexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.app, self.seq, self.at, self.tex, self.sizes = app, [], 0, {}, {}
        self.dx = self.dy = self.px = self.py = 0.0
        self.zoom, self.anim, self.tick_id, self.pinching = 1.0, None, 0, False
        self.mode, self.pad_from = None, None
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self.begin)
        drag.connect("drag-update", self.update)
        drag.connect("drag-end", self.end)
        pinch = Gtk.GestureZoom()
        pinch.connect("begin", self.pinch_begin)
        pinch.connect("scale-changed", self.pinch)
        pinch.connect("end", self.pinch_end)
        taps = Gtk.GestureClick()
        taps.connect("pressed", lambda g, n, x, y: n == 2 and self.toggle_zoom(x, y))
        for controller in (drag, pinch, taps):
            self.add_controller(controller)

    def show(self, seq, at):
        self.seq, self.at, self.tex, self.sizes = seq, at, {}, {}
        self.dx = self.dy = self.px = self.py = 0.0
        self.zoom = 1.0
        self.fetch()

    def item(self, k=0):
        i = self.at + k
        return self.app.items[self.seq[i]] if 0 <= i < len(self.seq) else None

    def fetch(self):
        items = [i for i in (self.item(), self.item(1), self.item(-1)) if i]
        tex, sizes = {}, {}
        for item in items:
            for size in ("thumbnail", "preview"):
                if t := self.tex.get(item.key) if self.sizes.get(item.key) == size else self.app.loader.cached(item, size):
                    tex[item.key], sizes[item.key] = t, size
            tex.setdefault(item.key, None)
        self.tex, self.sizes = tex, sizes
        for item in items:
            for size in ("thumbnail", "preview"):
                self.app.loader.get(item, size, lambda t, key=item.key, size=size: self.loaded(key, size, t), lambda key=item.key: key in self.tex)
        self.queue_draw()
        self.app.photo_changed(self.item())

    def loaded(self, key, size, tex):
        if key in self.tex and SIZES.index(size) >= SIZES.index(self.sizes.get(key, "thumbnail")):
            self.tex[key], self.sizes[key] = tex, size
            self.queue_draw()

    def fit(self, tex, zoom=1.0):
        w, h = self.get_width(), self.get_height()
        s = min(w / tex.get_width(), h / tex.get_height()) * zoom
        return tex.get_width() * s, tex.get_height() * s

    def clamp(self, zoom, px, py):
        tex = self.tex.get(self.item().key) if self.item() else None
        if not tex:
            return 0.0, 0.0
        w, h = self.fit(tex, zoom)
        mx, my = max(0, (w - self.get_width()) / 2), max(0, (h - self.get_height()) / 2)
        return min(max(px, -mx), mx), min(max(py, -my), my)

    def do_snapshot(self, snap):
        W, H = self.get_width(), self.get_height()
        shrink = 1 - min(self.dy / H, 1) * 0.4 if H else 1
        snap.append_color(Gdk.RGBA(red=0, green=0, blue=0, alpha=1 - min(self.dy / max(H, 1), 1) * 0.6), Graphene.Rect().init(0, 0, W, H))
        for k in (-1, 0, 1):
            item = self.item(k)
            tex = item and self.tex.get(item.key)
            if tex:
                w, h = self.fit(tex, self.zoom * shrink if k == 0 else 1)
                cx = W / 2 + k * (W + 16 * U) + self.dx + (self.px if k == 0 else 0)
                cy = H / 2 + (self.py + self.dy if k == 0 else 0)
                snap.append_scaled_texture(tex, Gsk.ScalingFilter.TRILINEAR, Graphene.Rect().init(cx - w / 2, cy - h / 2, w, h))
        item = self.item()
        tex = item and self.tex.get(item.key)
        if tex and self.zoom > 1.01:
            self.minimap(snap, tex, W, H)

    def minimap(self, snap, tex, W, H):
        w, h = self.fit(tex, self.zoom)
        left, top = W / 2 + self.dx + self.px - w / 2, H / 2 + self.py + self.dy - h / 2
        s = MAP / max(tex.get_width(), tex.get_height())
        mw, mh = tex.get_width() * s, tex.get_height() * s
        mx, my = W - mw - 12 * U, 12 * U
        snap.append_color(Gdk.RGBA(red=0, green=0, blue=0, alpha=0.6), Graphene.Rect().init(mx - 3 * U, my - 3 * U, mw + 6 * U, mh + 6 * U))
        snap.append_scaled_texture(tex, Gsk.ScalingFilter.LINEAR, Graphene.Rect().init(mx, my, mw, mh))
        x0, x1 = (min(max(v, 0), 1) for v in ((0 - left) / w, (W - left) / w))
        y0, y1 = (min(max(v, 0), 1) for v in ((0 - top) / h, (H - top) / h))
        frame = Gsk.RoundedRect().init_from_rect(Graphene.Rect().init(mx + x0 * mw, my + y0 * mh, (x1 - x0) * mw, (y1 - y0) * mh), 0)
        snap.append_border(frame, [1.5 * U] * 4, [Gdk.RGBA(red=1, green=1, blue=1, alpha=1)] * 4)

    def begin(self, g, x, y):
        self.settle()
        self.mode, self.p0, self.last, self.vel = None, (self.px, self.py), (time.monotonic(), 0.0, 0.0), (0.0, 0.0)

    def update(self, g, ox, oy):
        now = time.monotonic()
        t, lx, ly = self.last
        if now > t:
            self.vel, self.last = ((ox - lx) / (now - t), (oy - ly) / (now - t)), (now, ox, oy)
        if self.pinching:
            return
        if self.zoom > 1.01:
            self.px, self.py = self.clamp(self.zoom, self.p0[0] + ox, self.p0[1] + oy)
        elif self.mode is None and math.hypot(ox, oy) > 8 * U:
            self.mode = "page" if abs(ox) > abs(oy) else "close" if oy > 0 else "none"
        if self.mode == "page":
            self.dx = ox if self.item(-1 if ox > 0 else 1) else ox * 0.3
        elif self.mode == "close":
            self.dy = max(oy, 0)
        self.queue_draw()

    def end(self, g, ox, oy):
        vx, vy = self.vel
        if self.mode == "page":
            flick = getattr(self, "flick", False)
            step = 1 if ox < -self.get_width() / 4 or vx < -600 or (flick and vx < 0) else -1 if ox > self.get_width() / 4 or vx > 600 or (flick and vx > 0) else 0
            self.go(step if self.item(step) else 0)
        elif self.mode == "close":
            if self.dy > self.get_height() / 6 or vy > 600:
                self.app.close_photo()
            else:
                self.animate(dy=0)
        self.mode = None

    def slide(self, fraction):
        if self.zoom > 1.01:
            return
        if self.mode != "page":
            self.begin(None, 0, 0)
            self.mode = "page"
        self.update(None, fraction * self.get_width(), 0)

    def slide_end(self, fraction, speed, flick=False):
        if self.mode == "page":
            self.vel, self.flick = (speed * self.get_width(), 0.0), flick
            self.end(None, fraction * self.get_width(), 0)
            self.flick = False

    def go(self, step):
        self.settle()
        if not step:
            return self.animate(dx=0)
        if not self.item(step):
            return
        self.zoom, self.px, self.py = 1.0, 0.0, 0.0
        self.animate(lambda: self.moved(step), dx=-step * (self.get_width() + 16 * U))

    def moved(self, step):
        self.at, self.dx = self.at + step, 0.0
        self.fetch()
        self.app.hints()

    def toggle_zoom(self, x=None, y=None):
        W, H = self.get_width(), self.get_height()
        x, y = (W / 2, H / 2) if x is None else (x, y)
        if self.zoom > 1.01:
            return self.animate(self.app.hints, zoom=1.0, px=0.0, py=0.0)
        px, py = self.clamp(2.5, (W / 2 - x) * 1.5, (H / 2 - y) * 1.5)
        self.animate(self.app.hints, zoom=2.5, px=px, py=py)
        self.sharpen(2.5)

    def sharpen(self, zoom=None):
        item = self.item()
        if item and (zoom or self.zoom) > SHARPEN and self.sizes.get(item.key) != "fullsize" and not item.video and not item.path:
            self.app.loader.get(item, "fullsize", lambda t, key=item.key: self.loaded(key, "fullsize", t), lambda key=item.key: self.item() is not None and self.item().key == key)

    def pad_zoom(self, fraction):
        if self.pad_from is None:
            self.settle()
            self.pad_from = (self.zoom, self.px, self.py)
        z0, px0, py0 = self.pad_from
        self.zoom = min(max(z0 * math.exp(fraction * PAD_ZOOM), 1.0), MAX_ZOOM)
        self.sharpen()
        self.px, self.py = self.clamp(self.zoom, px0 * self.zoom / z0, py0 * self.zoom / z0)
        self.queue_draw()

    def pad_pan(self, dx, dy):
        if self.pad_from is None:
            self.settle()
            self.pad_from = (self.zoom, self.px, self.py)
        _, px0, py0 = self.pad_from
        self.px, self.py = self.clamp(self.zoom, px0 + dx, py0 + dy)
        self.queue_draw()

    def pad_end(self):
        self.pad_from = None
        self.app.hints()

    def pinch_begin(self, g, seq):
        self.settle()
        self.pinching, self.z0 = True, self.zoom
        _, cx, cy = g.get_bounding_box_center()
        self.q = ((cx - self.get_width() / 2 - self.px) / self.z0, (cy - self.get_height() / 2 - self.py) / self.z0)
        self.dx = self.dy = 0.0

    def pinch(self, g, scale):
        self.zoom = min(max(self.z0 * scale, 0.7), MAX_ZOOM)
        self.sharpen()
        _, cx, cy = g.get_bounding_box_center()
        self.px, self.py = self.clamp(self.zoom, cx - self.get_width() / 2 - self.q[0] * self.zoom, cy - self.get_height() / 2 - self.q[1] * self.zoom)
        self.queue_draw()

    def pinch_end(self, g, seq):
        if self.zoom < 1:
            self.animate(self.app.hints, zoom=1.0, px=0.0, py=0.0)
        else:
            self.app.hints()

    def animate(self, done=None, **target):
        self.settle()
        self.anim = (time.monotonic(), {k: (getattr(self, k), v) for k, v in target.items()}, done)
        if not self.get_mapped():
            return self.settle()
        if not self.tick_id:
            self.tick_id = self.add_tick_callback(self.tick)

    def tick(self, widget, frame_clock):
        start, props, done = self.anim
        f = min((time.monotonic() - start) / 0.25, 1)
        e = 1 - (1 - f) ** 3
        for k, (a, b) in props.items():
            setattr(self, k, a + (b - a) * e)
        self.queue_draw()
        if f < 1:
            return True
        self.tick_id, self.anim = 0, None
        if done:
            done()
        return False

    def settle(self):
        if not self.anim:
            self.pinching = False
            return
        _, props, done = self.anim
        if self.tick_id:
            self.remove_tick_callback(self.tick_id)
        self.tick_id, self.anim, self.pinching = 0, None, False
        for k, (_, b) in props.items():
            setattr(self, k, b)
        self.queue_draw()
        if done:
            done()


class Gallery(App):
    name = "Gallery"
    css = CSS

    def build(self):
        self.immich = Immich()
        self.loader = Loader(self.immich)
        self.items, self.extra, self.periods, self.albums, self.remote, self.pending = [], [], {}, [], {"assets": [], "albums": []}, None
        self.back_to = ""
        self.scroller_tick, self.scrolled_at = 0, 0.0
        self.status = Gtk.Label(css_classes=["sub"], halign=Gtk.Align.START, ellipsize=3, max_width_chars=1, hexpand=True, xalign=0)
        self.title = Gtk.Label(css_classes=["title"], halign=Gtk.Align.START)
        self.models = {name: Gtk.StringList() for name in ("Years", "Months", "All Photos", "albums", "album")}
        self.grids = {name: self.grid(name) for name in self.models}
        self.segment = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=150)
        for name in SEGMENTS:
            self.segment.add_named(self.scroller(name), name)
        self.grids["All Photos"].get_parent().get_vadjustment().connect("value-changed", lambda *_: self.dated())
        self.seg_buttons = self.switch(SEGMENTS, self.pick_segment)
        self.tabs = self.switch(["Library", "Albums"], self.pick_tab)
        library = Gtk.Overlay(child=self.segment)
        library.add_overlay(box(list(self.seg_buttons.values()), halign=Gtk.Align.CENTER, valign=Gtk.Align.END, css_classes=["seg"]))
        self.album_title = Gtk.Label(css_classes=["title"], hexpand=True, xalign=0)
        back = Gtk.Button(label="‹ Albums", css_classes=["back"])
        back.connect("clicked", lambda _: self.back())
        album = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        album.append(box([back], css_classes=["bar"]))
        album.append(box([self.album_title], margin_start=12 * U, margin_bottom=8 * U))
        album.append(self.scroller("album"))
        self.pager = Pager(self)
        self.photo_date = Gtk.Label(css_classes=["title"])
        self.photo_time = Gtk.Label(css_classes=["sub"])
        self.play = Gtk.Label(label="▶", css_classes=["play"], halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, can_target=False)
        photo = Gtk.Overlay(child=self.pager, css_classes=["photo"])
        top = box([self.photo_date, self.photo_time], orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.START, css_classes=["bar"], can_target=False)
        photo.add_overlay(top)
        photo.add_overlay(self.play)
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=150)
        top_level = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=200)
        top_level.add_named(library, "library")
        top_level.add_named(self.scroller("albums"), "albums")
        self.top_level = top_level
        browse = Gtk.Overlay(child=top_level)
        titles = box([self.title, self.status], orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        head = box([titles, box(list(self.tabs.values()), valign=Gtk.Align.START, css_classes=["seg", "tabs"])], valign=Gtk.Align.START, css_classes=["bar"])
        browse.add_overlay(head)
        for name, page in (("browse", browse), ("album", album), ("photo", photo)):
            self.pages.add_named(page, name)
        self.seg_buttons["All Photos"].set_active(True)
        self.tabs["Library"].set_active(True)
        self.load_cached()
        self.refresh()
        return self.pages

    def switch(self, names, picked):
        buttons, first = {}, None
        for name in names:
            b = Gtk.ToggleButton(label=name.replace(" Photos", ""))
            b.set_group(first)
            first = first or b
            b.connect("toggled", lambda b, n=name: b.get_active() and picked(n))
            buttons[name] = b
        return buttons

    def grid(self, name):
        kind = {"Years": "cards", "Months": "cards", "albums": "albums"}.get(name, "photos")
        cols = {"cards": 1, "albums": 2, "photos": COLS}[kind]
        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", lambda _, li: li.set_child(self.cell(kind)))
        factory.connect("bind", lambda _, li: self.bind(name, li))
        factory.connect("unbind", lambda _, li: setattr(li.get_child().pic, "want", None))
        select = Gtk.SingleSelection(model=self.models[name], autoselect=False, can_unselect=True)
        select.connect("selection-changed", lambda *_: self.hints())
        grid = Gtk.GridView(model=select, factory=factory, min_columns=cols, max_columns=cols, single_click_activate=True, css_classes=[kind])
        grid.connect("activate", lambda _, pos: self.open(name, pos))
        grid.cols = cols
        return grid

    def scroller(self, name):
        return Gtk.ScrolledWindow(child=self.grids[name], hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)

    def cell(self, kind):
        w, h = {"photos": (CELL, CELL), "cards": (CARD, CARD * 2 // 3), "albums": (ALBUM, ALBUM)}[kind]
        space = Gtk.Box()
        space.set_size_request(w, h)
        frame = Gtk.Overlay(child=space, overflow=Gtk.Overflow.HIDDEN, css_classes=["cover"] if kind != "photos" else [])
        frame.pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        frame.pic.want = None
        frame.label = Gtk.Label(css_classes=["period" if kind == "cards" else "dur"], halign=Gtk.Align.START if kind == "cards" else Gtk.Align.END, valign=Gtk.Align.START if kind == "cards" else Gtk.Align.END, xalign=0)
        frame.fav = Gtk.Label(css_classes=["fav"], halign=Gtk.Align.START, valign=Gtk.Align.END)
        for child in (frame.pic, frame.label, frame.fav, Gtk.Box(css_classes=["ring"])):
            frame.add_overlay(child)
            frame.set_clip_overlay(child, True)
        if kind != "albums":
            return frame
        outer = box([frame], orientation=Gtk.Orientation.VERTICAL)
        outer.pic, outer.label, outer.fav = frame.pic, frame.label, frame.fav
        outer.name, outer.count = Gtk.Label(css_classes=["name"], xalign=0, ellipsize=3), Gtk.Label(css_classes=["count"], xalign=0)
        outer.append(outer.name)
        outer.append(outer.count)
        return outer

    def bind(self, name, li):
        w, v = li.get_child(), int(li.get_item().get_string())
        if name in ("Years", "Months"):
            label, first, cover = self.periods[name][v]
            w.label.set_label(label)
            item, size = self.items[cover], "preview"
        elif name == "albums":
            title, count, item, _ = self.albums[v]
            w.name.set_label(title)
            w.count.set_label(f"{count:,}")
            size = "thumbnail"
        else:
            item, size = self.items[v], "thumbnail"
            w.fav.set_label("♥" if item.fav else "")
        self.picture(w, item, size)

    def picture(self, w, item, size):
        pic, video = w.pic, isinstance(w, Gtk.Overlay) and not w.label.has_css_class("period")
        pic.want = item and item.key
        pic.set_paintable(item and (self.loader.cached(item, size) or self.loader.cached(item, "thumbnail")))
        if video:
            w.label.set_label(clock(item.seconds) if item.video else "")
        if item:
            self.loader.get(item, size, lambda t: pic.want == item.key and self.painted(w, item, t, video), lambda: pic.want == item.key)

    def painted(self, w, item, tex, video):
        w.pic.set_paintable(tex)
        if video and item.video:
            w.label.set_label(clock(item.seconds))

    def load_cached(self):
        try:
            self.remote = json.loads((CACHE / "library.json").read_text())
        except (OSError, ValueError):
            pass
        self.rebuild()

    def refresh(self):
        self.status.set_label("Updating from Immich…" if self.immich.token else "Immich not signed in")
        threading.Thread(target=self.fetch_remote, daemon=True).start()

    def fetch_remote(self):
        try:
            remote = self.immich.library()
            (CACHE / "library.json").write_text(json.dumps(remote))
            GLib.idle_add(self.fetched, remote, "")
        except Exception as e:
            log(f"immich library failed: {e}")
            GLib.idle_add(self.fetched, None, f"Immich: {e}"[:60])

    def fetched(self, remote, error):
        self.status.set_label(error)
        if remote:
            self.pending = remote
            self.apply_pending()

    def apply_pending(self):
        if self.pending and self.pages.get_visible_child_name() == "browse":
            self.remote, self.pending = self.pending, None
            self.rebuild()

    def rebuild(self):
        items = local_items() + self.extra + [Item(*a) for a in self.remote["assets"]]
        items.sort(key=lambda i: i.when)
        if [i.key for i in items] == [i.key for i in self.items] and len(self.albums) == len(self.remote["albums"]) + 2:
            return
        log(f"library {len(items)} items")
        self.items, self.by_key = items, {i.key: n for n, i in enumerate(items)}
        for name, width in (("Years", 4), ("Months", 7)):
            groups = OrderedDict()
            for n, item in enumerate(items):
                groups.setdefault(item.when[:width], []).append(n)
            self.periods[name] = [(self.period_name(k), g[0], g[len(g) // 2]) for k, g in groups.items()]
            self.fill(name, range(len(self.periods[name])))
        self.fill("All Photos", range(len(items)))
        favs = [n for n, i in enumerate(items) if i.fav]
        mine = [n for n, i in enumerate(items) if i.path]
        self.albums = [("Favourites", len(favs), items[favs[-1]] if favs else None, favs), ("On this phone", len(mine), items[mine[-1]] if mine else None, mine)]
        for key, title, count, cover in self.remote["albums"]:
            self.albums.append((title, count, items[self.by_key[cover]] if cover in self.by_key else cover and Item(cover, ""), key))
        self.fill("albums", range(len(self.albums)))
        self.newest()

    def period_name(self, key):
        return key if len(key) == 4 else datetime.strptime(key, "%Y-%m").strftime("%B\n%Y")

    def fill(self, name, values):
        model = self.models[name]
        model.splice(0, model.get_n_items(), [str(v) for v in values])

    def newest(self):
        for name in SEGMENTS:
            n = self.models[name].get_n_items()
            if n:
                GLib.idle_add(self.grids[name].scroll_to, n - 1, Gtk.ListScrollFlags.NONE, None)
        GLib.idle_add(self.dated)

    def dated(self):
        page = self.top_level.get_visible_child_name()
        if page == "albums":
            return self.title.set_label("Albums")
        if self.segment.get_visible_child_name() != "All Photos" or not self.items:
            return self.title.set_label("Library")
        adj = self.grids["All Photos"].get_parent().get_vadjustment()
        n = min(int(adj.get_value() / (CELL + GAP)) * COLS, len(self.items) - 1)
        self.title.set_label(datetime.fromisoformat(self.items[n].when).strftime("%-d %b %Y"))

    def pick_segment(self, name):
        self.segment.set_visible_child_name(name)
        self.dated()
        self.hints()

    def pick_tab(self, name):
        self.top_level.set_visible_child_name(name.lower())
        self.dated()
        self.hints()

    def current(self):
        page = self.pages.get_visible_child_name()
        if page == "album":
            return "album"
        if page == "browse":
            return "albums" if self.top_level.get_visible_child_name() == "albums" else self.segment.get_visible_child_name()

    def open(self, name, pos):
        v = int(self.models[name].get_string(pos))
        if name in ("Years", "Months"):
            first = self.periods[name][v][1]
            self.seg_buttons["All Photos"].set_active(True)
            adj = self.grids["All Photos"].get_parent().get_vadjustment()
            GLib.idle_add(adj.set_value, first // COLS * (CELL + GAP))
        elif name == "albums":
            self.open_album(v)
        else:
            self.came_from = name
            self.pager.show([int(self.models[name].get_string(i)) for i in range(self.models[name].get_n_items())], pos)
            self.pages.set_visible_child_name("photo")
            self.hints()

    def open_album(self, v):
        title, count, _, source = self.albums[v]
        self.album_title.set_label(title)
        self.fill("album", source if isinstance(source, list) else [])
        self.pages.set_visible_child_name("album")
        self.hints()
        if isinstance(source, str):
            threading.Thread(target=self.fetch_album, args=(source,), daemon=True).start()
        elif source:
            GLib.idle_add(self.grids["album"].scroll_to, len(source) - 1, Gtk.ListScrollFlags.NONE, None)

    def fetch_album(self, key):
        try:
            assets = self.immich.json(f"/albums/{key}")["assets"]
            GLib.idle_add(self.album_loaded, sorted((self.by_key[a["id"]] for a in assets if a["id"] in self.by_key)))
        except Exception as e:
            GLib.idle_add(self.album_title.set_label, f"Album failed: {e}"[:40])

    def album_loaded(self, seq):
        if self.pages.get_visible_child_name() == "album":
            self.fill("album", seq)
            if seq:
                GLib.idle_add(self.grids["album"].scroll_to, len(seq) - 1, Gtk.ListScrollFlags.NONE, None)

    def photo_changed(self, item):
        if item:
            when = datetime.fromisoformat(item.when) if item.when else None
            self.photo_date.set_label(when.strftime("%-d %B %Y") if when else "")
            self.photo_time.set_label((when.strftime("%H:%M") if when else "") + (f"  ·  {clock(item.seconds)}" if item.video else ""))
            self.play.set_visible(item.video)

    def close_photo(self):
        if self.back_to:
            open_app(self.back_to)
            self.back_to = ""
        self.pager.settle()
        self.pages.set_visible_child_name("album" if self.came_from == "album" else "browse")
        self.grids[self.came_from].scroll_to(self.pager.at, Gtk.ListScrollFlags.NONE, None)
        self.pager.dy = 0.0
        self.hints()
        self.apply_pending()

    def back(self):
        page = self.pages.get_visible_child_name()
        if page == "photo":
            self.close_photo()
        elif page == "album":
            self.pages.set_visible_child_name("browse")
            self.hints()
            self.apply_pending()
        else:
            open_app("org.phoneos.Home")

    def gesture(self, gesture):
        page, name = self.pages.get_visible_child_name(), self.current()
        if gesture == "back":
            self.back()
        elif gesture.startswith(("wheel-next", "wheel-prev")):
            way, _, count = gesture.partition(":")
            step = int(count or 1) * (1 if way == "wheel-next" else -1)
            if page == "photo":
                self.pager.go(max(-self.pager.at, min(len(self.pager.seq) - 1 - self.pager.at, step)))
            else:
                self.step(name, step)
        elif page == "photo" and gesture.startswith(("zoom", "pan")):
            parts = gesture.split(":")
            if parts[0] == "zoom":
                self.pager.pad_zoom(float(parts[1]))
            elif parts[0] == "pan":
                self.pager.pad_pan(float(parts[1]), float(parts[2]))
            else:
                self.pager.pad_end()
        elif page == "photo" and gesture.startswith("slide"):
            parts = gesture.split(":")
            if parts[0] == "slide":
                self.pager.slide(float(parts[1]))
            else:
                self.pager.slide_end(float(parts[1]), float(parts[2]), parts[3:] == ["1"])
        elif page == "photo":
            if gesture in ("left", "right", "tap-left", "tap-right"):
                self.pager.go(1 if gesture in ("left", "tap-right") else -1)
            elif gesture == "tap":
                self.pager.toggle_zoom()
        elif gesture in MOVES:
            self.move(name, *MOVES[gesture])
        elif gesture == "tap":
            pos = self.grids[name].get_model().get_selected()
            if pos != NONE:
                self.open(name, pos)
        elif gesture == "right" and name != "albums" and page == "browse":
            self.tabs["Albums"].set_active(True)
        elif gesture == "left" and name == "albums":
            self.tabs["Library"].set_active(True)
        elif gesture == "down" and name in SEGMENTS:
            self.seg_buttons[SEGMENTS[(SEGMENTS.index(name) + 1) % 3]].set_active(True)

    def move(self, name, dr, dc):
        grid = self.grids[name]
        model, n = grid.get_model(), self.models[name].get_n_items()
        if not n:
            return
        at = model.get_selected()
        if at == NONE:
            at = n - 1
        else:
            r, c = divmod(at, grid.cols)
            c = min(max(c + dc, 0), grid.cols - 1)
            r = min(max(r + dr, 0), (n - 1) // grid.cols)
            at = min(r * grid.cols + c, n - 1)
        self.select(name, at)

    def step(self, name, by):
        model, n = self.grids[name].get_model(), self.models[name].get_n_items()
        if n:
            at = model.get_selected()
            self.select(name, n - 1 if at == NONE else min(max(at + by, 0), n - 1))

    def select(self, name, at):
        grid = self.grids[name]
        model, n = grid.get_model(), self.models[name].get_n_items()
        model.set_selected(at)
        adj = grid.get_parent().get_vadjustment()
        h = adj.get_upper() / ((n - 1) // grid.cols + 1)
        top = at // grid.cols * h
        self.scroll = adj, min(max(adj.get_value(), top + h - adj.get_page_size()), top)
        if not self.scroller_tick:
            self.scrolled_at = GLib.get_monotonic_time() / 1e6
            self.scroller_tick = grid.add_tick_callback(self.scroll_step)

    def scroll_step(self, grid, clock):
        adj, target = self.scroll
        now = clock.get_frame_time() / 1e6
        dt, self.scrolled_at = min(now - self.scrolled_at, 0.05), now
        value = adj.get_value()
        if abs(target - value) < 1:
            adj.set_value(target)
            self.scroller_tick = 0
            return False
        adj.set_value(value + (target - value) * (1 - math.exp(-dt / SCROLL_TAU)))
        return True

    def hints(self):
        page, name = self.pages.get_visible_child_name(), self.current()
        if page == "photo":
            if self.pager.zoom > 1.01:
                return self.hint(tap="zoom-out-symbolic", pan="1", zoom="1", edges="0")
            return self.hint(left="go-previous-symbolic", right="go-next-symbolic", tap="zoom-in-symbolic", slide="1", zoom="1", wheel="1", edgetaps="1")
        chosen = self.grids[name].get_model().get_selected() != NONE
        hints = {"tap": "go-next-symbolic" if chosen else "", "navigate": "1", "wheel": "1"}
        if name in SEGMENTS:
            hints.update(right="folder-pictures-symbolic", down="zoom-out-symbolic" if name == "All Photos" else "zoom-in-symbolic")
        elif name == "albums":
            hints.update(left="image-x-generic-symbolic")
        self.hint(**hints)

    def show_item(self, n):
        self.tabs["Library"].set_active(True)
        self.seg_buttons["All Photos"].set_active(True)
        self.came_from = "All Photos"
        self.pager.show(list(range(len(self.items))), n)
        self.pages.set_visible_child_name("photo")
        self.hints()

    def tool_show_latest_photo(self, call_id):
        self.rebuild()
        if not self.items:
            return "There are no photos"
        self.show_item(len(self.items) - 1)
        return f"Your latest {'video' if self.items[-1].video else 'photo'}, from {datetime.fromisoformat(self.items[-1].when):%-d %B %Y at %H:%M}"

    def tool_count_photos(self, call_id):
        if self.pages.get_visible_child_name() != "photo":
            self.rebuild()
        videos = sum(i.video for i in self.items)
        mine = sum(bool(i.path) for i in self.items)
        return f"{len(self.items) - videos:,} photos and {videos:,} videos, {mine:,} of them on this phone"

    def tool_show_photo_from(self, call_id, day=""):
        wanted = day_of(day)
        if not wanted:
            return f"I don't know which day {day} is"
        self.rebuild()
        if not self.items:
            return "There are no photos"
        whens = [i.when[:10] for i in self.items]
        at = bisect.bisect_left(whens, wanted.isoformat())
        same = bisect.bisect_right(whens, wanted.isoformat()) - at
        if not same:
            near = [n for n in (at - 1, at) if 0 <= n < len(whens)]
            at = min(near, key=lambda n: abs((date.fromisoformat(whens[n]) - wanted).days))
        self.show_item(at)
        shown = f"{date.fromisoformat(whens[at]):%A %-d %B %Y}"
        if same:
            return f"The first of {same} from {shown}" if same > 1 else f"The one from {shown}"
        return f"Nothing from {wanted:%-d %B %Y}; the nearest is from {shown}"

    def tool_open_file(self, call_id, path, back=""):
        p, self.back_to = Path(path), back
        self.rebuild()
        if str(p) not in self.by_key:
            self.extra.append(local_item(p))
            self.rebuild()
        self.show_item(self.by_key[str(p)])
        return f"Showing {p.name}"

    def shown(self, active):
        if active and self.items:
            self.rebuild()


Gst.init(None)
Gallery().run(sys.argv)
