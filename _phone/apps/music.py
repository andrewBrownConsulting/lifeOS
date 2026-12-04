import json
import random
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("GstPbutils", "1.0")
from phoneos import U, App, background, clock, label, log, open_app, pause_others
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gst, GstPbutils, Gtk, Pango

SERVERS = [("http://192.168.1.158:8090", 0.8), ("https://listen.andrewb.site", 4)]
SESSION = Path.home() / ".config/PhoneOS/home-music"
COVERS = Path.home() / ".cache/phoneos/music/covers"
CATALOGUE = Path.home() / ".cache/phoneos/music/catalogue.json"
QUEUE = Path.home() / ".cache/phoneos/music/queue.json"
SAVE_S = 5
SONG_SCORE, ARTIST_SCORE, SHOWN = 75, 80, 50
COOKIE = "hm_session"
FILLER = {"playlist", "music", "songs", "song", "some", "my", "the", "a"}
LISTS = ("menu", "search", "playlists", "songs")
SEARCH_MS = 300
GLIDE_S = 0.35
CSS = f"""
.crumb {{ color: #66667a; font-size: {12 * U}px; margin: {16 * U}px {24 * U}px 0; }}
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {4 * U}px {24 * U}px {12 * U}px; }}
list {{ background: none; margin: 0 {24 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: 0 {16 * U}px; min-height: {48 * U}px; margin-bottom: {4 * U}px; }}
list > row.highlight {{ background: #3b82f6; }}
.item {{ color: #ffffff; font-size: {20 * U}px; }}
.side {{ color: #9a9aa8; font-size: {12 * U}px; }}
.highlight .side {{ color: #dbe8ff; }}
.chevron {{ color: #9a9aa8; -gtk-icon-size: {16 * U}px; }}
.playing {{ color: #3b82f6; -gtk-icon-size: {16 * U}px; }}
.highlight .playing, .highlight .chevron {{ color: #dbe8ff; }}
.note {{ color: #9a9aa8; font-size: {15 * U}px; margin: {12 * U}px {24 * U}px; }}
.mini {{ background: #1c1c26; border-radius: {16 * U}px; margin: {8 * U}px {24 * U}px {16 * U}px; padding: {8 * U}px {16 * U}px {8 * U}px {8 * U}px; }}
.mini-art {{ border-radius: {8 * U}px; }}
.mini-title {{ font-size: {16 * U}px; font-weight: 700; }}
.mini-sub {{ color: #9a9aa8; font-size: {12 * U}px; }}
.art {{ border-radius: {24 * U}px; margin: {8 * U}px {24 * U}px {16 * U}px; background: #1c1c26; }}
.title {{ font-size: {28 * U}px; font-weight: 700; margin: 0 {24 * U}px; }}
.artist {{ color: #b4b4c4; font-size: {20 * U}px; margin: 0 {24 * U}px {12 * U}px; }}
progressbar {{ margin: 0 {24 * U}px; }}
progressbar trough {{ background: #2a2a38; border-radius: 999px; min-height: {4 * U}px; border: none; }}
progressbar progress {{ background: #ffffff; border-radius: 999px; min-height: {4 * U}px; min-width: 0; border: none; }}
.mini progressbar {{ margin: {6 * U}px 0 0; }}
.times {{ color: #9a9aa8; font-size: {12 * U}px; font-feature-settings: "tnum"; margin: {8 * U}px {24 * U}px; }}
.lyrics-page {{ background: #5b2a86; }}
.lyrics-page .times, .lyrics-page .mini-sub {{ color: rgba(255,255,255,0.72); }}
.lyrics-head {{ margin: {12 * U}px {24 * U}px; }}
.line {{ font-size: {28 * U}px; font-weight: 700; margin: {8 * U}px {24 * U}px; color: rgba(20,8,32,0.72); transition: color 300ms ease-out; }}
.line.past {{ color: rgba(255,255,255,0.56); }}
.line.now, .line.plain {{ color: #ffffff; }}
entry {{ background: #1c1c26; color: #ffffff; border: none; border-radius: {12 * U}px; min-height: {48 * U}px; padding: 0 {12 * U}px; margin: {6 * U}px {24 * U}px; font-size: {18 * U}px; caret-color: #3b82f6; }}
"""


class SignedOut(Exception):
    pass


