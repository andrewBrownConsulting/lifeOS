import json
import math
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
import sound
from phoneos import HERE, U, App, log, open_app
from gi.repository import GLib, Gst, Gtk

VOICE = Path.home() / "Voice"
TUNED = Path.home() / ".local/share/alfred/models"
LINES = [line.strip() for line in Path(HERE, "voice-lines.txt").read_text().splitlines() if line.strip()]
RECORD = "pulsesrc ! audioconvert ! audioresample ! audio/x-raw,rate=16000,channels=1,format=S16LE ! wavenc ! filesink location={}"
MIN_BYTES = 16000 * 2 * 0.8
CSS = f"""
.heading {{ font-size: {32 * U}px; font-weight: 700; margin: {16 * U}px {24 * U}px 0; }}
.count {{ color: #9a9aa8; font-size: {14 * U}px; margin: {4 * U}px {24 * U}px; }}
.line {{ font-size: {28 * U}px; font-weight: 700; margin: {48 * U}px {24 * U}px {24 * U}px; }}
.line.done {{ color: #4ade80; }}
.status {{ color: #9a9aa8; font-size: {16 * U}px; margin: 0 {24 * U}px; }}
.row {{ background: #1c1c26; border-radius: {16 * U}px; padding: {12 * U}px {16 * U}px; margin: {8 * U}px {24 * U}px 0; border: {U}px solid transparent; }}
.row.highlight {{ border-color: #3b82f6; background: #22222e; }}
button.row {{ color: #e8e8ee; background: #1c1c26; box-shadow: none; }}
.move {{ font-size: {20 * U}px; font-weight: 700; margin: {12 * U}px {24 * U}px; }}
.name {{ font-size: {20 * U}px; }}
.band {{ padding-top: {4 * U}px; padding-bottom: {4 * U}px; }}
.gain {{ color: #9a9aa8; font-size: {14 * U}px; }}
scale trough {{ min-height: {4 * U}px; background: #2a2a38; }}
scale highlight {{ background: none; }}
scale slider {{ min-width: {20 * U}px; min-height: {20 * U}px; background: #ffffff; border-radius: 999px; }}
"""
MENU = [("voice", "Train my voice"), ("sound", "Sound"), ("gestures", "Gestures")]
TUNING = Path.home() / ".config/phoneos/gestures.json"
REPORT = Path.home() / ".cache/phoneos/last-gesture"
STEPS = [("swipe", "Swipe up quickly, the way you go back", 5), ("scroll", "Scroll slowly, the way you browse a list", 5),
         ("still", "Rest your thumb still for a moment, then lift", 3)]
TUNABLE = [("flick_speed", "Keyboard flick above", 0.3, 3.0, 0.05, "{:.2f} units/ms", 1.0), ("swipe_speed", "Swipe above", 0.1, 2.0, 0.05, "{:.2f} units/ms", 0.35), ("decide", "Decide after", 10, 60, 2, "{:.0f} units", 30),
           ("wheel_arm_ms", "Wheel arms", 100, 600, 25, "{:.0f} ms", 250), ("hold_ms", "Hold after", 200, 800, 50, "{:.0f} ms", 400),
           ("wheel_step", "Wheel step", 15, 60, 5, "{:.0f}°", 30), ("deadzone", "Wheel zone", 8, 60, 2, "{:.0f} units", 20)]


