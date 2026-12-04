#!/usr/bin/env python3
""""Get a song" for Home Assistant: type a song, get the best Soulseek copy downloaded into the library.

Home Assistant gets a text box and a status sensor via MQTT discovery. A request searches slskd,
ranks the files (title/artist match, lossless first, free upload slot, speed), downloads the best
one and falls back to the next candidates if a download fails.
Test without MQTT: python3 main.py "artist song"
"""
import hashlib
import json
import logging
import os
import queue
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid


SLSKD_URL = os.environ.get("SLSKD_URL", "http://local-home-music:5030").rstrip("/")
SLSKD_API_KEY = os.environ.get("SLSKD_API_KEY", "")
NAVIDROME_URL = os.environ.get("NAVIDROME_URL", "http://db21ed7f-navidrome:4533").rstrip("/")
NAVIDROME_USER = os.environ.get("NAVIDROME_USERNAME", "")
NAVIDROME_PASSWORD = os.environ.get("NAVIDROME_PASSWORD", "")
MA_PROVIDER = os.environ.get("MA_PROVIDER", "")  # Music Assistant's Navidrome provider instance, e.g. opensubsonic--i5Uc8xmS
HA_API = "http://supervisor/core/api"
STATE_FILE = "/data/state.json"
AUDIO = {"flac": 3, "alac": 3, "wav": 2, "mp3": 1, "m4a": 1, "ogg": 1, "opus": 1, "aac": 1}
UNWANTED = ["live", "remix", "instrumental", "karaoke", "acapella", "a cappella", "demo", "cover",
            "vs", "mashup", "medley", "extended", "edit", "8d", "slowed", "sped up", "nightcore", "reverb"]
COMPILATION = re.compile(r"\b(now thats what i call|hits|various artists|va|compilation|yearbook|collection|"
                         r"greatest|best of|anthology|essentials)\b")
MAX_ATTEMPTS = 5
DOWNLOAD_TIMEOUT = 15 * 60
STALL_TIMEOUT = 3 * 60

BASE = "music/get_song"
DEVICE = {"identifiers": ["home_music_get_song"], "name": "Get a song", "manufacturer": "Home music",
          "model": "Soulseek downloader"}

log = logging.getLogger("get-a-song")


def words(text):
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return re.sub(r"[^a-z0-9]+", " ", text.replace("'", "")).split()


