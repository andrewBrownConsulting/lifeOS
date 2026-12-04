import glob
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RUN = "/run/user/10000"
os.environ.update(XDG_RUNTIME_DIR=RUN, DBUS_SESSION_BUS_ADDRESS=f"unix:path={RUN}/bus", WAYLAND_DISPLAY="wayland-1")
os.environ["SWAYSOCK"] = max(glob.glob(f"{RUN}/sway-ipc.*.sock"), key=os.path.getmtime, default="")
APPS = "/usr/local/share/phoneos-v2"
LOG = Path.home() / ".local/state/phoneos-v2.log"
SNAPSHOT = Path("/tmp/phoneos-test.state")
EQ = Path.home() / ".config/phoneos/eq.json"


def run(*args, timeout=30):
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return done.stdout if done.returncode == 0 else None
    except subprocess.TimeoutExpired:
        return None


def sway(command):
    return run("swaymsg", command) is not None


def tree():
    return json.loads(run("swaymsg", "-t", "get_tree") or "{}")


def focused_app(node=None):
    node = node or tree()
    if node.get("focused"):
        return node.get("app_id") or ""
    for child in node.get("nodes", []) + node.get("floating_nodes", []):
        found = focused_app(child)
        if found is not None:
            return found
    return None


def note(text):
    sway(f"exec echo {time.monotonic():.3f} testmode.sh {text}")


def lines():
    return LOG.read_text(errors="replace").splitlines()


def app_name(app):
    return app.lower(), app if app[:1].isupper() else app.capitalize()


def bus():
    from gi.repository import Gio
    return Gio.bus_get_sync(Gio.BusType.SESSION)


def running(app_id):
    from gi.repository import GLib
    return bus().call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner", GLib.Variant("(s)", (app_id,)), None, 0, -1, None).unpack()[0]


def tool(app, name, args=None, seconds=30):
    import uuid
    from gi.repository import GLib
    file, app = app_name(app)
    app_id, path, call_id, loop, result = f"org.phoneos.{app}", f"/org/phoneos/{app}", uuid.uuid4().hex, GLib.MainLoop(), []
    if not running(app_id):
        sway(f"exec python3 {APPS}/{file}.py")
        for _ in range(100):
            if running(app_id):
                break
            time.sleep(0.1)

    def changed(*signal):
        state = signal[-1].unpack()[2].get("tool-result")
        if state and json.loads(state)["id"] == call_id:
            result.append(json.loads(state)["text"])
            loop.quit()

    connection = bus()
    connection.signal_subscribe(app_id, "org.gtk.Actions", "Changed", path, None, 0, changed)
    call = GLib.Variant("s", json.dumps({"id": call_id, "name": name, "args": args or {}}))
    connection.call_sync(app_id, path, "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", ("tool", [call], {})), None, 0, -1, None)
    GLib.timeout_add(seconds * 1000, loop.quit)
    loop.run()
    return result[0] if result else None


def wifi():
    active = [line.split(":", 2) for line in (run("nmcli", "-t", "-f", "UUID,TYPE,NAME", "connection", "show", "--active") or "").splitlines()]
    found = next((c for c in active if c[1] == "802-11-wireless"), None)
    radio = run("nmcli", "-t", "radio", "wifi")
    return {"on": None if radio is None else radio.strip() == "enabled", "uuid": found and found[0], "name": found and found[2].replace("\\:", ":")}


def bluetooth():
    connected = [(line.split(" ", 2) + [""])[1:3] for line in (run("bluetoothctl", "devices", "Connected") or "").splitlines() if line.startswith("Device ")]
    shown = run("bluetoothctl", "show")
    return {"on": None if shown is None else "Powered: yes" in shown, "connected": connected}


def sink_names():
    return [line.split("\t")[1] for line in (run("pactl", "list", "short", "sinks") or "").splitlines()]


def sinks():
    found = {}
    for name in sink_names():
        found[name] = {"volume": re.findall(r":\s*(\d+) /", run("pactl", "get-sink-volume", name) or ""), "mute": "yes" in (run("pactl", "get-sink-mute", name) or "")}
    return found


def music():
    if not running("org.phoneos.Music"):
        return "closed"
    said = tool("Music", "now_playing") or ""
    if said.startswith("Nothing"):
        return "none"
    if " by " not in said:
        return "unknown"
    return "paused" if said.endswith(", paused") else "playing"


