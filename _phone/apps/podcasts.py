import math
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
from phoneos import SPONSOR, U, App, background, clock, key, label, length, log, open_app, pause_others, sections
from gi.repository import Gdk, GLib, Gst, Gtk, Pango

DATA = Path.home() / ".config/phoneos/podcasts.json"
CACHE = Path.home() / ".cache/phoneos/podcasts"
BAR = Path.home() / ".cache/phoneos/bar/Podcasts"
NS = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd", "podcast": "https://podcastindex.org/namespace/1.0"}
AGENT = {"User-Agent": "PhoneOS-Podcasts/1.0"}
SPEEDS = (1.0, 1.2, 1.5, 1.8, 2.0)
SLEEPS = (None, 15, 30, 60, "end")
BACK_S, FORWARD_S, SAVE_S, FRESH_S, UNDO_S, DONE_S, LAND_S = 15, 30, 5, 1800, 6, 30, 5
CSS = f"""
.crumb {{ color: #66667a; font-size: {12 * U}px; margin: {16 * U}px {24 * U}px 0; }}
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {4 * U}px {24 * U}px {12 * U}px; }}
list {{ background: none; margin: 0 {16 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: {8 * U}px {12 * U}px; min-height: {44 * U}px; margin-bottom: {2 * U}px; }}
list > row.highlight {{ background: #1c1c28; }}
.section {{ color: #7a7a8c; font-size: {12 * U}px; letter-spacing: 0.06em; margin: {12 * U}px {12 * U}px {4 * U}px; }}
.small {{ color: #9a9aa8; font-size: {12 * U}px; }}
.name {{ color: #ffffff; font-size: {16 * U}px; }}
.done {{ color: #7a7a8c; }}
.new {{ color: #3b82f6; font-size: {12 * U}px; font-weight: 700; }}
.thumb {{ border-radius: {10 * U}px; background: #1c1c28; }}
.art {{ border-radius: {24 * U}px; margin: {8 * U}px {24 * U}px {16 * U}px; background: #1c1c28; }}
.title {{ font-size: {22 * U}px; font-weight: 700; margin: 0 {24 * U}px; }}
.show {{ color: #b4b4c4; font-size: {16 * U}px; margin: {4 * U}px {24 * U}px {12 * U}px; }}
.note {{ color: #9a9aa8; font-size: {15 * U}px; margin: {12 * U}px {24 * U}px; }}
.chips {{ color: #e8e8ee; font-size: {13 * U}px; font-weight: 700; margin: {4 * U}px {24 * U}px {12 * U}px; }}
progressbar {{ margin: 0 {24 * U}px; }}
list progressbar {{ margin: {4 * U}px 0 0; }}
progressbar trough {{ background: #2a2a38; border-radius: 999px; min-height: {4 * U}px; border: none; }}
progressbar progress {{ background: #ffffff; border-radius: 999px; min-height: {4 * U}px; min-width: 0; border: none; }}
list progressbar trough, list progressbar progress {{ min-height: {3 * U}px; }}
list progressbar progress {{ background: #3b82f6; }}
.bar {{ margin: 0 {24 * U}px; }}
.part {{ color: #ffffff; font-size: {15 * U}px; font-weight: 700; margin: 0 {24 * U}px; }}
.after {{ color: #7a7a8c; font-size: {13 * U}px; margin: {2 * U}px {24 * U}px 0; }}
.times {{ color: #9a9aa8; font-size: {12 * U}px; font-feature-settings: "tnum"; margin: {8 * U}px {24 * U}px; }}
entry {{ background: #1c1c26; color: #ffffff; border: none; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {6 * U}px {24 * U}px; font-size: {18 * U}px; caret-color: #3b82f6; }}
"""


def fetch(url, timeout=20):
    return urllib.request.urlopen(urllib.request.Request(url, headers=AGENT), timeout=timeout).read()


def seconds(text):
    parts = [p for p in (text or "").strip().split(":") if p.strip().isdigit()]
    return sum(int(p) * 60 ** i for i, p in enumerate(reversed(parts)))


def stamp(text):
    try:
        return parsedate_to_datetime(text).timestamp()
    except (TypeError, ValueError):
        return 0


