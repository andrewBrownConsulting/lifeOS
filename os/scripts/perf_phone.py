import argparse
import glob
import json
import os
import subprocess
import sys
import time

APPS = ("Camera", "Gallery", "Notes", "Wifi", "Headphones", "Music", "Alfred", "Settings")
SHARE = "/usr/local/share/phoneos-v2/"
LOG = "/home/user/.local/state/phoneos-v2.log"
SYSTEM = ("sway", "wvkbd-phoneos", "pipewire", "pipewire-pulse", "wireplumber", "llama-server", "whisper-server")
SUPPLY = "/sys/class/power_supply/"
TICK = os.sysconf("SC_CLK_TCK")


def say(text):
    print(f"{time.strftime('%H:%M:%S')} {text}", file=sys.stderr, flush=True)


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def number(path):
    try:
        return int(read(path))
    except (TypeError, ValueError):
        return None


def name_of(argv):
    program = os.path.basename(argv[0])
    if program.startswith("python") and len(argv) > 1 and SHARE in argv[1]:
        return os.path.basename(argv[1])[:-3]
    if program in SYSTEM:
        return program + (f":{argv[argv.index('--port') + 1]}" if "--port" in argv[:-1] else "")
    return None


def processes():
    found = {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        argv = (read(f"/proc/{pid}/cmdline", "") or "").split("\0")
        name = argv[0] and name_of([a for a in argv if a])
        if name:
            found[f"{name}" if name not in found else f"{name}#{pid}"] = int(pid)
    return found


def memory(pid):
    status = dict(line.split(":", 1) for line in (read(f"/proc/{pid}/status", "") or "").splitlines() if ":" in line)
    rollup = dict(line.split(":", 1) for line in (read(f"/proc/{pid}/smaps_rollup", "") or "").splitlines()[1:] if ":" in line)
    mb = lambda table, key: round(int(table[key].split()[0]) / 1024, 1) if key in table else None
    return {"rss_mb": mb(status, "VmRSS"), "pss_mb": mb(rollup, "Pss"), "swap_mb": mb(status, "VmSwap")}


def meminfo():
    table = {line.split(":")[0]: int(line.split()[1]) for line in open("/proc/meminfo")}
    mb = lambda key: round(table[key] / 1024)
    return {"total_mb": mb("MemTotal"), "available_mb": mb("MemAvailable"), "swap_total_mb": mb("SwapTotal"), "swap_used_mb": mb("SwapTotal") - mb("SwapFree")}


def ticks(pid):
    fields = (read(f"/proc/{pid}/stat", "") or ")").rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12]) if len(fields) > 12 else None


def system_ticks():
    fields = [int(x) for x in open("/proc/stat").readline().split()[1:]]
    return sum(fields), fields[3] + fields[4]


def policies():
    return sorted(glob.glob("/sys/devices/system/cpu/cpufreq/policy*"))


def cpu(seconds, procs):
    say(f"sampling CPU for {seconds} s; leave the phone alone")
    before = {name: ticks(pid) for name, pid in procs.items()}
    total0, idle0 = system_ticks()
    freqs = {p: [] for p in policies()}
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        for p in freqs:
            freqs[p].append(number(p + "/scaling_cur_freq") or 0)
        time.sleep(1)
    elapsed = time.monotonic() - start
    total1, idle1 = system_ticks()
    after = {name: ticks(pid) for name, pid in procs.items()}
    per = {name: round(100 * (after[name] - before[name]) / TICK / elapsed, 2) for name in procs if before[name] is not None and after[name] is not None}
    clusters = {f"cpu{read(p + '/related_cpus').replace(' ', ',')}": {"mean_mhz": round(sum(v) / len(v) / 1000), "max_mhz": round(max(v) / 1000), "limit_mhz": round(number(p + "/cpuinfo_max_freq") / 1000)} for p, v in freqs.items() if v}
    return {
        "seconds": round(elapsed, 1),
        "busy_pct_all_cores": round(100 * ((total1 - total0) - (idle1 - idle0)) / max(1, total1 - total0), 2),
        "process_pct_of_one_core": dict(sorted(per.items(), key=lambda kv: -kv[1])),
        "loadavg": [float(x) for x in read("/proc/loadavg").split()[:3]],
        "clusters": clusters,
    }


def supply(kind):
    return next((path for path in glob.glob(SUPPLY + "*/") if read(path + "type") == kind), None)


def battery():
    path, usb = supply("Battery"), supply("USB")
    if not path:
        return None
    ua, uv = number(path + "current_now"), number(path + "voltage_now")
    return {
        "capacity_pct": number(path + "capacity"),
        "status": read(path + "status"),
        "plugged": bool(usb and number(usb + "online")),
        "current_ma": ua and round(ua / 1000, 1),
        "voltage_v": uv and round(uv / 1e6, 3),
        "draw_w": round(-ua * uv / 1e12, 3) if ua is not None and uv is not None else None,
        "charge_mah": number(path + "charge_now") and round(number(path + "charge_now") / 1000),
        "charge_full_mah": number(path + "charge_full") and round(number(path + "charge_full") / 1000),
        "brightness": number((glob.glob("/sys/class/backlight/*/brightness") or [""])[0]),
    }