def screen():
    outputs = {o["name"]: o.get("power", True) for o in json.loads(run("swaymsg", "-t", "get_outputs") or "[]")}
    touch = {i["identifier"]: i.get("libinput", {}).get("send_events", "enabled") for i in json.loads(run("swaymsg", "-t", "get_inputs") or "[]") if i["type"] == "touch"}
    return {"outputs": outputs, "touch": touch}


def snapshot():
    outputs = run("swaymsg", "-t", "get_outputs")
    if wifi()["on"] is None or bluetooth()["on"] is None or outputs is None:
        sys.exit("testmode: couldn't read Wi-Fi, Bluetooth or the screen; not taking a snapshot")
    workspace = next((w["name"] for w in json.loads(run("swaymsg", "-t", "get_workspaces") or "[]") if w["focused"]), "")
    return {"wifi": wifi(), "bluetooth": bluetooth(), "default_sink": (run("pactl", "get-default-sink") or "").strip(), "sinks": sinks(),
            "workspace": workspace, "app": focused_app() or "", "screen": screen(), "music": music(), "eq": EQ.read_text() if EQ.exists() else None}


def restore(saved):
    problems = []

    def check(ok, what):
        if not ok:
            problems.append(what)

    woke = any(on and not screen()["outputs"].get(name, True) for name, on in saved["screen"]["outputs"].items())
    for name, on in saved["screen"]["outputs"].items():
        check(sway(f"output {name} power {'on' if on else 'off'}"), f"screen {name}")
    if woke and running("org.phoneos.Camera"):
        run("gdbus", "call", "-e", "-d", "org.phoneos.Camera", "-o", "/org/phoneos/Camera", "-m", "org.gtk.Actions.Activate", "sleep", "[<false>]", "{}")
    for name, events in saved["screen"]["touch"].items():
        check(sway(f"input {name} events {events}"), f"touch {name}")
    was, now = saved["wifi"], wifi()
    check(run("nmcli", "radio", "wifi", "on" if was["on"] else "off") is not None, "wifi radio")
    if was["on"] and not now["on"]:
        for _ in range(40):
            now = wifi()
            if now["uuid"] == was["uuid"]:
                break
            time.sleep(0.5)
    if was["on"] and was["uuid"] and now["uuid"] != was["uuid"]:
        check(run("nmcli", "--wait", "30", "connection", "up", "uuid", was["uuid"], timeout=40) is not None, f"wifi {was['name']}")
    elif was["on"] and not was["uuid"] and now["uuid"]:
        check(run("nmcli", "connection", "down", "uuid", now["uuid"]) is not None, f"wifi off {now['name']}")
    was, now = saved["bluetooth"], bluetooth()
    for mac, name in now["connected"] if was["on"] else []:
        if [mac, name] not in was["connected"]:
            check(run("bluetoothctl", "disconnect", mac) is not None, f"bluetooth disconnect {name}")
    check(run("bluetoothctl", "power", "on" if was["on"] else "off") is not None, "bluetooth power")
    for mac, name in was["connected"]:
        if [mac, name] not in now["connected"]:
            check(run("bluetoothctl", "connect", mac, timeout=30) is not None, f"bluetooth connect {name}")
    for _ in range(100):
        if set(saved["sinks"]) <= set(sink_names()):
            break
        time.sleep(0.1)
    for name, sink in saved["sinks"].items():
        check(run("pactl", "set-sink-volume", name, *sink["volume"]) is not None and run("pactl", "set-sink-mute", name, str(int(sink["mute"]))) is not None, f"volume {name}")
    if (run("pactl", "get-default-sink") or "").strip() != saved["default_sink"]:
        check(run("pactl", "set-default-sink", saved["default_sink"]) is not None, f"default sink {saved['default_sink']}")
    eq_changed = (EQ.read_text() if EQ.exists() else None) != saved["eq"]
    if saved["eq"] is None:
        EQ.unlink(missing_ok=True)
    else:
        EQ.write_text(saved["eq"])
    sys.path.insert(0, APPS)
    import sound
    gains = sound.load()
    sound.write_conf(gains)
    for key, *_ in sound.OUTPUTS:
        sound.set_params(key, {f"{band}:Gain": gains[key][band] for band, *_ in sound.BANDS}, wait=True)
    sound.apply_tuning(gains)
    now = music()
    if "unknown" in (saved["music"], now):
        problems.append("music state unknown")
    elif saved["music"] == "playing" and now == "closed":
        problems.append("music was playing but Music is closed")
    elif saved["music"] == "playing" and now != "playing":
        check((tool("Music", "resume_music") or "").startswith("Playing"), "music resume")
    elif saved["music"] != "playing" and now == "playing":
        check(tool("Music", "pause_music"), "music pause")
    if eq_changed and running("org.phoneos.Settings"):
        problems.append("Settings is open with the test-time EQ in memory; close it before changing sound settings")
    check(sway(f"workspace {saved['workspace']}") if saved["workspace"] else True, f"workspace {saved['workspace']}")
    if saved["app"]:
        check(sway(f'[app_id="{saved["app"]}"] focus'), f"focus {saved['app']}")
    return problems


