import json
import logging
import multiprocessing
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import dng, merge, superres, upscale

log = logging.getLogger("enhancer")
COLOR_CONFIG = Path(os.environ.get("COLOR_CONFIG", Path(__file__).resolve().parent.parent / "config" / "color.json"))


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
    with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
        return pool.submit(fn, *args).result()


def _pass():
    pass


def read_burst(paths):
    frames = [dng.read_dng(p) for p in paths]
    first = frames[0]
    for f in frames[1:]:
        if f.cfa.shape != first.cfa.shape or f.pattern != first.pattern:
            raise ValueError("frames in burst differ in size or CFA pattern")
    return frames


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
    cfg = color_config()
    dng.write_dng(
        out_dng,
        np.rint(merge.join(planes) * 65535).astype(np.uint16),
        first.pattern,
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
    report.update(neutral=neutral, read_s=t_read - t0, merge_s=t_merge - t_read, write_s=time.monotonic() - t_merge,
                  datetime_original=first.datetime_original)
    return report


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


def develop(in_dng, out_jpg, quality=92, style="pretty"):
    template = os.environ.get("DT_CONFIG_TEMPLATE", "/opt/dtconfig")
    with tempfile.TemporaryDirectory(prefix="dtcfg-") as cfg:
        shutil.copytree(template, cfg, dirs_exist_ok=True)
        tmp_out = str(Path(out_jpg).with_suffix(".tmp.jpg"))
        cmd = [
            os.environ.get("DARKTABLE_CLI", "darktable-cli"), str(in_dng), tmp_out,
            "--style", style,
            "--core", "--configdir", cfg, "--library", ":memory:", "--disable-opencl",
            "--conf", "plugins/darkroom/workflow=scene-referred (AgX)",
            "--conf", f"plugins/imageio/format/jpeg/quality={quality}",
            "--conf", "write_sidecar_files=never",
            "--conf", f"resource_default={os.environ.get('DT_MEMORY_PERMILLE', '200')} 8 128 700",
        ]
        t0 = time.monotonic()
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if res.returncode != 0 or not Path(tmp_out).exists():
            raise RuntimeError(f"darktable-cli failed ({res.returncode}): {res.stderr[-2000:] or res.stdout[-2000:]}")
        os.replace(tmp_out, out_jpg)
        return time.monotonic() - t0


def enhance(paths, work_dir, name, gate=_pass):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dng = work_dir / f"{name}-merged.dng"
    out_jpg = work_dir / f"{name}-enhanced.jpg"
    report = merge_burst(paths, out_dng)
    gate()
    report["develop_s"] = develop(out_dng, out_jpg)
    log.info("enhanced %s: %s", name, {k: v for k, v in report.items() if k != "sharpness"})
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
