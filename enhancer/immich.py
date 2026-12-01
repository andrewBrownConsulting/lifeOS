import base64
import hashlib
import mimetypes
from pathlib import Path

import requests


def sha1_b64(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode()


def sha1_hex(path):
    return base64.b64decode(sha1_b64(path)).hex()


class ImmichError(RuntimeError):
    pass


class Immich:
    def __init__(self, url, api_key, timeout=120):
        self.base = url.rstrip("/") + "/api"
        self.s = requests.Session()
        self.s.headers.update({"x-api-key": api_key, "Accept": "application/json"})
        self.timeout = timeout

    def _req(self, method, path, **kw):
        r = self.s.request(method, self.base + path, timeout=self.timeout, **kw)
        if r.status_code >= 400:
            raise ImmichError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
        return r

    def server_features(self):
        return self._req("GET", "/server/features").json()

    def server_config(self):
        return self._req("GET", "/server/config").json()

    def search(self, body):
        page = 1
        while page:
            data = self._req("POST", "/search/metadata", json={**body, "page": page}).json()["assets"]
            yield from data["items"]
            page = int(data["nextPage"]) if data.get("nextPage") else None

    def stack(self, stack_id):
        return self._req("GET", f"/stacks/{stack_id}").json()

    def asset(self, asset_id):
        return self._req("GET", f"/assets/{asset_id}").json()

    def download(self, asset_id, dest):
        tmp = Path(str(dest) + ".part")
        with self._req("GET", f"/assets/{asset_id}/original", stream=True) as r, open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        tmp.replace(dest)
        return dest

    def upload(self, path, created_at, filename=None):
        path = Path(path)
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        checksum = sha1_hex(path)
        with open(path, "rb") as f:
            r = self._req(
                "POST", "/assets",
                headers={"x-immich-checksum": checksum},
                data={"fileCreatedAt": created_at, "fileModifiedAt": created_at, "filename": filename or path.name},
                files={"assetData": (filename or path.name, f, mime)},
            )
        return r.json()

    def create_stack(self, asset_ids):
        return self._req("POST", "/stacks", json={"assetIds": asset_ids}).json()

    def trash(self, asset_ids):
        self._req("DELETE", "/assets", json={"ids": asset_ids, "force": False})

    def delete_permanently(self, asset_ids):
        self._req("DELETE", "/assets", json={"ids": asset_ids, "force": True})