class Settings(App):
    name = "Settings"
    css = CSS

    def build(self):
        self.pages = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=150)
        self.pages.add_named(self.build_menu(), "menu")
        self.pages.add_named(self.build_voice(), "voice")
        self.pages.add_named(self.build_sound(), "sound")
        self.pages.add_named(self.build_gestures(), "gestures")
        self.go("menu")
        return self.pages

    def build_menu(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(Gtk.Label(label="Settings", xalign=0, css_classes=["heading"]))
        self.items, self.picked = [], None
        for page, title in MENU:
            row = Gtk.Label(label=title, xalign=0, css_classes=["row", "name"])
            click = Gtk.GestureClick()
            click.connect("released", lambda *_, p=page: self.go(p))
            row.add_controller(click)
            box.append(row)
            self.items.append(row)
        return box

    def build_sound(self):
        self.gains, self.output, self.band, self.saver = sound.load(), sound.current(), None, 0
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.output_name = Gtk.Label(xalign=0, css_classes=["heading"])
        self.output_note = Gtk.Label(xalign=0, css_classes=["count"])
        box.append(self.output_name)
        box.append(self.output_note)
        self.tuner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["row"])
        self.tuner.append(Gtk.Label(label="Auto-tune the speaker", xalign=0, css_classes=["name"]))
        self.tuned = Gtk.Label(xalign=0, wrap=True, css_classes=["gain"])
        self.tuner.append(self.tuned)
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: self.auto_tune())
        self.tuner.add_controller(click)
        box.append(self.tuner)
        self.tuning = False
        self.sliders, self.rows, self.values = [], [], []
        for band, title, *_ in sound.BANDS:
            row = Gtk.Box(css_classes=["row", "band"])
            row.append(Gtk.Label(label=title, xalign=0, width_chars=8, css_classes=["name"]))
            slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -sound.LIMIT, sound.LIMIT, 1)
            slider.set_draw_value(False)
            slider.set_hexpand(True)
            slider.add_mark(0, Gtk.PositionType.BOTTOM, None)
            value = Gtk.Label(xalign=1, width_chars=6, css_classes=["gain"])
            slider.connect("value-changed", self.slid, band, value)
            row.append(slider)
            row.append(value)
            box.append(row)
            self.rows.append(row)
            self.sliders.append(slider)
            self.values.append(value)
        return box

    def build_gestures(self):
        saved = json.loads(TUNING.read_text()) if TUNING.exists() else {}
        self.feel, self.tune_saver, self.watching, self.seen = {k: saved.get(k, d) for k, *_, d in TUNABLE}, 0, 0, None
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        leave = Gtk.Button(label="‹ Settings", halign=Gtk.Align.START, css_classes=["count"])
        leave.connect("clicked", lambda _: self.go("menu"))
        box.append(leave)
        box.append(Gtk.Label(label="Gestures", xalign=0, css_classes=["heading"]))
        self.last_move = Gtk.Label(xalign=0, wrap=True, css_classes=["move"], label="Try gestures on the Pad: it says how it read each move")
        box.append(self.last_move)
        calibrate = Gtk.Button(label="Calibrate to my thumb", halign=Gtk.Align.START, css_classes=["row", "name"])
        calibrate.connect("clicked", lambda _: self.calibrate())
        box.append(calibrate)
        self.calib, self.sliders_by = None, {}
        for key, title, low, high, step, shown, _ in TUNABLE:
            row = Gtk.Box(css_classes=["row", "band"])
            row.append(Gtk.Label(label=title, xalign=0, width_chars=11, css_classes=["name"]))
            slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, step)
            slider.set_draw_value(False)
            slider.set_hexpand(True)
            slider.set_value(self.feel[key])
            value = Gtk.Label(xalign=1, width_chars=11, css_classes=["gain"], label=shown.format(self.feel[key]))
            slider.connect("value-changed", self.retuned, key, value, shown)
            self.sliders_by[key] = slider
            row.append(slider)
            row.append(value)
            box.append(row)
        return box

    def retuned(self, slider, key, value, shown):
        self.feel[key] = round(slider.get_value(), 2)
        value.set_label(shown.format(self.feel[key]))
        if self.tune_saver:
            GLib.source_remove(self.tune_saver)
        self.tune_saver = GLib.timeout_add(300, self.save_tuning)

    def save_tuning(self):
        self.tune_saver = 0
        TUNING.parent.mkdir(parents=True, exist_ok=True)
        TUNING.write_text(json.dumps(self.feel))
        log(f"gestures {self.feel}")
        return False

    def watch_moves(self):
        if self.pages.get_visible_child_name() != "gestures":
            self.watching = 0
            return False
        said = REPORT.read_text() if REPORT.exists() else ""
        if said != self.seen:
            text = said.split(" ", 1)[1] if " " in said else said
            if self.seen is not None:
                self.last_move.set_label(text)
                if self.calib:
                    self.calibrating(text)
            self.seen = said
        return True

    def calibrate(self):
        self.calib = {"step": 0, "swipe": [], "scroll": [], "still": []}
        self.hint(test="1", label="Calibrating")
        self.prompt()

    def prompt(self, note=""):
        key, words, count = STEPS[self.calib["step"]]
        self.last_move.set_label(f"{note}Step {self.calib['step'] + 1} of 3: {words} ({len(self.calib[key])} of {count})")

    def calibrating(self, text):
        key, _, count = STEPS[self.calib["step"]]
        found = re.search(r"([\d.]+) units/ms" if key != "still" else r"drift ([\d.]+) units", text)
        if not found:
            return None if text.startswith("wheel") else self.prompt("Not counted. ")
        self.calib[key].append(float(found.group(1)))
        if len(self.calib[key]) < count:
            return self.prompt()
        self.calib["step"] += 1
        if self.calib["step"] < len(STEPS):
            return self.prompt()
        self.finish_calibration()

    def finish_calibration(self):
        swipes, scrolls, drift = self.calib["swipe"], self.calib["scroll"], max(self.calib["still"])
        line = min(max(math.sqrt(min(swipes) * max(scrolls)), 0.1), 2.0)
        arm = self.feel["wheel_arm_ms"]
        zone = max(2 * drift, 8)
        if zone > 0.8 * min(scrolls) * arm:
            arm = min(600, 25 * math.ceil(zone / (0.8 * min(scrolls)) / 25))
        self.calib = None
        self.hint(test="1", label="Test pad", wheel="1")
        for key, value in (("swipe_speed", round(line / 0.05) * 0.05), ("deadzone", 2 * math.ceil(zone / 2)), ("wheel_arm_ms", arm)):
            self.sliders_by[key].set_value(value)
        clash = " Your slowest swipe is slower than your fastest scroll, so some moves will be misread." if min(swipes) <= max(scrolls) else ""
        self.last_move.set_label(f"Calibrated: swipes {min(swipes):.2f}-{max(swipes):.2f}, scrolls {min(scrolls):.2f}-{max(scrolls):.2f} units/ms, "
                                 f"drift {drift:.1f} units. Swipe above {self.feel['swipe_speed']:.2f}, wheel zone {self.feel['deadzone']:.0f} units, "
                                 f"wheel arms {self.feel['wheel_arm_ms']:.0f} ms.{clash}")

    def go(self, page):
        self.pages.set_visible_child_name(page)
        if page == "gestures":
            self.hint(test="1", label="Test pad", wheel="1")
            if not self.watching:
                self.watching = GLib.timeout_add(250, self.watch_moves)
        elif page == "sound":
            self.show_output(sound.current())
        elif page == "voice":
            self.show_line("Hold the Pad and read this aloud")
        else:
            self.hint(navigate="1", tap="go-next-symbolic" if self.picked is not None else "")

    def show_output(self, output):
        self.output = output
        keys = [k for k, *_ in sound.OUTPUTS]
        self.output_name.set_label(dict((k, n) for k, n, _ in sound.OUTPUTS)[output])
        self.output_note.set_label(("Playing now" if output == sound.current() else "Not playing now") + "  ·  Pad ‹ › for other outputs")
        for slider, value, (band, *_) in zip(self.sliders, self.values, sound.BANDS):
            slider.set_value(self.gains[output][band])
            self.slid(slider, band, value)
        self.tuner.set_visible(output == "speaker")
        if not self.tuning:
            self.tuned.set_label(self.describe(self.gains["tuning"]))
        at = keys.index(output)
        self.hint(navigate="1", left="go-previous-symbolic" if at else "", right="go-next-symbolic" if at < len(keys) - 1 else "",
                  tap="edit-undo-symbolic" if self.band is not None else "", down="audio-speakers-symbolic" if output == "speaker" else "",
                  **{"class": "loading" if self.tuning else ""})

    def describe(self, tuning):
        peaks = [f"{g:+.0f} dB at {f / 1000:.1f} kHz" if f >= 1000 else f"{g:+.0f} dB at {f} Hz" for f, g, _ in tuning["peaks"] if g]
        return f"Tuned: bass below {tuning['rumble']} Hz cut" + "".join(f", {p}" for p in peaks) + ". Swipe down on the Pad to measure again"

    def auto_tune(self):
        if self.tuning or self.output != "speaker":
            return
        self.tuning = True
        self.tuned.set_label("Measuring… you'll hear three rising tones. Keep the phone still and the room quiet")
        self.show_output("speaker")

        def run():
            try:
                tuning = sound.auto_tune(self.gains)
                log(f"auto-tune {tuning}")
                text = None
            except OSError as e:
                log(f"auto-tune failed: {e}")
                text = f"Couldn't measure: {e}"
            GLib.idle_add(self.tuned_done, text)

        threading.Thread(target=run, daemon=True).start()

    def tuned_done(self, text):
        self.tuning = False
        self.show_output(self.output)
        if text:
            self.tuned.set_label(text)
        return False

    def slid(self, slider, band, value):
        gain = int(slider.get_value())
        value.set_label(f"{gain:+d} dB" if gain else "0 dB")
        if self.gains[self.output][band] == gain:
            return
        self.gains[self.output][band] = gain
        sound.apply(self.output, band, gain)
        if self.saver:
            GLib.source_remove(self.saver)
        self.saver = GLib.timeout_add(500, self.keep_gains)

    def keep_gains(self):
        self.saver = 0
        sound.save(self.gains)
        log(f"eq {self.output} {self.gains[self.output]}")
        return False

    def pick(self, rows, at):
        for row in rows:
            row.remove_css_class("highlight")
        if at is not None:
            rows[at].add_css_class("highlight")
        return at

    def build_voice(self):
        Gst.init(None)
        VOICE.mkdir(exist_ok=True)
        self.recorder, self.listening, self.forgetting = None, False, False
        self.count = Gtk.Label(xalign=0, css_classes=["count"])
        self.learned = Gtk.Label(xalign=0, wrap=True, css_classes=["count"])
        self.line = Gtk.Label(xalign=0, wrap=True, css_classes=["line"])
        self.status = Gtk.Label(xalign=0, wrap=True, css_classes=["status"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        for widget in (Gtk.Label(label="Train my voice", xalign=0, css_classes=["heading"]), self.count, self.learned, self.line, self.status):
            box.append(widget)
        self.at = next((i for i in range(len(LINES)) if not self.clip(i).exists()), 0)
        return box

    def clip(self, at):
        return VOICE / f"{at + 1:03}.wav"

    def show_line(self, status):
        done = sum(self.clip(i).exists() for i in range(len(LINES)))
        self.count.set_label(f"Line {self.at + 1} of {len(LINES)}  ·  {done} read")
        self.line.set_label(LINES[self.at])
        (self.line.add_css_class if self.clip(self.at).exists() else self.line.remove_css_class)("done")
        self.status.set_label(status)
        learned = json.loads((VOICE / "learned.json").read_text()) if (VOICE / "learned.json").exists() else None
        self.learned.set_label(f"Heard you right {learned['right']:.0%} of the time  ·  learned from {learned['clips']} clips  ·  {learned['when']}" if learned and learned['right'] is not None else "Alfred keeps what he hears and learns your voice each night")
        if self.listening:
            return self.hint(label="Listening", **{"class": "listen", "edges": "0"})
        if self.forgetting:
            return self.hint(hold="user-trash-symbolic", confirm="1")
        self.hint(hold="audio-input-microphone-symbolic", down="user-trash-symbolic", left="go-previous-symbolic" if self.at else "", right="go-next-symbolic" if self.at < len(LINES) - 1 else "")

    def gesture(self, gesture):
        page = self.pages.get_visible_child_name()
        if page == "menu":
            return self.menu_gesture(gesture)
        if page == "sound":
            return self.sound_gesture(gesture)
        if self.forgetting:
            self.forgetting = False
            return self.forget() if gesture == "hold" else self.show_line("Kept your recordings")
        if gesture == "back" and not self.recorder:
            self.go("menu")
        elif gesture == "down" and not self.recorder:
            self.forgetting = True
            self.show_line("Forget every recording of your voice, here and on the home server? Hold the Pad until the ring fills. Swipe up to keep them")
        elif gesture == "hold" and not self.recorder:
            self.record()
        elif gesture in ("hold-end", "hold-cancel") and self.recorder:
            self.finish(gesture == "hold-end")
        elif gesture in ("left", "right") and not self.recorder:
            self.at = min(max(self.at + (1 if gesture == "right" else -1), 0), len(LINES) - 1)
            self.show_line("Read it again to replace it" if self.clip(self.at).exists() else "Hold the Pad and read this aloud")

    def menu_gesture(self, gesture):
        if gesture == "back":
            open_app("org.phoneos.Home")
        elif gesture in ("drag-up", "drag-down"):
            step = {"drag-up": -1, "drag-down": 1}.get(gesture, 0)
            self.picked = self.pick(self.items, 0 if self.picked is None else min(max(self.picked + step, 0), len(MENU) - 1))
            self.go("menu")
        elif gesture == "tap" and self.picked is not None:
            self.go(MENU[self.picked][0])

    def sound_gesture(self, gesture):
        keys = [k for k, *_ in sound.OUTPUTS]
        if gesture == "back":
            self.band = self.pick(self.rows, None)
            self.go("menu")
        elif gesture == "down":
            self.auto_tune()
        elif gesture in ("left", "right"):
            self.show_output(keys[min(max(keys.index(self.output) + (1 if gesture == "right" else -1), 0), len(keys) - 1)])
        elif gesture in ("drag-up", "drag-down"):
            step = {"drag-up": -1, "drag-down": 1}.get(gesture, 0)
            self.band = self.pick(self.rows, 0 if self.band is None else min(max(self.band + step, 0), len(self.rows) - 1))
            self.show_output(self.output)
        elif gesture in ("drag-left", "drag-right"):
            if self.band is None:
                self.band = self.pick(self.rows, 0)
                return self.show_output(self.output)
            slider = self.sliders[self.band]
            slider.set_value(slider.get_value() + (1 if gesture == "drag-right" else -1))
        elif gesture == "tap" and self.band is not None:
            self.sliders[self.band].set_value(0)

    def record(self):
        self.taking = VOICE / "taking.wav"
        self.recorder = Gst.parse_launch(RECORD.format(self.taking))
        self.recorder.set_state(Gst.State.PLAYING)
        self.listening = True
        self.show_line("Listening… let go when you've finished")

    def finish(self, keep):
        recorder, self.recorder, self.listening = self.recorder, None, False
        recorder.send_event(Gst.Event.new_eos())
        recorder.get_bus().timed_pop_filtered(2 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
        recorder.set_state(Gst.State.NULL)
        if not keep or self.taking.stat().st_size < MIN_BYTES:
            self.taking.unlink(missing_ok=True)
            return self.show_line("Cancelled" if not keep else "Too short, hold the Pad and read it again")
        if sound.silent(self.taking.read_bytes()[44:]):
            self.taking.unlink()
            return self.show_line(sound.DEAD_MIC)
        self.taking.replace(self.clip(self.at))
        self.clip(self.at).with_suffix(".txt").write_text(LINES[self.at] + "\n")
        log(f"voice line {self.at + 1} saved")
        following = next((i for i in range(self.at + 1, len(LINES)) if not self.clip(i).exists()), None)
        if following is None:
            return self.show_line("All read. Alfred learns from everything he hears from now on")
        self.at = following
        self.show_line("Saved. Next one")

    def forget(self):
        shutil.rmtree(VOICE / "heard", ignore_errors=True)
        for path in [*VOICE.glob("[0-9]*.*"), VOICE / "learned.json", VOICE / ".sent.json", *TUNED.glob("ggml-*-andy.bin")]:
            path.unlink(missing_ok=True)
        (VOICE / "forget").write_text(f"{time.time():.0f}")
        subprocess.run(["pkill", "-x", "whisper-server"])
        log("voice recordings forgotten")
        self.at = 0
        self.show_line("Forgotten. Alfred is back to his stock ears, and the home server forgets tonight")

    def shown(self, active):
        if not active and self.recorder:
            self.finish(False)
        if not active and self.forgetting:
            self.forgetting = False
            self.show_line("Kept your recordings")


Settings().run(sys.argv)
