import itertools
import mmap
import selectors
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gst", "1.0")
import libcamera as lc
import numpy as np
from phoneos import U, App, log, open_app
from gi.repository import Gio, GLib, Gst, Gtk

BLACK = 16
PREVIEW = "appsrc name=src is-live=true do-timestamp=true format=time ! glupload ! glcolorconvert ! glshader name=shader ! glvideoflip method=clockwise ! gtk4paintablesink name=sink"
PHOTO = "appsrc name=src caps=video/x-bayer,format=rggb,width={w},height={h},framerate=0/1 ! bayer2rgb ! videoflip method={turn} ! videoconvert ! jpegenc quality=92 ! filesink location={f}"
VIDEO = "appsrc name=src is-live=true do-timestamp=true format=time caps=video/x-raw,format=RGB,{caps},framerate=30/1 ! glupload ! glcolorconvert ! glshader name=shader ! glvideoflip method={turn} ! gldownload ! videoconvert ! x264enc speed-preset=superfast tune=zerolatency pass=qual quantizer=23 ! h264parse ! matroskamux name=m ! filesink location={f} pulsesrc ! audioconvert ! opusenc ! m."
SHADER = """#version 100
precision mediump float;
varying vec2 v_texcoord;
uniform sampler2D tex;
uniform float r, g, b, m;
void main() {
  vec3 c = (texture2D(tex, vec2(mix(v_texcoord.x, 1.0 - v_texcoord.x, m), v_texcoord.y)).rgb - 0.0627) * vec3(r, g, b) / 0.9373;
  gl_FragColor = vec4(pow(clamp(c, 0.0, 1.0), vec3(0.4545)), 1.0);
}
"""
FRONT, BACK = lc.properties.LocationEnum.Front, lc.properties.LocationEnum.Back
TURN = {FRONT: "counterclockwise", BACK: "clockwise"}
QUAD = {"imx371"}
BATCH = itertools.count(1)
STALL_S = 0.6
DEAD_MS = 4000
REAR = False
LEDS = list(Path("/sys/class/leds").glob("*:flash"))
BACKLIGHT = next(Path("/sys/class/backlight").glob("*"), None)
CSS = f".view {{ border-radius: {4 * U}px; margin: {8 * U}px; }}\nwindow.lit {{ background: #ffffff; }}"


def stamp(folder, ext):
    path = Path.home() / folder
    path.mkdir(exist_ok=True)
    return path / time.strftime(f"PhoneOS-%Y%m%d-%H%M%S.{ext}")


def torch(on):
    for led in LEDS:
        try:
            (led / "brightness").write_text("255" if on else "0")
        except OSError as e:
            log(f"flash failed: {e}")


def backlight(level=None):
    try:
        if level is None:
            return (BACKLIGHT / "brightness").read_text().strip()
        (BACKLIGHT / "brightness").write_text(level)
    except (OSError, TypeError) as e:
        log(f"backlight failed: {e}")


def largest(cam):
    raw = cam.generate_configuration([lc.StreamRole.Raw]).at(0)
    return max(size.width for size in raw.formats.sizes(raw.pixel_format))