def drain(minutes):
    say(f"measuring battery drain for {minutes} min; unplug the phone and leave it alone")
    first, samples = battery(), []
    start = time.monotonic()
    while time.monotonic() - start < minutes * 60:
        samples.append(battery())
        if len(samples) % 30 == 0:
            say(f"drain {len(samples) * 10 // 60} min: {samples[-1]['draw_w']} W, {samples[-1]['capacity_pct']}%")
        time.sleep(10)
    last, hours = battery(), (time.monotonic() - start) / 3600
    powers = [s["draw_w"] for s in samples if s["draw_w"] is not None]
    used = first["charge_mah"] - last["charge_mah"] if first["charge_mah"] and last["charge_mah"] else None
    mean_w = round(sum(powers) / len(powers), 3) if powers else None
    return {
        "minutes": round(hours * 60, 1),
        "samples": len(samples),
        "plugged_samples": sum(s["plugged"] for s in samples),
        "mean_draw_w": mean_w,
        "capacity_pct": [first["capacity_pct"], last["capacity_pct"]],
        "pct_per_hour": round((first["capacity_pct"] - last["capacity_pct"]) / hours, 2),
        "charge_used_mah": used,
        "coulomb_ma": round(used / hours, 1) if used is not None else None,
        "hours_to_empty": round(last["charge_mah"] / (used / hours), 1) if used else None,
    }


def sway(command):
    return subprocess.run(["swaymsg", command], capture_output=True).returncode == 0


def shown_after(app, start, offset, timeout=20):
    deadline = time.monotonic() + timeout
    with open(LOG, errors="replace") as f:
        f.seek(offset)
        while time.monotonic() < deadline:
            at, line = f.tell(), f.readline()
            if not line.endswith("\n"):
                f.seek(at)
                time.sleep(0.02)
                continue
            parts = line.split()
            if parts[1:] == [f"{app}.py", "shown"] and float(parts[0]) >= start:
                return round((float(parts[0]) - start) * 1000)
    return None


def home():
    sway('[app_id="org.phoneos.Home"] focus') or sway("workspace home")


def open_timed(name, cold):
    app = name.lower()
    home()
    time.sleep(1.5)
    offset, start = os.path.getsize(LOG), time.monotonic()
    if cold or not sway(f'[app_id="org.phoneos.{name}"] focus'):
        sway(f"workspace {app}; exec python3 {SHARE}{app}.py")
    ms = shown_after(app, start, offset)
    say(f"{app} {'cold' if cold else 'warm'}: {ms} ms")
    time.sleep(1)
    return ms


def launch():
    times = {}
    for name in APPS:
        running = any(n.split("#")[0] == name.lower() for n in processes())
        times[name] = {"cold_ms": None if running else open_timed(name, True), "warm_ms": open_timed(name, False)}
    home()
    return times


def summary(report):
    mem, procs = report["memory"], report["processes"]
    ours = sum(p["pss_mb"] or 0 for n, p in procs.items() if n.split("#")[0].split(":")[0] not in SYSTEM)
    models = sum(p["pss_mb"] or 0 for n, p in procs.items() if n.split(":")[0] in ("llama-server", "whisper-server"))
    c = report["cpu"]
    top = ", ".join(f"{n} {v}%" for n, v in list(c["process_pct_of_one_core"].items())[:3])
    parts = [
        f"mem avail {mem['available_mb']}/{mem['total_mb']} MB, swap {mem['swap_used_mb']} MB, PhoneOS PSS {ours:.0f} MB, models PSS {models:.0f} MB",
        f"CPU {c['busy_pct_all_cores']}% over {c['seconds']:.0f} s (top {top}), load {c['loadavg'][0]}",
    ]
    b = report["battery"]
    if b:
        parts.append(f"battery {b['capacity_pct']}% {b['status']} draw {b['draw_w']} W{' plugged' if b['plugged'] else ''}")
    if report.get("launch"):
        parts.append("open ms " + " ".join(f"{n.lower()} {t['cold_ms'] or '-'}/{t['warm_ms'] or '-'}" for n, t in report["launch"].items()) + " (cold/warm)")
    d = report.get("drain")
    if d:
        parts.append(f"drain {d['mean_draw_w']} W, {d['pct_per_hour']} %/h, {d['hours_to_empty']} h to empty{' (plugged!)' if d['plugged_samples'] else ''}")
    return " | ".join(parts)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=10)
    parser.add_argument("--launch", action="store_true")
    parser.add_argument("--battery", type=float, default=0, metavar="MINUTES")
    parser.add_argument("--out")
    args = parser.parse_args()
    os.environ.setdefault("XDG_RUNTIME_DIR", "/run/user/10000")
    os.environ.setdefault("SWAYSOCK", (glob.glob(os.environ["XDG_RUNTIME_DIR"] + "/sway-ipc.*.sock") or [""])[0])
    procs = processes()
    report = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "kernel": os.uname().release, "memory": meminfo(), "processes": {n: memory(p) for n, p in sorted(procs.items())}}
    report["cpu"] = cpu(args.seconds, procs)
    report["battery"] = battery()
    if args.launch:
        report["launch"] = launch()
    if args.battery:
        report["drain"] = drain(args.battery)
    report["summary"] = summary(report)
    if not args.out:
        return json.dump(report, sys.stdout, indent=1)
    with open(args.out + ".part", "w") as f:
        json.dump(report, f, indent=1)
    os.rename(args.out + ".part", args.out)
    say("done")


if __name__ == "__main__":
    main()