def parse(xml):
    channel = ET.fromstring(xml).find("channel")
    image = channel.find("itunes:image", NS)
    episodes = []
    for item in channel.findall("item"):
        enclosure = item.find("enclosure")
        if enclosure is None or not enclosure.get("url"):
            continue
        chapters = item.find("podcast:chapters", NS)
        notes = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or item.findtext("description") or item.findtext("itunes:summary", "", NS)
        episodes.append({"sections": sections(notes), "guid": (item.findtext("guid") or enclosure.get("url")).strip(), "title": (item.findtext("title") or "").strip(), "url": enclosure.get("url"),
                         "date": stamp(item.findtext("pubDate")), "length": seconds(item.findtext("itunes:duration", "", NS)), "chapters": chapters.get("url") if chapters is not None else None})
    episodes.sort(key=lambda e: e["date"], reverse=True)
    return {"title": (channel.findtext("title") or "").strip(), "art": image.get("href") if image is not None else channel.findtext("image/url"), "episodes": episodes}


def search(text):
    url = "https://itunes.apple.com/search?" + urllib.parse.urlencode({"media": "podcast", "limit": 25, "term": text})
    return [{"feed": r["feedUrl"], "title": r.get("collectionName", ""), "author": r.get("artistName", ""), "art": r.get("artworkUrl600") or r.get("artworkUrl100")}
            for r in json.loads(fetch(url)).get("results", []) if r.get("feedUrl")]


def day(ts):
    days = (time.time() - ts) / 86400
    return "Today" if days < 1 else time.strftime("%A", time.localtime(ts)) if days < 6 else time.strftime("%-d %b", time.localtime(ts))


