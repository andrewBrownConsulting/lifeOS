#!/usr/bin/env python3
import http.server
import json
import os
import socket
import sys
import tempfile
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("VM_HOME", ROOT / "out" / "vm"))
PORT = int(os.environ.get("VM_VIEW_PORT", "8799"))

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
img { height: min(78vh, 760px); aspect-ratio: 1080 / 2280; border-radius: 18px; border: 2px solid #2a2a33; background: #000; }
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
function tick(name, img) {
  const next = new Image();
  next.onload = () => { img.src = next.src; setTimeout(() => tick(name, img), 250); };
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
    fig.append(img, cap);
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


def main():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"vms live at {url}")
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
