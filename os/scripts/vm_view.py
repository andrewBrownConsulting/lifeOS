#!/usr/bin/env python3
import http.server
import json
import os
import re
import subprocess
import socket
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("VM_HOME", ROOT / "out" / "vm"))
PORT = int(os.environ.get("VM_VIEW_PORT", "8799"))
SSH = os.path.expanduser("~/LocalStorage/PhoneOS/scripts/ssh.sh")
PASSWORD = os.environ.get("PHONEOS_PASSWORD", "147147")
EVENT = re.compile(r"(d -?\d+(\.\d+)? -?\d+(\.\d+)?|m -?\d+(\.\d+)? -?\d+(\.\d+)?|u|k (power|volup|voldown) [01])")
LIVE = {}

LOCKS = {}
LOCKS_GUARD = threading.Lock()

PAGE = """<!doctype html>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PhoneOS VMs</title>
<style>
:root { color-scheme: dark; }
body { margin: 0; padding: 16px; background: #0b0b0f; color: #e8e8ee; font: 14px system-ui, sans-serif; }
h1 { font-size: 16px; font-weight: 600; margin: 0 0 12px; }
#grid { display: flex; flex-wrap: wrap; gap: 16px; }
figure { margin: 0; display: flex; flex-direction: column; gap: 6px; align-items: center; }
img { height: min(78vh, 760px); aspect-ratio: 1080 / 2280; border-radius: 18px; border: 2px solid #2a2a33; background: #000; touch-action: none; cursor: pointer; -webkit-user-drag: none; user-select: none; }
.screen { position: relative; }
.screen canvas { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; border-radius: 18px; }
.keys { display: flex; gap: 8px; }
button { background: #20202c; color: #e8e8ee; border: 1px solid #2a2a38; border-radius: 12px; font: inherit; padding: 8px 14px; min-height: 40px; cursor: pointer; }
button:active { background: #2a2a38; }
figcaption { color: #9a9aa8; }
.empty { color: #9a9aa8; }
</style>
<h1>PhoneOS VMs</h1>
<div id="grid"></div>
<script>
const grid = document.getElementById("grid");
const shown = new Map();
async function names() {
  try { return await (await fetch("/list")).json(); } catch { return []; }
}
const queues = new Map();
function send(name, line) {
  const q = queues.get(name) || { lines: [], busy: false };
  queues.set(name, q);
  q.lines.push(line);
  flush(name, q);
}
async function flush(name, q) {
  if (q.busy || !q.lines.length) return;
  q.busy = true;
  const body = q.lines.splice(0).join("\\n");
  try { await fetch("/input/" + name, { method: "POST", body }); } catch {}
  q.busy = false;
  flush(name, q);
}
function live(name, img, canvas) {
  let down = false, points = [], strokes = [];
  const ctx = canvas.getContext("2d");
  const mark = ev => { const r = img.getBoundingClientRect(); return { x: ev.clientX - r.left, y: ev.clientY - r.top, t: performance.now() }; };
  function paint() {
    const r = img.getBoundingClientRect(), dpr = devicePixelRatio || 1, now = performance.now();
    if (canvas.width !== Math.round(r.width * dpr)) { canvas.width = Math.round(r.width * dpr); canvas.height = Math.round(r.height * dpr); }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, r.width, r.height);
    strokes = strokes.filter(s => now - s.end < 900);
    for (const s of [...strokes, ...(down ? [{ pts: points, end: now }] : [])]) {
      const alpha = down && s.pts === points ? 1 : 1 - (now - s.end) / 900;
      const pts = s.pts;
      if (!pts.length) continue;
      ctx.lineCap = ctx.lineJoin = "round";
      ctx.strokeStyle = `rgba(234,179,8,${0.85 * alpha})`;
      ctx.lineWidth = 6;
      ctx.beginPath();
      pts.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
      ctx.stroke();
      const last = pts[pts.length - 1], first = pts[0];
      ctx.fillStyle = `rgba(255,255,255,${0.35 * alpha})`;
      ctx.beginPath(); ctx.arc(first.x, first.y, 10, 0, 7); ctx.fill();
      ctx.fillStyle = `rgba(234,179,8,${alpha})`;
      ctx.beginPath(); ctx.arc(last.x, last.y, down && s.pts === points ? 16 : 9, 0, 7); ctx.fill();
      if (s.label) { ctx.font = "600 14px system-ui"; ctx.fillStyle = `rgba(255,255,255,${alpha})`; ctx.fillText(s.label, Math.min(last.x + 14, r.width - 90), Math.max(last.y - 14, 20)); }
    }
    requestAnimationFrame(paint);
  }
  requestAnimationFrame(paint);
  const describe = pts => {
    const a = pts[0], b = pts[pts.length - 1], dx = b.x - a.x, dy = b.y - a.y, ms = b.t - a.t, d = Math.hypot(dx, dy), u = img.getBoundingClientRect().width / 400;
    if (d < 12 * u) return ms > 400 ? `hold ${Math.round(ms)} ms` : "tap";
    const way = Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up");
    return `${way} ${(d / u / Math.max(ms, 1)).toFixed(2)} u/ms`;
  };
  const at = ev => { const r = img.getBoundingClientRect(); return `${((ev.clientX - r.left) / r.width * 1080).toFixed(1)} ${((ev.clientY - r.top) / r.height * 2280).toFixed(1)}`; };
  img.addEventListener("pointerdown", ev => { ev.preventDefault(); img.setPointerCapture(ev.pointerId); down = true; points = [mark(ev)]; send(name, "d " + at(ev)); });
  img.addEventListener("pointermove", ev => { if (down) { points.push(mark(ev)); send(name, "m " + at(ev)); } });
  const up = ev => { if (down) { send(name, "u"); points.push(mark(ev)); strokes.push({ pts: points, end: performance.now(), label: describe(points) }); } down = false; };
  img.addEventListener("pointerup", up);
  img.addEventListener("pointercancel", up);
  img.addEventListener("dragstart", ev => ev.preventDefault());
}
function tick(name, img) {
  const next = new Image();
  next.onload = () => { img.src = next.src; setTimeout(() => tick(name, img), 40); };
  next.onerror = () => setTimeout(() => tick(name, img), 1000);
  next.src = "/shot/" + name + "?" + Date.now();
}
async function refresh() {
  const list = await names();
  for (const [name, fig] of shown) if (!list.includes(name)) { fig.remove(); shown.delete(name); }
  for (const name of list) if (!shown.has(name)) {
    const fig = document.createElement("figure");
    const img = document.createElement("img");
    const cap = document.createElement("figcaption");
    cap.textContent = name;
    const keys = document.createElement("div");
    keys.className = "keys";
    for (const [key, label] of [["power", "Power"], ["voldown", "Vol -"], ["volup", "Vol +"]]) {
      const b = document.createElement("button");
      b.textContent = label;
      b.onpointerdown = () => send(name, `k ${key} 1`);
      b.onpointerup = b.onpointerleave = () => { if (b.dataset.on) send(name, `k ${key} 0`); delete b.dataset.on; };
      b.addEventListener("pointerdown", () => b.dataset.on = 1);
      keys.append(b);
    }
    const screen = document.createElement("div");
    screen.className = "screen";
    const trail = document.createElement("canvas");
    screen.append(img, trail);
    live(name, img, trail);
    fig.append(screen, keys, cap);
    grid.append(fig);
    shown.set(name, fig);
    tick(name, img);
  }
  if (!list.length) grid.innerHTML = '<p class="empty">No vm is running (scripts/vm.sh start NAME).</p>';
  else grid.querySelector(".empty")?.remove();
}
refresh();
setInterval(refresh, 3000);
</script>
"""