class Podcasts(App):
    name = "Podcasts"
    css = CSS

    def build(self):
        CACHE.mkdir(parents=True, exist_ok=True)
        try:
            self.data = json.loads(DATA.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.data = {"shows": [], "progress": {}, "now": None, **self.data}
        self.feeds = {}
        for show in self.data["shows"]:
            cached = CACHE / f"{key(show['feed'])}.json"
            if cached.exists():
                self.feeds[show["feed"]] = json.loads(cached.read_text())
        self.items = {"home": [], "show": [], "search": [], "sections": []}
        self.at = {page: None for page in self.items}
        self.lists, self.scrolls, self.notes = {}, {}, {}
        self.show_feed, self.came_from, self.removed, self.undo_timer = None, "home", None, 0
        self.playing, self.rate, self.sleep, self.sleep_at, self.chapters, self.loading = False, 1.0, None, None, [], None
        self.saved, self.refreshed, self.searching, self.scrub, self.scrub_from, self.target, self.active = 0, 0, 0, None, None, None, False
        self.player = Gst.ElementFactory.make("playbin")
        self.player.set_property("audio-filter", Gst.ElementFactory.make("scaletempo"))
        bus = self.player.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", lambda *_: self.finished())
        bus.connect("message::error", self.failed)
        bus.connect("message::async-done", lambda *_: self.started())
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150, vexpand=True)
        for page, crumb, heading in (("home", "", "Podcasts"), ("show", "Podcasts", ""), ("search", "Podcasts", "Add a show"), ("sections", "Now playing", "Sections")):
            self.pages.add_named(self.list_page(page, crumb, heading), page)
        self.pages.add_named(self.now_page(), "now")
        if self.data["now"]:
            self.cue()
        self.fill_home()
        self.refresh()
        GLib.timeout_add(250, self.tick)
        self.show_page("home")
        self.mark()
        return self.pages

    def list_page(self, page, crumb, heading):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if crumb:
            box.append(label(crumb, "crumb"))
        title = label(heading, "heading")
        if page == "show":
            self.show_title = title
        box.append(title)
        if page == "search":
            self.query = Gtk.SearchEntry(placeholder_text="Podcast name")
            self.query.connect("search-changed", lambda _: self.search_later())
            self.query.connect("activate", lambda _: self.searched())
            box.append(self.query)
        self.notes[page] = label("", "note", visible=False, wrap=True)
        box.append(self.notes[page])
        self.lists[page] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[page].connect("row-activated", lambda _, row, p=page: self.choose(p, row.get_index()))
        if page == "home":
            self.lists[page].set_header_func(self.header)
        self.scrolls[page] = Gtk.ScrolledWindow(child=self.lists[page], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        box.append(self.scrolls[page])
        return box

    def now_page(self):
        self.art = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, css_classes=["art"], overflow=Gtk.Overflow.HIDDEN, vexpand=True)
        self.np_title = Gtk.Label(wrap=True, lines=2, ellipsize=Pango.EllipsizeMode.END, justify=Gtk.Justification.CENTER, css_classes=["title"])
        self.np_show = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, css_classes=["show"])
        self.bar = Gtk.DrawingArea(content_height=int(10 * U), css_classes=["bar"])
        self.bar.set_draw_func(self.draw_bar)
        self.bar_at = 0
        self.times = [Gtk.Label(), Gtk.Label(ellipsize=Pango.EllipsizeMode.END), Gtk.Label()]
        row = Gtk.CenterBox(css_classes=["times"], start_widget=self.times[0], center_widget=self.times[1], end_widget=self.times[2])
        self.part = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, css_classes=["part"])
        self.after = Gtk.Label(ellipsize=Pango.EllipsizeMode.END, css_classes=["after"])
        self.chips = Gtk.Label(css_classes=["chips"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.art, self.np_title, self.np_show, self.bar, row, self.part, self.after, self.chips):
            box.append(widget)
        return box

    def thumb(self, url, size=48):
        picture = Gtk.Image(pixel_size=int(size * U), css_classes=["thumb"], overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        self.show_art(picture, url)
        return picture

    def show_art(self, picture, url):
        if not url:
            return
        path = CACHE / f"{key(url)}.img"
        if path.exists():
            return picture.set_from_paintable(Gdk.Texture.new_from_filename(str(path))) if isinstance(picture, Gtk.Image) else picture.set_paintable(Gdk.Texture.new_from_filename(str(path)))

        def got(result):
            if not isinstance(result, Exception):
                self.show_art(picture, url)

        background(lambda: path.write_bytes(fetch(url)), got)

    def episode(self, feed, guid):
        return next((e for e in self.feeds.get(feed, {}).get("episodes", []) if e["guid"] == guid), None)

    def show_of(self, feed):
        return next((s for s in self.data["shows"] if s["feed"] == feed), {"feed": feed, "title": self.feeds.get(feed, {}).get("title", ""), "art": None})

    def progress(self, guid):
        return self.data["progress"].get(guid, {})

    def fresh(self, feed, e):
        return not self.progress(e["guid"]) and time.time() - e["date"] < 7 * 86400

    def fill_home(self):
        items = [{"kind": "now"}] if self.current() else []
        if self.removed:
            items.append({"kind": "undo"})
        going = sorted(((g, p) for g, p in self.data["progress"].items() if p.get("at") and not p.get("played")), key=lambda x: x[1].get("when", 0), reverse=True)
        for guid, p in going:
            if self.data["now"] and guid == self.data["now"]["guid"]:
                continue
            if (e := self.episode(p.get("feed"), guid)) and len(items) < 6:
                items.append({"kind": "episode", "feed": p["feed"], "ep": e})
        items.append({"kind": "add"})
        items += [{"kind": "show", "feed": s["feed"]} for s in self.data["shows"]]
        self.fill("home", items)
        names = ", ".join(s["title"] for s in self.data["shows"])
        self.context(f"Andy's podcasts in Podcasts: {names}." if names else "Andy has no podcasts yet.")

    def fill(self, page, items):
        keep = self.at[page]
        self.items[page] = items
        self.lists[page].remove_all()
        for item in items:
            self.lists[page].append(self.row(page, item))
        self.at[page] = None
        if keep is not None and items:
            self.highlight(page, min(keep, len(items) - 1))
        self.hints()

    def row(self, page, item):
        kind = item["kind"]
        box = Gtk.Box(spacing=int(12 * U))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        if kind == "now":
            e, show = self.current(), self.show_of(self.data["now"]["feed"])
            box.append(self.thumb(show.get("art")))
            texts.append(label("Now playing" if self.playing else "Paused", "new"))
            texts.append(label(e["title"], "name"))
        elif kind == "undo":
            texts.append(label(f"Unsubscribed from {self.removed['title']}", "name"))
            texts.append(label("Tap to undo", "small"))
            box.append(Gtk.Image(icon_name="edit-undo-symbolic"))
        elif kind == "add":
            box.append(Gtk.Image(icon_name="list-add-symbolic"))
            texts.append(label("Add a show", "name"))
        elif kind == "show":
            show = self.show_of(item["feed"])
            box.append(self.thumb(show.get("art")))
            texts.append(label(show["title"] or item["feed"], "name"))
            new = sum(self.fresh(item["feed"], e) for e in self.feeds.get(item["feed"], {}).get("episodes", []))
            box.append(texts)
            if new:
                box.append(label(f"{new} new", "new"))
            return box
        elif kind == "unsubscribe":
            texts.append(label("Unsubscribe", "name"))
        elif kind == "section":
            playing = self.chapter(self.position()) == item["at"]
            texts.append(label(clock(item["start"]) + ("   Playing" if playing else ""), "new" if playing else "small"))
            texts.append(label(item["title"] or f"Section {item['at'] + 1}", "name"))
        elif kind in ("speed", "sleep"):
            texts.append(label("Speed" if kind == "speed" else "Sleep timer", "name"))
            box.append(texts)
            box.append(label(f"{self.rate:g}×" if kind == "speed" else self.sleep_text() or "Off", "small"))
            return box
        elif kind == "result":
            r = item["result"]
            box.append(self.thumb(r["art"]))
            texts.append(label(r["title"], "name"))
            texts.append(label(r["author"], "small"))
        else:
            e, p = item["ep"], self.progress(item["ep"]["guid"])
            if page == "home":
                box.append(self.thumb(self.show_of(item["feed"]).get("art")))
                texts.append(label(self.show_of(item["feed"])["title"], "small"))
            else:
                mark = "✓ " if p.get("played") else "● " if self.fresh(item["feed"], e) else ""
                texts.append(label(mark + " · ".join(x for x in (day(e["date"]), length(e["length"]) if e["length"] else "") if x), "small"))
            texts.append(label(e["title"], "name", *(["done"] if p.get("played") else [])))
            if p.get("at") and not p.get("played"):
                total = p.get("length") or e["length"] or 1
                bar = Gtk.ProgressBar(fraction=min(p["at"] / total, 1))
                texts.append(bar)
        box.append(texts)
        return box

    def header(self, row, before):
        kinds = [i["kind"] for i in self.items["home"]]
        at = row.get_index()
        title = {"episode": "CONTINUE", "show": "SHOWS"}.get(kinds[at])
        if title and (at == 0 or kinds[at - 1] != kinds[at]):
            row.set_header(Gtk.Label(label=title, xalign=0, css_classes=["section"]))
        else:
            row.set_header(None)

    def note(self, page, text):
        self.notes[page].set_label(text)
        self.notes[page].set_visible(bool(text))

    def refresh(self, force=False):
        if not force and time.time() - self.refreshed < FRESH_S:
            return
        self.refreshed = time.time()
        for show in list(self.data["shows"]):
            background(lambda f=show["feed"]: parse(fetch(f)), lambda r, f=show["feed"]: self.got_feed(f, r))

    def got_feed(self, feed, result):
        if isinstance(result, Exception):
            log(f"feed {feed} failed: {result}")
            return
        self.feeds[feed] = result
        (CACHE / f"{key(feed)}.json").write_text(json.dumps(result))
        if self.data["now"] and self.data["now"]["feed"] == feed and not self.chapters and (e := self.current()):
            self.chapters = [tuple(c) for c in e.get("sections", [])]
            self.hints()
        show = self.show_of(feed)
        if show in self.data["shows"] and (show["title"] != result["title"] or not show.get("art")):
            show["title"], show["art"] = result["title"] or show["title"], show.get("art") or result["art"]
            self.save()
        self.redraw()

    def redraw(self):
        self.fill_home()
        if self.show_feed:
            self.fill_show()

    def subscribe(self, result):
        if not any(s["feed"] == result["feed"] for s in self.data["shows"]):
            self.data["shows"].append({"feed": result["feed"], "title": result["title"], "art": result["art"]})
            self.save()
        self.fill_home()

    def open_show(self, feed):
        self.show_feed = feed
        self.at["show"] = None
        self.fill_show()
        self.show_page("show")
        if feed not in self.feeds:
            self.note("show", "Fetching episodes…")
            background(lambda: parse(fetch(feed)), lambda r: self.got_feed(feed, r))

    def fill_show(self):
        show = self.show_of(self.show_feed)
        self.show_title.set_label(show["title"])
        episodes = self.feeds.get(self.show_feed, {}).get("episodes", [])[:100]
        if episodes:
            self.note("show", "")
        self.fill("show", [{"kind": "episode", "feed": self.show_feed, "ep": e} for e in episodes] + [{"kind": "unsubscribe"}])

    def unsubscribe(self, feed):
        show = self.show_of(feed)
        self.data["shows"] = [s for s in self.data["shows"] if s["feed"] != feed]
        self.removed = show
        self.save()
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.undo_timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        self.show_feed = None
        self.fill_home()
        self.show_page("home")
        return show["title"]

    def forget(self):
        self.removed, self.undo_timer = None, 0
        self.fill_home()
        return False

    def restore(self):
        show = self.removed
        self.data["shows"].append(show)
        self.save()
        if self.undo_timer:
            GLib.source_remove(self.undo_timer)
        self.forget()

    def search_later(self):
        if self.searching:
            GLib.source_remove(self.searching)
        self.searching = GLib.timeout_add(400, self.search)

    def search(self):
        self.searching = 0
        text = self.query.get_text().strip()
        if text:
            background(lambda: search(text), lambda r: self.found(r, text))
        return False

    def found(self, result, text):
        if text != self.query.get_text().strip():
            return
        if isinstance(result, Exception):
            return self.note("search", "Can't reach the podcast directory")
        self.note("search", "" if result else f"Nothing for “{text}”")
        self.fill("search", [{"kind": "result", "result": r} for r in result])

    def searched(self):
        self.win.set_focus(None)
        self.keyboard(False)
        if self.items["search"]:
            self.highlight("search", 0)

    def choose(self, page, at):
        item = self.items[page][at]
        kind = item["kind"]
        if kind == "now":
            self.show_page("now")
        elif kind == "undo":
            self.restore()
        elif kind == "add":
            self.query.set_text("")
            self.fill("search", [])
            self.show_page("search")
        elif kind == "show":
            self.open_show(item["feed"])
        elif kind == "unsubscribe":
            self.unsubscribe(self.show_feed)
        elif kind == "section":
            self.seek(item["start"])
            self.store()
            self.show_page("now")
        elif kind == "speed":
            self.speed()
            self.open_sections(at)
        elif kind == "sleep":
            self.snooze()
            self.open_sections(at)
        elif kind == "result":
            self.subscribe(item["result"])
            self.open_show(item["result"]["feed"])
        else:
            self.play(item["feed"], item["ep"])
            self.show_page("now")

    def open_sections(self, at=None):
        self.fill("sections", [{"kind": "section", "at": i, "start": start, "title": title} for i, (start, title) in enumerate(self.chapters)] + [{"kind": "speed"}, {"kind": "sleep"}])
        here = self.chapter(self.position())
        self.highlight("sections", at if at is not None else here if here is not None else 0)
        self.show_page("sections")

    def sleep_text(self):
        return f"Sleep in {max(int((self.sleep_at - time.monotonic()) / 60) + 1, 1)} min" if self.sleep_at else "Sleep at the end" if self.sleep == "end" else ""

    def current(self):
        now = self.data["now"]
        return now and self.episode(now["feed"], now["guid"])

    def play(self, feed, e):
        self.store()
        p = self.progress(e["guid"])
        self.data["now"] = {"feed": feed, "guid": e["guid"]}
        at = 0 if p.get("played") else p.get("at", 0)
        self.data["progress"][e["guid"]] = {**p, "feed": feed, "at": at, "played": False, "when": time.time()}
        self.cue()
        self.playing = True
        self.load(at)
        pause_others(self.name)
        self.save()
        self.fill_home()

    def cue(self):
        e = self.current()
        if not e:
            return
        show = self.show_of(self.data["now"]["feed"])
        self.np_title.set_label(e["title"])
        self.np_show.set_label(show["title"])
        self.art.set_paintable(None)
        self.show_art(self.art, show.get("art"))
        self.chapters = [tuple(c) for c in e.get("sections", [])]
        if e.get("chapters"):
            background(lambda: json.loads(fetch(e["chapters"])).get("chapters", []), lambda r: self.got_chapters(e, r))

    def got_chapters(self, e, result):
        if e is self.current() and not isinstance(result, Exception):
            self.chapters = [(c.get("startTime", 0), c.get("title", "")) for c in result if c.get("toc", True) is not False]
            self.hints()

    def load(self, at):
        e = self.current()
        log(f"play {e['title']} at {int(at)}")
        self.player.set_state(Gst.State.NULL)
        self.player.set_property("uri", e["url"])
        self.loading = at
        self.player.set_state(Gst.State.PAUSED)

    def started(self):
        if self.loading is None:
            return
        at, self.loading = self.loading, None
        self.seek(at)
        self.player.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)

    def position(self):
        if self.loading is not None:
            return self.loading
        ok, ns = self.player.query_position(Gst.Format.TIME)
        now = ns / Gst.SECOND if ok else self.progress(self.data["now"]["guid"]).get("at", 0) if self.data["now"] else 0
        if self.target:
            at, since = self.target
            if abs(now - at) > 1 and time.monotonic() - since < LAND_S:
                return at
            self.target = None
        return now

    def total(self):
        ok, ns = self.player.query_duration(Gst.Format.TIME)
        return ns / Gst.SECOND if ok and ns > 0 else (self.current() or {}).get("length") or 1

    def seek(self, at):
        at = min(max(at, 0), self.total())
        if self.loading is not None:
            self.loading = at
            return
        self.target = at, time.monotonic()
        self.player.seek(self.rate, Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, Gst.SeekType.SET, int(at * Gst.SECOND), Gst.SeekType.NONE, 0)

    def jump(self, by):
        if self.current():
            self.seek(self.position() + by)
            self.store()

    def skip(self, way):
        if not self.chapters:
            return self.jump(FORWARD_S if way > 0 else -BACK_S)
        at = self.position()
        here = self.chapter(at) or 0
        target = here + 1 if way > 0 else here - 1 if at - self.chapters[here][0] < 3 else here
        if target >= len(self.chapters):
            return self.jump(FORWARD_S)
        self.seek(self.chapters[max(target, 0)][0])
        self.store()

    def toggle(self, playing=None):
        if not self.current():
            return
        self.playing = not self.playing if playing is None else playing
        if self.playing and self.player.get_state(0)[1] == Gst.State.NULL:
            self.load(self.position())
        else:
            self.player.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
        if self.playing:
            pause_others(self.name)
        log("resume" if self.playing else "pause")
        self.store()
        self.fill_home()
        self.hints()

    def speed(self, rate=None):
        self.rate = rate or (SPEEDS[(SPEEDS.index(self.rate) + 1) % len(SPEEDS)] if self.rate in SPEEDS else 1.0)
        self.seek(self.position())
        self.hints()

    def snooze(self, minutes=False):
        self.sleep = SLEEPS[(SLEEPS.index(self.sleep) + 1) % len(SLEEPS)] if minutes is False else minutes
        self.sleep_at = time.monotonic() + self.sleep * 60 if isinstance(self.sleep, int) else None
        self.hints()

    def finished(self):
        e = self.current()
        if e:
            self.data["progress"][e["guid"]] = {**self.progress(e["guid"]), "at": 0, "played": True, "when": time.time()}
        self.playing, self.sleep, self.sleep_at = False, None, None
        self.player.set_state(Gst.State.NULL)
        self.save()
        self.mark()
        self.redraw()
        self.hints()

    def failed(self, bus, message):
        error, _ = message.parse_error()
        log(f"playback failed: {error.message}")
        self.playing = False
        self.mark()
        self.note("home", f"Couldn't play: {error.message}")
        self.hints()

    def store(self):
        e = self.current()
        if e and self.loading is None:
            at, total = self.position(), self.total()
            self.data["progress"][e["guid"]] = {**self.progress(e["guid"]), "feed": self.data["now"]["feed"], "at": at, "length": total, "played": total - at < DONE_S and total > DONE_S, "when": time.time()}
            self.save()
        self.mark()

    def mark(self):
        text = f"▶ {length((self.total() - self.position()) / self.rate)} left" if self.playing and not self.active and self.current() else ""
        if text:
            BAR.parent.mkdir(parents=True, exist_ok=True)
            BAR.write_text(text)
        else:
            BAR.unlink(missing_ok=True)

    def save(self):
        DATA.parent.mkdir(parents=True, exist_ok=True)
        part = DATA.with_suffix(".part")
        part.write_text(json.dumps(self.data))
        part.replace(DATA)
        self.saved = time.monotonic()

    def draw_bar(self, area, cr, w, h):
        total = self.total()
        starts = [start / total for start, _ in self.chapters if 0 < start < total] if self.chapters else []
        edges = [0, *starts, 1]
        here = max((i for i in range(len(edges) - 1) if edges[i] <= self.bar_at), default=0)
        gap = 3 * U if len(edges) > 2 else 0
        for i in range(len(edges) - 1):
            x0, x1 = edges[i] * w + (gap / 2 if i else 0), edges[i + 1] * w - (gap / 2 if i + 1 < len(edges) - 1 else 0)
            if x1 - x0 < 1:
                continue
            tall = (6 if i == here and gap else 4) * U
            y = (h - tall) / 2
            for colour, right in (((0.165, 0.165, 0.220), x1), ((1, 1, 1), min(x1, self.bar_at * w))):
                if right > x0:
                    cr.set_source_rgb(*colour)
                    r = min(tall / 2, (right - x0) / 2)
                    cr.new_sub_path()
                    cr.arc(x0 + r, y + r, r, math.pi / 2, 3 * math.pi / 2)
                    cr.arc(right - r, y + r, r, 3 * math.pi / 2, math.pi / 2)
                    cr.close_path()
                    cr.fill()
                    cr.new_path()
                    cr.rectangle(x0 + r, y, max(right - x0 - 2 * r, 0), tall)
                    cr.fill()

    def chapter(self, at):
        started = [i for i, (start, _) in enumerate(self.chapters) if start <= at]
        return started[-1] if started else None

    def tick(self):
        e = self.current()
        if not e:
            return True
        at, total = self.position() if self.scrub is None else self.scrub, self.total()
        self.bar_at = min(at / total, 1)
        self.bar.queue_draw()
        self.times[0].set_label(clock(at))
        self.times[2].set_label("-" + clock(total - at))
        now = self.chapter(at)
        self.times[1].set_label(f"{now + 1} of {len(self.chapters)}" if now is not None else time.strftime("%-d %B %Y", time.localtime(e["date"])) if e["date"] else "")
        self.part.set_label(self.chapters[now][1] if now is not None else "")
        self.part.set_visible(now is not None)
        upcoming = self.chapters[now + 1] if now is not None and now + 1 < len(self.chapters) else None
        self.after.set_label(f"Next · {upcoming[1]} · in {clock((upcoming[0] - at) / self.rate)}" if upcoming else "")
        self.after.set_visible(bool(upcoming))
        if self.playing and self.scrub is None and now is not None and SPONSOR.search(self.chapters[now][1]) and now + 1 < len(self.chapters):
            log(f"skipped chapter {self.chapters[now][1]}")
            self.seek(self.chapters[now + 1][0])
        self.chips.set_label("   ".join(x for x in (f"{self.rate:g}×", self.sleep_text()) if x))
        if self.sleep_at and time.monotonic() >= self.sleep_at:
            self.sleep, self.sleep_at = None, None
            self.toggle(False)
        if self.playing and self.scrub is None and time.monotonic() - self.saved > SAVE_S:
            self.store()
        self.state_text(f"Podcasts: {'playing' if self.playing else 'paused'} “{e['title']}” from {self.show_of(self.data['now']['feed'])['title']}, {clock(at)} of {clock(total)}, {self.rate:g}× speed")
        return True

    def show_page(self, page):
        if page == "now" and not self.current():
            page = "home"
        if page == "now" and self.pages.get_visible_child_name() in ("home", "show", "search"):
            self.came_from = self.pages.get_visible_child_name()
        self.pages.set_visible_child_name(page)
        if page == "search" and not self.items["search"]:
            self.query.grab_focus()
            self.keyboard(True)
        else:
            self.win and self.win.set_focus(None)
        self.hints()

    def highlight(self, page, at):
        rows = self.lists[page]
        if self.at[page] is not None and (old := rows.get_row_at_index(self.at[page])):
            old.remove_css_class("highlight")
        self.at[page] = at
        row = rows.get_row_at_index(at)
        row.add_css_class("highlight")
        GLib.idle_add(lambda: self.reveal(page, row))
        self.hints()

    def reveal(self, page, row):
        ok, bounds = row.compute_bounds(self.lists[page])
        if ok:
            self.scrolls[page].get_vadjustment().clamp_page(bounds.get_y() - 30 * U, bounds.get_y() + bounds.get_height())
        return False

    def hints(self):
        page = self.pages.get_visible_child_name()
        if page == "now":
            return self.hint(tap="media-playback-pause-symbolic" if self.playing else "media-playback-start-symbolic", left="media-skip-backward-symbolic" if self.chapters else "media-seek-backward-symbolic",
                             right="media-skip-forward-symbolic" if self.chapters else "media-seek-forward-symbolic", down="view-list-symbolic", hold="night-light-symbolic", slide="slow")
        at = self.at.get(page)
        kind = self.items[page][at]["kind"] if at is not None else None
        tap = {"episode": "media-playback-start-symbolic", "add": "list-add-symbolic", "result": "list-add-symbolic", "undo": "edit-undo-symbolic",
               "unsubscribe": "user-trash-symbolic", "section": "media-playback-start-symbolic", "speed": "power-profile-performance-symbolic", "sleep": "night-light-symbolic"}.get(kind, "go-next-symbolic" if kind else "input-keyboard-symbolic" if page == "search" else "")
        self.hint(tap=tap, navigate="1")

    def gesture(self, gesture):
        page = self.pages.get_visible_child_name()
        if gesture == "back":
            if page == "home":
                return open_app("org.phoneos.Home")
            self.win.set_focus(None)
            self.keyboard(False)
            return self.show_page(self.came_from if page == "now" else "now" if page == "sections" else "home")
        if page == "now":
            if gesture == "tap":
                self.toggle()
            elif gesture in ("left", "right"):
                self.skip(1 if gesture == "right" else -1)
            elif gesture == "down":
                self.open_sections()
            elif gesture == "hold":
                self.snooze()
            elif gesture.startswith("slide"):
                self.slide(gesture)
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif gesture == "tap" and self.at[page] is not None:
            self.choose(page, self.at[page])
        elif gesture == "tap" and page == "search":
            self.query.grab_focus()
            self.keyboard(True)

    def slide(self, gesture):
        parts = gesture.split(":")
        if self.scrub_from is None:
            self.scrub_from = self.position()
        self.scrub = min(max(self.scrub_from + float(parts[1]) * min(self.total(), 600), 0), self.total())
        if parts[0] == "slide-end":
            self.seek(self.scrub)
            self.scrub = self.scrub_from = None
            self.store()
        self.tick()

    def shown(self, active):
        self.active = active
        if active:
            self.refresh()
        self.mark()

    def find_show(self, name):
        wanted = name.casefold().strip()
        return next((s for s in self.data["shows"] if s["title"].casefold() == wanted), None) or next((s for s in self.data["shows"] if wanted and wanted in s["title"].casefold()), None)

    def tool_subscribe_podcast(self, call_id, name):
        def done(result):
            if isinstance(result, Exception) or not result:
                return self.answer(call_id, f"I couldn't find a podcast called {name}")
            self.subscribe(result[0])
            self.open_show(result[0]["feed"])
            self.answer(call_id, f"Subscribed to {result[0]['title']}")

        background(lambda: search(name), done)

    def tool_unsubscribe_podcast(self, call_id, name):
        show = self.find_show(name)
        return f"Unsubscribed from {self.unsubscribe(show['feed'])}" if show else f"You're not subscribed to {name}"

    def tool_play_podcast(self, call_id, name=""):
        if not name:
            if not self.current():
                return "There's no podcast to resume"
            self.toggle(True)
            self.show_page("now")
            return f"Playing {self.current()['title']}"
        show = self.find_show(name)
        if not show:
            return f"You're not subscribed to {name}"

        def done(result):
            if isinstance(result, Exception):
                return self.answer(call_id, f"I couldn't fetch {show['title']}")
            self.got_feed(show["feed"], result)
            episodes = result["episodes"]
            going = [e for e in episodes if self.progress(e["guid"]).get("at") and not self.progress(e["guid"]).get("played")]
            e = (going or [e for e in episodes if not self.progress(e["guid"]).get("played")] or episodes or [None])[0]
            if not e:
                return self.answer(call_id, f"{show['title']} has no episodes")
            self.play(show["feed"], e)
            self.show_page("now")
            self.answer(call_id, f"Playing {e['title']}")

        background(lambda: parse(fetch(show["feed"])), done)

    def tool_pause_podcast(self, call_id):
        self.toggle(False)
        return "Paused" if self.current() else "Nothing is playing"

    def tool_skip_podcast(self, call_id, seconds):
        self.jump(int(seconds))
        return f"Skipped {'forward' if int(seconds) > 0 else 'back'} {abs(int(seconds))} seconds" if self.current() else "Nothing is playing"

    def tool_podcast_speed(self, call_id, speed):
        self.speed(min(max(float(speed), 0.5), 3.0))
        return f"Playing at {self.rate:g}×"

    def tool_podcast_sleep(self, call_id, minutes=0):
        self.snooze(int(minutes) if minutes else "end")
        return f"Stopping in {int(minutes)} minutes" if minutes else "Stopping at the end of this episode"

    def tool_podcast_section(self, call_id, section):
        if not self.current() or not self.chapters:
            return "This episode has no sections"
        here, wanted = self.chapter(self.position()) or 0, section.casefold().strip()
        if wanted in ("next", "previous", "back", "last", "start", "again"):
            at = here + 1 if wanted == "next" else here if wanted in ("start", "again") else here - 1
        elif wanted.isdigit():
            at = int(wanted) - 1
        else:
            at = next((i for i, (_, title) in enumerate(self.chapters) if wanted in title.casefold()), None)
            if at is None:
                words = set(re.findall(r"\w+", wanted))
                at = max(range(len(self.chapters)), key=lambda i: len(words & set(re.findall(r"\w+", self.chapters[i][1].casefold()))))
        at = min(max(at, 0), len(self.chapters) - 1)
        self.seek(self.chapters[at][0])
        self.toggle(True)
        self.show_page("now")
        return f"Section {at + 1}: {self.chapters[at][1]}"

    def tool_list_sections(self, call_id):
        if not self.chapters:
            return "This episode has no sections"
        return "; ".join(f"{i + 1}. {title} at {clock(start)}" for i, (start, title) in enumerate(self.chapters))

    def tool_new_podcasts(self, call_id):
        fresh = [(self.show_of(f)["title"], e["title"]) for f, feed in self.feeds.items() for e in feed["episodes"][:5] if self.fresh(f, e)]
        return "New: " + "; ".join(f"{t} from {s}" for s, t in fresh[:6]) if fresh else "No new episodes this week"


Gst.init(None)
Podcasts().run(sys.argv)