class Server:
    def __init__(self):
        self.base = None
        self.session = SESSION.read_text().strip() if SESSION.exists() else ""

    def pick(self):
        for base, timeout in SERVERS:
            try:
                urllib.request.urlopen(urllib.request.Request(base + "/api/me", headers=self.headers()), timeout=timeout)
                self.base = base
                return
            except urllib.error.HTTPError:
                self.base = base
                return
            except OSError:
                continue
        raise OSError("Can't reach Home Music")

    def headers(self):
        return {"Cookie": f"{COOKIE}={self.session}"} if self.session else {}

    def get(self, path, **params):
        if not self.base:
            self.pick()
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=self.headers()), timeout=15).read()
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise SignedOut() from e
            raise

    def sub(self, endpoint, **params):
        return json.loads(self.get(f"/api/sub/{endpoint}", **params))

    def login(self, username, password):
        if not self.base:
            self.pick()
        body = json.dumps({"username": username, "password": password}).encode()
        request = urllib.request.Request(self.base + "/api/login", data=body, headers={"Content-Type": "application/json"})
        try:
            response = urllib.request.urlopen(request, timeout=15)
        except urllib.error.HTTPError as e:
            raise OSError("Wrong username or password" if e.code in (400, 401, 403) else f"Error {e.code}") from e
        for header in response.headers.get_all("Set-Cookie") or []:
            name, _, value = header.split(";")[0].strip().partition("=")
            if name == COOKIE and value:
                self.session = value
                SESSION.parent.mkdir(parents=True, exist_ok=True)
                SESSION.write_text(value)
                SESSION.chmod(0o600)
                return
        raise OSError("No session from Home Music")

    def stream(self, song):
        return song["id"] if song["id"].startswith("file:") else f"{self.base}/api/stream/{urllib.parse.quote(song['id'], safe='')}"

    def cover(self, cover):
        path = COVERS / urllib.parse.quote(cover, safe="")
        if not path.exists():
            COVERS.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.get(f"/api/cover/{urllib.parse.quote(cover, safe='')}", size=600))
        return path.read_bytes()


def song_of(entry):
    return {"id": str(entry["id"]), "title": entry.get("title", ""), "artist": entry.get("artist", ""), "album": entry.get("album", ""), "duration": entry.get("duration", 0), "cover": entry.get("coverArt"), "album_id": entry.get("albumId") or entry.get("parent")}


def fetch_catalogue(server):
    songs, offset = [], 0
    while True:
        page = server.sub("search3", query="", artistCount=0, albumCount=0, songCount=500, songOffset=offset).get("searchResult3", {}).get("song", [])
        songs += [song_of(e) for e in page]
        offset += 500
        if len(page) < 500:
            return songs


class Catalogue:
    def __init__(self, songs):
        import numpy
        from rapidfuzz import utils
        self.songs = songs
        albums = {}
        for song in songs:
            albums.setdefault(song["album_id"], {"id": song["album_id"], "name": song["album"], "artist": song["artist"]})
        self.albums = [a for a in albums.values() if a["id"]]
        texts = [f"{s['title']} {s['artist']}" for s in songs] + [f"{a['name']} {a['artist']}" for a in self.albums]
        words = [utils.default_process(t).split() for t in texts]
        self.vocab = sorted({w for ws in words for w in ws})
        index = {w: i for i, w in enumerate(self.vocab)}
        self.keys = [numpy.array([index[w] for w in ws] or [0]) for ws in words]
        self.titles = [utils.default_process(s["title"]) for s in songs] + [utils.default_process(a["name"]) for a in self.albums]
        counts = {}
        for song in songs:
            counts[song["artist"]] = counts.get(song["artist"], 0) + 1
        self.artists, self.counts = sorted(counts), counts

    def search(self, text):
        import numpy
        from rapidfuzz import fuzz, process, utils
        wanted = utils.default_process(text)
        typed = wanted.split()
        if not typed:
            return []
        close = process.cdist(typed, self.vocab, scorer=fuzz.ratio)
        for row, word in enumerate(typed):
            if len(word) >= 3:
                close[row, [i for i, v in enumerate(self.vocab) if v.startswith(word)]] = 95
        ranked = []
        for i, key in enumerate(self.keys):
            score = close[:, key].max(axis=1).mean()
            if score >= SONG_SCORE:
                ranked.append((score, fuzz.ratio(wanted, self.titles[i]), i < len(self.songs), -i))
        ranked.sort(reverse=True)
        return [("song", self.songs[-i]) if -i < len(self.songs) else ("album", self.albums[-i - len(self.songs)]) for *_, i in ranked[:SHOWN]]

    def artist(self, text):
        from rapidfuzz import fuzz, process, utils
        wanted = utils.default_process(text)
        close = process.extract(wanted, self.artists, scorer=fuzz.WRatio, processor=utils.default_process, score_cutoff=ARTIST_SCORE, limit=5)
        close = [c for c in close if fuzz.token_set_ratio(wanted, utils.default_process(c[0])) >= ARTIST_SCORE]
        if not close:
            return None, []
        best = max(close, key=lambda c: (round(c[1]), fuzz.ratio(wanted, utils.default_process(c[0])), self.counts[c[0]]))[0]
        return best, [s for s in self.songs if s["artist"] == best]