def running():
    names = []
    for d in sorted(HOME.iterdir()) if HOME.exists() else []:
        sock = d / "qmp.sock"
        pid = d / "pid"
        if sock.exists() and pid.exists():
            try:
                os.kill(int(pid.read_text().strip()), 0)
                names.append(d.name)
            except (OSError, ValueError):
                pass
    return names


def qmp(sock_path, command):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(5)
        s.connect(str(sock_path))
        f = s.makefile("rwb")
        f.readline()
        for message in ({"execute": "qmp_capabilities"}, command):
            f.write((json.dumps(message) + "\n").encode())
            f.flush()
            while True:
                reply = json.loads(f.readline())
                if "return" in reply or "error" in reply:
                    break
        return reply


def screenshot(name):
    with LOCKS_GUARD:
        lock = LOCKS.setdefault(name, threading.Lock())
    with lock:
        out = Path(tempfile.gettempdir()) / f"vm-view-{name}.png"
        reply = qmp(HOME / name / "qmp.sock", {"execute": "screendump", "arguments": {"filename": str(out), "format": "png"}})
        if "error" in reply:
            raise RuntimeError(reply["error"].get("desc", "screendump failed"))
        return out.read_bytes()


class Live:
    def __init__(self, name):
        port = (HOME / name / "port").read_text().strip()
        env = {**os.environ, "PHONEOS_HOST": "127.0.0.1", "PHONEOS_PORT": port}
        source = (ROOT / "scripts" / "vm_live.py").read_bytes()
        subprocess.run([SSH, "cat >/tmp/vm_live.py"], input=source, env=env, check=True, timeout=20)
        self.proc = subprocess.Popen([SSH, "sudo -S -p '' python3 -I -u /tmp/vm_live.py"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, env=env)
        self.proc.stdin.write((PASSWORD + "\n").encode())
        self.proc.stdin.flush()
        self.lock = threading.Lock()

    def send(self, lines):
        with self.lock:
            self.proc.stdin.write(("\n".join(lines) + "\n").encode())
            self.proc.stdin.flush()


def live(name):
    with LOCKS_GUARD:
        current = LIVE.get(name)
        if current is None or current.proc.poll() is not None:
            current = LIVE[name] = Live(name)
        return current


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.send(200, "text/html; charset=utf-8", PAGE.encode())
        elif path == "/list":
            self.send(200, "application/json", json.dumps(running()).encode())
        elif path.startswith("/shot/"):
            name = path[len("/shot/"):]
            if name not in running():
                self.send(404, "text/plain", b"not running")
                return
            try:
                self.send(200, "image/png", screenshot(name))
            except Exception as error:
                self.send(503, "text/plain", str(error).encode())
        else:
            self.send(404, "text/plain", b"not found")

    def do_POST(self):
        path = self.path.split("?")[0]
        name = path[len("/input/"):] if path.startswith("/input/") else ""
        body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536)).decode(errors="replace")
        lines = [line.strip() for line in body.splitlines() if EVENT.fullmatch(line.strip())]
        if name not in running():
            self.send(404, "text/plain", b"not running")
            return
        try:
            if lines:
                live(name).send(lines)
            self.send(204, "text/plain", b"")
        except Exception as error:
            LIVE.pop(name, None)
            self.send(503, "text/plain", str(error).encode())


def main():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"vms live at {url}")
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