def battery():
    for supply in Path("/sys/class/power_supply").iterdir():
        if (supply / "type").read_text().strip() == "Battery":
            return f"{(supply / 'capacity').read_text().strip()}% {(supply / 'status').read_text().strip().lower()}"
    return "unknown"


def state():
    w, b, sink, s = wifi(), bluetooth(), (run("pactl", "get-default-sink") or "").strip(), screen()
    volume = run("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@") or ""
    print(f"wifi: {'on' if w['on'] else 'off'}{', ' + w['name'] if w['name'] else ''}")
    print(f"bluetooth: {'on' if b['on'] else 'off'}" + "".join(f", {name} ({mac})" for mac, name in b["connected"]))
    print(f"volume: {volume.replace('Volume: ', '').strip()}")
    print(f"sink: {sink}")
    print(f"focused: {focused_app() or '-'}")
    print(f"screen: {'on' if all(s['outputs'].values()) else 'off'}, touch {', '.join(s['touch'].values())}")
    print(f"battery: {battery()}")


def wait(mark, pattern, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        seen = lines()
        for line in seen[mark if len(seen) >= mark else 0:]:
            if re.search(pattern, line):
                return line
        time.sleep(0.1)
    return None


def open_app(app):
    file, name = app_name(app)
    app_id = f"org.phoneos.{name}"
    if focused_app() == app_id:
        return print(f"{name} already focused")
    mark, started = len(lines()), time.monotonic()
    how = "focused" if sway(f'[app_id="{app_id}"] focus') else "launched"
    if how == "launched":
        sway(f"workspace {file}; exec python3 {APPS}/{file}.py")
    line = wait(mark, rf"^\S+ {file}\.py shown$", 30)
    if not line:
        sys.exit(f"{name} not shown after 30 s")
    print(f"{name} {how}, shown in {float(line.split()[0]) - started:.3f} s")


def main(command, *args):
    if command == "test" and args == ("on",):
        if SNAPSHOT.exists():
            sys.exit(f"test mode is already on; keeping the snapshot from {time.ctime(SNAPSHOT.stat().st_mtime)} (test off restores it)")
        SNAPSHOT.write_text(json.dumps(snapshot(), indent=1))
        note("test on")
        print(f"test mode on, log line {len(lines())}")
    elif command == "test" and args == ("off",):
        if not SNAPSHOT.exists():
            return print("test mode is already off")
        problems = restore(json.loads(SNAPSHOT.read_text()))
        SNAPSHOT.unlink()
        note("test off")
        if problems:
            sys.exit("restored, except: " + "; ".join(problems))
        print("test mode off, everything restored")
    elif command == "test" and args == ("status",):
        print(f"test mode on since {time.ctime(SNAPSHOT.stat().st_mtime)}\n{SNAPSHOT.read_text()}" if SNAPSHOT.exists() else "test mode off")
    elif command == "open" and len(args) == 1:
        open_app(args[0])
    elif command == "tool" and len(args) in (2, 3):
        answer = tool(args[0], args[1], json.loads(args[2]) if len(args) == 3 else {})
        print(answer if answer is not None else f"{args[0]} didn't answer")
        sys.exit(answer is None)
    elif command == "mark" and not args:
        print(len(lines()))
    elif command == "log" and len(args) <= 2:
        seen = lines()
        mark = int(args[0]) if args else len(seen) - 40
        print("\n".join(line for line in seen[max(mark if len(seen) >= mark else 0, 0):] if len(args) < 2 or re.search(args[1], line)))
    elif command == "wait" and len(args) in (2, 3):
        line = wait(int(args[0]), args[1], float(args[2]) if len(args) == 3 else 10)
        print(line or f"no '{args[1]}' in the log")
        sys.exit(line is None)
    elif command == "state" and not args:
        state()
    else:
        sys.exit(2)


if __name__ == "__main__":
    main(*sys.argv[1:] or ["help"])
