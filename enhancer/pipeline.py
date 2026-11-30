import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

from . import dng, merge

log = logging.getLogger("enhancer")
COLOR_CONFIG = Path(os.environ.get("COLOR_CONFIG", Path(__file__).resolve().parent.parent / "config" / "color.json"))


def color_config():
    return json.loads(COLOR_CONFIG.read_text())


def merge_burst(paths, out_dng):
    t0 = time.monotonic()
    frames = [dng.read_dng(p) for p in paths]
    first = frames[0]
    for f in frames[1:]:
        if f.cfa.shape != first.cfa.shape or f.pattern != first.pattern:
            raise ValueError("frames in burst differ in size or CFA pattern")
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


def enhance(paths, work_dir, name):
    work_dir = Path(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    out_dng = work_dir / f"{name}-merged.dng"
    out_jpg = work_dir / f"{name}-enhanced.jpg"
    report = merge_burst(paths, out_dng)
    report["develop_s"] = develop(out_dng, out_jpg)
    log.info("enhanced %s: %s", name, {k: v for k, v in report.items() if k != "sharpness"})
    return out_jpg, out_dng, report
