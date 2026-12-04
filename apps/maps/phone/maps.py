import json
import math
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError

import gi

gi.require_version("Shumate", "1.0")
gi.require_version("Geoclue", "2.0")
from phoneos import U, App, background, label, length, log, open_app
from gi.repository import Gdk, Geoclue, GLib, Gtk, Shumate

PLACES = Path.home() / ".local/share/phoneos/places.json"
CONFIG = Path.home() / ".config/phoneos/maps.json"
CACHE = Path.home() / ".cache/phoneos/maps"
TILES = CACHE / "tiles"
LOOKUPS = CACHE / "lookups.json"
AGENT = "PhoneOS-Maps/0.1"
SERVERS = {"tiles": "https://tile.openstreetmap.org/{z}/{x}/{y}.png", "search": "https://nominatim.openstreetmap.org", "route": "https://valhalla1.openstreetmap.de/route", "mode": "walk"}
MODES = {"walk": ("pedestrian", "Walk", "walking"), "cycle": ("bicycle", "Cycle", "cycling"), "drive": ("auto", "Drive", "driving")}
ORDER = list(MODES)
FIXED = [float(v) for v in os.environ.get("PHONEOS_MAPS_AT", "").split(",") if v.strip()]
FRESH_S, LOOKUP_S, UNDO_S, FIX_WAIT_S = 7 * 86400, 30 * 86400, 6, 10
GATES, LAST = defaultdict(threading.Lock), {}
CSS = f"""
.heading {{ font-size: {28 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {8 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {9 * U}px {12 * U}px; min-height: {42 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.section {{ color: #7a7a8c; font-size: {12 * U}px; letter-spacing: 0.06em; margin: {12 * U}px {28 * U}px {4 * U}px; }}
.name {{ color: #ffffff; font-size: {16 * U}px; }}
.small {{ color: #9a9aa8; font-size: {13 * U}px; }}
.card {{ background: rgba(15, 15, 20, 0.94); border-radius: {16 * U}px; padding: {12 * U}px {16 * U}px; margin: {12 * U}px; }}
.card .name {{ font-size: {17 * U}px; font-weight: 700; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; font-weight: 400; border-radius: {12 * U}px; padding: {10 * U}px {14 * U}px; margin: {8 * U}px {16 * U}px; font-size: {14 * U}px; }}
.star {{ color: #f59e0b; }}
.pin {{ color: #ef4444; margin-bottom: {36 * U}px; }}
entry {{ background: #1c1c26; color: #ffffff; border: none; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {6 * U}px {24 * U}px; font-size: {18 * U}px; caret-color: #3b82f6; }}
entry.highlight {{ box-shadow: inset 0 0 0 {U}px #3b82f6; }}
"""


def get(url, body=None, polite=True):
    host = urllib.parse.urlsplit(url).netloc
    if polite:
        with GATES[host]:
            time.sleep(max(LAST.get(host, 0) + 1 - time.monotonic(), 0))
            LAST[host] = time.monotonic()
    log(f"fetch {url.split('?')[0]}")
    headers = {"User-Agent": AGENT, **({"Content-Type": "application/json"} if body else {})}
    return urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=20).read()


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(path)


def put(path, data):
    tmp = path.with_suffix(f".{threading.get_ident()}")
    tmp.write_bytes(data)
    tmp.replace(path)


def read(path, empty):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return empty