def lut(gain, top):
    v = np.clip((np.arange(top + 1) - BLACK * (top + 1) // 256) * gain / (top + 1 - BLACK * (top + 1) // 256), 0, 1)
    return (v ** (1 / 2.2) * 255).astype(np.uint8)


def run_once(desc, data, **caps):
    pipe = Gst.parse_launch(desc.format(**caps))
    pipe.set_state(Gst.State.PLAYING)
    src = pipe.get_by_name("src")
    src.emit("push-buffer", Gst.Buffer.new_wrapped(data.tobytes()))
    src.emit("end-of-stream")
    msg = pipe.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
    pipe.set_state(Gst.State.NULL)
    return msg and msg.type == Gst.MessageType.EOS


class Sensor(threading.Thread):
    def __init__(self, app, gains, previous, facing):
        super().__init__(daemon=True)
        self.facing = facing
        self.app, self.photo_at, self.rows, self.gains, self.done, self.previous, self.live, self.cam = app, None, 0, gains, False, previous, False, None

    def open(self):
        self.cm = lc.CameraManager.singleton()
        self.cam = max((c for c in self.cm.cameras if c.properties[lc.properties.Location] == self.facing), key=largest)
        self.quad = self.cam.properties[lc.properties.Model] in QUAD
        self.cam.acquire()
        self.batch = next(BATCH) * 100
        cfg = self.cam.generate_configuration([lc.StreamRole.Raw, lc.StreamRole.Viewfinder])
        cfg.at(1).size = lc.Size(320, 240)
        cfg.validate()
        self.cam.configure(cfg)
        raw, view = cfg.at(0), cfg.at(1)
        self.w, self.h, self.stride = raw.size.width, raw.size.height, raw.stride
        alloc = lc.FrameBufferAllocator(self.cam)
        alloc.allocate(raw.stream)
        alloc.allocate(view.stream)
        self.requests, self.frames = [], []
        for i, (b, v) in enumerate(zip(alloc.buffers(raw.stream), alloc.buffers(view.stream))):
            req = self.cam.create_request(self.batch + i)
            req.add_buffer(raw.stream, b)
            req.add_buffer(view.stream, v)
            p = b.planes[0]
            m = mmap.mmap(p.fd, p.length, mmap.MAP_SHARED, mmap.PROT_READ, offset=p.offset)
            self.requests.append(req)
            self.frames.append(np.frombuffer(m, np.uint8)[: self.stride * self.h].reshape(self.h, self.stride))
        self.alloc = alloc

    def run(self):
        if self.previous:
            self.previous.join()
        while not self.stream() and not self.done:
            log("camera stalled, reopening")
        log("camera released")

    def stream(self):
        started = time.monotonic()
        try:
            self.open()
            self.cam.start()
            for req in self.requests:
                self.cam.queue_request(req)
            sel = selectors.DefaultSelector()
            sel.register(self.cm.event_fd, selectors.EVENT_READ)
            while not self.done:
                sel.select(0.1)
                if not self.live and time.monotonic() - started > STALL_S:
                    return False
                for req in self.cm.get_ready_requests():
                    mine = req.cookie - self.batch
                    if not 0 <= mine < len(self.frames) or self.done:
                        continue
                    if req.status == lc.Request.Status.Complete:
                        self.frame(self.frames[mine])
                    req.reuse()
                    self.cam.queue_request(req)
        except Exception as e:
            log(f"camera failed: {e}")
            GLib.idle_add(self.app.say, "Camera failed")
        finally:
            self.close()
        return True

    def close(self):
        for step in (self.cam.stop, self.cm.get_ready_requests, self.free, self.cam.release):
            try:
                step()
            except Exception:
                pass

    def free(self):
        self.requests = self.frames = self.alloc = None

    def frame(self, raw):
        self.live = True
        if not self.rows:
            self.rows = (np.flatnonzero(raw[:, :64].any(axis=1))[-1] + 1) // 8 * 8
        raw = raw[: self.rows]
        tiles = raw[:, : self.w * 5 // 4].reshape(self.rows // 4, 4, self.w // 4, 5)
        q = 2 if self.quad else 1
        r, g, b = tiles[:, 0, :, 0], tiles[:, 0, :, q], tiles[:, q, :, q]
        m = np.maximum(np.array([c[::8, ::8].mean() for c in (r, g, b)]) - BLACK, 1)
        target = np.clip(0.18 * (255 - BLACK) / m[1], 1, 16) * m[1] / m
        self.gains += (target - self.gains) * 0.1
        self.app.show(np.dstack((r, g, b)), self.gains)
        if self.photo_at:
            threading.Thread(target=self.save, args=(raw.copy(), self.gains.copy(), self.photo_at)).start()
            self.photo_at = None

    def save(self, raw, gains, tapped):
        px = raw[:, : self.w * 5 // 4].reshape(self.rows, self.w // 4, 5)[:, :, :4]
        if self.quad:
            cells = px.reshape(self.rows // 2, 2, self.w // 2, 2).sum(axis=(1, 3), dtype=np.uint16)
        else:
            cells = px.reshape(self.rows, self.w).astype(np.uint16) * 4
        out = np.empty(cells.shape, np.uint8)
        for (y, x), k in zip(((0, 0), (0, 1), (1, 0), (1, 1)), gains[[0, 1, 1, 2]]):
            out[y::2, x::2] = lut(k, 1023)[cells[y::2, x::2]]
        path = stamp("Pictures", "jpg")
        part = path.with_suffix(".jpg.part")
        ok = run_once(PHOTO, out, w=out.shape[1], h=out.shape[0], f=part, turn=TURN[self.facing])
        if ok:
            part.rename(path)
        GLib.idle_add(self.app.saved, ok, (time.monotonic() - tapped) * 1000)


class Camera(App):
    name = "Camera"
    css = CSS

    def __init__(self):
        super().__init__()
        sleep = Gio.SimpleAction(name="sleep", parameter_type=GLib.VariantType("b"))
        sleep.connect("activate", lambda _, asleep: self.shown(bool(self.win and self.win.is_active()) and not asleep.get_boolean()))
        self.add_action(sleep)

    def build(self):
        self.frames, self.first, self.rec, self.camera, self.camera_was, self.caps = 0, False, None, None, None, None
        self.facing, self.flash, self.lit = BACK if REAR else FRONT, False, None
        self.gains = np.array([2.0, 1.0, 2.0])
        self.preview = self.pipeline(PREVIEW)
        self.src = self.preview.get_by_name("src")
        paintable = self.preview.get_by_name("sink").props.paintable
        paintable.connect("invalidate-contents", self.painted)
        self.view = Gtk.Picture(paintable=paintable, content_fit=Gtk.ContentFit.CONTAIN, overflow=Gtk.Overflow.HIDDEN, vexpand=True)
        self.view.add_css_class("view")
        self.preview.set_state(Gst.State.PLAYING)
        self.say("")
        GLib.timeout_add_seconds(5, self.report)
        return self.view

    def shown(self, active):
        if active and not self.camera:
            self.first = True
            log("camera starting")
            self.open()
        elif not active and self.camera:
            if self.rec:
                self.stop(True)
            self.close()

    def open(self):
        self.camera = Sensor(self, self.gains, self.camera_was, self.facing)
        self.camera.start()
        GLib.timeout_add(DEAD_MS, self.check, self.camera)
        self.say("")

    def check(self, sensor):
        if sensor is self.camera and not sensor.live:
            log("camera not responding")
            self.say("Camera not responding")
        return False

    def close(self):
        torch(False)
        self.light(False)
        self.camera.done = True
        self.camera_was, self.camera = self.camera, None

    def switch(self):
        if REAR and self.camera and self.camera.live and not self.rec:
            log("camera switching")
            self.close()
            self.facing = FRONT if self.facing == BACK else BACK
            self.open()

    def gesture(self, gesture):
        if gesture == "tap":
            self.photo()
        elif gesture == "hold":
            self.record()
        elif gesture in ("hold-in", "hold-out") and self.rec:
            self.inside = gesture == "hold-in"
            self.tick()
        elif gesture in ("hold-end", "hold-cancel") and self.rec:
            self.stop(gesture == "hold-end")
        elif gesture == "right":
            self.switch()
        elif gesture == "left" and not self.rec:
            self.flash = not self.flash
            self.say("")
        elif gesture == "back":
            open_app("org.phoneos.Home")

    def pipeline(self, desc):
        pipe = Gst.parse_launch(desc)
        pipe.get_by_name("shader").props.fragment = SHADER
        return pipe

    def show(self, rgb, gains):
        for pipe, m in ((self.preview, float(self.facing == FRONT)), (self.rec, 0.0)):
            if pipe:
                pipe.get_by_name("shader").props.uniforms = Gst.Structure.new_from_string("u, r=(float)%f, g=(float)%f, b=(float)%f, m=(float)%f" % (*gains, m))
        rgb = rgb[: rgb.shape[0] // 32 * 32]
        caps = f"width={rgb.shape[1]},height={rgb.shape[0]}"
        if caps != self.caps:
            log(f"preview caps {caps}")
            self.caps = caps
            self.src.props.caps = Gst.Caps.from_string(f"video/x-raw,format=RGB,{self.caps},framerate=30/1")
        self.src.emit("push-buffer", Gst.Buffer.new_wrapped(rgb.tobytes()))
        if self.rec:
            self.rec.get_by_name("src").emit("push-buffer", Gst.Buffer.new_wrapped(rgb.tobytes()))

    def painted(self, _):
        self.frames += 1
        if self.first:
            self.first = False
            log("first frame")

    def report(self):
        if self.frames:
            log(f"preview {self.frames / 5:.1f} fps")
        self.frames = 0
        return True

    def say(self, text, ms=0):
        if self.rec:
            self.hint(**{"class": "rec", "label": text, "edges": "0"})
        else:
            self.hint(label=text, tap="" if text else "camera-photo-symbolic", hold="" if text else "camera-video-symbolic", edges="0", left="flash-symbolic" if self.flash else "flash-off-symbolic", right="camera-switch-symbolic" if REAR else "")
        if ms:
            GLib.timeout_add(ms, self.clear)

    def clear(self):
        if not self.rec:
            self.say("")
        return False

    def tool_take_photo(self, call_id, tries=25):
        if self.camera and not self.first:
            self.photo()
            return self.answer(call_id, "Photo taken")
        if tries:
            GLib.timeout_add(200, lambda: self.tool_take_photo(call_id, tries - 1) and False)
            return None
        self.answer(call_id, "The camera didn't start")

    def photo(self):
        if not self.camera:
            return
        if self.flash:
            self.light(True)
            return GLib.timeout_add(600, self.shoot)
        self.shoot()

    def light(self, on):
        if self.facing == BACK:
            return torch(on)
        if on and self.lit is None:
            self.lit = backlight()
            backlight((BACKLIGHT / "max_brightness").read_text().strip() if BACKLIGHT else None)
            self.win.add_css_class("lit")
            self.view.set_opacity(0)
        elif not on and self.lit is not None:
            backlight(self.lit)
            self.lit = None
            self.win.remove_css_class("lit")
            self.view.set_opacity(1)

    def shoot(self):
        if self.camera:
            self.camera.photo_at = time.monotonic()
        if self.lit is None:
            self.view.set_opacity(0)
            GLib.timeout_add(120, lambda: self.view.set_opacity(1))

    def record(self):
        if not self.camera or not self.caps:
            return
        self.path = stamp("Videos", "mkv")
        self.part = self.path.with_suffix(".mkv.part")
        rec = self.pipeline(VIDEO.format(caps=self.caps, f=self.part, turn=TURN[self.facing]))
        if self.flash and self.facing == BACK:
            torch(True)
        rec.set_state(Gst.State.PLAYING)
        self.rec, self.inside, self.started = rec, True, time.monotonic()
        self.timer = GLib.timeout_add(250, self.tick)
        self.tick()

    def tick(self):
        s = int(time.monotonic() - self.started)
        self.say(f"{s // 60}:{s % 60:02d}" if self.inside else "Cancelled")
        return True

    def stop(self, keep):
        rec, self.rec = self.rec, None
        torch(False)
        GLib.source_remove(self.timer)
        threading.Thread(target=self.finish, args=(rec, keep, self.part, self.path)).start()
        self.say("Saving" if keep else "Cancelled", 0 if keep else 1500)

    def finish(self, rec, keep, part, path):
        released = time.monotonic()
        if keep:
            rec.send_event(Gst.Event.new_eos())
            msg = rec.get_bus().timed_pop_filtered(10 * Gst.SECOND, Gst.MessageType.EOS | Gst.MessageType.ERROR)
            keep = msg and msg.type == Gst.MessageType.EOS
        rec.set_state(Gst.State.NULL)
        if keep:
            part.rename(path)
        else:
            part.unlink(missing_ok=True)
        log(f"video {'saved' if keep else 'discarded'} {(time.monotonic() - released) * 1000:.0f} ms after release")
        GLib.idle_add(self.say, "Video saved" if keep else "Cancelled", 1500)

    def saved(self, ok, ms):
        self.light(False)
        log(f"photo {'saved' if ok else 'failed'} {ms:.0f} ms after tap")
        self.say("Saved" if ok else "Photo failed", 1500)


Gst.init(None)
Camera().run(sys.argv)
