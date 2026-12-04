import math, sys, time
from evdev import InputDevice, ecodes as e, list_devices
U, PAD_TOP, SECONDS = 2.7, 1520, float(sys.argv[1])
dev = next(d for d in map(InputDevice, list_devices()) if "Synaptics" in d.name or "touch" in d.name.lower())
end = time.monotonic() + SECONDS
x = y = None
points, n = [], 0
print(f"recording for {SECONDS:.0f} s", flush=True)
while time.monotonic() < end:
    event = dev.read_one()
    if event is None:
        time.sleep(0.002)
        continue
    t = event.timestamp()
    if event.type == e.EV_ABS and event.code == e.ABS_MT_POSITION_X:
        x = event.value
    elif event.type == e.EV_ABS and event.code == e.ABS_MT_POSITION_Y:
        y = event.value
    elif event.type == e.EV_KEY and event.code == e.BTN_TOUCH and event.value == 1:
        points = []
    elif event.type == e.EV_SYN and x is not None and y is not None:
        points.append((t, x, y))
    if event.type == e.EV_KEY and event.code == e.BTN_TOUCH and event.value == 0 and len(points) > 1:
        n += 1
        t0, x0, y0 = points[0]
        t1, x1, y1 = points[-1]
        dist = math.hypot(x1 - x0, y1 - y0)
        ms = (t1 - t0) * 1000
        peak = max((math.hypot(b[1] - a[1], b[2] - a[2]) / max((b[0] - a[0]) * 1000, 1e-3) for a, b in zip(points, points[5:]) if b[0] > a[0]), default=0)
        rest = t0
        for p in points:
            moved = math.hypot(p[1] - x0, p[2] - y0)
            if moved < 3 * U:
                rest = p[0]
            elif moved > 30 * U:
                break
        at_move = (p[0] - t0) * 1000 if moved > 30 * U else None
        decide = moved / max((p[0] - rest) * 1000, 1) / U if at_move else 0
        where = "pad" if y0 >= PAD_TOP else "screen"
        way = ("up" if y1 < y0 else "down") if abs(y1 - y0) > abs(x1 - x0) else ("left" if x1 < x0 else "right")
        print(f"#{n} {way:5} on {where}: {dist:4.0f} px in {ms:4.0f} ms, avg {dist / max(ms, 1) / U:4.2f} U/ms, peak {peak / U:4.2f} U/ms, at 30 units after {at_move or 0:3.0f} ms: {decide:4.2f} U/ms (swipe above 0.35)", flush=True)
        points = []
