import json
import logging
import multiprocessing
import os
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

import cv2
import numpy as np
import tifffile

from . import denoise, dng, merge, superres, upscale

log = logging.getLogger("enhancer")
DENOISE_MODES = ("nind", "darktable", "off")
DENOISE_STYLE = "pretty-denoise"
GUARD_REF_SIDE = 1024
NIND_MAX_MP = float(os.environ.get("NIND_MAX_MP", "8"))
OLD_MERGE_MARGIN = 8
COLOR_CONFIG = Path(os.environ.get("COLOR_CONFIG", Path(__file__).resolve().parent.parent / "config" / "color.json"))


class LowMemory(RuntimeError):
    pass


class OutOfMemory(LowMemory):
    pass


def color_config():
    return json.loads(COLOR_CONFIG.read_text())


def peak_rss_mb():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024)
    except OSError:
        pass
    return None


def in_child(fn, *args):
    try:
        with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
            return pool.submit(fn, *args).result()
    except BrokenProcessPool as e:
        raise OutOfMemory(f"{getattr(fn, '__name__', fn)} child was killed, most likely out of memory") from e


def _pass():
    pass


def read_burst(paths):
    frames = [dng.read_dng(p, trim=False) for p in paths]
    edges = dng.common_dead_edges(frames)
    for f in frames:
        f.cfa = dng.crop(f.cfa, edges)
    first = frames[0]
    for f in frames[1:]:
        if f.cfa.shape != first.cfa.shape or f.pattern != first.pattern:
            raise ValueError("frames in burst differ in size or CFA pattern")
    return frames


def write_merged(out_dng, cfa16, pattern, neutral, first):
    cfg = color_config()
    dng.write_dng(
        out_dng,
        cfa16,
        pattern,
        white=65535,
        black=0,
        neutral=neutral,
        color_matrix=cfg["color_matrix"],
        illuminant=cfg.get("calibration_illuminant", 21),
        orientation=first.orientation,
        make=first.make,
        model=first.model,
        unique_model=cfg.get("unique_camera_model", "photo-enhancer"),
        datetime_original=first.datetime_original,
        extra=first.tags,
    )


def merge_burst(paths, out_dng):
    t0 = time.monotonic()
    frames = read_burst(paths)
    first = frames[0]
    t_read = time.monotonic()
    planes, report = merge.merge(frames)
    del frames
    t_merge = time.monotonic()
    np.clip(planes, 0, 1, out=planes)
    neutral = merge.gray_world(planes, first.pattern)
    write_merged(out_dng, np.rint(merge.join(planes) * 65535).astype(np.uint16), first.pattern, neutral, first)
    report.update(neutral=neutral, read_s=t_read - t0, merge_s=t_merge - t_read, write_s=time.monotonic() - t_merge,
                  datetime_original=first.datetime_original)
    return report


def rewrite_merged(src_dng, out_dng):
    f = dng.read_dng(src_dng, trim=False)
    edges = dng.with_margin(dng.dead_edges(f.cfa, float(f.black.min())), OLD_MERGE_MARGIN)
    f.cfa = dng.crop(f.cfa, edges)
    neutral = list(f.neutral) if f.neutral else merge.gray_world(merge.split(f.cfa.astype(np.float32) / 65535),
                                                                  f.pattern)
    write_merged(out_dng, np.ascontiguousarray(f.cfa), f.pattern, neutral, f)
    return {"size": list(f.cfa.shape), "neutral": neutral, "trimmed": list(edges)}


def superres_burst(paths, scale=2.0, neutral=None):
    t0 = time.monotonic()
    frames = read_burst(paths)
    first = frames[0]
    rgb, report = superres.superres(frames, scale=scale, out_dtype=np.uint16)
    del frames
    if neutral is None:
        means = rgb[::8, ::8].reshape(-1, 3).astype(np.float64).mean(axis=0)
        neutral = tuple(float(np.clip(m / max(means[1], 1e-6), 0.1, 10)) for m in means)
    cfg = color_config()
    meta = dict(neutral=list(neutral), color_matrix=cfg["color_matrix"],
                illuminant=cfg.get("calibration_illuminant", 21),
                unique_model=cfg.get("unique_camera_model", "photo-enhancer"), orientation=first.orientation,
                make=first.make, model=first.model, datetime_original=first.datetime_original, extra=first.tags)
    report.update(neutral=list(neutral), superres_s=time.monotonic() - t0)
    return rgb, meta, report