def apart(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 7917.5 * math.asin(math.sqrt(h))


def miles(m, spoken=False):
    if m < 0.1:
        return f"{max(round(m * 1760, -1), 10):.0f} {'yards' if spoken else 'yd'}"
    return f"{m:.1f} {'miles' if spoken else 'mi'}"


def decode(shape):
    points, i, at = [], 0, [0, 0]
    while i < len(shape):
        for n in range(2):
            value = shift = 0
            while True:
                b = ord(shape[i]) - 63
                i += 1
                value |= (b & 0x1F) << shift
                shift += 5
                if b < 0x20:
                    break
            at[n] += ~(value >> 1) if value & 1 else value >> 1
        points.append((at[0] / 1e6, at[1] / 1e6))
    return points


def place_of(result):
    parts = [p.strip() for p in result.get("display_name", "").split(",")]
    name = result.get("name") or parts[0]
    return {"name": name, "lat": float(result["lat"]), "lon": float(result["lon"]), "address": ", ".join(p for p in parts[:4] if p != name)}


def prune():
    files = sorted((p.stat().st_mtime, p.stat().st_size, p) for p in TILES.rglob("*") if p.is_file())
    total = sum(f[1] for f in files)
    if total > 200e6:
        while total > 150e6:
            _, size, path = files.pop(0)
            path.unlink(missing_ok=True)
            total -= size
    return total


class Tiles(Shumate.DataSource):
    def __init__(self, app, url):
        super().__init__()
        self.app, self.url, self.pool = app, url, ThreadPoolExecutor(2)

    def do_start_request(self, x, y, z, cancellable):
        request = Shumate.DataSourceRequest.new(x, y, z)
        path = TILES / str(z) / str(x) / f"{y}.png"
        if path.exists():
            fresh, data = time.time() - path.stat().st_mtime < FRESH_S, GLib.Bytes.new(path.read_bytes())
            GLib.idle_add(lambda: request.emit_data(data, fresh) and False)
            if fresh:
                return request
        self.app.busy_by(1)
        self.pool.submit(self.fetch, request, path, x, y, z, cancellable)
        return request

    def fetch(self, request, path, x, y, z, cancellable):
        old = path.read_bytes() if path.exists() else None
        tag = path.with_suffix(".etag")
        result = None
        try:
            if not (cancellable and cancellable.is_cancelled()):
                headers = {"User-Agent": AGENT, **({"If-None-Match": tag.read_text()} if old and tag.exists() else {})}
                with urllib.request.urlopen(urllib.request.Request(self.url.format(x=x, y=y, z=z), headers=headers), timeout=20) as r:
                    result, etag = r.read(), r.headers.get("ETag")
                path.parent.mkdir(parents=True, exist_ok=True)
                put(path, result)
                if etag:
                    put(tag, etag.encode())
        except HTTPError as e:
            if e.code == 304:
                path.touch()
                result = True
            else:
                result = e
        except Exception as e:
            result = e
        GLib.idle_add(self.done, request, old, result)

    def done(self, request, old, result):
        self.app.busy_by(-1, result)
        if isinstance(result, bytes):
            request.emit_data(GLib.Bytes.new(result), True)
        elif old:
            request.emit_data(GLib.Bytes.new(old), True)
        elif not request.is_completed():
            request.emit_error(GLib.Error(str(result or "cancelled")))
        return False


class Maps(App):
    name = "Maps"
    css = CSS

    def build(self):
        self.servers = {**SERVERS, **read(CONFIG, {})}
        self.places = read(PLACES, [])
        self.lookups = read(LOOKUPS, {})
        self.mode, self.busy, self.offline, self.clue, self.here, self.following = self.servers["mode"], 0, False, None, None, True
        self.place, self.route, self.problem, self.items, self.at, self.turn_at = None, None, "", [], None, None
        self.before, self.undo_timer, self.panned, self.z0, self.waiting, self.asked, self.naming, self.moves = None, 0, None, None, [], None, None, []
        TILES.mkdir(parents=True, exist_ok=True)
        background(prune, lambda total: log(f"tile cache {total / 1e6 if isinstance(total, int) else 0:.0f} MB"))

        self.simple = Shumate.SimpleMap(show_zoom_buttons=False, vexpand=True)
        self.simple.set_map_source(Shumate.RasterRenderer.new_full("osm", "OpenStreetMap", "© OpenStreetMap contributors", "https://www.openstreetmap.org/copyright", 0, 19, 256, Shumate.MapProjection.MERCATOR, Tiles(self, self.servers["tiles"])))
        self.simple.get_license().set_extra_text("Routes © Valhalla, FOSSGIS · Report a map issue: openstreetmap.org/fixthemap")
        self.simple.get_license().set_valign(Gtk.Align.START)
        self.simple.get_scale().set_valign(Gtk.Align.START)
        self.map, self.viewport = self.simple.get_map(), self.simple.get_viewport()
        self.viewport.set_min_zoom_level(2)
        self.path = Shumate.PathLayer.new(self.viewport)
        blue = Gdk.RGBA()
        blue.parse("#3b82f6")
        self.path.set_stroke_color(blue)
        self.path.set_stroke_width(6 * U)
        self.stars, self.pins = Shumate.MarkerLayer.new(self.viewport), Shumate.MarkerLayer.new(self.viewport)
        self.me = Shumate.Point(visible=False)
        self.pins.add_marker(self.me)
        for layer in (self.path, self.stars, self.pins):
            self.map.add_layer(layer)
        self.pin = Shumate.Marker(child=Gtk.Image(icon_name="mark-location-symbolic", pixel_size=int(36 * U), css_classes=["pin"]), visible=False)
        self.pins.add_marker(self.pin)
        start = FIXED[:2] or self.servers.get("last")
        self.viewport.set_zoom_level(15 if start else 6)
        self.map.center_on(*(start or (54.0, -2.5)))

        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"], valign=Gtk.Align.END, visible=False)
        self.lines = [label("", "name"), label("", "small", wrap=True), label("", "small", wrap=True)]
        for line in self.lines:
            self.card.append(line)
        view = Gtk.Overlay(child=self.simple)
        view.add_overlay(self.card)

        self.entry = Gtk.Entry(placeholder_text="Search OpenStreetMap")
        self.entry.connect("activate", lambda _: self.named(self.entry.get_text()) if self.naming else self.search(self.entry.get_text()))
        self.note = label("", "section", wrap=True)
        places = self.column(label("Places", "heading"), self.entry, self.note)
        self.list = self.listing(places, lambda at: self.choose(at))
        self.turns_heading = label("", "heading")
        turns = self.column(self.turns_heading)
        self.turns = self.listing(turns, lambda at: self.go_turn(at))

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        for name, page in (("map", view), ("places", places), ("turns", turns)):
            self.pages.add_named(page, name)
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.restore())
        self.draw_stars()
        self.located(FIXED and (FIXED + [10])[:3])
        return self.column(self.pages, self.undo)

    def column(self, *widgets):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in widgets:
            box.append(widget)
        return box

    def listing(self, box, chosen):
        rows = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        rows.connect("row-activated", lambda _, row: chosen(row.get_index()))
        box.append(Gtk.ScrolledWindow(child=rows, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        return rows

    def busy_by(self, n, result=None):
        was, off = self.busy, self.offline
        self.busy += n
        if result is not None:
            self.offline = isinstance(result, OSError) and not isinstance(result, HTTPError)
        if bool(was) != bool(self.busy) or off != self.offline:
            self.hints()

    def online(self, work, done):
        self.busy_by(1)

        def finish(result):
            self.busy_by(-1, result if isinstance(result, Exception) else True)
            done(result)

        background(work, finish)

    def trouble(self, e, unreachable, refused):
        log(f"trouble {e!r}")
        if isinstance(e, HTTPError) and (e.code in (403, 429) or e.code >= 500):
            return f"{urllib.parse.urlsplit(e.filename).netloc} is turning PhoneOS away (HTTP {e.code}). Try again in a minute."
        return refused if isinstance(e, HTTPError) else unreachable

    def lookup(self, kind, params, done):
        key = f"{kind}|" + "|".join(str(v) for v in params.values())
        hit = self.lookups.get(key)
        if hit and time.time() - hit["at"] < LOOKUP_S:
            log(f"lookup cached {key}")
            return done(hit["results"])

        def got(result):
            if not isinstance(result, Exception):
                self.lookups = {k: v for k, v in self.lookups.items() if time.time() - v["at"] < LOOKUP_S}
                self.lookups[key] = {"at": int(time.time()), "results": result}
                write(LOOKUPS, self.lookups)
            done(result)

        url = f"{self.servers['search']}/{kind}?" + urllib.parse.urlencode({**params, "format": "jsonv2"})
        self.online(lambda: json.loads(get(url)), got)

    def centre(self):
        return self.viewport.get_latitude(), self.viewport.get_longitude()

    def origin(self):
        return self.here[:2] if self.here else self.centre()

    def find(self, text, done):
        work = lambda: self.near(text, done)
        self.with_fix(work, work)

    def near(self, text, done):
        lat, lon = self.origin()
        box = ",".join(f"{v:.2f}" for v in (lon - 0.05, lat + 0.03, lon + 0.05, lat - 0.03))
        query = {"q": text.strip().casefold(), "viewbox": box, "limit": 10}

        def finish(results):
            found = [place_of(r) for r in results]
            done(sorted(found, key=lambda p: apart(self.origin(), (p["lat"], p["lon"]))))

        def near(result):
            if isinstance(result, Exception):
                return done(result)
            if result and result[0].get("importance", 0) >= 0.3:
                return finish(result)
            self.lookup("search", {**query, "bounded": 0}, lambda far: done(far) if isinstance(far, Exception) else finish([r for r in far if r.get("importance", 0) >= 0.6][:1] or result))

        self.lookup("search", {**query, "bounded": 1}, near)

    def saved(self, name):
        want = name.casefold().strip()
        return self.saved_exact(name) or next((p for p in self.places if want and want in p["name"].casefold()), None)

    def resolve(self, text, done):
        hit = self.saved(text)
        if hit:
            return done(hit)
        self.find(text, lambda r: done(r if isinstance(r, Exception) else r[0] if r else None))

    def search(self, text):
        self.win.set_focus(None)
        self.keyboard(False)
        if not text.strip():
            return self.fill_saved()
        self.note.set_label("Searching OpenStreetMap")
        self.fill([])

        def got(result):
            if isinstance(result, Exception):
                return self.note.set_label(self.trouble(result, "Can't reach OpenStreetMap search. Check Wi-Fi.", "OpenStreetMap search failed."))
            self.note.set_label(f"RESULTS FOR “{text.strip().upper()}”" if result else f"Nothing called “{text.strip()}” near here.")
            self.fill([{"kind": "result", "place": p} for p in result])
            if result:
                self.highlight(0)

        self.find(text, got)

    def fill_saved(self):
        self.note.set_label("SAVED PLACES" if self.places else "No saved places yet")
        self.fill([{"kind": "saved", "place": p} for p in sorted(self.places, key=lambda p: p["name"].casefold())])

    def fill(self, items):
        self.items, self.at = items, None
        self.list.remove_all()
        for item in items:
            p = item["place"]
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.append(label(("★ " if item["kind"] == "saved" else "") + p["name"], "name"))
            row.append(label(" · ".join(filter(None, (miles(apart(self.origin(), (p["lat"], p["lon"]))), p.get("address")))), "small"))
            self.list.append(row)
        self.hints()

    def highlight(self, at, rows=None):
        rows = rows or (self.turns if self.pages.get_visible_child_name() == "turns" else self.list)
        old = self.turn_at if rows is self.turns else self.at
        if old is not None and (row := rows.get_row_at_index(old)):
            row.remove_css_class("highlight")
        self.entry.remove_css_class("highlight")
        if rows is self.turns:
            self.turn_at = at
        else:
            self.at = at
        if at is None:
            self.entry.add_css_class("highlight")
        elif row := rows.get_row_at_index(at):
            row.add_css_class("highlight")
            GLib.idle_add(self.reveal, rows, row)
        self.hints()

    def reveal(self, rows, row):
        ok, bounds = row.compute_bounds(rows)
        if ok:
            rows.get_parent().get_parent().get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height() + 8 * U)
        return False

    def choose(self, at):
        self.show(self.items[at]["place"])

    def show(self, place):
        self.place, self.route, self.problem, self.following = place, None, "", False
        self.path.remove_all()
        self.pin.set_location(place["lat"], place["lon"])
        self.pin.set_visible(True)
        self.viewport.set_zoom_level(max(self.viewport.get_zoom_level(), 16))
        self.map.center_on(place["lat"], place["lon"])
        self.page("map")

    def page(self, name):
        self.naming = None
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name(name)
        if name == "places":
            self.entry.set_text("")
            self.fill_saved()
            self.highlight(0 if self.items else None)
        self.hints()

    def draw_stars(self):
        self.stars.remove_all()
        for p in self.places:
            self.stars.add_marker(Shumate.Marker(latitude=p["lat"], longitude=p["lon"], child=Gtk.Image(icon_name="starred-symbolic", pixel_size=int(16 * U), css_classes=["star"])))

    def store(self, places, undo=None):
        if undo:
            self.before = self.places
            self.undo.set_label(f"{undo}  ·  Pad › to undo")
            self.undo.set_visible(True)
            if self.undo_timer:
                GLib.source_remove(self.undo_timer)
            self.undo_timer = GLib.timeout_add_seconds(UNDO_S, lambda: setattr(self, "undo_timer", 0) or self.unoffer())
        elif self.before is not None:
            self.unoffer()
        self.places = places
        write(PLACES, places)
        self.draw_stars()
        if self.pages.get_visible_child_name() == "places" and not self.entry.get_text():
            at = self.at
            self.fill_saved()
            if self.items:
                self.highlight(min(at or 0, len(self.items) - 1))
        self.hints()

    def save(self, name, place):
        old = self.saved_exact(name)
        new = {"name": name, "lat": round(place["lat"], 6), "lon": round(place["lon"], 6), "address": place.get("address", ""), "saved": datetime.now().isoformat(timespec="seconds")}
        self.store([p for p in self.places if p is not old] + [new], f"Moved “{old['name']}”" if old else None)
        if self.place and (self.place is place or self.place["name"] == name):
            self.place = new
        self.hints()

    def saved_exact(self, name):
        return next((p for p in self.places if p["name"].casefold() == name.casefold().strip()), None)

    def forget(self, place):
        self.store([p for p in self.places if p is not place], f"Forgot “{place['name']}”")

    def restore(self):
        if self.before is not None:
            self.store(self.before)

    def unoffer(self):
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.before, self.undo_timer = None, 0
        self.undo.set_visible(False)
        self.hints()
        return False

    def go(self, place, mode, call_id=None):
        self.mode, self.place, self.problem = mode, place, ""
        self.asked, centre = (ticket := object()), self.centre()
        write(CONFIG, {**read(CONFIG, {}), "mode": mode})

        def ask():
            if ticket is not self.asked:
                return call_id is not None and self.answer(call_id, "Cancelled.")
            start = self.here[:2] if self.here else centre
            body = json.dumps({"locations": [{"lat": start[0], "lon": start[1]}, {"lat": place["lat"], "lon": place["lon"]}], "costing": MODES[mode][0],
                               "directions_options": {"units": "miles", "language": "en-GB"}}).encode()
            self.online(lambda: json.loads(get(self.servers["route"], body)), got)

        def got(result):
            if ticket is not self.asked:
                return call_id is not None and self.answer(call_id, "Cancelled.")
            if isinstance(result, Exception):
                self.route, self.problem = None, self.trouble(result, "Can't reach the route server. Check Wi-Fi.", f"No {MODES[mode][2]} route to {place['name']}.")
                self.hints()
                return call_id is not None and self.answer(call_id, ("No GPS fix, so from the map centre: " if not self.here else "") + self.problem)
            leg, summary = result["trip"]["legs"][0], result["trip"]["summary"]
            self.route = {"mode": mode, "to": place, "time": summary["time"], "length": summary["length"], "turns": leg["maneuvers"], "shape": decode(leg["shape"]), "centre": not self.here}
            self.path.remove_all()
            for lat, lon in self.route["shape"]:
                self.path.add_node(Shumate.Coordinate.new_full(lat, lon))
            self.fit(self.route["shape"])
            self.page("map")
            if call_id is not None:
                first = self.route["turns"][self.next_turn()]
                self.answer(call_id, ("No GPS fix, so from the map centre: " if self.route["centre"] else "") + f"{length(summary['time'])} {mode}, {miles(summary['length'], True)}. First, {first['instruction']}")

        self.hints()
        self.with_fix(ask, ask)

    def fit(self, points):
        lats, lons = [p[0] for p in points], [p[1] for p in points]
        w, h = max(self.map.get_width(), 100), max(self.map.get_height() - 140 * U, 100)
        merc = lambda la: math.log(math.tan(math.pi / 4 + math.radians(la) / 2))
        zx = math.log2(w * 360 / 256 / max(max(lons) - min(lons), 1e-5))
        zy = math.log2(h * 2 * math.pi / 256 / max(merc(max(lats)) - merc(min(lats)), 1e-7))
        self.following = False
        self.viewport.set_zoom_level(min(zx, zy, 17) - 0.3)
        self.map.center_on((max(lats) + min(lats)) / 2, (max(lons) + min(lons)) / 2)

    def next_turn(self):
        shape = self.route["shape"]
        near = min(range(len(shape)), key=lambda i: apart(self.origin(), shape[i])) if self.here and not self.route["centre"] else 0
        return next((i for i, m in enumerate(self.route["turns"]) if m["begin_shape_index"] >= near), len(self.route["turns"]) - 1)

    def go_turn(self, at):
        lat, lon = self.route["shape"][self.route["turns"][at]["begin_shape_index"]]
        self.following = False
        self.viewport.set_zoom_level(17)
        self.map.center_on(lat, lon)
        self.page("map")

    def open_turns(self):
        r = self.route
        self.turns_heading.set_label(f"{MODES[r['mode']][1]} · {length(r['time'])} · {miles(r['length'])}")
        self.turns.remove_all()
        for m in r["turns"]:
            row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            row.append(label(m["instruction"], "name", wrap=True))
            row.append(label(f"{miles(m['length'])} · {length(m['time'])}" if m["length"] else "", "small"))
            self.turns.append(row)
        self.pages.set_visible_child_name("turns")
        self.turn_at = None
        self.highlight(self.next_turn(), self.turns)

    def locate(self, on):
        if FIXED or bool(on) == bool(self.clue):
            return
        if not on:
            if self.here:
                write(CONFIG, {**read(CONFIG, {}), "last": list(self.here[:2])})
            self.clue, self.here = None, None
            self.me.set_visible(False)
            return self.hints()
        self.clue = True
        Geoclue.Simple.new("org.phoneos.Maps", Geoclue.AccuracyLevel.EXACT, None, self.clued)
        self.hints()

    def clued(self, _, result):
        try:
            clue = Geoclue.Simple.new_finish(result)
        except GLib.Error as e:
            log(f"geoclue {e.message}")
            self.clue, waiting, self.waiting = False, self.waiting, []
            for _, fail in waiting:
                fail()
            return self.hints()
        if not self.clue:
            return
        self.clue = clue
        clue.connect("notify::location", lambda *_: self.fixed())
        self.fixed()

    def fixed(self):
        where = self.clue and self.clue is not True and self.clue.get_location()
        if where:
            self.located((where.props.latitude, where.props.longitude, where.props.accuracy))

    def located(self, fix):
        if not fix:
            return self.hints()
        self.here = tuple(fix)
        self.me.set_location(*self.here[:2])
        self.me.set_visible(True)
        if self.following:
            self.map.center_on(*self.here[:2])
        waiting, self.waiting = self.waiting, []
        for then, _ in waiting:
            then()
        self.hints()

    def with_fix(self, then, fail):
        if self.here:
            return then()
        pair = (then, fail)
        self.waiting.append(pair)
        self.locate(True)

        def give_up():
            if pair in self.waiting:
                self.waiting.remove(pair)
                fail()
            return False

        GLib.timeout_add_seconds(FIX_WAIT_S, give_up)

    def follow(self):
        self.following = True
        if self.here:
            self.viewport.set_zoom_level(16)
            self.map.center_on(*self.here[:2])
        self.hints()

    def status(self):
        gps = f"{'VM' if FIXED else 'GPS'} ±{self.here[2]:.0f} m" if self.here else "Finding GPS" if self.clue else "No GPS"
        return "Offline" if self.offline else "Following" if self.following and self.here else gps

    def draw_card(self):
        r, p = self.route, self.place
        if r:
            turn = r["turns"][self.next_turn()]
            point = r["shape"][turn["begin_shape_index"]]
            lines = [f"{length(r['time'])} · {miles(r['length'])} · {MODES[r['mode']][1]}", f"Next: {turn['instruction']} · {miles(apart(self.origin(), point))}", "From the map centre (no GPS)" if r["centre"] else self.problem]
        elif p:
            lines = [p["name"] + (" ★" if self.saved_exact(p["name"]) else ""), p.get("address", ""), self.problem or (f"{miles(apart(self.here, (p['lat'], p['lon'])))} away" if self.here else "")]
        else:
            lines = ["", self.problem, ""]
        for line, text in zip(self.lines, lines):
            line.set_label(text or "")
            line.set_visible(bool(text))
        self.card.set_visible(any(lines))
        what = f"{MODES[r['mode']][2]} route to {r['to']['name']}, {length(r['time'])}, {miles(r['length'], True)}" if r else f"showing {p['name']}" if p else "map"
        self.state_text(f"Maps: {what}; {self.status()}")

    def hints(self):
        if not self.win:
            return
        page = self.pages.get_visible_child_name()
        common = {"label": self.status(), "class": "loading" if self.busy else ""}
        undo = "edit-undo-symbolic" if self.before is not None else ""
        if page == "places":
            item = self.items[self.at] if self.at is not None and self.at < len(self.items) else None
            return self.hint(navigate="1", tap="mark-location-symbolic" if item else "input-keyboard-symbolic", left="user-trash-symbolic" if item and item["kind"] == "saved" else "", right=undo, **common)
        if page == "turns":
            return self.hint(navigate="1", tap="mark-location-symbolic", **common)
        self.draw_card()
        icon = lambda step: f"maps-{ORDER[(ORDER.index(self.route['mode']) + step) % 3]}-symbolic"
        if self.route:
            sides = {"tap": "view-list-symbolic", "left": icon(-1), "right": undo or icon(1)}
        elif self.place:
            sides = {"tap": f"maps-{self.mode}-symbolic", "right": undo or ("starred-symbolic" if not self.saved_exact(self.place["name"]) else "non-starred-symbolic"), "down": "view-list-symbolic", "hold": "document-edit-symbolic"}
        else:
            sides = {"tap": "system-search-symbolic", "down": "view-list-symbolic", "right": undo or ("mark-location-symbolic" if self.here else "")}
        self.hint(pan="1", zoom="1", up="find-location-symbolic", **sides, **common)

    def gesture(self, g):
        page = self.pages.get_visible_child_name()
        moves, self.moves = self.moves, self.moves + [(g, time.monotonic())] if g.startswith("drag-") and g != "drag-end" else []
        g = moves[0][0][5:] if g == "drag-end" and len(moves) == 1 and time.monotonic() - moves[0][1] < 0.05 else g
        if g == "right" and self.before is not None:
            return self.restore()
        if g == "back":
            if page != "map":
                return self.page("map")
            self.asked = None
            if self.route:
                self.route, self.problem = None, ""
                self.path.remove_all()
            elif self.place or self.problem:
                self.place, self.problem = None, ""
                self.pin.set_visible(False)
            else:
                return open_app("org.phoneos.Home")
            return self.hints()
        if page != "map":
            return self.listed(g, page)
        if g.startswith("pan:"):
            dx, dy = map(float, g.split(":")[1:])
            px, py = self.panned or (0, 0)
            self.panned, self.following = (dx, dy), False
            w, h = self.map.get_width(), self.map.get_height()
            self.map.center_on(*self.viewport.widget_coords_to_location(self.map, w / 2 - (dx - px), h / 2 - (dy - py)))
        elif g.startswith("zoom:"):
            self.z0 = self.viewport.get_zoom_level() if self.z0 is None else self.z0
            self.viewport.set_zoom_level(min(max(self.z0 + 4 * float(g[5:]), 2), 19))
        elif g in ("pan-end", "zoom-end", "drag-end"):
            self.panned = self.z0 = None
            self.hints()
        elif g == "up":
            self.follow()
        elif g == "tap" and self.route:
            self.open_turns()
        elif g == "tap" and self.place:
            self.go(self.place, self.mode)
        elif g == "tap":
            self.page("places")
            self.highlight(None)
            self.type()
        elif g in ("left", "right") and self.route:
            self.go(self.route["to"], ORDER[(ORDER.index(self.route["mode"]) + (1 if g == "right" else -1)) % 3])
        elif g == "right" and self.place:
            old = self.saved_exact(self.place["name"])
            self.forget(old) if old else self.save(self.place["name"], self.place)
        elif g == "right" and self.here:
            self.show({"name": "Here", "lat": self.here[0], "lon": self.here[1], "address": ""})
        elif g == "hold" and self.place and not self.route:
            place = self.place
            self.page("places")
            self.naming = place
            self.note.set_label("SAVE THIS PLACE AS")
            self.fill([])
            self.entry.set_text(place["name"])
            self.highlight(None)
            self.type()
        elif g == "down" and not self.route:
            self.page("places")

    def listed(self, g, page):
        rows, at, count = (self.turns, self.turn_at, len(self.route["turns"])) if page == "turns" else (self.list, self.at, len(self.items))
        if g in ("drag-up", "drag-down") and count:
            step = -1 if g == "drag-up" else 1
            self.highlight(0 if at is None else None if page == "places" and at + step < 0 else min(max(at + step, 0), count - 1), rows)
        elif g == "tap" and page == "turns" and at is not None:
            self.go_turn(at)
        elif g == "tap" and at is not None:
            self.choose(at)
        elif g == "tap":
            self.type()
        elif page == "places" and g == "left" and at is not None and self.items[at]["kind"] == "saved":
            self.forget(self.items[at]["place"])

    def named(self, text):
        place = self.naming
        if not text.strip():
            return self.page("places")
        self.save(text.strip(), place)
        self.show(self.saved_exact(text.strip()))

    def type(self):
        self.entry.grab_focus()
        self.keyboard(True)

    def shown(self, active):
        self.locate(active)
        if active:
            self.hints()

    def tool_find_place(self, call_id, query):
        def got(result):
            if isinstance(result, Exception):
                return self.answer(call_id, self.trouble(result, "I can't reach OpenStreetMap search.", "OpenStreetMap search failed."))
            if not result:
                return self.answer(call_id, f"I couldn't find {query} near " + ("here." if self.here else "the map centre (no GPS fix)."))
            self.entry.set_text(query)
            self.note.set_label(f"RESULTS FOR “{query.upper()}”")
            self.fill([{"kind": "result", "place": p} for p in result])
            near = "; ".join(f"{p['name']}, {miles(apart(self.origin(), (p['lat'], p['lon'])), True)}" for p in result[:3])
            self.show(result[0])
            self.answer(call_id, ("No GPS fix, so from the map centre: " if not self.here else "") + f"Nearest: {near}. Showing {result[0]['name']}.")

        self.find(query, got)

    def tool_show_place(self, call_id, place):
        def got(found):
            if isinstance(found, Exception) or not found:
                return self.answer(call_id, f"I couldn't find {place}.")
            self.show(found)
            self.answer(call_id, f"Showing {found['name']}" + (f", {found['address']}." if found.get("address") else "."))

        self.resolve(place, got)

    def tool_route_to(self, call_id, place, mode="walk"):
        def got(found):
            if isinstance(found, Exception) or not found:
                return self.answer(call_id, f"I couldn't find {place}.")
            self.go(found, mode if mode in MODES else "walk", call_id)
            self.show(found)

        self.resolve(place, got)

    def tool_where_am_i(self, call_id):
        def then():
            lat, lon, acc = self.here

            def got(result):
                where = place_of(result) if isinstance(result, dict) and "lat" in result else None
                text = ", ".join(where["address"].split(", ")[:2]) or where["name"] if where else f"{lat:.5f}, {lon:.5f}"
                self.answer(call_id, f"{text} (GPS, within {acc:.0f} metres).")

            self.lookup("reverse", {"lat": f"{lat:.4f}", "lon": f"{lon:.4f}", "zoom": 18}, got)

        self.with_fix(then, lambda: self.answer(call_id, "I can't get a GPS fix yet."))

    def tool_save_place(self, call_id, name, place=None):
        name = name.strip().title() if name.islower() else name.strip()

        def keep(found):
            if isinstance(found, Exception) or not found:
                return self.answer(call_id, f"I couldn't find {place}.")
            self.save(name, found)
            if not self.route:
                self.show(self.saved_exact(name))
            self.answer(call_id, f"Saved {name}.")

        here = lambda: keep({"lat": self.here[0], "lon": self.here[1], "address": ""})
        if place and place.casefold().strip() not in ("here", "this", "current location", "my location"):
            return self.resolve(place, keep)
        if not place and self.place:
            return keep(self.place)
        self.with_fix(here, lambda: self.answer(call_id, "I can't get a GPS fix yet."))

    def tool_forget_place(self, call_id, name):
        hit = self.saved(name)
        if not hit:
            return f"There's no saved place called {name}."
        self.forget(hit)
        return f"Forgot {hit['name']}."

    def tool_read_directions(self, call_id, count=5):
        if not self.route:
            return "There's no route."
        turns = self.route["turns"][self.next_turn():][: max(int(count), 1)]
        return " ".join(f"{m['instruction']} {m.get('verbal_post_transition_instruction', '')}".strip() for m in turns)

    def tool_clear_route(self, call_id):
        if not self.route:
            return "There's no route."
        self.route, self.asked = None, None
        self.path.remove_all()
        self.page("map")
        return "Route cleared."


Maps().run(sys.argv)
