import fcntl
import logging
import os
import re
import shutil
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import pipeline
from .immich import Immich, ImmichError, sha1_b64
from .pipeline import LowMemory
from .state import State

log = logging.getLogger("enhancer")


STACK_ORDER = ("jpeg", "superres", "upscaled", "dng")
REPROCESSED = ("jpeg", "upscaled")
REPROCESS_VERSION = "2"


def _flag(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _denoise_mode(raw):
    mode = (raw or "nind").strip().lower()
    if mode not in pipeline.DENOISE_MODES:
        log.error("unknown DENOISE=%r; using nind (choices: %s)", raw, ", ".join(pipeline.DENOISE_MODES))
        return "nind"
    return mode


@dataclass
class Config:
    url: str
    api_key: str
    data_dir: Path
    dry_run: bool = False
    settle_seconds: int = 30
    quiet_seconds: float = 45
    fallback_scan_seconds: float = 3600
    reconnect_max_seconds: float = 300
    low_memory_retry_seconds: int = 300
    frame_pattern: str = r"(?:^|[-_])frame-\d+\.dng$"
    name_hint: str = "frame-"
    model_match: str = "OnePlus 6"
    lone_settle_seconds: int = 21600
    cluster_seconds: int = 5
    min_free_mb: int = 4000
    delete_frames: str = "permanent"
    output_superres: bool = True
    output_upscaled: bool = True
    sr_scale: float = 2.0
    extra_max_attempts: int = 3
    extra_retry_seconds: int = 1800
    denoise: str = "nind"
    lock_busy_retry_seconds: int = 60

    @classmethod
    def from_env(cls):
        return cls(
            url=os.environ.get("IMMICH_URL", "http://192.168.1.158:2283"),
            api_key=os.environ.get("IMMICH_API_KEY", "").strip(),
            data_dir=Path(os.environ.get("DATA_DIR", "/data")),
            dry_run=os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes"),
            settle_seconds=int(os.environ.get("SETTLE_SECONDS", "30")),
            quiet_seconds=float(os.environ.get("QUIET_SECONDS", "45")),
            fallback_scan_seconds=float(os.environ.get("FALLBACK_SCAN_SECONDS", "3600")),
            reconnect_max_seconds=float(os.environ.get("RECONNECT_MAX_SECONDS", "300")),
            frame_pattern=os.environ.get("FRAME_PATTERN", r"(?:^|[-_])frame-\d+\.dng$"),
            name_hint=os.environ.get("FRAME_NAME_HINT", "frame-"),
            model_match=os.environ.get("MODEL_MATCH", "OnePlus 6"),
            lone_settle_seconds=int(os.environ.get("LONE_SETTLE_SECONDS", "21600")),
            delete_frames=os.environ.get("DELETE_FRAMES", "permanent").strip().lower(),
            min_free_mb=int(os.environ.get("MIN_FREE_MB", "4000")),
            output_superres=_flag("OUTPUT_SUPERRES", True),
            output_upscaled=_flag("OUTPUT_UPSCALED", True),
            sr_scale=float(os.environ.get("SR_SCALE", "2")),
            extra_max_attempts=int(os.environ.get("EXTRA_MAX_ATTEMPTS", "3")),
            extra_retry_seconds=int(os.environ.get("EXTRA_RETRY_SECONDS", "1800")),
            denoise=_denoise_mode(os.environ.get("DENOISE")),
        )

    @property
    def extras(self):
        return [k for k, on in (("superres", self.output_superres), ("upscaled", self.output_upscaled)) if on]


@dataclass
class Burst:
    key: str
    assets: list

    @property
    def ids(self):
        return [a["id"] for a in self.assets]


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
    m = re.search(r"frame-(\d+)", asset["originalFileName"], re.I)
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
        self.next_wake = None
        self.waiting = False

    def _camera_matches(self, a):
        if not self.cfg.model_match:
            return True
        exif = a.get("exifInfo") or {}
        cam = f"{exif.get('make') or ''} {exif.get('model') or ''}".strip()
        return bool(cam) and self.cfg.model_match.lower() in cam.lower()

    def _is_frame(self, a):
        if a.get("isTrashed") or not self.rx.search(a.get("originalFileName", "")):
            return False
        return self._camera_matches(a)

    def may_be_frame(self, a):
        if not isinstance(a, dict) or not self.rx.search(a.get("originalFileName") or ""):
            return False
        exif = a.get("exifInfo") or {}
        return not (exif.get("make") or exif.get("model")) or self._camera_matches(a)

    def _wake_at(self, when):
        if self.next_wake is None or when < self.next_wake:
            self.next_wake = when

    def _settled(self, members, settle):
        newest = max(_parse_time(m.get("createdAt") or m["fileCreatedAt"]) for m in members)
        if (self.now() - newest).total_seconds() >= settle:
            return True
        self._wake_at(newest + timedelta(seconds=settle))
        return False

    def _retry_wake(self, key):
        row = self.state.get(key)
        if row and row["status"] not in ("done", "dry-run"):
            self._wake_at(datetime.fromtimestamp(row["next_try"], timezone.utc))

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
        self.next_wake, self.waiting = None, False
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
                self._retry_wake(key)
                continue
            if not members or not all(self._is_frame(m) for m in members):
                log.info("skip %s: not a pure burst", key)
                continue
            if self._settled(members, self.cfg.settle_seconds):
                bursts.append(Burst(key, sorted(members, key=_frame_no)))
        self.waiting = bool(lone)
        for group in self._clusters(lone):
            if len(group) != 1 or _frame_no(group[0]) != 1:
                log.info("waiting for stack: %d unstacked frames from %s", len(group), group[0]["fileCreatedAt"])
                continue
            key = f"asset:{group[0]['id']}"
            if not self.state.due(key, self.cfg.dry_run):
                self._retry_wake(key)
            elif self._settled(group, self.cfg.lone_settle_seconds):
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

    def _check_memory(self):
        free = self.mem_available()
        if free is not None and free < self.cfg.min_free_mb:
            raise LowMemory(f"only {free} MB available, need {self.cfg.min_free_mb} MB")

    def _download_frames(self, burst, work):
        paths = []
        for i, a in enumerate(burst.assets, 1):
            dest = work / f"frame-{i:02d}.dng"
            if not (dest.exists() and a.get("checksum") and sha1_b64(dest) == a["checksum"]):
                self.client.download(a["id"], dest)
            if a.get("checksum") and sha1_b64(dest) != a["checksum"]:
                raise RuntimeError(f"download checksum mismatch for {a['id']}")
            paths.append(dest)
        return paths

    def _enhance(self, burst, work, name, outputs):
        files = outputs.get("files") or {}
        if all(files.get(k) and Path(files[k]).exists() for k in ("jpeg", "dng")):
            return Path(files["jpeg"]), Path(files["dng"]), outputs.get("report") or {}
        self._check_memory()
        paths = self._download_frames(burst, work)
        jpg, merged, report = pipeline.enhance(paths, work / "out", name, gate=self._check_memory,
                                               denoise_mode=self.cfg.denoise)
        report = {k: report[k] for k in ("frames", "reference", "neutral", "merge_s", "develop_s", "denoise")
                  if k in report}
        outputs["files"] = {**files, "jpeg": str(jpg), "dng": str(merged)}
        outputs["report"] = report
        outputs["name"] = name
        self.state.set(burst.key, "developed", burst.ids,
                       outputs={"files": outputs["files"], "report": report, "name": name}, retry_after=0)
        return jpg, merged, report

    def _enhanced_jpeg(self, work, name, outputs):
        path = Path((outputs.get("files") or {}).get("jpeg") or work / "out" / f"{name}-enhanced.jpg")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            self.client.download(outputs["jpeg"]["id"], path)
        if sha1_b64(path) != outputs["jpeg"]["checksum"]:
            raise RuntimeError("enhanced JPEG on disk does not match the uploaded one")
        return path

    def _make_extra(self, kind, burst, work, name, outputs):
        files = outputs.get("files") or {}
        if files.get(kind) and Path(files[kind]).exists():
            return Path(files[kind])
        self._check_memory()
        if kind == "superres":
            neutral = (outputs.get("report") or {}).get("neutral")
            path, report = pipeline.make_superres(self._download_frames(burst, work), work / "out", name,
                                                  self.cfg.sr_scale, neutral, gate=self._check_memory)
        else:
            path, report = pipeline.make_upscaled(self._enhanced_jpeg(work, name, outputs), work / "out", name)
        outputs["files"] = {**files, kind: str(path)}
        outputs.setdefault("reports", {})[kind] = report
        self.state.set(burst.key, "extras", outputs={"files": outputs["files"], "reports": outputs["reports"]},
                       retry_after=0)
        return path

    def _extras(self, burst, work, name, created, outputs, dry_run=False):
        tries = outputs.setdefault("extras", {})
        made, pending = [], []
        for kind in self.cfg.extras:
            if not dry_run and self._confirmed(outputs.get(kind)):
                continue
            info = tries.setdefault(kind, {"attempts": 0})
            if info["attempts"] >= self.cfg.extra_max_attempts:
                continue
            info["attempts"] += 1
            self.state.set(burst.key, "extras", outputs={"extras": tries}, retry_after=0)
            try:
                path = self._make_extra(kind, burst, work, name, outputs)
                if not dry_run:
                    self._upload(burst.key, kind, path, created, outputs)
                info.pop("error", None)
                made.append(kind)
            except LowMemory:
                info["attempts"] -= 1
                self.state.set(burst.key, "extras", outputs={"extras": tries}, retry_after=0)
                raise
            except Exception as e:
                log.exception("%s output of %s failed (attempt %d of %d)", kind, burst.key, info["attempts"],
                              self.cfg.extra_max_attempts)
                info["error"] = str(e)[:500]
                if info["attempts"] < self.cfg.extra_max_attempts:
                    pending.append(kind)
            self.state.set(burst.key, "extras", outputs={"extras": tries}, retry_after=0)
        return made, pending

    def _stack(self, ids, absorb=()):
        current = self.client.asset(ids[0]).get("stack")
        if current and current.get("primaryAssetId") == ids[0]:
            stack = self.client.stack(current["id"])
            if set(ids) <= {x["id"] for x in stack.get("assets", [])}:
                return stack["id"]
        stack = self.client.create_stack(ids + [a for a in absorb if a not in ids])
        have = {x["id"] for x in stack.get("assets", [])}
        if stack.get("primaryAssetId") != ids[0] or not set(ids) <= have:
            raise RuntimeError(f"stack not confirmed: {stack}")
        return stack["id"]

    def _stack_outputs(self, burst, outputs):
        ids = [outputs[k]["id"] for k in STACK_ORDER if k in ("jpeg", "dng") or self._confirmed(outputs.get(k))]
        stack_id = self._stack(ids)
        self.state.set(burst.key, "stacked", burst.ids, outputs={"stack": stack_id}, retry_after=0)
        return stack_id

    def _check_trash_is_soft(self):
        if self.client.server_features().get("trash") is not True:
            raise RuntimeError("Immich trash feature is off; deleting would be permanent, refusing")
        days = self.client.server_config().get("trashDays") or 0
        if days <= 0:
            raise RuntimeError("Immich trashDays is 0; refusing to delete originals")

    def _remove_frames(self, ids, outputs):
        if self.cfg.delete_frames == "keep":
            return "kept"
        if self.cfg.delete_frames == "trash":
            self._check_trash_is_soft()
            self.client.trash(ids)
            return "trashed"
        if self.cfg.delete_frames != "permanent":
            raise RuntimeError(f"unknown DELETE_FRAMES {self.cfg.delete_frames!r}; refusing to delete")
        if not all(self._confirmed(outputs.get(k)) for k in ("jpeg", "dng")):
            raise RuntimeError("outputs no longer confirmed in Immich; refusing to delete frames")
        self.client.delete_permanently(ids)
        return "deleted"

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
                return self._dry_run(burst, work, name, created, outputs)
            have = {k: self._confirmed(outputs.get(k)) for k in ("jpeg", "dng")}
            if not all(have.values()):
                jpg, merged, _ = self._enhance(burst, work, name, outputs)
                if not have["jpeg"]:
                    self._upload(burst.key, "jpeg", jpg, created, outputs)
                if not have["dng"]:
                    self._upload(burst.key, "dng", merged, created, outputs)
            stack_id = self._stack_outputs(burst, outputs)
            made, pending = self._extras(burst, work, name, created, outputs)
            if made:
                stack_id = self._stack_outputs(burst, outputs)
            missing = [k for k in self.cfg.extras if not self._confirmed(outputs.get(k))]
            if pending:
                self.state.set(burst.key, "partial", burst.ids, outputs={"missing": missing},
                               error="; ".join(f"{k}: {outputs['extras'][k].get('error')}" for k in pending),
                               retry_after=self.cfg.extra_retry_seconds)
                log.warning("burst %s shipped without %s; will retry", burst.key, ", ".join(pending))
                return "partial"
            self.state.set(burst.key, "trashing", burst.ids, outputs={"stack": stack_id, "missing": missing},
                           retry_after=0)
            how = self._remove_frames(burst.ids, outputs)
            self.state.set(burst.key, "done", burst.ids)
            shutil.rmtree(work, ignore_errors=True)
            shipped = [k for k in STACK_ORDER if k in ("jpeg", "dng") or k in self.cfg.extras and k not in missing]
            log.info("done %s -> stack %s %s%s; %d frames %s", burst.key, stack_id, shipped,
                     f", missing {missing}" if missing else "", len(burst.ids), how)
            return "done"
        except LowMemory as e:
            log.warning("burst %s deferred: %s", burst.key, e)
            return "low-memory"
        except Exception as e:
            log.exception("burst %s failed; keeping everything", burst.key)
            self.state.set(burst.key, "failed", burst.ids, error=str(e)[:1000])
            return "failed"

    def _dry_run(self, burst, work, name, created, outputs):
        jpg, _, _ = self._enhance(burst, work, name, outputs)
        outputs["jpeg"] = {"id": None, "checksum": sha1_b64(jpg)}
        self._extras(burst, work, name, created, outputs, dry_run=True)
        keep = self.cfg.data_dir / "dry-run" / name
        keep.mkdir(parents=True, exist_ok=True)
        previews = []
        for kind in ("jpeg", *self.cfg.extras):
            src = (outputs.get("files") or {}).get(kind)
            if src and Path(src).exists():
                shutil.copy2(src, keep / Path(src).name)
                previews.append(str(keep / Path(src).name))
        self.state.set(burst.key, "dry-run", burst.ids, outputs={"preview": previews, "files": {}, "extras": {}})
        shutil.rmtree(work, ignore_errors=True)
        log.info("DRY_RUN %s: kept %s, Immich untouched", burst.key, previews)
        return "dry-run"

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
                log.info("done %s (frames were already removed)", key)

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
                log.info("another run in progress; checking again in %ss", self.cfg.lock_busy_retry_seconds)
                self.next_wake = self.now() + timedelta(seconds=self.cfg.lock_busy_retry_seconds)
                return {}
            self._finish_trashed()
            results = {}
            for burst in self.discover():
                results[burst.key] = self.process(burst)
                if results[burst.key] in ("failed", "partial"):
                    self._retry_wake(burst.key)
                if results[burst.key] == "low-memory":
                    self._wake_at(self.now() + timedelta(seconds=self.cfg.low_memory_retry_seconds))
                    break
            return results
        finally:
            lock.close()

    def _live_asset(self, asset_id):
        try:
            info = self.client.asset(asset_id)
        except ImmichError as e:
            if "-> 404" in str(e) or "-> 400" in str(e):
                return None
            raise
        return None if info.get("isTrashed") else info

    def reprocess_candidates(self, names=(), since=None):
        out = []
        for key in self.state.with_status("done"):
            outputs = self.state.get(key)["outputs"]
            if not (outputs.get("jpeg") and outputs.get("dng")):
                continue
            dng_asset = self._live_asset(outputs["dng"]["id"])
            if not dng_asset or dng_asset.get("checksum") != outputs["dng"]["checksum"]:
                log.warning("skip %s: merged DNG is gone or changed in Immich", key)
                continue
            name = outputs.get("name") or re.sub(r"-merged\.dng$", "", dng_asset["originalFileName"], flags=re.I)
            created = dng_asset["fileCreatedAt"]
            if names and name not in names:
                continue
            if since and _parse_time(created) < since:
                continue
            out.append((key, name, created))
        return sorted(out, key=lambda c: c[2])

    def reprocess(self, names=(), since=None, force=False):
        results = {}
        for key, name, created in self.reprocess_candidates(names, since):
            with open(self.cfg.data_dir / "enhancer.lock", "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    results[name] = self._reprocess(key, name, created, force)
                except LowMemory as e:
                    log.warning("reprocess of %s deferred: %s", name, e)
                    results[name] = "low-memory"
                    break
                except Exception as e:
                    log.exception("reprocess of %s failed; old outputs kept", name)
                    results[name] = f"failed: {e}"[:300]
        return results

    def _save_reprocess(self, key, rp):
        self.state.set(key, "done", outputs={"reprocess": rp}, retry_after=0)

    def _reprocess(self, key, name, created, force=False):
        row = self.state.get(key)
        outputs = row["outputs"]
        version = f"{REPROCESS_VERSION}:{self.cfg.denoise}"
        rp = outputs.get("reprocess") or {}
        if not rp or rp.get("done"):
            made_by = (rp.get("report") if rp else (outputs.get("report") or {}).get("denoise")) or {}
            if not force and (rp.get("version") == version or made_by.get("path") == self.cfg.denoise):
                return "already"
            rp = {"version": version, "old": {k: outputs[k] for k in REPROCESSED if outputs.get(k)},
                  "new": {}, "files": {}}
            self._save_reprocess(key, rp)
        work = self._work_dir(key) / "reprocess"
        kinds = ["jpeg"] + (["upscaled"] if self.cfg.output_upscaled else [])
        self._reprocess_files(key, name, outputs, row["frames"], rp, work, kinds)
        if self.cfg.dry_run:
            keep = self.cfg.data_dir / "dry-run" / "reprocess" / name
            keep.mkdir(parents=True, exist_ok=True)
            for kind in kinds:
                shutil.copy2(rp["files"][kind], keep / Path(rp["files"][kind]).name)
            log.info("DRY_RUN reprocess %s via %s: kept %s, Immich untouched", name,
                     rp.get("report", {}).get("path"), keep)
            return "dry-run"
        self._check_trash_is_soft()
        for kind in kinds:
            if not self._confirmed(rp["new"].get(kind)):
                path = Path(rp["files"][kind])
                resp = self.client.upload(path, created)
                ref = {"id": resp.get("id"), "checksum": sha1_b64(path)}
                if not self._confirmed(ref):
                    raise RuntimeError(f"upload of {path.name} not confirmed")
                rp["new"][kind] = ref
                self._save_reprocess(key, rp)
        superres = outputs.get("superres") if self._confirmed(outputs.get("superres")) else None
        ids = [rp["new"]["jpeg"]["id"]] + ([superres["id"]] if superres else [])
        ids += [rp["new"]["upscaled"]["id"]] if "upscaled" in kinds else []
        ids.append(outputs["dng"]["id"])
        old_ids = [rp["old"][k]["id"] for k in REPROCESSED if k in rp["old"]]
        old_ids += self._stacked_outputs(outputs["dng"]["id"], name)
        absorb = [i for i in dict.fromkeys(old_ids) if i not in ids and self._live_asset(i)]
        rp["stack"] = self._stack(ids, absorb)
        self._save_reprocess(key, rp)
        doomed = [i for i in absorb if self._is_old_output(i, name)]
        if doomed:
            self.client.trash(doomed)
        rp["trashed"] = doomed
        rp["done"] = True
        self.state.set(key, "done", outputs={"reprocess": rp, "stack": rp["stack"], "name": name,
                                             **{k: rp["new"].get(k) for k in REPROCESSED}}, retry_after=0)
        shutil.rmtree(work, ignore_errors=True)
        log.info("reprocessed %s via %s: new %s on top of stack %s, trashed %d old outputs", name,
                 rp.get("report", {}).get("path"), ", ".join(kinds), rp["stack"], len(doomed))
        return rp.get("report", {}).get("path") or "done"

    def _stacked_outputs(self, member_id, name):
        stack = (self._live_asset(member_id) or {}).get("stack")
        if not stack:
            return []
        wanted = (f"{name}-enhanced.jpg", f"{name}-upscaled.jpg")
        return [a["id"] for a in self.client.stack(stack["id"]).get("assets", [])
                if a.get("originalFileName") in wanted and not a.get("isTrashed")]

    def _is_old_output(self, asset_id, name):
        info = self._live_asset(asset_id)
        fname = (info or {}).get("originalFileName") or ""
        return fname in (f"{name}-enhanced.jpg", f"{name}-upscaled.jpg")

    def _reprocess_files(self, key, name, outputs, frames, rp, work, kinds):
        files = rp["files"]
        missing = [k for k in kinds if not (files.get(k) and Path(files[k]).exists())]
        if not missing or all(self._confirmed(rp["new"].get(k)) for k in missing):
            return
        out = work / "out"
        out.mkdir(parents=True, exist_ok=True)
        jpg = Path(files["jpeg"]) if files.get("jpeg") else None
        if not (jpg and jpg.exists()):
            if self._confirmed(rp["new"].get("jpeg")):
                jpg = out / f"{name}-enhanced.jpg"
                self.client.download(rp["new"]["jpeg"]["id"], jpg)
                if sha1_b64(jpg) != rp["new"]["jpeg"]["checksum"]:
                    raise RuntimeError("uploaded enhanced JPEG does not match its checksum")
            else:
                jpg = self._reprocess_enhanced(name, outputs, frames, rp, work, out)
            files["jpeg"] = str(jpg)
            self._save_reprocess(key, rp)
        if "upscaled" in kinds and not (files.get("upscaled") and Path(files["upscaled"]).exists()) \
                and not self._confirmed(rp["new"].get("upscaled")):
            self._check_memory()
            path, report = pipeline.make_upscaled(jpg, out, name)
            files["upscaled"] = str(path)
            rp.setdefault("reports", {})["upscaled"] = report
            self._save_reprocess(key, rp)

    def _live_frames(self, frame_ids):
        infos = [self._live_asset(i) for i in frame_ids]
        if len(infos) < 2 or not all(i and i.get("checksum") for i in infos):
            return None
        return infos

    def _reprocess_enhanced(self, name, outputs, frames, rp, work, out):
        self._check_memory()
        merged = work / f"{name}-source.dng"
        live = self._live_frames(frames)
        if live:
            report = pipeline.merge_burst(self._download_frames(Burst(name, live), work), merged)
            rp["source"] = {"from": "frames", "frames": len(live), "neutral": report["neutral"]}
            for p in work.glob("frame-*.dng"):
                p.unlink()
        else:
            src = work / f"{name}-merged.dng"
            if not (src.exists() and sha1_b64(src) == outputs["dng"]["checksum"]):
                self.client.download(outputs["dng"]["id"], src)
            if sha1_b64(src) != outputs["dng"]["checksum"]:
                raise RuntimeError("downloaded merged DNG does not match its checksum")
            rp["source"] = {"from": "dng", **pipeline.rewrite_merged(src, merged)}
            src.unlink()
        self._check_memory()
        jpg = out / f"{name}-enhanced.jpg"
        rp["report"] = pipeline.develop_enhanced(merged, jpg, self.cfg.denoise, gate=self._check_memory)
        merged.unlink(missing_ok=True)
        return jpg


def serve(cfg):
    from .listener import Listener

    while not cfg.api_key:
        log.info("waiting for IMMICH_API_KEY")
        threading.Event().wait(60)
        cfg = Config.from_env()
    Listener(Service(cfg), cfg).run()
