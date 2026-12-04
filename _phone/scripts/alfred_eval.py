#!/usr/bin/env python3
import argparse
import ast
import base64
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SSH = os.path.expanduser("~/LocalStorage/PhoneOS/scripts/ssh.sh")
ENV = "XDG_RUNTIME_DIR=/run/user/10000 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/10000/bus"
TIMEOUT_S = 60
PHONE = r'''
import base64, json, os, sys, time
from gi.repository import Gio, GLib
text, wait = base64.b64decode(sys.argv[1]).decode(), float(sys.argv[2])
log = os.path.expanduser("~/.local/state/phoneos-v2.log")
start = os.path.getsize(log)
bus = Gio.bus_get_sync(Gio.BusType.SESSION)
t0 = time.monotonic()
try:
    bus.call_sync("org.phoneos.Alfred", "/org/phoneos/Alfred", "org.gtk.Actions", "Activate", GLib.Variant("(sava{sv})", ("ask", [GLib.Variant("s", text)], {})), None, 0, -1, None)
except GLib.Error as e:
    print(json.dumps({"error": e.message}))
    sys.exit()
lines = []
while time.monotonic() - t0 < wait:
    time.sleep(0.2)
    with open(log, "rb") as f:
        f.seek(start)
        lines = [l for l in f.read().decode(errors="replace").splitlines() if " alfred.py " in l]
    if any(" alfred.py summon reply " in l for l in lines):
        break
print(json.dumps({"t0": t0, "lines": lines}))
'''


def ask(text):
    code = base64.b64encode(PHONE.encode()).decode()
    words = base64.b64encode(text.encode()).decode()
    command = f"{ENV} python3 -c \"import base64;exec(base64.b64decode('{code}'))\" {words} {TIMEOUT_S}"
    out = subprocess.run([SSH, command], capture_output=True, text=True, timeout=TIMEOUT_S + 30).stdout
    return json.loads(out.strip().splitlines()[-1]) if out.strip() else {"error": "no answer over ssh"}


def run(case):
    row = {"text": case["text"], "want": case.get("tool"), "want_args": case.get("args", {}), "tool": None, "args": None,
           "app": None, "reply": None, "brain": None, "latency_s": None}
    try:
        got = ask(case["text"])
    except (subprocess.TimeoutExpired, ValueError) as e:
        got = {"error": str(e)}
    row["error"] = got.get("error")
    for line in got.get("lines", []):
        stamp, _, message = line.split(" ", 2)
        tool = re.match(r"tool (\S+) (\{.*\}) on (\w+)$", message)
        if tool and row["tool"] is None:
            row["tool"], row["args"], row["app"] = tool[1], ast.literal_eval(tool[2]), tool[3]
        elif message.startswith("answered by "):
            row["brain"] = message[len("answered by "):]
        elif message.startswith("summon failed"):
            row["error"] = message
        elif message.startswith("summon reply "):
            row["reply"], row["latency_s"] = ast.literal_eval(message[len("summon reply "):]), round(float(stamp) - got["t0"], 2)
    if row["reply"] is None and not row["error"]:
        row["error"] = f"no summon reply in {TIMEOUT_S} s"
    row["tool_ok"] = row["reply"] is not None and row["tool"] == row["want"]
    values = row["args"] or {}
    row["args_ok"] = row["tool_ok"] and all((sub.lower() in v.lower()) if isinstance(v, str) else json.dumps(v) == str(sub)
                                            for k, sub in row["want_args"].items() for v in [values.get(k, "")])
    row["pass"] = row["args_ok"]
    return row


def main():
    parser = argparse.ArgumentParser(description="Score Alfred's tool choice on the phone through its ask action.")
    parser.add_argument("--only", help="run only cases whose text contains this")
    parser.add_argument("--all", action="store_true", help="also send dry cases, whose tools change the phone")
    parser.add_argument("--min", type=float, default=0.8, help="lowest passing rate, 0 to 1 (default 0.8)")
    parser.add_argument("--cases", default=os.path.join(ROOT, "tests/alfred_cases.json"))
    options = parser.parse_args()
    cases = [c for c in json.load(open(options.cases)) if (options.all or not c.get("dry"))
             and (not options.only or options.only.lower() in c["text"].lower())]
    rows = []
    owns_test = subprocess.run([os.path.join(ROOT, "scripts/testmode.sh"), "test", "on"]).returncode == 0
    try:
        print_rows(cases, rows)
    finally:
        if owns_test:
            subprocess.run([os.path.join(ROOT, "scripts/testmode.sh"), "test", "off"])
    finish(rows, options)


def print_rows(cases, rows):
    print(f"{'':4} {'request':42} {'want':22} {'got':22} {'secs':>5} brain")
    for case in cases:
        row = run(case)
        rows.append(row)
        brain = "phone" if "127.0.0.1" in (row["brain"] or "") else "home" if row["brain"] else "-"
        got = row["tool"] or ("-" if row["reply"] is not None else "ERROR")
        mark = "ok" if row["pass"] else "BAD" if row["tool_ok"] else "FAIL"
        print(f"{mark:4} {row['text'][:42]:42} {str(row['want'] or '-'):22} {got:22} {row['latency_s'] or '':>5} {brain}", flush=True)
        if not row["pass"]:
            print(f"     args {row['args']} reply {row['reply']!r} {row['error'] or ''}", flush=True)


def finish(rows, options):
    passed = sum(r["pass"] for r in rows)
    rate = passed / len(rows) if rows else 0
    latencies = sorted(r["latency_s"] for r in rows if r["latency_s"] is not None)
    summary = {"passed": passed, "of": len(rows), "rate": round(rate, 3), "tool_right": sum(r["tool_ok"] for r in rows),
               "median_s": latencies[len(latencies) // 2] if latencies else None, "max_s": latencies[-1] if latencies else None}
    print(f"\n{passed}/{len(rows)} passed ({rate:.0%}), tool right {summary['tool_right']}, latency median {summary['median_s']} s, max {summary['max_s']} s")
    os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
    path = os.path.join(ROOT, "out", f"alfred-eval-{time.strftime('%Y%m%d-%H%M%S')}.json")
    with open(path, "w") as f:
        json.dump({"summary": summary, "results": rows}, f, indent=1)
    print(path)
    sys.exit(0 if rate >= options.min else 1)


if __name__ == "__main__":
    main()