def tile_grid(h, w, max_mp, overlap):
    for n in range(1, 64):
        if (-(-min(h, w) // n) + overlap) * max(h, w) <= max_mp * 1e6:
            return (n, 1) if w >= h else (1, n)
    return (64, 1) if w >= h else (1, 64)


def _ramp(n):
    return (np.arange(n, dtype=np.float32) + 0.5) / n


ORIENT = {2: lambda a: a[:, ::-1], 3: lambda a: a[::-1, ::-1], 4: lambda a: a[::-1], 5: lambda a: a.transpose(1, 0, 2),
          6: lambda a: a[::-1].transpose(1, 0, 2), 7: lambda a: a[::-1, ::-1].transpose(1, 0, 2),
          8: lambda a: a[:, ::-1].transpose(1, 0, 2)}


def develop_linear(rgb, meta, out_jpg, max_mp=None, overlap=256, quality=92, gate=_pass):
    out_jpg = Path(out_jpg)
    max_mp = max_mp or float(os.environ.get("DT_TILE_MP", "8"))
    h, w = rgb.shape[:2]
    t0 = time.monotonic()
    tmp_dng = out_jpg.with_suffix(".tile.dng")
    tmp_jpg = out_jpg.with_suffix(".tile.jpg")
    if h * w <= max_mp * 1e6:
        try:
            gate()
            dng.write_linear_dng(tmp_dng, rgb, **meta)
            develop(tmp_dng, out_jpg, quality)
        finally:
            tmp_dng.unlink(missing_ok=True)
        return {"tiles": 1, "develop_s": time.monotonic() - t0}
    ny, nx = tile_grid(h, w, max_mp, overlap)
    ys = [int(round(h * i / ny)) // 2 * 2 for i in range(ny + 1)]
    xs = [int(round(w * i / nx)) // 2 * 2 for i in range(nx + 1)]
    half = overlap // 2
    out = np.zeros((h, w, 3), np.uint8)
    meta_segments = b""
    mismatch = []
    try:
        for i in range(ny):
            for j in range(nx):
                y0, y1 = max(ys[i] - half, 0), min(ys[i + 1] + half, h)
                x0, x1 = max(xs[j] - half, 0), min(xs[j + 1] + half, w)
                gate()
                dng.write_linear_dng(tmp_dng, rgb[y0:y1, x0:x1], **{**meta, "orientation": 1})
                develop(tmp_dng, tmp_jpg, 98)
                data = tmp_jpg.read_bytes()
                meta_segments = meta_segments or upscale.metadata_segments(data)
                tile = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if tile is None or tile.shape[:2] != (y1 - y0, x1 - x0):
                    raise RuntimeError(f"darktable tile came back {None if tile is None else tile.shape}, "
                                       f"expected {(y1 - y0, x1 - x0)}")
                wy = np.ones(y1 - y0, np.float32)
                wx = np.ones(x1 - x0, np.float32)
                if i:
                    wy[:overlap] = _ramp(overlap)
                if j:
                    wx[:overlap] = _ramp(overlap)
                region = out[y0:y1, x0:x1]
                seen = (wy[:, None] < 1) | (wx[None, :] < 1)
                if seen.any():
                    diff = np.abs(region.astype(np.int16) - tile.astype(np.int16)).mean(axis=2)
                    mismatch.append(float(diff[seen].mean()))
                wt = (wy[:, None] * wx[None, :])[..., None]
                out[y0:y1, x0:x1] = np.clip(region * (1 - wt) + tile * wt + 0.5, 0, 255).astype(np.uint8)
                del tile, region, wt
    finally:
        tmp_dng.unlink(missing_ok=True)
        tmp_jpg.unlink(missing_ok=True)
    out = ORIENT.get(int(meta.get("orientation") or 1), lambda a: a)(out)
    ok, enc = cv2.imencode(".jpg", np.ascontiguousarray(out), upscale.jpeg_params(quality))
    if not ok:
        raise RuntimeError("JPEG encode failed")
    data = upscale.with_metadata(enc.tobytes(), meta_segments)
    tmp = Path(str(out_jpg) + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, out_jpg)
    return {"tiles": ny * nx, "grid": [ny, nx], "overlap_mismatch_mean_8bit": mismatch,
            "develop_s": time.monotonic() - t0}


def darktable(in_path, out_path, style="pretty", quality=92, max_side=None, timeout=1800):
    out_path = Path(out_path)
    template = os.environ.get("DT_CONFIG_TEMPLATE", "/opt/dtconfig")
    tmp_out = out_path.with_name(out_path.stem + ".tmp" + out_path.suffix)
    with tempfile.TemporaryDirectory(prefix="dtcfg-") as cfg, tempfile.TemporaryFile() as output:
        shutil.copytree(template, cfg, dirs_exist_ok=True)
        cmd = [os.environ.get("DARKTABLE_CLI", "darktable-cli"), str(in_path), str(tmp_out), "--style", style]
        if max_side:
            cmd += ["--width", str(max_side), "--height", str(max_side), "--hq", "false"]
        cmd += [
            "--core", "--configdir", cfg, "--library", ":memory:", "--disable-opencl",
            "--conf", "plugins/darkroom/workflow=scene-referred (AgX)",
            "--conf", f"plugins/imageio/format/jpeg/quality={quality}",
            "--conf", "plugins/imageio/format/tiff/bpp=16",
            "--conf", "plugins/imageio/format/tiff/compress=0",
            "--conf", "write_sidecar_files=never",
            "--conf", f"resource_default={os.environ.get('DT_MEMORY_PERMILLE', '200')} 8 128 700",
        ]
        t0 = time.monotonic()
        proc = subprocess.Popen(cmd, stdout=output, stderr=subprocess.STDOUT)
        timed_out = threading.Event()
        timer = threading.Timer(timeout, lambda: (timed_out.set(), proc.kill()))
        timer.start()
        try:
            _, status, usage = os.wait4(proc.pid, 0)
        finally:
            timer.cancel()
        proc.returncode = os.waitstatus_to_exitcode(status)
        if proc.returncode == -9 and not timed_out.is_set():
            tmp_out.unlink(missing_ok=True)
            raise OutOfMemory(f"darktable-cli was killed (-9) after {round(usage.ru_maxrss / 1024)} MB, "
                              "most likely out of memory")
        if proc.returncode != 0 or not tmp_out.exists():
            tmp_out.unlink(missing_ok=True)
            output.seek(0)
            raise RuntimeError(f"darktable-cli failed ({proc.returncode}): {output.read()[-2000:].decode(errors='replace')}")
        os.replace(tmp_out, out_path)
        return {"s": round(time.monotonic() - t0, 2), "rss_mb": round(usage.ru_maxrss / 1024)}


def develop(in_dng, out_jpg, quality=92, style="pretty"):
    return darktable(in_dng, out_jpg, style=style, quality=quality)["s"]


def megapixels(path):
    with tifffile.TiffFile(path) as tif:
        page = dng._cfa_page(tif)
        return page.shape[0] * page.shape[1] / 1e6


def to16(rgb):
    return np.rint(np.clip(rgb, 0, 1) * 65535).astype(np.uint16)


def _rawnind_job(merged_dng, linear_dng):
    f = dng.read_dng(merged_dng)
    neutral = list(f.neutral or (1.0, 1.0, 1.0))
    rgb, report = denoise.rawnind(f.cfa, f.pattern, neutral)
    cfg = color_config()
    dng.write_linear_dng(linear_dng, to16(rgb), neutral=neutral, color_matrix=cfg["color_matrix"],
                         illuminant=cfg.get("calibration_illuminant", 21),
                         unique_model=cfg.get("unique_camera_model", "photo-enhancer"), orientation=f.orientation,
                         make=f.make, model=f.model, datetime_original=f.datetime_original)
    report["peak_rss_mb"] = peak_rss_mb()
    return report


def _nind_job(dev16_tif, ref_jpg, out_jpg, quality=92):
    img = cv2.imread(str(dev16_tif), cv2.IMREAD_UNCHANGED | cv2.IMREAD_IGNORE_ORIENTATION)
    if img is None or img.ndim != 3 or img.dtype != np.uint16:
        raise RuntimeError(f"darktable 16-bit TIFF unreadable: {None if img is None else (img.shape, img.dtype)}")
    rgb = img[..., 2::-1].astype(np.float32) / 65535
    del img
    den, report = denoise.nind(rgb, os.environ.get("DENOISE_DEVICE", "auto"))
    del rgb
    out8 = np.clip(den[..., ::-1] * 255 + 0.5, 0, 255).astype(np.uint8)
    del den
    ref_bytes = Path(ref_jpg).read_bytes()
    ref = cv2.imdecode(np.frombuffer(ref_bytes, np.uint8), cv2.IMREAD_COLOR)
    report["guard"] = denoise.color_guard(out8, ref)
    ok, enc = cv2.imencode(".jpg", out8, upscale.jpeg_params(quality))
    if not ok:
        raise RuntimeError("JPEG encode failed")
    Path(out_jpg).write_bytes(upscale.with_metadata(enc.tobytes(), upscale.metadata_segments(ref_bytes)))
    report["size"] = list(out8.shape[:2])
    report["peak_rss_mb"] = peak_rss_mb()
    return report


def develop_nind(merged_dng, out_jpg, gate=_pass):
    out_jpg = Path(out_jpg)
    ref, linear, dev16, result = (out_jpg.with_name(out_jpg.stem + suffix)
                                  for suffix in (".ref.jpg", ".linear.dng", ".dev16.tif", ".nind.jpg"))
    report = {}
    try:
        gate()
        report["reference"] = darktable(merged_dng, ref, max_side=GUARD_REF_SIDE)
        gate()
        report["rawnind"] = in_child(_rawnind_job, str(merged_dng), str(linear))
        gate()
        report["develop16"] = darktable(linear, dev16)
        linear.unlink()
        gate()
        report["nind"] = in_child(_nind_job, str(dev16), str(ref), str(result))
        report["guard"] = report["nind"].pop("guard")
        if report["guard"]["ok"]:
            os.replace(result, out_jpg)
    finally:
        for p in (ref, linear, dev16, result):
            p.unlink(missing_ok=True)
    return report


def develop_enhanced(merged_dng, out_jpg, mode="nind", gate=_pass):
    if mode not in DENOISE_MODES:
        raise ValueError(f"unknown DENOISE {mode!r}; use one of {', '.join(DENOISE_MODES)}")
    t0 = time.monotonic()
    report = {"requested": mode, "path": mode}
    if mode == "nind" and (mp := megapixels(merged_dng)) > NIND_MAX_MP:
        report["fallback"] = f"{mp:.1f} MP is above NIND_MAX_MP={NIND_MAX_MP:g}"
        log.info("%s: %s; using the darktable denoise", Path(merged_dng).name, report["fallback"])
        report["path"] = "darktable"
    if report["path"] == "nind":
        for attempt in (1, 2):
            try:
                report.update(develop_nind(merged_dng, out_jpg, gate))
                if report["guard"]["ok"]:
                    report.pop("fallback", None)
                    report["total_s"] = round(time.monotonic() - t0, 2)
                    return report
                report["fallback"] = "colour guard: " + report["guard"]["why"]
                break
            except OutOfMemory as e:
                log.warning("nind denoise of %s ran out of memory (attempt %d): %s", Path(merged_dng).name,
                            attempt, e)
                report["fallback"] = f"OutOfMemory: {e}"[:500]
                report["oom_attempts"] = attempt
                gate()
            except LowMemory:
                raise
            except Exception as e:
                log.exception("nind denoise of %s failed; falling back to darktable", Path(merged_dng).name)
                report["fallback"] = f"{type(e).__name__}: {e}"[:500]
                break
        report["path"] = "darktable"
    if report["path"] == "darktable":
        gate()
        try:
            report["develop"] = darktable(merged_dng, out_jpg, style=DENOISE_STYLE)
            report["total_s"] = round(time.monotonic() - t0, 2)
            return report
        except LowMemory:
            raise
        except Exception as e:
            log.exception("darktable denoise of %s failed; developing without denoise", Path(merged_dng).name)
            report["fallback"] = "; ".join(x for x in (report.get("fallback"), f"{type(e).__name__}: {e}"[:500]) if x)
            report["path"] = "off"
        gate()
    report["develop"] = darktable(merged_dng, out_jpg)
    report["total_s"] = round(time.monotonic() - t0, 2)
    return report


def enhance(paths, work_dir, name, gate=_pass, denoise_mode="nind"):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dng = work_dir / f"{name}-merged.dng"
    out_jpg = work_dir / f"{name}-enhanced.jpg"
    report = merge_burst(paths, out_dng)
    gate()
    t0 = time.monotonic()
    report["denoise"] = develop_enhanced(out_dng, out_jpg, denoise_mode, gate)
    report["develop_s"] = time.monotonic() - t0
    log.info("enhanced %s via %s: %s", name, report["denoise"]["path"],
             {k: v for k, v in report.items() if k != "sharpness"})
    return out_jpg, out_dng, report


def _superres_job(paths, scale, neutral, npy):
    rgb, meta, report = superres_burst(paths, scale, neutral)
    np.save(npy, rgb)
    report["compute_peak_rss_mb"] = peak_rss_mb()
    return meta, report


def _upscale_job(src, dst, factor):
    report = upscale.upscale_file(src, dst, factor)
    report["compute_peak_rss_mb"] = peak_rss_mb()
    return report


def make_superres(paths, work_dir, name, scale=2.0, neutral=None, gate=_pass):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = work_dir / f"{name}-superres.jpg"
    npy = work_dir / f"{name}-superres.npy"
    try:
        meta, report = in_child(_superres_job, [str(p) for p in paths], scale, neutral, str(npy))
        rgb = np.load(npy, mmap_mode="r")
        report.update(develop_linear(rgb, meta, out_jpg, gate=gate))
        del rgb
    finally:
        npy.unlink(missing_ok=True)
    log.info("superres %s: %s", name, report)
    return out_jpg, report


def make_upscaled(enhanced_jpg, work_dir, name, factor=2.0):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = work_dir / f"{name}-upscaled.jpg"
    report = in_child(_upscale_job, str(enhanced_jpg), str(out_jpg), factor)
    log.info("upscaled %s: %s", name, report)
    return out_jpg, report