class Slskd:
    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(f"{SLSKD_URL}/api/v0{path}", data=data, method=method, headers={
            "X-API-Key": SLSKD_API_KEY, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode("utf-8", "replace")
        if not text:
            return None
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # Some peers share filenames that slskd serialises with invalid escapes
            return json.loads(re.sub(r'\\(?!["\\/bfnrtu])', r"\\\\", text))

    def search(self, text, timeout=15):
        search_id = str(uuid.uuid4())
        self.request("POST", "/searches", {"id": search_id, "searchText": text, "searchTimeout": timeout * 1000})
        deadline = time.time() + timeout + 15
        while time.time() < deadline:
            time.sleep(2)
            if self.request("GET", f"/searches/{search_id}").get("isComplete"):
                break
        responses = self.request("GET", f"/searches/{search_id}/responses") or []
        try:
            self.request("DELETE", f"/searches/{search_id}")
        except urllib.error.URLError:
            pass
        return responses

    def enqueue(self, username, file):
        self.request("POST", f"/transfers/downloads/{urllib.parse.quote(username)}",
                     [{"filename": file["filename"], "size": file["size"]}])

    def transfer(self, username, filename):
        try:
            data = self.request("GET", f"/transfers/downloads/{urllib.parse.quote(username)}")
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return None
            raise
        for directory in (data or {}).get("directories", []):
            for f in directory.get("files", []):
                if f.get("filename") == filename:
                    return f
        return None


class Navidrome:
    def request(self, endpoint, **params):
        salt = uuid.uuid4().hex[:12]
        token = hashlib.md5((NAVIDROME_PASSWORD + salt).encode()).hexdigest()
        query = urllib.parse.urlencode({"u": NAVIDROME_USER, "t": token, "s": salt, "v": "1.16.1",
                                        "c": "get-a-song", "f": "json", **params})
        with urllib.request.urlopen(f"{NAVIDROME_URL}/rest/{endpoint}.view?{query}", timeout=30) as resp:
            data = json.load(resp)["subsonic-response"]
        if data.get("status") != "ok":
            raise RuntimeError(data.get("error", {}).get("message", "Navidrome request failed"))
        return data

    def scan(self, timeout=120):
        """Quick scan, so a new file is in Navidrome in seconds instead of at the next scheduled scan."""
        self.request("startScan")
        deadline = time.time() + timeout
        while time.time() < deadline:
            time.sleep(2)
            if not self.request("getScanStatus")["scanStatus"].get("scanning"):
                return True
        return False

    def find(self, query, filename, size):
        """The Navidrome song for the downloaded file. Navidrome's API hides real file paths, so the
        exact file size identifies it."""
        for q in (query, " ".join(words(display_name(filename)))):
            songs = self.request("search3", query=q, songCount=100, artistCount=0, albumCount=0)
            for song in songs.get("searchResult3", {}).get("song", []):
                if song.get("size") == size:
                    return song
        return None


class HomeAssistant:
    def request(self, method, path, body=None):
        req = urllib.request.Request(f"{HA_API}{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {os.environ.get('SUPERVISOR_TOKEN', '')}",
                                              "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode()
        return json.loads(text) if text.startswith(("{", "[")) else text

    def players(self):
        """Music Assistant players as {friendly name: entity_id}."""
        template = ("{% for e in integration_entities('music_assistant') | select('match', 'media_player\\\\.') %}"
                    "{{ e }}|{{ state_attr(e, 'friendly_name') or e }}\n{% endfor %}")
        lines = self.request("POST", "/template", {"template": template}).strip().splitlines()
        return {name: entity for entity, name in (line.split("|", 1) for line in lines if "|" in line)}

    def state(self, entity_id):
        return self.request("GET", f"/states/{entity_id}").get("state")

    def play(self, entity_id, song):
        data = {"entity_id": entity_id, "media_type": "track", "enqueue": "play"}
        if MA_PROVIDER:
            data["media_id"] = f"{MA_PROVIDER}://track/{song['id']}"
        else:
            data.update(media_id=song["title"], artist=song.get("artist"), album=song.get("album"))
        self.request("POST", "/services/music_assistant/play_media", data)


def masked(query):
    """Soulseek's server silently drops searches for some artists; masking the first letter gets past it."""
    parts = query.split()
    return " ".join(["*" + parts[0][1:]] + parts[1:]) if parts and len(parts[0]) > 1 else query


def rank(query, responses):
    wanted = set(words(query))
    unwanted = [w for w in UNWANTED if not set(w.split()) & wanted]
    candidates = []
    for r in responses:
        for f in r.get("files", []):
            name = f.get("filename", "")
            ext = (f.get("extension") or name.rsplit(".", 1)[-1]).casefold().lstrip(".")
            if ext not in AUDIO or f.get("isLocked"):
                continue
            path_words = words(name)
            if not wanted <= set(path_words):
                continue
            file_words = " ".join(words(name.replace("\\", "/").rsplit("/", 1)[-1]))
            if any(re.search(rf"\b{re.escape(w)}\b", file_words) for w in unwanted):
                continue
            bitrate = f.get("bitRate") or 0
            if ext == "mp3" and bitrate and bitrate < 256:
                continue
            score = AUDIO[ext] * 100
            score += min(bitrate, 320) / 10 if ext != "flac" else 32
            score += 60 if r.get("hasFreeUploadSlot") else -10 * min(r.get("queueLength") or 0, 10)
            score += min((r.get("uploadSpeed") or 0) / 100_000, 40)
            # Prefer files whose own name carries the query (not just the folder), and shorter names
            score += 30 * len(wanted & set(file_words.split())) / max(len(wanted), 1)
            score -= len(file_words) / 20
            if COMPILATION.search(" ".join(path_words)):
                score -= 15
            candidates.append((score, r["username"], f))
    candidates.sort(key=lambda c: -c[0])
    # One attempt per user, so a single unreachable user can't use up every attempt
    seen, best = set(), []
    for c in candidates:
        if c[1] not in seen:
            seen.add(c[1])
            best.append(c)
    return best


def display_name(filename):
    name = filename.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return re.sub(r"^[\d\s.\-_]+", "", name).replace("_", " ").strip() or name


class GetSong:
    def __init__(self, status=print, play_on=lambda: None):
        self.slskd = Slskd()
        self.navidrome = Navidrome() if NAVIDROME_USER else None
        self.ha = HomeAssistant()
        self.status = status
        self.play_on = play_on  # -> (name, entity_id) of the player to start the song on, or None

    def run(self, query):
        query = " ".join(query.split())
        if len(words(query)) < 2:
            self.status("Type the artist and song, e.g. Gorillaz Clint Eastwood")
            return False
        self.status(f"Searching for {query}…")
        responses = self.slskd.search(query)
        candidates = rank(query, responses)
        if not candidates:
            responses = self.slskd.search(masked(query))
            candidates = rank(query, responses)
        if not candidates:
            self.status(f"Couldn't find {query}")
            return False
        log.info("%d candidates for %r", len(candidates), query)

        for attempt, (score, username, f) in enumerate(candidates[:MAX_ATTEMPTS], 1):
            name = display_name(f["filename"])
            ext = f["filename"].rsplit(".", 1)[-1].upper()
            log.info("Attempt %d: %s from %s (score %.0f)", attempt, f["filename"], username, score)
            self.status(f"Downloading {name} ({ext})…")
            if self.download(username, f, name):
                self.after_download(query, f, name)
                return True
        self.status(f"Found {query} but every download failed, try again later")
        return False

    def after_download(self, query, f, name):
        if not self.navidrome:
            self.status(f"Added {name}. It'll show up in Navidrome within 15 minutes.")
            return
        self.status(f"Adding {name} to the library…")
        song = None
        try:
            self.navidrome.scan()
            song = self.navidrome.find(query, f["filename"], f["size"])
        except Exception as err:
            log.warning("Navidrome scan/lookup failed: %s", err)
        if not song:
            self.status(f"Added {name}. It'll show up in Navidrome within 15 minutes.")
            return
        title = f"{song['title']} – {song.get('artist', '')}".strip(" –")
        target = self.play_on()
        if not target:
            self.status(f"Added {title}. It's in Navidrome and Music Assistant search now.")
            return
        player_name, entity_id = target
        try:
            if self.ha.state(entity_id) == "unavailable":
                self.status(f"Added {title}, but {player_name} isn't available to play it")
                return
            self.ha.play(entity_id, song)
            self.status(f"Added {title}. Playing on {player_name}.")
        except Exception as err:
            log.warning("Couldn't start playback on %s: %s", entity_id, err)
            self.status(f"Added {title}, but couldn't play it on {player_name}")

    def download(self, username, f, name):
        try:
            self.slskd.enqueue(username, f)
        except urllib.error.URLError as err:
            log.info("Couldn't queue from %s: %s", username, err)
            return False
        started = last_progress_at = time.time()
        last_bytes, t = -1, None
        while time.time() - started < DOWNLOAD_TIMEOUT:
            time.sleep(3)
            t = self.slskd.transfer(username, f["filename"])
            if not t:
                continue
            state = t.get("state", "")
            if state.startswith("Completed"):
                ok = "Succeeded" in state
                log.info("%s: %s", name, state)
                return ok
            done = t.get("bytesTransferred") or 0
            if done != last_bytes:
                last_bytes, last_progress_at = done, time.time()
                if "InProgress" in state:
                    self.status(f"Downloading {name}… {t.get('percentComplete', 0):.0f}%")
            elif time.time() - last_progress_at > STALL_TIMEOUT:
                log.info("%s stalled in state %s, trying someone else", name, state)
                break
        if t:
            try:
                self.slskd.request("DELETE", f"/transfers/downloads/{urllib.parse.quote(username)}/{t['id']}?remove=true")
            except urllib.error.URLError:
                pass
        return False


class Service:
    busy = False

    def __init__(self):
        global mqtt
        import paho.mqtt.client as mqtt

        self.requests = queue.Queue()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="home-music-get-song")
        if os.environ.get("MQTT_USER"):
            self.client.username_pw_set(os.environ["MQTT_USER"], os.environ.get("MQTT_PASSWORD", ""))
        self.client.will_set(f"{BASE}/available", "offline", retain=True)
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message
        self.ha = HomeAssistant()
        self.players = {}
        try:
            with open(STATE_FILE) as f:
                self.settings = {"play": False, "player": "", **json.load(f)}
        except (FileNotFoundError, json.JSONDecodeError):
            self.settings = {"play": False, "player": ""}
        self.worker = GetSong(self.set_status, self.play_target)

    def save_settings(self):
        with open(STATE_FILE, "w") as f:
            json.dump(self.settings, f)

    def refresh_players(self):
        try:
            self.players = self.ha.players() or self.players
        except Exception as err:
            log.warning("Couldn't list Music Assistant players: %s", err)
        if self.players and self.settings["player"] not in self.players.values():
            self.settings["player"] = next(iter(self.players.values()))

    def player_name(self):
        return next((n for n, e in self.players.items() if e == self.settings["player"]), "")

    def play_target(self):
        if not self.settings["play"] or not self.settings["player"]:
            return None
        return self.player_name() or self.settings["player"], self.settings["player"]

    def publish_settings(self):
        self.client.publish(f"{BASE}/play", "ON" if self.settings["play"] else "OFF", retain=True)
        self.client.publish(f"{BASE}/player", self.player_name(), retain=True)

    def set_status(self, text):
        log.info(text)
        self.client.publish(f"{BASE}/status", text[:255], retain=True)

    def announce(self):
        client = self.client
        avail = {"availability_topic": f"{BASE}/available", "device": DEVICE}
        client.publish("homeassistant/text/home_music_get_song/config", json.dumps({
            **avail, "name": "Request", "unique_id": "home_music_get_song_request", "icon": "mdi:music-note-plus",
            "command_topic": f"{BASE}/request", "state_topic": f"{BASE}/last_request", "max": 200,
        }), retain=True)
        client.publish("homeassistant/sensor/home_music_get_song_status/config", json.dumps({
            **avail, "name": "Status", "unique_id": "home_music_get_song_status", "icon": "mdi:download-circle",
            "state_topic": f"{BASE}/status",
        }), retain=True)
        client.publish("homeassistant/switch/home_music_get_song_play/config", json.dumps({
            **avail, "name": "Play it when it's ready", "unique_id": "home_music_get_song_play", "icon": "mdi:play-circle",
            "command_topic": f"{BASE}/play/set", "state_topic": f"{BASE}/play",
        }), retain=True)
        self.refresh_players()
        if self.players:
            client.publish("homeassistant/select/home_music_get_song_player/config", json.dumps({
                **avail, "name": "Play on", "unique_id": "home_music_get_song_player", "icon": "mdi:speaker",
                "command_topic": f"{BASE}/player/set", "state_topic": f"{BASE}/player",
                "options": sorted(self.players),
            }), retain=True)
        client.publish(f"{BASE}/available", "online", retain=True)
        self.publish_settings()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error("MQTT connect failed: %s", reason_code)
            return
        self.announce()
        client.subscribe([(f"{BASE}/request", 0), (f"{BASE}/play/set", 0), (f"{BASE}/player/set", 0),
                          ("homeassistant/status", 0)])
        log.info("MQTT connected")

    def on_message(self, client, userdata, msg):
        payload = msg.payload.decode(errors="replace").strip()
        if msg.topic == "homeassistant/status":
            if payload == "online":
                self.announce()
            return
        if msg.topic == f"{BASE}/play/set":
            self.settings["play"] = payload.upper() == "ON"
            self.save_settings()
            self.publish_settings()
            return
        if msg.topic == f"{BASE}/player/set":
            if payload in self.players:
                self.settings["player"] = self.players[payload]
                self.save_settings()
            self.publish_settings()
            return
        if payload:
            client.publish(f"{BASE}/last_request", payload[:200], retain=True)
            if not self.requests.empty() or self.busy:
                self.set_status(f"Queued {payload}")
            self.requests.put(payload)

    def work(self):
        while True:
            query = self.requests.get()
            self.busy = True
            try:
                self.worker.run(query)
            except Exception as err:
                log.exception("Request failed")
                self.set_status(f"Something went wrong: {err}"[:255])
            finally:
                self.busy = False

    def watch_players(self):
        """Re-announce when Music Assistant players are added, removed or renamed."""
        while True:
            time.sleep(600)
            before = dict(self.players)
            self.refresh_players()
            if self.players != before and self.client.is_connected():
                self.announce()

    def run(self):
        threading.Thread(target=self.work, daemon=True).start()
        threading.Thread(target=self.watch_players, daemon=True).start()
        self.client.reconnect_delay_set(1, 30)
        self.client.connect(os.environ.get("MQTT_HOST", "core-mosquitto"), int(os.environ.get("MQTT_PORT", 1883)))
        self.client.loop_forever(retry_first_connection=True)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    if len(sys.argv) > 1:
        sys.exit(0 if GetSong().run(" ".join(sys.argv[1:])) else 1)
    Service().run()


if __name__ == "__main__":
    main()
