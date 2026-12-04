import ctypes
import http.client
import io
import json
import re
import socket
import wave
import zlib
import uuid
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime
from pathlib import Path

import gi
import numpy
from rapidfuzz import fuzz, process, utils

gi.require_version("Gst", "1.0")
import sound
from phoneos import CONTEXT, HERE, STATE, U, App, log, open_app, sway
from gi.repository import Gio, GLib, Gst, Gtk, Pango

DATA = Path.home() / ".local/share/alfred"
MODEL = DATA / "models/Qwen3-1.7B-Q4_K_M.gguf"
VOICE = DATA / "voices/en_GB-alan-medium.onnx"
CLAUSES = {0x80028: ".", 0x82028: "?", 0x8302D: "!", 0x41014: ", ", 0x4001E: ": ", 0x4101E: "; "}
CHATS = DATA / "v2"
HEARD = Path.home() / "Voice/heard"
SERVER = "http://127.0.0.1:8081"
HOME_BRAIN, HOME_NAME = "http://192.168.1.158:8092", "Qwen 3 4B · home"
EARS, LIVE_EARS, SHORT_EARS = "http://127.0.0.1:8082", "http://127.0.0.1:8083", "http://127.0.0.1:8084"
VOICE_INBOX, AI_KEY, SYNC_S, SETTLE_S = "https://ai.andrewb.site/voice/", Path.home() / ".config/phoneos/ai-key", 600, 120
RECORD = "pulsesrc ! audioconvert ! audioresample ! audio/x-raw,rate=16000,channels=1,format=S16LE ! appsink name=sink emit-signals=true sync=false"
RATE, LIVE_MS, MIN_S, LIVE_S = 16000, 300, 0.6, 10
MODEL_NAME = "Qwen 3 1.7B · on this phone"
SYSTEM = "You are Alfred, a helpful assistant on Andy's phone. Answer briefly and plainly."
SUMMON = "You are Alfred, the assistant built into Andy's phone. When a request matches one of your tools, call it. Otherwise answer in one or two short sentences."
REPLY = '\n\nReply in JSON: {"name": tool, "arguments": {...}} to use a tool, or {"answer": "..."} to answer.'
SHORTLIST = 16
ASSISTANT = CHATS / "assistant.json"
READ_S, TOOL_S = 4, 20
UNDO_S = 6
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px {12 * U}px; }}
list {{ background: none; margin: 0 {24 * U}px; }}
list > row {{ border-radius: {12 * U}px; padding: 0 {16 * U}px; min-height: {48 * U}px; margin-bottom: {4 * U}px; }}
list > row.highlight {{ background: #3b82f6; }}
.item {{ color: #ffffff; font-size: {20 * U}px; }}
.side {{ color: #9a9aa8; font-size: {12 * U}px; }}
.highlight .side {{ color: #dbe8ff; }}
.model {{ color: #66667a; font-size: {12 * U}px; margin: {8 * U}px {24 * U}px; }}
.title {{ font-size: {20 * U}px; font-weight: 700; margin: {12 * U}px {24 * U}px 0; }}
.thread .model {{ margin-top: {2 * U}px; }}
.bubble {{ border-radius: {16 * U}px; padding: {8 * U}px {12 * U}px; font-size: {16 * U}px; margin: {4 * U}px {24 * U}px; }}
.mine {{ background: #3b82f6; color: #ffffff; border-bottom-right-radius: {4 * U}px; }}
.theirs {{ background: #1c1c26; color: #e8e8f0; border-bottom-left-radius: {4 * U}px; }}
.failed {{ color: #f87171; }}
entry {{ background: #1c1c26; color: #ffffff; border: {U}px solid #2a2a38; border-radius: 999px; min-height: {48 * U}px; padding: 0 {16 * U}px; margin: {8 * U}px {24 * U}px {12 * U}px; font-size: {16 * U}px; caret-color: #3b82f6; }}
.undo {{ background: #262632; color: #e8e8ee; border: none; box-shadow: none; border-radius: {12 * U}px; padding: {10 * U}px; margin: {8 * U}px {24 * U}px; font-size: {14 * U}px; font-weight: 400; }}
"""


def when(stamp):
    moment = datetime.fromtimestamp(stamp)
    days = (date.today() - moment.date()).days
    return moment.strftime("%H:%M") if days == 0 else "yesterday" if days == 1 else moment.strftime("%a") if days < 7 else f"{moment.day} {moment:%b}"


def healthy(base, path):
    try:
        urllib.request.urlopen(base + path, timeout=1)
        return True
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False


def start(base, path, command):
    if healthy(base, path):
        return True
    log(f"starting {command[0]}")
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(240):
        time.sleep(0.5)
        if healthy(base, path):
            log(f"{command[0]} ready")
            return True
    return False


def home_up():
    try:
        return urllib.request.urlopen(HOME_BRAIN + "/health", timeout=0.5).status == 200
    except OSError:
        return False


def brain():
    if home_up():
        return HOME_BRAIN, HOME_NAME
    return (SERVER, MODEL_NAME) if start_server() else (None, "")


def start_server():
    return start(SERVER, "/health", ["llama-server", "-m", str(MODEL), "--host", "127.0.0.1", "--port", "8081", "-c", "8192", "-np", "2", "-t", "4", "--jinja"])


def ears(size):
    return next(p for p in (DATA / f"models/ggml-{size}.en-andy.bin", DATA / f"models/ggml-{size}.en.bin") if p.exists())


def voice(path, data=None):
    request = urllib.request.Request(VOICE_INBOX + path, data=data, method="PUT" if data is not None else "GET", headers={"Authorization": f"Bearer {AI_KEY.read_text().strip()}", "User-Agent": "PhoneOS"})
    return urllib.request.urlopen(request, timeout=60).read()


def sync_voice():
    VOICE = HEARD.parent
    sent_path = VOICE / ".sent.json"
    sent = json.loads(sent_path.read_text()) if sent_path.exists() else {}
    forget = VOICE / "forget"
    pending = forget.read_text() if forget.exists() else None
    if pending and sent.get("forget") != pending:
        voice("inbox/forget", pending.encode())
        sent["forget"] = pending
        sent_path.write_text(json.dumps(sent))
    for clip in sorted(HEARD.glob("*.json")) if HEARD.exists() else []:
        if time.time() - clip.stat().st_mtime > SETTLE_S:
            for part in (clip.with_suffix(".wav"), clip):
                voice(f"inbox/heard-{part.name}", part.read_bytes()) if part.exists() else None
            clip.with_suffix(".wav").unlink(missing_ok=True)
            clip.unlink()
    context = "\n".join(p.read_text().strip() for p in sorted(Path(CONTEXT).glob("*.txt"))) if Path(CONTEXT).is_dir() else ""
    for name, data in [(p.name, p.read_bytes()) for p in sorted(VOICE.glob("[0-9]*.*"))] + [("context.txt", context.encode())]:
        stamp = str(zlib.crc32(data))
        if sent.get(name) != stamp:
            voice(f"inbox/{'' if name == 'context.txt' else 'exam-'}{name}", data)
            sent[name] = stamp
    sent_path.write_text(json.dumps(sent))
    learned = json.loads(voice("outbox/learned.json"))
    pending = forget.read_text() if forget.exists() else None
    if pending and learned.get("forgot") != pending:
        return
    forget.unlink(missing_ok=True)
    (VOICE / "learned.json").write_text(json.dumps(learned))
    for name, stamp in learned.get("models", {}).items():
        if sent.get(name) != stamp:
            (DATA / "models" / f"{name}.part").write_bytes(voice(f"outbox/{name}"))
            (DATA / "models" / f"{name}.part").replace(DATA / "models" / name)
            sent[name] = stamp
            sent_path.write_text(json.dumps(sent))
            log(f"new voice model {name}")
            subprocess.run(["pkill", "-x", "whisper-server"])


def start_ears():
    return all(start(base, "/", ["whisper-server", "-m", str(ears(model)), "--host", "127.0.0.1", "--port", base.rsplit(":", 1)[1], "-t", threads, "-ac", context])
               for base, model, threads, context in ((SHORT_EARS, "base", "4", "512"), (LIVE_EARS, "tiny", "3", "512"), (EARS, "base", "4", "0")))


def transcribe(data, base=EARS):
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="clip.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode() + data
    body += f'\r\n--{boundary}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\ntext\r\n--{boundary}--\r\n'.encode()
    request = urllib.request.Request(base + "/inference", data=body, headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    text = urllib.request.urlopen(request, timeout=60).read().decode()
    return " ".join(re.sub(r"\[[^\]]*\]|\([^)]*\)", "", text).split())


def wav(pcm):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(bytes(pcm))
    return out.getvalue()


def catalogue():
    return [{**tool, "app": found["app"]} for path in sorted(Path(HERE).glob("*.tools.json")) for found in [json.loads(path.read_text())] for tool in found["tools"]]


def shortlist(text, tools, focused):
    docs = {t["name"]: f"{t['app']} {t['name'].replace('_', ' ')} {t['description']} " + " ".join(f"{k} {v.get('description', '')}" for k, v in t["parameters"].get("properties", {}).items()) for t in tools}
    keep = {hit[2] for hit in process.extract(text, docs, scorer=fuzz.token_set_ratio, processor=utils.default_process, limit=SHORTLIST)} | {"open_app"}
    return sorted((t for t in tools if t["name"] in keep or f"org.phoneos.{t['app']}" == focused), key=lambda t: f"org.phoneos.{t['app']}" != focused)


def signature(t):
    props, need = t["parameters"].get("properties", {}), t["parameters"].get("required", [])
    args = ", ".join(f"{k}{'' if k in need else '?'}: {'|'.join(map(str, v['enum'])) if 'enum' in v else v.get('type', 'string')}{' (' + v['description'] + ')' if v.get('description') else ''}" for k, v in props.items())
    return f"{t['name']}({args}): {t['description']}"


def reply_schema(tools):
    return {"anyOf": [{"type": "object", "properties": {"name": {"const": t["name"]}, "arguments": {**t["parameters"], "additionalProperties": False}}, "required": ["name", "arguments"], "additionalProperties": False} for t in tools]
            + [{"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"], "additionalProperties": False}]}


def focused_app():
    def find(node):
        return node.get("app_id") if node.get("focused") else next(filter(None, map(find, node.get("nodes", []) + node.get("floating_nodes", []))), None)
    return find(json.loads(subprocess.run(["swaymsg", "-t", "get_tree"], capture_output=True, text=True).stdout or "{}"))


class Voice:
    def __init__(self):
        import onnxruntime

        config = json.loads(VOICE.with_suffix(".onnx.json").read_text())
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads, options.inter_op_num_threads = 2, 1
        self.session = onnxruntime.InferenceSession(str(VOICE), options)
        self.ids, self.rate, scales = config["phoneme_id_map"], config["audio"]["sample_rate"], config["inference"]
        self.scales = numpy.array([scales["noise_scale"], scales["length_scale"], scales["noise_w"]], dtype=numpy.float32)
        self.espeak = ctypes.CDLL("libespeak-ng.so.1")
        self.espeak.espeak_TextToPhonemesWithTerminator.restype = ctypes.c_char_p
        self.espeak.espeak_Initialize(2, 0, None, 0)
        self.espeak.espeak_SetVoiceByName(config["espeak"]["voice"].encode())

    def sentences(self, text):
        data = ctypes.create_string_buffer(text.encode())
        pointer, end, found, sentence = ctypes.c_void_p(ctypes.addressof(data)), ctypes.c_int(), [], ""
        while pointer.value:
            phonemes = self.espeak.espeak_TextToPhonemesWithTerminator(ctypes.byref(pointer), 1, 2, ctypes.byref(end))
            if phonemes is None:
                break
            sentence += phonemes.decode() + CLAUSES.get(end.value & 0xFFFFF, "")
            if end.value & 0x80000:
                found, sentence = found + [sentence], ""
        return found + [sentence] * bool(sentence.strip())

    def pcm(self, phonemes):
        ids = self.ids["^"] + self.ids["_"]
        for c in unicodedata.normalize("NFD", phonemes):
            ids += self.ids[c] + self.ids["_"] if c in self.ids else []
        ids += self.ids["$"]
        inputs = {"input": numpy.array([ids], dtype=numpy.int64), "input_lengths": numpy.array([len(ids)], dtype=numpy.int64), "scales": self.scales}
        audio = self.session.run(None, inputs)[0].squeeze()
        return (audio * (32767 / max(numpy.abs(audio).max(), 0.01))).clip(-32767, 32767).astype(numpy.int16).tobytes()


class Alfred(App):
    name = "Alfred"
    css = CSS

    def __init__(self):
        super().__init__()
        summon = Gio.SimpleAction(name="summon", parameter_type=GLib.VariantType("s"))
        summon.connect("activate", lambda _, what: self.summon(what.get_string()))
        self.add_action(summon)
        ask = Gio.SimpleAction(name="ask", parameter_type=GLib.VariantType("s"))
        ask.connect("activate", lambda _, text: self.hush() or setattr(self, "summoned", True) or self.ask(text.get_string()))
        self.add_action(ask)
        self.summon_state = Gio.SimpleAction.new_stateful("summon-state", None, GLib.Variant("a{ss}", {}))
        self.add_action(self.summon_state)
        self.summoned, self.calls, self.clearing, self.asking, self.clip, self.asked, self.pending = False, {}, 0, 0, None, "", None
        self.voice, self.player, self.speech, self.speaking = None, None, 0, threading.Lock()
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.signal_subscribe(None, "org.gtk.Actions", "Changed", None, None, 0, self.tool_changed)

    def build(self):
        CHATS.mkdir(parents=True, exist_ok=True)
        self.chats, self.at, self.chat, self.stop, self.busy, self.deleted, self.timer = [], None, None, None, False, None, 0
        self.ready = False
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, activate_on_single_click=True)
        self.list.connect("row-activated", lambda _, row: self.open(row.get_index()))
        self.scroll = Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.status = Gtk.Label(label="Loading the model…", xalign=0, css_classes=["model"])
        self.undo = Gtk.Button(css_classes=["undo"], visible=False)
        self.undo.connect("clicked", lambda _: self.restore())
        browse = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (Gtk.Label(label="Alfred", xalign=0, css_classes=["heading"]), self.scroll, self.undo, self.status):
            browse.append(widget)

        self.title = Gtk.Label(xalign=0, css_classes=["title"], ellipsize=Pango.EllipsizeMode.END)
        self.thread_status = Gtk.Label(label=MODEL_NAME, xalign=0, css_classes=["model"])
        self.bubbles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.END, vexpand=True)
        self.messages = Gtk.ScrolledWindow(child=self.bubbles, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.messages.get_vadjustment().connect("changed", lambda adj: adj.set_value(adj.get_upper()))
        self.entry = Gtk.Entry(placeholder_text="Message")
        self.entry.connect("activate", lambda _: self.send())
        thread = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["thread"])
        for widget in (self.title, self.thread_status, self.messages, self.entry):
            thread.append(widget)

        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        self.pages.add_named(browse, "list")
        self.pages.add_named(thread, "thread")
        self.load()
        self.recorder, self.listening, self.guess = None, False, None
        threading.Thread(target=lambda: GLib.idle_add(self.loaded, start_server() and start_ears() and self.warm()), daemon=True).start()
        GLib.timeout_add_seconds(SYNC_S, self.sync)
        GLib.timeout_add_seconds(30, lambda: self.sync() and False)
        return self.pages

    def loaded(self, ok):
        self.ready = ok
        self.status.set_label(MODEL_NAME if ok else "Couldn't start the model")
        self.thread_status.set_label(self.status.get_label())
        self.hints()
        return False

    def load(self, keep=None):
        found = []
        for path in CHATS.glob("*.json"):
            try:
                found.append((path, json.loads(path.read_text())))
            except (OSError, ValueError):
                continue
        self.chats = [None] + sorted(found, key=lambda c: c[1].get("updated", 0), reverse=True)
        self.list.remove_all()
        for chat in self.chats:
            box = Gtk.Box()
            box.append(Gtk.Label(label=chat[1]["title"] if chat else "New chat", xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END, css_classes=["item"]))
            box.append(Gtk.Label(label=when(chat[1]["updated"]) if chat else "", css_classes=["side"]))
            self.list.append(box)
        paths = [c and c[0] for c in self.chats]
        self.at = None
        if keep in paths:
            self.highlight(paths.index(keep))
        self.hints()

    def highlight(self, at):
        if self.at is not None and (old := self.list.get_row_at_index(self.at)):
            old.remove_css_class("highlight")
        self.at = at
        row = self.list.get_row_at_index(at)
        row.add_css_class("highlight")
        self.hints()

    def hints(self):
        if self.pages.get_visible_child_name() == "thread":
            if self.listening and not self.summoned:
                return self.hint(label=self.listening, **{"class": "loading" if self.listening == "Transcribing" else "listen", "edges": "0"})
            waiting = (self.busy and not self.answer) or not self.ready
            return self.hint(tap="input-keyboard-symbolic", down="input-keyboard-symbolic", hold="audio-input-microphone-symbolic", **{"class": "loading" if waiting else ""})
        chat = self.at is not None and self.chats[self.at]
        tap = "chat-message-new-symbolic" if self.at == 0 else "go-next-symbolic" if chat else ""
        self.hint(**{"class": "" if self.ready else "loading"}, navigate="1", tap=tap, left="user-trash-symbolic" if chat else "", right="edit-undo-symbolic" if self.deleted else "")

    def gesture(self, gesture):
        if self.pages.get_visible_child_name() == "thread":
            if gesture == "back":
                self.leave()
            elif gesture in ("tap", "down"):
                self.type()
            elif gesture == "hold":
                self.listen()
            elif gesture in ("hold-out", "hold-in") and self.recorder:
                self.listening = "Listening" if gesture == "hold-in" else "Release to cancel"
                self.hints()
            elif gesture in ("hold-end", "hold-cancel") and self.recorder:
                self.heard(gesture == "hold-end")
            return
        if gesture == "back":
            open_app("org.phoneos.Home")
        elif gesture in ("drag-up", "drag-down"):
            step = -1 if gesture == "drag-up" else 1
            self.highlight(0 if self.at is None else min(max(self.at + step, 0), len(self.chats) - 1))
        elif gesture == "tap" and self.at is not None:
            self.open(self.at)
        elif gesture == "left" and self.at is not None and self.chats[self.at]:
            self.delete(self.chats[self.at][0])
        elif gesture == "right" and self.deleted:
            self.restore()

    def open(self, at):
        chat = self.chats[at]
        if chat:
            self.chat = {"path": chat[0], **chat[1]}
        else:
            self.chat = {"path": CHATS / f"{datetime.now():%Y%m%d-%H%M%S}.json", "title": "New chat", "updated": time.time(), "messages": []}
        self.title.set_label(self.chat["title"])
        while child := self.bubbles.get_first_child():
            self.bubbles.remove(child)
        for message in self.chat["messages"]:
            self.bubble(message["role"], message["content"])
        self.pages.set_visible_child_name("thread")
        self.hints()
        if not chat:
            self.type()

    def bubble(self, role, text):
        mine = role == "user"
        label = Gtk.Label(label=text, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, xalign=0, selectable=False,
                          max_width_chars=26 if mine else 30, halign=Gtk.Align.END if mine else Gtk.Align.START,
                          css_classes=["bubble", "mine" if mine else "theirs"])
        self.bubbles.append(label)
        return label

    def listen(self):
        if self.busy:
            self.stop = True
        if not self.summoned:
            self.win.set_focus(None)
            self.keyboard(False)
        self.pcm, self.guessing, self.guess = bytearray(), False, None
        self.recorder = Gst.parse_launch(RECORD)
        self.recorder.get_by_name("sink").connect("new-sample", self.sample)
        self.recorder.set_state(Gst.State.PLAYING)
        self.listening = "Listening"
        self.live = GLib.timeout_add(LIVE_MS, self.partial)
        log("listening")
        self.hints()

    def sample(self, sink):
        buffer = sink.emit("pull-sample").get_buffer()
        self.pcm.extend(buffer.extract_dup(0, buffer.get_size()))
        return Gst.FlowReturn.OK

    def partial(self):
        if not self.recorder:
            self.live = 0
            return False
        if not self.guessing and len(self.pcm) > MIN_S * RATE * 2:
            recent = self.pcm[-LIVE_S * RATE * 2:]
            self.guessing, clip, cut = True, wav(recent), len(recent) < len(self.pcm)

            def guess():
                try:
                    text = transcribe(clip, LIVE_EARS)
                except OSError:
                    text = ""
                text = f"… {text}" if text and cut else text
                GLib.idle_add(self.guessed, text)

            threading.Thread(target=guess, daemon=True).start()
        return True

    def guessed(self, text):
        self.guessing = False
        if not self.recorder or not text:
            return False
        if self.summoned:
            return self.show_summon("", text, "listen") and False
        if not self.guess:
            self.guess = self.bubble("user", "")
            self.guess.set_opacity(0.6)
        self.guess.set_label(text)
        return False

    def heard(self, keep):
        recorder, self.recorder = self.recorder, None
        self.released = time.monotonic()
        self.listening = "Transcribing" if keep else "Cancelled"
        self.hints()

        def finish():
            recorder.set_state(Gst.State.NULL)
            try:
                server = SHORT_EARS if len(self.pcm) <= LIVE_S * RATE * 2 else EARS
                clip, long = wav(self.pcm), keep and len(self.pcm) > MIN_S * RATE * 2
                if long and sound.silent(self.pcm):
                    log("microphone records silence")
                    return GLib.idle_add(self.dead_mic)
                text = transcribe(clip, server) if long and start_ears() else ""
                if long:
                    self.keep_clip(clip, text, server)
            except OSError as e:
                log(f"transcribe failed: {e}")
                text = ""
            GLib.idle_add(self.transcribed, text, keep)

        threading.Thread(target=finish, daemon=True).start()

    def keep_clip(self, clip, text, server):
        HEARD.mkdir(parents=True, exist_ok=True)
        self.clip = HEARD / f"{datetime.now():%Y%m%d-%H%M%S}"
        self.clip.with_suffix(".wav").write_bytes(clip)
        self.clip.with_suffix(".json").write_text(json.dumps({"phone": text, "model": ears("base").name}))

    def transcribed(self, text, keep):
        log(f"heard {text!r} {time.monotonic() - self.released:.2f}s after release")
        if self.summoned:
            self.listening = False
            if not keep:
                return False
            return self.ask(text) if text else self.show_summon("", "Didn't catch that", "", READ_S) and False
        if self.guess:
            self.bubbles.remove(self.guess)
            self.guess = None
        self.listening = False if text or not keep else "Didn't catch that"
        self.hints()
        if self.listening:
            GLib.timeout_add(1500, self.unlisten)
        if self.busy and text:
            GLib.timeout_add(100, self.transcribed, text, keep)
            return False
        if text:
            self.entry.set_text(text)
            self.send()
        return False

    def dead_mic(self):
        self.listening, self.clip = False, None
        if self.summoned:
            return self.show_summon("", sound.DEAD_MIC, "", READ_S * 2) and False
        if self.guess:
            self.bubbles.remove(self.guess)
            self.guess = None
        self.bubble("assistant", sound.DEAD_MIC).add_css_class("failed")
        self.hints()
        return False

    def unlisten(self):
        self.listening = False
        self.hints()
        return False

    def summon(self, what):
        log(f"summon {what}")
        if what in ("start", "cancel", "dismiss"):
            self.hush()
        if what == "start" and not self.recorder:
            if not self.win:
                self.activate()
            self.summoned = True
            self.show_summon("", "", "listen")
            self.listen()
        elif what in ("end", "cancel") and self.summoned and self.recorder:
            self.show_summon("", "", "loading") if what == "end" else self.end_summon()
            self.heard(what == "end")
        elif what == "cancel" and self.summoned:
            self.asking += 1
            if self.clip and self.clip.with_suffix(".json").exists():
                self.clip.with_suffix(".json").write_text(json.dumps({**json.loads(self.clip.with_suffix(".json").read_text()), "cancelled": True}))
            log("summon cancelled")
            self.end_summon()
        elif what == "dismiss":
            self.end_summon()
        elif what == "keep" and self.clearing:
            GLib.source_remove(self.clearing)
            self.clearing = GLib.timeout_add_seconds(READ_S * 2, self.end_summon)

    def show_summon(self, label, text, cls, seconds=0, asked=None):
        cancel = {"up": "process-stop-symbolic"} if cls in ("listen", "loading") else {}
        sheet = {"sheet": "1", "asked": asked, "close": str(seconds), "up": "go-up-symbolic", "down": "go-down-symbolic", "tap": "window-close-symbolic"} if asked is not None else {}
        self.summon_state.set_state(GLib.Variant("a{ss}", {"label": label, "text": text, "class": cls, "edges": "0", **cancel, **sheet}))
        if self.clearing:
            GLib.source_remove(self.clearing)
            self.clearing = 0
        if seconds:
            self.clearing = GLib.timeout_add_seconds(seconds, self.end_summon)
        return True

    def end_summon(self):
        self.summoned, self.clearing = False, 0
        self.summon_state.set_state(GLib.Variant("a{ss}", {}))
        return False

    def ask(self, text):
        self.show_summon("", text, "loading")
        self.asking += 1
        threading.Thread(target=self.answer_summon, args=(text, self.asking), daemon=True).start()
        return False

    def answer_summon(self, text, asking):
        try:
            reply = self.act(text, asking)
        except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
            log(f"summon failed: {e}")
            reply = "Sorry, I couldn't do that"
        if asking == self.asking:
            GLib.idle_add(self.replied, text, reply)

    def act(self, text, asking=None, base=None):
        base, name = (base, "") if base else brain()
        if not base:
            return "My model isn't running"
        tools = shortlist(text or "Hello", catalogue(), focused_app())
        facts = "".join(f"\n{p.read_text().strip()}" for p in sorted(Path(CONTEXT).glob("*.txt"))) if Path(CONTEXT).is_dir() else ""
        now = "; ".join(p.read_text().strip() for p in sorted(Path(STATE).glob("*.txt")) if self.running(f"org.phoneos.{p.stem}")) if text and Path(STATE).is_dir() else ""
        system = SUMMON + facts + "\n\nYour tools:\n" + "\n".join(map(signature, tools)) + REPLY
        body = {"messages": [{"role": "system", "content": system}, {"role": "user", "content": f"(Phone now: {now}.)\n{text}" if now else text or "Hello"}],
                "response_format": {"type": "json_object", "schema": reply_schema(tools)}, "temperature": 0,
                "chat_template_kwargs": {"enable_thinking": False}, "id_slot": 1, "cache_prompt": True, "max_tokens": 1 if text is None else 200}
        url = urllib.parse.urlsplit(base)
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=300)
        if asking is not None:
            self.pending = conn
        try:
            conn.request("POST", "/v1/chat/completions", json.dumps(body), {"Content-Type": "application/json"})
            message = json.loads(conn.getresponse().read())["choices"][0]["message"]
        finally:
            conn.close()
        log(f"answered by {base}")
        if text is None:
            return ""
        reply, owners = json.loads(message.get("content") or "{}"), {t["name"]: t for t in tools}
        if reply.get("name") in owners and asking == self.asking:
            tool = owners[reply["name"]]
            return self.use(tool["name"], reply.get("arguments") or {}, tool["app"], tool.get("open", False))
        return (reply.get("answer") or "").strip() or "I'm not sure how to help with that"

    def sync(self):
        def run():
            try:
                sync_voice()
            except (OSError, ValueError) as e:
                log(f"voice sync: {e}")
        threading.Thread(target=run, daemon=True).start()
        return True

    def warm(self):
        started = time.monotonic()
        for base in [HOME_BRAIN] * home_up() + [SERVER]:
            try:
                self.act(None, base=base)
            except (OSError, ValueError, KeyError, http.client.HTTPException) as e:
                log(f"warm failed on {base}: {e}")
        log(f"summon prompt cached in {time.monotonic() - started:.1f}s")
        return True

    def use(self, name, args, app, opens):
        app_id = f"org.phoneos.{app}"
        log(f"tool {name} {args} on {app}")
        if opens:
            GLib.idle_add(lambda: open_app(app_id) and False)
        elif not self.running(app_id):
            sway(f"exec python3 {HERE}/{app.lower()}.py")
        for _ in range(100):
            if self.running(app_id):
                break
            time.sleep(0.1)
        call_id, done = uuid.uuid4().hex, threading.Event()
        self.calls[call_id] = [done, None]
        call = GLib.Variant("s", json.dumps({"id": call_id, "name": name, "args": args}))
        self.bus.call_sync(app_id, "/" + app_id.replace(".", "/"), "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", ("tool", [call], {})), None, 0, -1, None)
        done.wait(TOOL_S)
        return self.calls.pop(call_id)[1] or f"{app} didn't answer"

    def running(self, app_id):
        return self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", (app_id,)), None, 0, -1, None).unpack()[0]

    def tool_changed(self, bus, sender, path, interface, signal, params):
        changed = params.unpack()[2]
        if "tool-result" in changed:
            result = json.loads(changed["tool-result"] or "{}")
            if result.get("id") in self.calls:
                self.calls[result["id"]][1] = result["text"]
                self.calls[result["id"]][0].set()

    def replied(self, text, reply):
        log(f"summon reply {reply!r}")
        self.asked = text
        self.show_summon("", reply, "", 0, text)
        self.speak(reply)
        chat = json.loads(ASSISTANT.read_text()) if ASSISTANT.exists() else {"title": "Assistant", "messages": []}
        chat["messages"] += [{"role": "user", "content": text}, {"role": "assistant", "content": reply}]
        chat["updated"] = time.time()
        ASSISTANT.write_text(json.dumps(chat))
        return False

    def speak(self, text):
        self.hush()
        threading.Thread(target=self.say, args=(text, self.speech), daemon=True).start()

    def drop(self):
        conn, self.pending = self.pending, None
        if conn and conn.sock:
            log("dropped the previous request")
            self.asking += 1
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def hush(self):
        self.drop()
        self.speech += 1
        if self.player and self.player.poll() is None:
            log("speech stopped")
            self.player.kill()

    def say(self, text, speech):
        with self.speaking:
            started, player = time.monotonic(), None
            try:
                self.voice = self.voice or Voice()
                for phonemes in self.voice.sentences(" ".join(re.sub(r"[*#`_~|]", " ", text).split())):
                    pcm = self.voice.pcm(phonemes)
                    if speech != self.speech:
                        return
                    if not player:
                        player = self.player = subprocess.Popen(["pw-cat", "--playback", "--raw", "--rate", str(self.voice.rate), "--channels", "1", "--format", "s16", "--latency", "50ms", "-"],
                                                                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        log(f"speaking {time.monotonic() - started:.2f}s after the reply")
                        if speech != self.speech:
                            player.kill()
                    player.stdin.write(pcm)
                if player:
                    player.stdin.close()
                    player.wait()
                    log(f"spoke for {time.monotonic() - started:.1f}s")
            except Exception as e:
                if player:
                    player.kill()
                if speech == self.speech:
                    log(f"speech failed: {e}")
            finally:
                if player:
                    player.wait()
                GLib.idle_add(self.spoken, text, speech)

    def spoken(self, text, speech):
        if speech == self.speech and self.summoned:
            self.show_summon("", text, "", READ_S * 2, self.asked)
        return False

    def type(self):
        self.entry.grab_focus()
        self.keyboard(True)

    def send(self):
        text = self.entry.get_text().strip()
        if not text or self.busy:
            return
        self.entry.set_text("")
        self.win.set_focus(None)
        self.keyboard(False)
        if not self.chat["messages"]:
            self.chat["title"] = text[:40]
            self.title.set_label(self.chat["title"])
        self.chat["messages"].append({"role": "user", "content": text})
        self.bubble("user", text)
        self.reply = self.bubble("assistant", "▍")
        self.busy, self.stop, self.answer = True, False, ""
        self.hints()
        self.save()
        messages = [{"role": "system", "content": SYSTEM}] + self.chat["messages"]
        threading.Thread(target=self.generate, args=(messages,), daemon=True).start()

    def generate(self, messages):
        body = json.dumps({"messages": messages, "stream": True, "chat_template_kwargs": {"enable_thinking": False}, "id_slot": 0, "cache_prompt": True}).encode()
        try:
            base, name = brain()
            if not base:
                raise OSError("the model is not running")
            GLib.idle_add(self.thread_status.set_label, name)
            request = urllib.request.Request(base + "/v1/chat/completions", data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(request, timeout=300) as response:
                for raw in response:
                    if self.stop:
                        break
                    line = raw.decode().strip()
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    piece = json.loads(line[6:])["choices"][0]["delta"].get("content") or ""
                    if piece:
                        GLib.idle_add(self.grow, piece)
            GLib.idle_add(self.finished, None)
        except (OSError, ValueError, KeyError) as e:
            GLib.idle_add(self.finished, str(e))

    def grow(self, piece):
        if not self.answer:
            GLib.idle_add(self.hints)
        self.answer += piece
        self.reply.set_label(self.answer.lstrip() + "▍")
        return False

    def finished(self, error):
        self.busy = False
        text = self.answer.strip()
        if error and not text:
            self.reply.set_label(f"Couldn't answer: {error}")
            self.reply.add_css_class("failed")
            log(f"alfred failed: {error}")
        else:
            self.reply.set_label(text + (" …" if self.stop else ""))
            self.chat["messages"].append({"role": "assistant", "content": text})
            self.save()
        self.hints()
        return False

    def save(self):
        self.chat["updated"] = time.time()
        data = {k: v for k, v in self.chat.items() if k != "path"}
        self.chat["path"].write_text(json.dumps(data))

    def leave(self):
        self.stop = True
        self.win.set_focus(None)
        self.keyboard(False)
        self.pages.set_visible_child_name("list")
        self.load(keep=self.chat and self.chat["path"])

    def delete(self, path):
        if self.deleted:
            self.forget()
        hidden = path.with_suffix(".deleted")
        path.replace(hidden)
        self.deleted = (hidden, path)
        self.undo.set_label("Deleted chat  ·  Pad › to undo")
        self.undo.set_visible(True)
        self.timer = GLib.timeout_add_seconds(UNDO_S, self.forget)
        self.load()

    def restore(self):
        hidden, path = self.deleted
        hidden.replace(path)
        self.clear()
        self.load(keep=path)

    def forget(self):
        if self.deleted:
            self.deleted[0].unlink(missing_ok=True)
        self.clear()
        return False

    def clear(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.deleted, self.timer = None, 0
        self.undo.set_visible(False)
        self.hints()

    def shown(self, active):
        if not active and self.pages.get_visible_child_name() == "thread":
            self.keyboard(False)


Gst.init(None)
Alfred().run(sys.argv)
