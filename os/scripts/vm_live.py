import sys

from evdev import AbsInfo, UInput, ecodes as e

W, H = 1080, 2280
KEYS = {"power": e.KEY_POWER, "volup": e.KEY_VOLUMEUP, "voldown": e.KEY_VOLUMEDOWN}


def main():
    axis = lambda top: AbsInfo(0, 0, top, 0, 0, 0)
    caps = [(e.ABS_X, axis(W - 1)), (e.ABS_Y, axis(H - 1)), (e.ABS_MT_SLOT, axis(9)), (e.ABS_MT_TRACKING_ID, axis(65535)), (e.ABS_MT_POSITION_X, axis(W - 1)), (e.ABS_MT_POSITION_Y, axis(H - 1))]
    touch = UInput({e.EV_KEY: [e.BTN_TOUCH], e.EV_ABS: caps}, name="phoneos-live-touch", input_props=[e.INPUT_PROP_DIRECT])
    keys = UInput({e.EV_KEY: list(KEYS.values())}, name="phoneos-live-keys")
    serial, down = 0, False
    print("ready", flush=True)
    for line in sys.stdin:
        word, *args = line.split()
        if word in ("d", "m") and len(args) == 2:
            x, y = (min(max(round(float(v)), 0), top - 1) for v, top in zip(args, (W, H)))
            if word == "d" or not down:
                serial = serial % 65535 + 1
                touch.write(e.EV_ABS, e.ABS_MT_SLOT, 0)
                touch.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, serial)
                touch.write(e.EV_KEY, e.BTN_TOUCH, 1)
                down = True
            for code, value in ((e.ABS_MT_POSITION_X, x), (e.ABS_MT_POSITION_Y, y), (e.ABS_X, x), (e.ABS_Y, y)):
                touch.write(e.EV_ABS, code, value)
            touch.syn()
        elif word == "u" and down:
            touch.write(e.EV_ABS, e.ABS_MT_TRACKING_ID, -1)
            touch.write(e.EV_KEY, e.BTN_TOUCH, 0)
            touch.syn()
            down = False
        elif word == "k" and len(args) == 2 and args[0] in KEYS:
            keys.write(e.EV_KEY, KEYS[args[0]], 1 if args[1] == "1" else 0)
            keys.syn()


if __name__ == "__main__":
    main()
