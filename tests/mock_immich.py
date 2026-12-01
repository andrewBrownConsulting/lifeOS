import asyncio
import base64
import email
import email.policy
import hashlib
import json
import re
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import socketio
import uvicorn


class MockImmich:
    def __init__(self):
        self.assets = {}
        self.blobs = {}
        self.stacks = {}
        self.events = []
        self.fail_upload = False
        self.fail_upload_names = set()
        self.fail_stack = 0
        self.trash_days = 30
        self.trash_enabled = True
        self.deleted = set()
        self.refuse_socket = False
        self.lock = threading.Lock()
        self.sio = None
        self.uv = None

    def emit(self, event, *data):
        if self.sio:
            asyncio.run_coroutine_threadsafe(self.sio.emit(event, data[0] if len(data) == 1 else data or None,
                                                           room="user"), self.loop).result(5)

    def kick(self):
        async def go():
            for sid in list(self.sio.manager.get_participants("/", "user")):
                await self.sio.disconnect(sid[0])
        asyncio.run_coroutine_threadsafe(go(), self.loop).result(5)

    def connected(self):
        return len(list(self.sio.manager.get_participants("/", "user"))) if self.sio else 0

    def upload_event(self, aid):
        self.emit("on_upload_success", {k: v for k, v in self.assets[aid].items() if k != "stack"})

    def add_asset(self, path, created_at, stack_id=None, created=None, exif=None):
        data = open(path, "rb").read()
        aid = str(uuid.uuid4())
        self.blobs[aid] = data
        self.assets[aid] = {
            "id": aid, "type": "IMAGE", "originalFileName": path.name, "originalMimeType": "image/x-adobe-dng",
            "fileCreatedAt": created_at, "localDateTime": created_at, "createdAt": created or created_at,
            "isTrashed": False, "checksum": base64.b64encode(hashlib.sha1(data).digest()).decode(),
            "exifInfo": exif if exif is not None else {"make": "OnePlus", "model": "OnePlus 6 IMX371"}, "stack": None,
        }
        return aid

    def make_stack(self, ids, emit=True):
        sid = str(uuid.uuid4())
        members = list(ids)
        for old in [k for k, v in self.stacks.items() if v["primaryAssetId"] in ids]:
            members += [a for a in self.stacks.pop(old)["assetIds"] if a not in members]
        for v in self.stacks.values():
            v["assetIds"] = [a for a in v["assetIds"] if a not in members]
        self.stacks[sid] = {"id": sid, "primaryAssetId": ids[0], "assetIds": members}
        for a in members:
            self.assets[a]["stack"] = {"id": sid, "primaryAssetId": ids[0], "assetCount": len(members)}
        if emit:
            self.emit("on_asset_stack_update")
        return sid

    def stack_dto(self, sid):
        s = self.stacks[sid]
        return {"id": sid, "primaryAssetId": s["primaryAssetId"],
                "assets": [self.assets[a] for a in s["assetIds"] if not self.assets[a]["isTrashed"]]}

    def names(self):
        return [e[0] for e in self.events]

    def start(self):
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=None, raw=None, ctype="application/json"):
                payload = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def _body(self):
                n = int(self.headers.get("Content-Length", 0))
                return self.rfile.read(n) if n else b""

            def do_GET(self):
                if self.headers.get("x-api-key") != "test-key":
                    return self._send(401, {"message": "unauthorized"})
                p = self.path.split("?")[0]
                if p == "/api/server/features":
                    return self._send(200, {"trash": mock.trash_enabled, "search": True})
                if p == "/api/server/config":
                    return self._send(200, {"trashDays": mock.trash_days})
                if m := re.fullmatch(r"/api/stacks/([\w-]+)", p):
                    return self._send(200, mock.stack_dto(m.group(1)))
                if m := re.fullmatch(r"/api/assets/([\w-]+)/original", p):
                    mock.events.append(("download", m.group(1)))
                    return self._send(200, raw=mock.blobs[m.group(1)], ctype="application/octet-stream")
                if m := re.fullmatch(r"/api/assets/([\w-]+)", p):
                    if m.group(1) not in mock.assets or m.group(1) in mock.deleted:
                        return self._send(404, {"message": "not found"})
                    return self._send(200, mock.assets[m.group(1)])
                return self._send(404, {"message": "not found"})

            def do_POST(self):
                if self.headers.get("x-api-key") != "test-key":
                    return self._send(401, {"message": "unauthorized"})
                body = self._body()
                if self.path == "/api/search/metadata":
                    q = json.loads(body)
                    hint = (q.get("originalFileName") or "").lower()
                    items = [a for a in mock.assets.values() if not a["isTrashed"] and hint in a["originalFileName"].lower()]
                    size, page = q.get("size", 250), q.get("page", 1)
                    chunk = [{**a, "stack": None} for a in items[(page - 1) * size: page * size]]
                    nxt = str(page + 1) if page * size < len(items) else None
                    return self._send(200, {"albums": {"items": []}, "assets": {
                        "total": len(items), "count": len(chunk), "items": chunk, "facets": [], "nextPage": nxt}})
                if self.path == "/api/assets":
                    msg = email.message_from_bytes(
                        b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + body,
                        policy=email.policy.default)
                    fields, data, fname = {}, None, None
                    for part in msg.iter_parts():
                        name = part.get_param("name", header="content-disposition")
                        if name == "assetData":
                            data, fname = part.get_payload(decode=True), part.get_filename()
                        else:
                            fields[name] = part.get_content()
                    if mock.fail_upload or fname in mock.fail_upload_names:
                        mock.events.append(("upload-failed", fname))
                        return self._send(500, {"message": "boom"})
                    if not data or "fileCreatedAt" not in fields or "fileModifiedAt" not in fields:
                        return self._send(400, {"message": "bad upload"})
                    digest = hashlib.sha1(data).digest()
                    if self.headers.get("x-immich-checksum") != digest.hex():
                        return self._send(400, {"message": "checksum header mismatch"})
                    checksum = base64.b64encode(digest).decode()
                    for a in mock.assets.values():
                        if a["checksum"] == checksum:
                            mock.events.append(("upload-duplicate", fname, a["id"]))
                            return self._send(200, {"id": a["id"], "status": "duplicate"})
                    aid = str(uuid.uuid4())
                    mock.blobs[aid] = data
                    mock.assets[aid] = {"id": aid, "type": "IMAGE", "originalFileName": fname,
                                        "fileCreatedAt": fields["fileCreatedAt"], "createdAt": fields["fileCreatedAt"],
                                        "isTrashed": False, "checksum": checksum, "stack": None, "exifInfo": {}}
                    mock.events.append(("upload", fname, aid, fields["fileCreatedAt"]))
                    mock.upload_event(aid)
                    return self._send(201, {"id": aid, "status": "created"})
                if self.path == "/api/stacks":
                    ids = json.loads(body)["assetIds"]
                    if mock.fail_stack:
                        mock.fail_stack -= 1
                        mock.events.append(("stack-failed", ids))
                        return self._send(500, {"message": "boom"})
                    sid = mock.make_stack(ids)
                    mock.events.append(("stack", ids))
                    return self._send(201, mock.stack_dto(sid))
                return self._send(404, {"message": "not found"})

            def do_DELETE(self):
                if self.headers.get("x-api-key") != "test-key":
                    return self._send(401, {"message": "unauthorized"})
                body = json.loads(self._body() or b"{}")
                if self.path == "/api/assets":
                    mock.events.append(("trash", list(body["ids"]), body.get("force")))
                    if body.get("force") or mock.trash_days <= 0 or not mock.trash_enabled:
                        mock.events.append(("PERMANENT-DELETE", list(body["ids"])))
                    for a in body["ids"]:
                        mock.assets[a]["isTrashed"] = True
                        if body.get("force"):
                            mock.deleted.add(a)
                    mock.emit("on_asset_trash", list(body["ids"]))
                    return self._send(204)
                return self._send(404, {"message": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        return self

    def start_socket(self):
        mock = self
        sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*", always_connect=True)

        @sio.event
        async def connect(sid, environ, auth=None):
            if mock.refuse_socket or environ.get("HTTP_X_API_KEY") != "test-key":
                await sio.emit("error", "unauthorized", to=sid)
                await sio.disconnect(sid)
                return
            await sio.enter_room(sid, "user")
            await sio.emit("on_server_version", {"major": 3, "minor": 4, "patch": 2}, to=sid)

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.socket_url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        app = socketio.ASGIApp(sio, socketio_path="/api/socket.io")
        self.uv = uvicorn.Server(uvicorn.Config(app, log_level="warning", ws="websockets", lifespan="off"))
        self.loop = asyncio.new_event_loop()
        self.uv_thread = threading.Thread(target=self.loop.run_until_complete, args=(self.uv.serve(sockets=[sock]),),
                                          daemon=True)
        self.uv_thread.start()
        while not self.uv.started:
            time.sleep(0.02)
        self.sio = self.server_sio = sio
        return self

    def stop(self):
        self.server.shutdown()
        if self.uv:
            asyncio.run_coroutine_threadsafe(self.server_sio.shutdown(), self.loop).result(10)
            self.uv.should_exit = True
            self.uv_thread.join(10)
