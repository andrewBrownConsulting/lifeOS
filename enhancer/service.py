import fcntl
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from . import pipeline
from .immich import Immich, ImmichError, sha1_b64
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
    lone_settle_seconds: int = 21600
    cluster_seconds: int = 5
    min_free_mb: int = 4000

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
            lone_settle_seconds=int(os.environ.get("LONE_SETTLE_SECONDS", "21600")),
            min_free_mb=int(os.environ.get("MIN_FREE_MB", "4000")),
        )


@dataclass
class Burst:
    key: str
    assets: list

    @property
    def ids(self):
        return [a["id"] for a in self.assets]


class LowMemory(RuntimeError):
    pass


def mem_available_mb():
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        return None
    return None


def _parse_time(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _frame_no(asset):
    m = re.search(r"(\d+)", asset["originalFileName"])
    return int(m.group(1)) if m else 0


class Service:
    def __init__(self, cfg, client=None, now=None, mem_available=mem_available_mb):
        self.cfg = cfg
        self.mem_available = mem_available
        self.client = client or Immich(cfg.url, cfg.api_key)
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        self.state = State(cfg.data_dir / "state.sqlite")
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.rx = re.compile(cfg.frame_pattern, re.I)

    def _is_frame(self, a):
        if a.get("isTrashed") or not self.rx.match(a.get("originalFileName", "")):
            return False
        if not self.cfg.model_match:
            return True
        exif = a.get("exifInfo") or {}
        cam = f"{exif.get('make') or ''} {exif.get('model') or ''}".strip()
        return bool(cam) and self.cfg.model_match.lower() in cam.lower()

    def _settled(self, members, settle):
        newest = max(_parse_time(m.get("createdAt") or m["fileCreatedAt"]) for m in members)
        return (self.now() - newest).total_seconds() >= settle

    def _clusters(self, assets):
        out = []
        for a in sorted(assets, key=lambda x: _parse_time(x["fileCreatedAt"])):
            t = _parse_time(a["fileCreatedAt"])
            if out and (t - out[-1][1]).total_seconds() <= self.cfg.cluster_seconds:
                out[-1][0].append(a)
                out[-1][1] = t
            else:
                out.append([[a], t])
        return [c[0] for c in out]

    def discover(self):
        body = {"originalFileName": self.cfg.name_hint, "type": "IMAGE", "withStacked": True, "withExif": True,
                "size": 250, "order": "asc"}
        seen, bursts, lone = set(), [], []
        for hit in self.client.search(body):
            if hit["id"] in seen or not self._is_frame(hit):
                continue
            seen.add(hit["id"])
            a = self.client.asset(hit["id"])
            stack = a.get("stack")
            if not stack:
                lone.append(a)
                continue
            members = self.client.stack(stack["id"])["assets"]
            seen.update(m["id"] for m in members)
            key = f"stack:{stack['id']}"
            if not self.state.due(key, self.cfg.dry_run):
                continue
            if not members or not all(self._is_frame(m) for m in members):
                log.info("skip %s: not a pure burst", key)
                continue
            if self._settled(members, self.cfg.settle_seconds):
                bursts.append(Burst(key, sorted(members, key=_frame_no)))
        for group in self._clusters(lone):
            if len(group) != 1 or _frame_no(group[0]) != 1:
                log.info("waiting for stack: %d unstacked frames from %s", len(group), group[0]["fileCreatedAt"])
                continue
            key = f"asset:{group[0]['id']}"
            if self.state.due(key, self.cfg.dry_run) and self._settled(group, self.cfg.lone_settle_seconds):
                bursts.append(Burst(key, group))
        return bursts

    def _confirmed(self, ref):
        if not ref or not ref.get("id"):
            return False
        try:
            info = self.client.asset(ref["id"])
        except ImmichError:
            return False
        return not info.get("isTrashed") and info.get("checksum") == ref.get("checksum")

    def _upload(self, key, kind, path, created, outputs):
        checksum = sha1_b64(path)
        resp = self.client.upload(path, created)
        ref = {"id": resp.get("id"), "checksum": checksum}
        if not self._confirmed(ref):
            raise RuntimeError(f"upload of {path.name} not confirmed (no id, checksum mismatch or trashed)")
        outputs[kind] = ref
        self.state.set(key, "uploading", outputs={kind: ref}, retry_after=0)
        return ref["id"]

    def _enhance(self, burst, work, name, outputs):
        files = outputs.get("files") or {}
        if files and all(Path(files[k]).exists() for k in ("jpeg", "dng")):
            return Path(files["jpeg"]), Path(files["dng"]), outputs.get("report") or {}
        free = self.mem_available()
        if free is not None and free < self.cfg.min_free_mb:
            raise LowMemory(f"only {free} MB available, need {self.cfg.min_free_mb} MB")
        paths = []
        for i, a in enumerate(burst.assets, 1):
            dest = work / f"frame-{i:02d}.dng"
            if not (dest.exists() and a.get("checksum") and sha1_b64(dest) == a["checksum"]):
                self.client.download(a["id"], dest)
            if a.get("checksum") and sha1_b64(dest) != a["checksum"]:
                raise RuntimeError(f"download checksum mismatch for {a['id']}")
            paths.append(dest)
        jpg, merged, report = pipeline.enhance(paths, work / "out", name)
        report = {k: report[k] for k in ("frames", "reference", "neutral", "merge_s", "develop_s") if k in report}
        outputs["files"] = {"jpeg": str(jpg), "dng": str(merged)}
        outputs["report"] = report
        self.state.set(burst.key, "developed", burst.ids, outputs={"files": outputs["files"], "report": report},
                       retry_after=0)
        return jpg, merged, report

    def _stack(self, jpg_id, dng_id):
        current = self.client.asset(jpg_id).get("stack")
        if current and current.get("primaryAssetId") == jpg_id:
            stack = self.client.stack(current["id"])
        else:
            stack = self.client.create_stack([jpg_id, dng_id])
        ids = {x["id"] for x in stack.get("assets", [])}
        if stack.get("primaryAssetId") != jpg_id or not {jpg_id, dng_id} <= ids:
            raise RuntimeError(f"stack not confirmed: {stack}")
        return stack["id"]

    def _check_trash_is_soft(self):
        if self.client.server_features().get("trash") is not True:
            raise RuntimeError("Immich trash feature is off; deleting would be permanent, refusing")
        days = self.client.server_config().get("trashDays") or 0
        if days <= 0:
            raise RuntimeError("Immich trashDays is 0; refusing to delete originals")

    def _work_dir(self, key):
        return self.cfg.data_dir / "work" / re.sub(r"[^A-Za-z0-9_.-]", "_", key)

    def process(self, burst):
        work = self._work_dir(burst.key)
        work.mkdir(parents=True, exist_ok=True)
        primary = burst.assets[0]
        created = primary["fileCreatedAt"]
        name = "PhoneOS-" + _parse_time(primary.get("localDateTime") or created).strftime("%Y%m%d-%H%M%S")
        outputs = dict((self.state.get(burst.key) or {}).get("outputs") or {})
        try:
            if self.cfg.dry_run:
                jpg, _, _ = self._enhance(burst, work, name, outputs)
                keep = self.cfg.data_dir / "dry-run" / name
                keep.mkdir(parents=True, exist_ok=True)
                shutil.copy2(jpg, keep / jpg.name)
                self.state.set(burst.key, "dry-run", burst.ids,
                               outputs={"preview": str(keep / jpg.name), "files": {}})
                shutil.rmtree(work, ignore_errors=True)
                log.info("DRY_RUN %s: kept %s, Immich untouched", burst.key, keep / jpg.name)
                return "dry-run"
            have = {k: self._confirmed(outputs.get(k)) for k in ("jpeg", "dng")}
            if not all(have.values()):
                jpg, merged, _ = self._enhance(burst, work, name, outputs)
                if not have["jpeg"]:
                    self._upload(burst.key, "jpeg", jpg, created, outputs)
                if not have["dng"]:
                    self._upload(burst.key, "dng", merged, created, outputs)
            jpg_id, dng_id = outputs["jpeg"]["id"], outputs["dng"]["id"]
            stack_id = self._stack(jpg_id, dng_id)
            self._check_trash_is_soft()
            self.state.set(burst.key, "trashing", burst.ids, outputs={"stack": stack_id}, retry_after=0)
            self.client.trash(burst.ids)
            self.state.set(burst.key, "done", burst.ids)
            shutil.rmtree(work, ignore_errors=True)
            log.info("done %s -> jpeg %s, dng %s; %d frames trashed", burst.key, jpg_id, dng_id, len(burst.ids))
            return "done"
        except LowMemory as e:
            log.warning("burst %s deferred: %s", burst.key, e)
            return "low-memory"
        except Exception as e:
            log.exception("burst %s failed; keeping everything", burst.key)
            self.state.set(burst.key, "failed", burst.ids, error=str(e)[:1000])
            return "failed"

    def _finish_trashed(self):
        for key in self.state.with_status("trashing"):
            frames = self.state.get(key)["frames"]
            try:
                gone = all(self._frame_gone(i) for i in frames)
            except Exception:
                log.exception("could not check frames of %s", key)
                continue
            if gone:
                self.state.set(key, "done")
                shutil.rmtree(self._work_dir(key), ignore_errors=True)
                log.info("done %s (frames were already trashed)", key)

    def _frame_gone(self, asset_id):
        try:
            return bool(self.client.asset(asset_id).get("isTrashed"))
        except ImmichError as e:
            if "-> 404" in str(e) or "-> 400" in str(e):
                return True
            raise

    def run_once(self):
        lock = open(self.cfg.data_dir / "enhancer.lock", "w")
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                log.info("another run in progress; skipping")
                return {}
            self._finish_trashed()
            results = {}
            for burst in self.discover():
                results[burst.key] = self.process(burst)
                if results[burst.key] == "low-memory":
                    break
            return results
        finally:
            lock.close()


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
