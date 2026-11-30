import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import pipeline
from .immich import Immich, sha1_b64
from .state import State

log = logging.getLogger("enhancer")


@dataclass
class Config:
    url: str
    api_key: str
    data_dir: Path
    poll_seconds: int = 300
    dry_run: bool = False
    settle_seconds: int = 600
    frame_pattern: str = r"^frame-\d+\.dng$"
    name_hint: str = "frame-"
    model_match: str = "OnePlus 6"

    @classmethod
    def from_env(cls):
        return cls(
            url=os.environ.get("IMMICH_URL", "http://192.168.1.158:2283"),
            api_key=os.environ.get("IMMICH_API_KEY", "").strip(),
            data_dir=Path(os.environ.get("DATA_DIR", "/data")),
            poll_seconds=int(os.environ.get("POLL_SECONDS", "300")),
            dry_run=os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes"),
            settle_seconds=int(os.environ.get("SETTLE_SECONDS", "600")),
            frame_pattern=os.environ.get("FRAME_PATTERN", r"^frame-\d+\.dng$"),
            name_hint=os.environ.get("FRAME_NAME_HINT", "frame-"),
            model_match=os.environ.get("MODEL_MATCH", "OnePlus 6"),
        )


@dataclass
class Burst:
    key: str
    assets: list

    @property
    def ids(self):
        return [a["id"] for a in self.assets]


def _parse_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _frame_no(asset):
    m = re.search(r"(\d+)", asset["originalFileName"])
    return int(m.group(1)) if m else 0


class Service:
    def __init__(self, cfg, client=None, now=None):
        self.cfg = cfg
        self.client = client or Immich(cfg.url, cfg.api_key)
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.state = State(cfg.data_dir / "state.sqlite")
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.rx = re.compile(cfg.frame_pattern, re.I)

    def _is_frame(self, a):
        if a.get("isTrashed") or not self.rx.match(a.get("originalFileName", "")):
            return False
        exif = a.get("exifInfo") or {}
        cam = f"{exif.get('make') or ''} {exif.get('model') or ''}".strip()
        return not cam or not self.cfg.model_match or self.cfg.model_match.lower() in cam.lower()

    def discover(self):
        body = {"originalFileName": self.cfg.name_hint, "type": "IMAGE", "withStacked": True, "withExif": True,
                "size": 250, "order": "asc"}
        seen, bursts = set(), []
        for a in self.client.search(body):
            if not self._is_frame(a):
                continue
            stack = a.get("stack")
            key = f"stack:{stack['id']}" if stack else f"asset:{a['id']}"
            if key in seen:
                continue
            seen.add(key)
            if not self.state.due(key):
                continue
            members = self.client.stack(stack["id"])["assets"] if stack else [a]
            if not members or not all(self._is_frame(m) for m in members):
                log.info("skip %s: not a pure burst", key)
                continue
            newest = max(_parse_time(m.get("createdAt") or m["fileCreatedAt"]) for m in members)
            if (self.now() - newest).total_seconds() < self.cfg.settle_seconds:
                continue
            bursts.append(Burst(key, sorted(members, key=_frame_no)))
        return bursts

    def _confirm(self, resp, path):
        asset_id = resp.get("id")
        if not asset_id:
            raise RuntimeError(f"upload of {path.name} returned no id")
        info = self.client.asset(asset_id)
        if info.get("isTrashed") or info.get("checksum") != sha1_b64(path):
            raise RuntimeError(f"upload of {path.name} not confirmed (checksum mismatch or trashed)")
        return asset_id

    def process(self, burst):
        work = self.cfg.data_dir / "work" / re.sub(r"[^A-Za-z0-9_.-]", "_", burst.key)
        work.mkdir(parents=True, exist_ok=True)
        primary = burst.assets[0]
        created = primary["fileCreatedAt"]
        name = "PhoneOS-" + _parse_time(primary.get("localDateTime") or created).strftime("%Y%m%d-%H%M%S")
        try:
            paths = []
            for i, a in enumerate(burst.assets, 1):
                dest = work / f"frame-{i:02d}.dng"
                if not (dest.exists() and a.get("checksum") and sha1_b64(dest) == a["checksum"]):
                    self.client.download(a["id"], dest)
                if a.get("checksum") and sha1_b64(dest) != a["checksum"]:
                    raise RuntimeError(f"download checksum mismatch for {a['id']}")
                paths.append(dest)
            jpg, merged, report = pipeline.enhance(paths, work / "out", name)
            if self.cfg.dry_run:
                keep = self.cfg.data_dir / "dry-run" / name
                keep.mkdir(parents=True, exist_ok=True)
                shutil.copy2(jpg, keep / jpg.name)
                self.state.set(burst.key, "dry-run", burst.ids, outputs={"preview": str(keep / jpg.name)})
                shutil.rmtree(work, ignore_errors=True)
                log.info("DRY_RUN %s: kept %s, Immich untouched", burst.key, keep / jpg.name)
                return "dry-run"
            jpg_id = self._confirm(self.client.upload(jpg, created), jpg)
            dng_id = self._confirm(self.client.upload(merged, created), merged)
            self.state.set(burst.key, "uploaded", burst.ids, outputs={"jpeg": jpg_id, "dng": dng_id}, retry_after=0)
            stack = self.client.create_stack([jpg_id, dng_id])
            stack_ids = {x["id"] for x in stack.get("assets", [])}
            if stack.get("primaryAssetId") != jpg_id or not {jpg_id, dng_id} <= stack_ids:
                raise RuntimeError(f"stack not confirmed: {stack}")
            trash_days = self.client.server_config().get("trashDays", 0)
            if not trash_days or trash_days <= 0:
                raise RuntimeError("Immich trash is disabled; refusing to delete originals")
            self.client.trash(burst.ids)
            self.state.set(burst.key, "done", burst.ids, outputs={"stack": stack.get("id"), "report": {
                k: report[k] for k in ("frames", "reference", "neutral", "merge_s", "develop_s") if k in report}})
            shutil.rmtree(work, ignore_errors=True)
            log.info("done %s -> jpeg %s, dng %s; %d frames trashed", burst.key, jpg_id, dng_id, len(burst.ids))
            return "done"
        except Exception as e:
            log.exception("burst %s failed; keeping everything", burst.key)
            self.state.set(burst.key, "failed", burst.ids, error=str(e)[:1000])
            return "failed"

    def run_once(self):
        results = {}
        for burst in self.discover():
            results[burst.key] = self.process(burst)
        return results


def serve(cfg):
    while not cfg.api_key:
        log.info("waiting for IMMICH_API_KEY")
        time.sleep(max(cfg.poll_seconds, 60))
        cfg = Config.from_env()
    svc = Service(cfg)
    while True:
        try:
            res = svc.run_once()
            if res:
                log.info("poll results: %s", res)
        except Exception:
            log.exception("poll failed")
        time.sleep(cfg.poll_seconds)
