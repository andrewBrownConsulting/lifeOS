import math
import sys
import time

from evdev import AbsInfo, UInput, ecodes as e

W, H, U = 1080, 2280, 2.7
TOP, PH = H - H // 3, H // 3
CX, CY = W / 2, TOP + PH / 2
HOLD_MS, MOVE, EDGE, NOTCH, FAST, SEGMENT = 400, 12 * U, 52 * U, 26 * U, 0.3 * U, 6 * U
CONFIRM_MS, TAP_WAIT_MS = 1000, 250
FRAME_MS, TAP_S, GAP_S, READY_S = 16, 0.06, 0.3, 1.2
SWIPE, QUICK_MS, SLIDE_MS, ZOOM_MS, SLOW, RADIUS = 150, 70, 300, 400, FAST / 2, 120
KEYS = {"power": e.KEY_POWER, "volup": e.KEY_VOLUMEUP, "voldown": e.KEY_VOLUMEDOWN}
WAYS = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}
FLAGS = ("ccw", "slow", "double")


class Touch:
    def __init__(self):
        axis = lambda top: AbsInfo(0, 0, top, 0, 0, 0)
        caps = [(e.ABS_X, axis(W - 1)), (e.ABS_Y, axis(H - 1)), (e.ABS_MT_SLOT, axis(9)), (e.ABS_MT_TRACKING_ID, axis(65535)), (e.ABS_MT_POSITION_X, axis(W - 1)), (e.ABS_MT_POSITION_Y, axis(H - 1))]
        self.ui = UInput({e.EV_KEY: [e.BTN_TOUCH], e.EV_ABS: caps}, name="phoneos-test-input", input_props=[e.INPUT_PROP_DIRECT])
        self.id, self.x, self.y = 0, 0, 0
        time.sleep(READY_S)

    def at(self, x, y):
        self.x, self.y = x, y
        x, y = round(min(max(x, 0), W - 1)), round(min(max(y, 0), H - 1))
        for code, value in ((e.ABS_MT_POSITION_X, x), (e.ABS_MT_POSITION_Y, y), (e.ABS_X, x), (e.ABS_Y, y)):
            self.ui.write(e.EV_ABS, code, value)
        self.ui.syn()

    def down(self, x, y, seconds=0):
        self.id += 1
        self.ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, self.id)
        self.ui.write(e.EV_KEY, e.BTN_TOUCH, 1)
        self.at(x, y)
        time.sleep(seconds)

    def up(self, seconds=0):
        time.sleep(seconds)
        self.ui.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)
        self.ui.write(e.EV_KEY, e.BTN_TOUCH, 0)
        self.ui.syn()

    def glide(self, path, ms):
        frames, start = max(1, round(ms / FRAME_MS)), time.monotonic()
        for i in range(1, frames + 1):
            time.sleep(max(0, start + i * ms / frames / 1000 - time.monotonic()))
            self.at(*path(i / frames))

    def to(self, x, y, ms):
        x0, y0 = self.x, self.y
        self.glide(lambda s: (x0 + (x - x0) * s, y0 + (y - y0) * s), ms)

    def stroke(self, points, ms=0, hold=0, still=0):
        self.down(*points[0], hold)
        legs = [math.dist(a, b) for a, b in zip(points, points[1:])]
        for point, leg in zip(points[1:], legs):
            self.to(*point, ms * leg / (sum(legs) or 1))
        self.up(still)

    def tap(self, x, y):
        self.stroke([(x, y)], hold=TAP_S)

    def circle(self, cx, cy, r, turns, ms, ccw=False):
        way = -1 if ccw else 1
        self.down(cx + r, cy, 0.35)
        self.glide(lambda s: (cx + r * math.cos(way * 2 * math.pi * turns * s), cy + r * math.sin(way * 2 * math.pi * turns * s)), ms)
        self.up()

    def navigate(self, steps):
        self.down(CX, CY, (HOLD_MS + 200) / 1000)
        pos, count, last = [CX, CY], [0, 0], None
        for step in steps:
            way = WAYS[step]
            axis, sign = (0, way[0]) if way[0] else (1, way[1])
            if last and last[axis] == 0:
                self.at(self.x - (last[0] + way[0]) * 1.5 * SEGMENT, self.y - (last[1] + way[1]) * 1.5 * SEGMENT)
            count[axis] += sign
            pos[axis] = (CX, CY)[axis] + (count[axis] + sign / 2) * NOTCH
            self.to(*pos, 150)
            last = way
        self.up(0.1)

    def zoom(self, fraction):
        self.tap(CX, CY)
        time.sleep(TAP_WAIT_MS / 2000)
        self.stroke([(CX, CY + fraction * PH / 2), (CX, CY - fraction * PH / 2)], ZOOM_MS)

    def pan(self, dx, dy, ms):
        x, y = CX - dx / 2, min(CY - dy / 2, H - 1.2 * EDGE)
        self.stroke([(x, y), (x + dx, y + dy)], ms, still=0.1)