def lyrics_of(structured, plain):
    for lyric in sorted((structured or {}).get("lyricsList", {}).get("structuredLyrics", []), key=lambda l: not l.get("synced")):
        lines = [(l.get("start") if lyric.get("synced") else None, l.get("value", "").strip() or "♪") for l in lyric.get("line", [])]
        if lines:
            return lines
    text = (plain or {}).get("lyrics", {}).get("value", "")
    return [(None, line.strip()) for line in text.splitlines()]


def shade(data):
    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        small = loader.get_pixbuf().scale_simple(8, 8, GdkPixbuf.InterpType.BILINEAR)
        data, n, stride = small.get_pixels(), small.get_n_channels(), small.get_rowstride()
        pixels = [tuple(data[y * stride + x * n: y * stride + x * n + 3]) for y in range(8) for x in range(8)]
        best = max(pixels, key=lambda p: (max(p) - min(p)) * max(p))
        return tuple(int(c * 0.55) for c in best)
    except GLib.Error:
        return (91, 42, 134)


class Music(App):
    name = "Music"
    css = CSS

    def build(self):
        self.server = Server()
        self.queue, self.index, self.source, self.lines, self.line_at = [], None, "", [], None
        self.items = {page: [] for page in LISTS}
        self.at = {page: None for page in LISTS}
        self.lists, self.scrolls, self.notes = {}, {}, {}
        self.playlist, self.scrub, self.came_from, self.playing = None, None, "menu", False
        self.target, self.songs_from, self.resume, self.saved = None, "playlists", None, (0, 0)
        self.catalogue = Catalogue(json.loads(CATALOGUE.read_text())) if CATALOGUE.exists() else None
        background(lambda: fetch_catalogue(self.server), self.got_catalogue)
        toggle = Gio.SimpleAction(name="play-pause")
        toggle.connect("activate", lambda *_: self.toggle())
        self.add_action(toggle)
        self.player = Gst.ElementFactory.make("playbin3") or Gst.ElementFactory.make("playbin")
        self.player.connect("source-setup", self.source_setup)
        bus = self.player.get_bus()
        bus.add_signal_watch()
        bus.connect("message::eos", lambda *_: self.skip(1))
        bus.connect("message::error", self.failed)
        bus.connect("message::async-done", lambda *_: self.resumed())

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150, vexpand=True)
        for page, crumb, heading in (("menu", "", "Music"), ("search", "Music", "Search"), ("playlists", "Music", "Playlists"), ("songs", "Music › Playlists", "")):
            self.pages.add_named(self.list_page(page, crumb, heading), page)
        self.pages.add_named(self.now_page(), "now")
        self.pages.add_named(self.lyrics_page(), "lyrics")
        self.pages.add_named(self.signin_page(), "signin")
        self.mini = self.mini_card()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.pages)
        box.append(self.mini)
        self.restore()
        self.fill("menu", [("Now Playing", "now"), ("Search", "search"), ("Playlists", "playlists"), ("Shuffle all", "shuffle")])
        self.load_playlists()
        GLib.timeout_add(250, self.tick)
        self.show_page("menu")
        return box

    def list_page(self, page, crumb, heading):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        if crumb:
            box.append(label(crumb, "crumb"))
        title = label(heading, "heading")
        if page == "songs":
            self.songs_title, self.songs_crumb = title, box.get_first_child()
        box.append(title)
        if page == "search":
            self.query = Gtk.SearchEntry(placeholder_text="Artists, albums, songs")
            self.query.connect("search-changed", lambda _: self.search_later())
            self.query.connect("activate", lambda _: self.searched())
            self.searching = 0
            box.append(self.query)
        self.notes[page] = label("", "note", visible=False, wrap=True)
        box.append(self.notes[page])
        self.lists[page] = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.lists[page].connect("row-activated", lambda _, row, p=page: self.choose(p, row.get_index()))
        self.scrolls[page] = Gtk.ScrolledWindow(child=self.lists[page], vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        box.append(self.scrolls[page])
        return box

    def now_page(self):
        self.art = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, css_classes=["art"], overflow=Gtk.Overflow.HIDDEN, vexpand=True)
        self.np_title = label("", "title")
        self.np_artist = label("", "artist")
        self.np_bar = Gtk.ProgressBar()
        self.np_times = self.times()
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (self.art, self.np_title, self.np_artist, self.np_bar, self.np_times[0]):
            box.append(widget)
        return box

    def lyrics_page(self):
        self.ly_title = label("", "mini-title")
        self.ly_artist = label("", "mini-sub")
        head = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["lyrics-head"])
        head.append(self.ly_title)
        head.append(self.ly_artist)
        self.ly_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.ly_scroll = Gtk.ScrolledWindow(child=self.ly_box, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.ly_bar = Gtk.ProgressBar()
        self.ly_times = self.times()
        self.ly_page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["lyrics-page"])
        for widget in (head, self.ly_scroll, self.ly_bar, self.ly_times[0]):
            self.ly_page.append(widget)
        self.ly_css = Gtk.CssProvider()
        self.ly_page.get_style_context().add_provider(self.ly_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        return self.ly_page

    def times(self):
        row = Gtk.CenterBox(css_classes=["times"])
        parts = [Gtk.Label(), Gtk.Label(ellipsize=Pango.EllipsizeMode.END), Gtk.Label()]
        row.set_start_widget(parts[0])
        row.set_center_widget(parts[1])
        row.set_end_widget(parts[2])
        return row, parts

    def signin_page(self):
        self.user = Gtk.Entry(placeholder_text="Username")
        self.password = Gtk.PasswordEntry(placeholder_text="Password", show_peek_icon=True)
        self.user.connect("activate", lambda _: self.password.grab_focus())
        self.password.connect("activate", lambda _: self.sign_in())
        self.signin_note = label("Your Home Music account", "note", wrap=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (label("Sign in", "heading"), self.user, self.password, self.signin_note):
            box.append(widget)
        return box

    def mini_card(self):
        self.mini_art = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, css_classes=["mini-art"], overflow=Gtk.Overflow.HIDDEN)
        self.mini_art.set_size_request(int(48 * U), int(48 * U))
        self.mini_title = label("", "mini-title")
        self.mini_sub = label("", "mini-sub")
        self.mini_state = Gtk.Image(css_classes=["playing"])
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
        texts.append(self.mini_title)
        texts.append(self.mini_sub)
        top = Gtk.Box(spacing=int(12 * U))
        for widget in (self.mini_art, texts, self.mini_state):
            top.append(widget)
        self.mini_bar = Gtk.ProgressBar()
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["mini"], visible=False)
        card.append(top)
        card.append(self.mini_bar)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.show_page("now"))
        card.add_controller(click)
        return card

    def fill(self, page, items):
        self.items[page] = items
        self.lists[page].remove_all()
        for item in items:
            self.lists[page].append(self.row(page, item))
        self.at[page] = None
        self.hints()

    def row(self, page, item):
        box = Gtk.Box(spacing=int(8 * U))
        playing = self.queue and self.index is not None and page == "songs" and item["id"] == self.queue[self.index]["id"]
        if playing:
            box.append(Gtk.Image(icon_name="audio-volume-high-symbolic", css_classes=["playing"]))
        if page == "menu":
            box.append(label(item[0], "item", hexpand=True))
            box.append(Gtk.Image(icon_name="go-next-symbolic", css_classes=["chevron"]))
        elif page == "playlists":
            box.append(label(item["name"], "item", hexpand=True))
            box.append(Gtk.Label(label=str(item.get("songCount", "")), css_classes=["side"]))
            box.append(Gtk.Image(icon_name="go-next-symbolic", css_classes=["chevron"]))
        elif page == "search":
            kind, data = item
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True, valign=Gtk.Align.CENTER)
            texts.append(label(data["name"] if kind == "album" else data["title"], "item"))
            texts.append(label(f"Album · {data.get('artist', '')}" if kind == "album" else f"{data['artist']} · {clock(data['duration'])}", "side"))
            box.append(texts)
            if kind == "album":
                box.append(Gtk.Image(icon_name="go-next-symbolic", css_classes=["chevron"]))
        else:
            box.append(label(item["title"], "item", hexpand=True))
            box.append(Gtk.Label(label=clock(item["duration"]), css_classes=["side"]))
        return box

    def search_later(self):
        if self.searching:
            GLib.source_remove(self.searching)
        self.searching = GLib.timeout_add(SEARCH_MS, self.search)

    def search(self):
        self.searching = 0
        text = self.query.get_text().strip()
        if not text:
            self.fill("search", [])
            return False
        if self.catalogue:
            items = self.catalogue.search(text)
            self.note("search", "" if items else f"Nothing for “{text}”")
            self.fill("search", items)
            return False
        background(lambda: self.server.sub("search3", query=text, artistCount=0, albumCount=10, songCount=50), lambda r: self.found(r, text))
        return False

    def got_catalogue(self, songs):
        if isinstance(songs, Exception) or not songs:
            return
        CATALOGUE.parent.mkdir(parents=True, exist_ok=True)
        CATALOGUE.write_text(json.dumps(songs))
        self.catalogue = Catalogue(songs)
        log(f"catalogue {len(songs)} songs")

    def found(self, result, text):
        if text != self.query.get_text().strip() or self.trouble(result, "search"):
            return
        found = result.get("searchResult3", {})
        items = [("album", a) for a in found.get("album", [])] + [("song", song_of(e)) for e in found.get("song", [])]
        self.note("search", "" if items else f"Nothing for “{text}”")
        self.fill("search", items)

    def searched(self):
        self.win.set_focus(None)
        self.keyboard(False)
        if self.items["search"]:
            self.highlight("search", 0)

    def note(self, page, text):
        self.notes[page].set_label(text)
        self.notes[page].set_visible(bool(text))

    def load_playlists(self):
        self.note("menu", "")
        background(lambda: self.server.sub("getPlaylists"), self.got_playlists)

    def got_playlists(self, result):
        if self.trouble(result, "menu"):
            return
        lists = result.get("playlists", {}).get("playlist", [])
        self.fill("playlists", lists)
        self.context("Andy's playlists in Music: " + ", ".join(p["name"] for p in lists) + ".")

    def trouble(self, result, page):
        if isinstance(result, SignedOut):
            self.show_page("signin")
            return True
        if isinstance(result, Exception):
            log(f"music failed: {result}")
            self.note(page, "Can't reach Home Music" if isinstance(result, OSError) else f"Failed: {result}")
            return True
        return False

    def choose(self, page, at):
        item = self.items[page][at]
        if page == "menu":
            if item[1] == "shuffle":
                self.source = "Shuffle all"
                background(lambda: self.server.sub("getRandomSongs", size=200), lambda r: self.got_queue(r, "randomSongs", "song"))
            elif item[1] == "now" and not self.queue:
                return
            else:
                self.show_page(item[1])
        elif page == "search":
            kind, data = item
            if kind == "song":
                songs = [d for k, d in self.items["search"] if k == "song"]
                self.queue, self.source = songs, f"“{self.query.get_text().strip()}”"
                self.play(songs.index(data))
                return self.show_page("now")
            self.playlist, self.songs_from = {"name": data["name"]}, "search"
            self.songs_title.set_label(data["name"])
            self.songs_crumb.set_label("Music › Search")
            self.fill("songs", [])
            self.show_page("songs")
            background(lambda: self.server.sub("getAlbum", id=data["id"]), lambda r: self.got_songs(r, "album", "song"))
        elif page == "playlists":
            self.playlist, self.songs_from = item, "playlists"
            self.songs_crumb.set_label("Music › Playlists")
            self.songs_title.set_label(item["name"])
            self.fill("songs", [])
            self.show_page("songs")
            background(lambda: self.server.sub("getPlaylist", id=item["id"]), lambda r: self.got_songs(r, "playlist", "entry"))
        else:
            self.queue, self.source = list(self.items["songs"]), self.playlist["name"]
            self.play(at)
            self.show_page("now")

    def got_songs(self, result, key, entries):
        if self.trouble(result, "songs"):
            return
        self.fill("songs", [song_of(e) for e in result.get(key, {}).get(entries, [])])

    def got_queue(self, result, key, entries):
        if self.trouble(result, "menu"):
            return
        self.queue = [song_of(e) for e in result.get(key, {}).get(entries, [])]
        if self.queue:
            self.play(0)
            self.show_page("now")

    def source_setup(self, _, source):
        if source.find_property("cookies") and self.server.session:
            source.set_property("cookies", [f"{COOKIE}={self.server.session}"])

    def play(self, index):
        self.index = index
        pause_others(self.name)
        self.start(0)
        self.cue()
        self.save()

    def start(self, at):
        song = self.current()
        log(f"play {song['title']} at {int(at)}")
        self.player.set_state(Gst.State.NULL)
        self.player.set_property("uri", self.server.stream(song))
        self.player.set_state(Gst.State.PAUSED if at else Gst.State.PLAYING)
        self.playing, self.resume = True, at or None

    def resumed(self):
        at, self.resume = self.resume, None
        if at:
            self.seek(at)
            self.player.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)

    def restore(self):
        try:
            saved = json.loads(QUEUE.read_text())
            saved["queue"][saved["index"]]
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            return
        self.queue, self.source, self.index, self.resume = saved["queue"], saved["source"], saved["index"], saved["position"]
        self.cue()

    def save(self):
        at = self.position()
        QUEUE.parent.mkdir(parents=True, exist_ok=True)
        part = QUEUE.with_suffix(".part")
        part.write_text(json.dumps({"queue": self.queue, "source": self.source, "index": self.index, "position": at}))
        part.replace(QUEUE)
        self.saved = at, GLib.get_monotonic_time()

    def cue(self):
        song = self.current()
        self.lines, self.line_at, self.target = [], None, None
        self.show_song()
        if song.get("cover"):
            background(lambda: self.server.cover(song["cover"]), lambda r: self.got_cover(r, song))
        background(lambda: self.fetch_lyrics(song), lambda r: self.got_lyrics(r, song))
        if self.pages.get_visible_child_name() == "songs":
            self.fill("songs", self.items["songs"])

    def fetch_lyrics(self, song):
        structured = self.server.sub("getLyricsBySongId", id=song["id"])
        lines = lyrics_of(structured, None)
        return lines or lyrics_of(None, self.server.sub("getLyrics", artist=song["artist"], title=song["title"]))

    def got_cover(self, result, song):
        if isinstance(result, Exception) or song is not self.current():
            return
        texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(result))
        self.art.set_paintable(texture)
        self.mini_art.set_paintable(texture)
        r, g, b = shade(result)
        self.ly_css.load_from_string(f".lyrics-page {{ background: rgb({r},{g},{b}); }}")

    def got_lyrics(self, result, song):
        if song is not self.current():
            return
        self.lines = [] if isinstance(result, Exception) else result
        while child := self.ly_box.get_first_child():
            self.ly_box.remove(child)
        synced = any(start is not None for start, _ in self.lines)
        for _, text in self.lines or [(None, "No lyrics for this song")]:
            self.ly_box.append(Gtk.Label(label=text, xalign=0, wrap=True, css_classes=["line", "next" if synced else "plain"]))
        self.line_at = None
        self.hints()

    def current(self):
        return self.queue[self.index] if self.queue and self.index is not None else None

    def show_song(self):
        song = self.current()
        if not song:
            return
        self.np_title.set_label(song["title"])
        self.np_artist.set_label(" · ".join(x for x in (song["artist"], song["album"]) if x))
        self.ly_title.set_label(song["title"])
        self.ly_artist.set_label(song["artist"])
        self.mini_title.set_label(song["title"])
        self.art.set_paintable(None)
        self.mini_art.set_paintable(None)
        self.show_page(self.pages.get_visible_child_name())

    def position(self):
        if self.resume is not None:
            return self.resume
        ok, ns = self.player.query_position(Gst.Format.TIME)
        return ns / Gst.SECOND if ok else 0

    def tick(self):
        song = self.current()
        if not song:
            return True
        at = self.scrub if self.scrub is not None else self.landed()
        length = song["duration"] or 1
        where = f"{self.source} · {self.index + 1} of {len(self.queue)}"
        for bar, (_, parts) in ((self.np_bar, self.np_times), (self.ly_bar, self.ly_times)):
            bar.set_fraction(min(at / length, 1))
            parts[0].set_label(clock(at))
            parts[1].set_label(where)
            parts[2].set_label("-" + clock(length - at))
        self.mini_bar.set_fraction(min(at / length, 1))
        self.mini_sub.set_label(f"{song['artist']} · {clock(at)} / {clock(length)}")
        self.mini_state.set_from_icon_name("media-playback-start-symbolic" if self.playing else "media-playback-pause-symbolic")
        self.follow_lyrics(at)
        if abs(at - self.saved[0]) >= 1 and GLib.get_monotonic_time() - self.saved[1] > SAVE_S * 1_000_000:
            self.save()
        return True

    def follow_lyrics(self, at):
        times = [start for start, _ in self.lines]
        if not self.lines or times[0] is None:
            return
        now = max((i for i, start in enumerate(times) if start / 1000 <= at), default=-1)
        if now == self.line_at:
            return
        self.line_at = now
        child, i = self.ly_box.get_first_child(), 0
        while child:
            child.set_css_classes(["line", "past" if i < now else "now" if i == now else "next"])
            if i == now:
                GLib.idle_add(self.center_line, child)
            child, i = child.get_next_sibling(), i + 1

    def center_line(self, widget):
        ok, bounds = widget.compute_bounds(self.ly_box)
        if not ok:
            return False
        adj = self.ly_scroll.get_vadjustment()
        self.glide = (adj.get_value(), max(bounds.get_y() - adj.get_page_size() / 3, 0), GLib.get_monotonic_time())
        if not getattr(self, "gliding", 0):
            self.gliding = self.ly_scroll.add_tick_callback(self.scroll_step)
        return False

    def scroll_step(self, *_):
        start, end, since = self.glide
        f = min((GLib.get_monotonic_time() - since) / (GLIDE_S * 1_000_000), 1)
        self.ly_scroll.get_vadjustment().set_value(start + (end - start) * (1 - (1 - f) ** 3))
        if f < 1:
            return True
        self.gliding = 0
        return False

    def toggle(self):
        if not self.current():
            return
        self.playing = not self.playing
        if self.playing and self.player.get_state(0)[1] == Gst.State.NULL:
            self.start(self.resume)
        else:
            self.player.set_state(Gst.State.PLAYING if self.playing else Gst.State.PAUSED)
        log("resume" if self.playing else "pause")
        if self.playing:
            pause_others(self.name)
        if not self.playing:
            self.save()
        self.hints()

    def skip(self, step):
        if not self.queue:
            return
        if step < 0 and self.position() > 3:
            return self.seek(0)
        target = self.index + step
        if 0 <= target < len(self.queue):
            self.play(target)
        elif step > 0 and self.resume is None:
            self.player.set_state(Gst.State.PAUSED)
            self.playing = False
            self.hints()

    def landed(self):
        now = self.position()
        if self.target is None:
            return now
        seconds, since = self.target
        if abs(now - seconds) < 1 or GLib.get_monotonic_time() - since > 5_000_000:
            self.target = None
            return now
        return seconds

    def seek(self, seconds):
        if self.resume is not None:
            self.resume = seconds
            return
        self.target = seconds, GLib.get_monotonic_time()
        self.player.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.KEY_UNIT, int(seconds * Gst.SECOND))

    def failed(self, bus, message):
        error, _ = message.parse_error()
        log(f"playback failed: {error.message}")
        self.note("menu", f"Couldn't play: {error.message}")

    def sign_in(self):
        user, password = self.user.get_text(), self.password.get_text()
        self.signin_note.set_label("Signing in…")
        background(lambda: self.server.login(user, password), self.signed_in)

    def signed_in(self, result):
        if isinstance(result, Exception):
            self.signin_note.set_label(str(result))
            return
        self.win.set_focus(None)
        self.keyboard(False)
        self.load_playlists()
        self.show_page("menu")

    def show_page(self, page):
        if page in ("now", "lyrics") and not self.current():
            page = "menu"
        if page in ("now", "lyrics") and self.pages.get_visible_child_name() in LISTS:
            self.came_from = self.pages.get_visible_child_name()
        self.pages.set_visible_child_name(page)
        self.mini.set_visible(page in LISTS and bool(self.current()))
        if page == "signin":
            self.user.grab_focus()
            self.keyboard(True)
        elif page == "search" and not self.items["search"]:
            self.query.grab_focus()
            self.keyboard(True)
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
            self.scrolls[page].get_vadjustment().clamp_page(bounds.get_y(), bounds.get_y() + bounds.get_height())
        return False

    def hints(self):
        page = self.pages.get_visible_child_name()
        song = self.current()
        queued = bool(song)
        self.state_text(f"Music: {'playing' if self.playing else 'paused'} {song['title']} by {song['artist']}" if song else "Music: nothing playing")
        skips = {"left": "media-skip-backward-symbolic", "right": "media-skip-forward-symbolic"} if queued else {}
        if page in ("now", "lyrics"):
            tap = "media-playback-pause-symbolic" if self.playing else "media-playback-start-symbolic"
            return self.hint(tap=tap, down="audio-x-generic-symbolic" if page == "lyrics" else "format-justify-left-symbolic", slide="1", **skips)
        if page == "signin":
            return self.hint(tap="input-keyboard-symbolic")
        picked = self.at.get(page) is not None
        tap = ("media-playback-start-symbolic" if page == "songs" else "go-next-symbolic") if picked else "input-keyboard-symbolic" if page == "search" else ""
        self.hint(tap=tap, navigate="1", down="audio-x-generic-symbolic" if queued else "", **skips)

    def gesture(self, gesture):
        page = self.pages.get_visible_child_name()
        if gesture == "back":
            return self.back(page)
        if gesture == "right":
            return self.skip(1)
        if gesture == "left":
            return self.skip(-1)
        if page in ("now", "lyrics"):
            if gesture == "tap":
                self.toggle()
            elif gesture == "down":
                self.show_page("now" if page == "lyrics" else "lyrics")
            elif gesture.startswith("slide"):
                self.slide(gesture)
        elif page == "signin":
            if gesture == "tap":
                self.user.grab_focus()
                self.keyboard(True)
        elif gesture == "down":
            self.show_page("now")
        elif gesture in ("drag-up", "drag-down") and self.items[page]:
            at, step = self.at[page], -1 if gesture == "drag-up" else 1
            self.highlight(page, 0 if at is None else min(max(at + step, 0), len(self.items[page]) - 1))
        elif gesture == "tap" and page == "search" and self.at[page] is None:
            self.query.grab_focus()
            self.keyboard(True)
        elif gesture == "tap" and self.at[page] is not None:
            self.choose(page, self.at[page])

    def slide(self, gesture):
        parts = gesture.split(":")
        length = self.current()["duration"] or 1
        if self.scrub is None:
            self.scrub_from = self.landed()
        self.scrub = min(max(self.scrub_from + float(parts[1]) * length, 0), length)
        starts = [start / 1000 for start, _ in self.lines if start is not None]
        if self.pages.get_visible_child_name() == "lyrics" and starts:
            self.scrub = min(starts, key=lambda t: abs(t - self.scrub))
        if parts[0] == "slide-end":
            fraction, speed, flick = float(parts[1]), float(parts[2]), parts[3:] == ["1"]
            self.scrub = None if flick else self.scrub
            if self.scrub is None:
                return self.skip(1 if fraction > 0 else -1)
            self.seek(self.scrub)
            self.scrub = None
        self.tick()

    def tool_play_music(self, call_id, query=""):
        wanted = query.strip().casefold()
        words = [w for w in re.findall(r"\w+", wanted) if w not in FILLER]

        def work():
            lists = self.server.sub("getPlaylists").get("playlists", {}).get("playlist", [])
            hit = next((p for p in lists if p["name"].casefold() == wanted), None) or next((p for p in lists if words and all(w in p["name"].casefold() for w in words)), None)
            if hit:
                return hit["name"], [song_of(e) for e in self.server.sub("getPlaylist", id=hit["id"]).get("playlist", {}).get("entry", [])]
            if self.catalogue:
                artist, by_artist = self.catalogue.artist(" ".join(words) or wanted)
                if by_artist:
                    random.shuffle(by_artist)
                    return artist, by_artist
                found = self.catalogue.search(query)
                if found and found[0][0] == "album":
                    album = found[0][1]
                    return album["name"], [song_of(e) for e in self.server.sub("getAlbum", id=album["id"]).get("album", {}).get("song", [])]
                return f"“{query}”", [data for kind, data in found if kind == "song"]
            found = [song_of(e) for e in self.server.sub("search3", query=query, artistCount=0, albumCount=0, songCount=100).get("searchResult3", {}).get("song", [])]
            by_artist = [song for song in found if wanted and wanted in song["artist"].casefold()]
            if by_artist:
                random.shuffle(by_artist)
                return by_artist[0]["artist"], by_artist
            return f"“{query}”", found

        def done(result):
            if isinstance(result, SignedOut):
                return self.answer(call_id, "Music needs you to sign in first")
            if isinstance(result, Exception):
                return self.answer(call_id, "I couldn't reach Home Music")
            source, songs = result
            if not songs:
                return self.answer(call_id, f"I couldn't find any {query}")
            self.queue, self.source = songs, source
            self.play(0)
            self.show_page("now")
            self.answer(call_id, f"Playing {songs[0]['title']} by {songs[0]['artist']}")

        background(work, done)

    def tool_open_file(self, call_id, path):
        p = Path(path)
        found = GstPbutils.Discoverer.new(10 * Gst.SECOND).discover_uri(p.as_uri())
        streams = found.get_audio_streams()
        tags = streams and streams[0].get_tags()
        tag = lambda name: tags and tags.get_string(name)[1] or ""
        self.queue, self.source = [{"id": p.as_uri(), "title": tag("title") or p.stem, "artist": tag("artist"), "album": tag("album"), "duration": found.get_duration() // Gst.SECOND, "cover": None, "album_id": None}], p.parent.name
        self.play(0)
        self.win.set_focus(None)
        self.keyboard(False)
        self.show_page("now")
        return f"Playing {self.queue[0]['title']}"

    def tool_pause_music(self, call_id):
        if self.current() and self.playing:
            self.toggle()
        return "Paused" if self.current() else "Nothing is playing"

    def tool_resume_music(self, call_id):
        if self.current() and not self.playing:
            self.toggle()
        return f"Playing {self.current()['title']}" if self.current() else "There's nothing to play yet"

    def tool_next_song(self, call_id):
        self.skip(1)
        return f"Playing {self.current()['title']}" if self.current() else "Nothing is playing"

    def tool_previous_song(self, call_id):
        self.skip(-1)
        return f"Playing {self.current()['title']}" if self.current() else "Nothing is playing"

    def tool_now_playing(self, call_id):
        song = self.current()
        if not song:
            return "Nothing is playing"
        return f"{song['title']} by {song['artist']}" + ("" if self.playing else ", paused")

    def back(self, page):
        if page == "menu":
            open_app("org.phoneos.Home")
        elif page in ("now", "lyrics"):
            self.show_page(self.came_from)
        elif page == "signin":
            self.win.set_focus(None)
            self.keyboard(False)
            open_app("org.phoneos.Home")
        else:
            if page == "search":
                self.win.set_focus(None)
                self.keyboard(False)
            self.show_page({"playlists": "menu", "search": "menu", "songs": self.songs_from}[page])


Gst.init(None)
Music().run(sys.argv)
