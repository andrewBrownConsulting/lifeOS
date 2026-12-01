import json
import os
from pathlib import Path

import cv2
import numpy as np

from enhancer import dng, merge

OP6 = os.environ.get("OP6_DNG", "/test-input/op6.dng")
BLACK, WHITE = 64, 1023
SHOT_GAIN, READ_SD = 1.5, 4.0


def truth_planes(crop=None):
    src = dng.read_dng(OP6)
    norm = np.clip(src.normalised(), 0, 1)
    if src.pattern != "RGGB":
        raise ValueError(f"expected RGGB test raw, got {src.pattern}")
    if crop:
        h, w = crop
        y0 = (norm.shape[0] - h) // 4 * 2
        x0 = (norm.shape[1] - w) // 4 * 2
        norm = norm[y0:y0 + h, x0:x0 + w]
    return merge.split(norm), src


def transform(shape, dx, dy, angle):
    h, w = shape
    m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
    m[:, 2] += (dx, dy)
    return m


def warp_planes(planes, m):
    h, w = planes.shape[1:]
    return np.stack([cv2.warpAffine(p, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT) for p in planes])


def make_burst(out_dir, n=8, seed=7, crop=None, orientation=1, max_shift=5.0, max_angle=0.12):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    planes, src = truth_planes(crop)
    motions = [(0.0, 0.0, 0.0)] + [
        (float(rng.uniform(-max_shift, max_shift)), float(rng.uniform(-max_shift, max_shift)),
         float(rng.uniform(-max_angle, max_angle)))
        for _ in range(n - 1)
    ]
    paths = []
    for i, (dx, dy, ang) in enumerate(motions, 1):
        clean = np.clip(warp_planes(planes, transform(planes.shape[1:], dx, dy, ang)), 0, 1)
        s = clean * (WHITE - BLACK)
        noisy = s + rng.standard_normal(s.shape, dtype=np.float32) * np.sqrt(SHOT_GAIN * s + READ_SD ** 2)
        cfa = np.clip(np.rint(merge.join(noisy) + BLACK), 0, WHITE).astype(np.uint16)
        p = out_dir / f"frame-{i:02d}.dng"
        dng.write_dng(p, cfa, "RGGB", white=WHITE, black=BLACK, orientation=orientation, make="OnePlus",
                      model="OnePlus 6 IMX371", unique_model="OnePlus 6 IMX371",
                      datetime_original="2026:11:30 12:00:00")
        paths.append(p)
        del clean, s, noisy, cfa
    (out_dir / "motions.json").write_text(json.dumps({"motions": motions, "crop": crop}))
    return paths


def clean_for(out_dir, index, crop=None):
    meta = json.loads((Path(out_dir) / "motions.json").read_text())
    planes, _ = truth_planes(crop or meta["crop"])
    dx, dy, ang = meta["motions"][index]
    return np.clip(warp_planes(planes, transform(planes.shape[1:], dx, dy, ang)), 0, 1)


def truth_rgb(crop=None):
    planes, _ = truth_planes(crop)
    return np.ascontiguousarray(np.stack([planes[0], (planes[1] + planes[2]) / 2, planes[3]], -1))


def mosaic(rgb, pattern="RGGB"):
    out = np.empty(rgb.shape[:2], np.float32)
    for k, c in enumerate(pattern):
        out[k // 2::2, k % 2::2] = rgb[k // 2::2, k % 2::2, "RGB".index(c)]
    return out


def warp_rgb(rgb, motion):
    dx, dy, ang = motion
    h, w = rgb.shape[:2]
    return np.clip(cv2.warpAffine(rgb, transform((h, w), dx, dy, ang), (w, h), flags=cv2.INTER_LANCZOS4,
                                  borderMode=cv2.BORDER_REFLECT), 0, 1)


def make_lowres_burst(out_dir, truth, n=8, seed=11, max_shift=6.0, max_angle=0.15, factor=2):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    h, w = truth.shape[:2]
    lh, lw = h // factor // 2 * 2, w // factor // 2 * 2
    motions = [(0.0, 0.0, 0.0)] + [
        (float(rng.uniform(-max_shift, max_shift)), float(rng.uniform(-max_shift, max_shift)),
         float(rng.uniform(-max_angle, max_angle)))
        for _ in range(n - 1)
    ]
    paths = []
    for i, motion in enumerate(motions, 1):
        lr = cv2.resize(warp_rgb(truth, motion)[:lh * factor, :lw * factor], (lw, lh), interpolation=cv2.INTER_AREA)
        s = mosaic(lr) * (WHITE - BLACK)
        sd = np.sqrt(SHOT_GAIN * np.clip(s, 0, None) + READ_SD ** 2)
        noisy = s + rng.standard_normal(s.shape, dtype=np.float32) * sd
        cfa = np.clip(np.rint(noisy + BLACK), 0, WHITE).astype(np.uint16)
        p = out_dir / f"frame-{i:02d}.dng"
        dng.write_dng(p, cfa, "RGGB", white=WHITE, black=BLACK, make="OnePlus", model="OnePlus 6 IMX371",
                      unique_model="OnePlus 6 IMX371", datetime_original="2026:11:30 12:00:00")
        paths.append(p)
    (out_dir / "motions.json").write_text(json.dumps({"motions": motions, "factor": factor, "lr": [lh, lw]}))
    return paths


def lowres_truth(out_dir, truth, index):
    meta = json.loads((Path(out_dir) / "motions.json").read_text())
    lh, lw = meta["lr"]
    f = meta["factor"]
    return warp_rgb(truth, meta["motions"][index])[:lh * f, :lw * f]