class Keys:
    def __init__(self):
        self.ui = UInput({e.EV_KEY: list(KEYS.values())}, name="phoneos-test-keys")
        time.sleep(READY_S)

    def press(self, code, ms):
        for value in (1, 0):
            self.ui.write(e.EV_KEY, code, value)
            self.ui.syn()
            time.sleep(ms / 1000 * value)


def swipe(t, x1, y1, x2, y2, ms):
    t.stroke([(x1, y1), (x2, y2)], ms)


def double(k, code):
    k.press(code, 80)
    time.sleep(0.15)
    k.press(code, 80)


TOUCH = {
    "tap": lambda t, n, w: t.tap(*n[:2]),
    "doubletap": lambda t, n, w: (t.tap(*n[:2]), time.sleep(0.12), t.tap(*n[:2])),
    "swipe": lambda t, n, w: swipe(t, *n[:4], n[4] if len(n) > 4 else 300),
    "drag": lambda t, n, w: t.stroke([n[0:2], n[2:4]], n[4], still=0.15),
    "hold": lambda t, n, w: t.stroke([n[0:2]], hold=n[2] / 1000),
    "holdslide": lambda t, n, w: t.stroke([n[0:2], n[3:5]], n[5], hold=n[2] / 1000),
    "trace": lambda t, n, w: t.stroke(list(zip(n[1::2], n[2::2])), n[0]),
    "circle": lambda t, n, w: t.circle(*n[:5], "ccw" in w),
}
PAD = {
    "tap": lambda t, n, w: t.tap(CX, CY),
    "hold": lambda t, n, w: t.stroke([(CX, CY)], hold=(n[0] if n else HOLD_MS + 300) / 1000),
    "confirm": lambda t, n, w: t.stroke([(CX, CY)], hold=(n[0] if n else HOLD_MS + CONFIRM_MS + 200) / 1000),
    "back": lambda t, n, w: swipe(t, CX, CY + SWIPE, CX, CY - SWIPE, QUICK_MS),
    "down": lambda t, n, w: swipe(t, CX, CY - SWIPE, CX, CY + SWIPE, QUICK_MS),
    "left": lambda t, n, w: swipe(t, CX + SWIPE, CY, CX - SWIPE, CY, QUICK_MS),
    "right": lambda t, n, w: swipe(t, CX - SWIPE, CY, CX + SWIPE, CY, QUICK_MS),
    "home": lambda t, n, w: swipe(t, CX, H - EDGE / 3, CX, CY, 150),
    "tap-left": lambda t, n, w: t.tap(EDGE / 2, CY),
    "tap-right": lambda t, n, w: t.tap(W - EDGE / 2, CY),
    "tap-up": lambda t, n, w: t.tap(CX, TOP + EDGE / 2),
    "tap-down": lambda t, n, w: t.tap(CX, H - EDGE / 2),
    "navigate": lambda t, n, w: t.navigate([s for word in w for s in word.split(",")]),
    "slide": lambda t, n, w: swipe(t, CX - n[0] * W / 2, CY, CX + n[0] * W / 2, CY, abs(n[0]) * W / SLOW if "slow" in w else SLIDE_MS),
    "wheel": lambda t, n, w: t.circle(CX, CY, RADIUS, n[0], (n[1] if len(n) > 1 else n[0]) * 1000, "ccw" in w),
    "tapslide": lambda t, n, w: t.zoom(n[0]),
    "pan": lambda t, n, w: t.pan(n[0], n[1], n[2] * 1000 if len(n) > 2 else math.hypot(n[0], n[1]) / SLOW),
}
KEY = {name: lambda k, n, w, code=code: double(k, code) if "double" in w else k.press(code, n[0] if n else 80) for name, code in KEYS.items()}
TABLES = {"touch": TOUCH, "pad": PAD, "key": KEY}


def number(word):
    try:
        float(word)
        return True
    except ValueError:
        return False


def steps(word):
    return set(word.split(",")) <= set(WAYS)


def parse(args):
    mode, plan = "touch", []
    while args:
        word = args.pop(0)
        if word in TABLES:
            mode = word
            continue
        if word != "wait" and word not in TABLES[mode]:
            sys.exit(f"unknown {mode} command: {word}")
        params = []
        while args and (number(args[0]) or args[0] in FLAGS or (word == "navigate" and steps(args[0]))):
            params.append(args.pop(0))
        plan.append((mode, word, params))
    return plan


def main():
    plan, devices = parse(sys.argv[1:]), {}
    try:
        for kind in {"key" if mode == "key" else "touch" for mode, word, _ in plan if word != "wait"}:
            devices[kind] = Keys() if kind == "key" else Touch()
        for mode, word, params in plan:
            numbers = [float(p) for p in params if number(p)]
            if word == "wait":
                time.sleep(numbers[0])
                continue
            kind = "key" if mode == "key" else "touch"
            if kind not in devices:
                devices[kind] = Keys() if kind == "key" else Touch()
            print(f"{time.monotonic():.3f} phone_input.py {mode} {word} {' '.join(params)}".rstrip(), flush=True)
            TABLES[mode][word](devices[kind], numbers, [p for p in params if not number(p)])
            time.sleep(GAP_S)
    finally:
        for device in devices.values():
            device.ui.close()


main()
