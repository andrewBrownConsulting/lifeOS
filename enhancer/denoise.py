import os
import time
from pathlib import Path

import cv2
import numpy as np

from . import merge

MODEL_DIR = Path(os.environ.get("MODEL_DIR", Path(__file__).resolve().parent.parent / "models"))
RAWNIND = {"file": "rawdenoise-nind-bayer.onnx", "tile": 512, "overlap": 32, "scale": 2, "out": 3}
NIND = {"file": "denoise-nind.onnx", "tile": 768, "overlap": 64, "scale": 1, "out": 3}
GUARD = {"side": 512, "p95_de": 10.0, "blue_db": 8.0, "blue_chroma_loss": 0.30, "blue_min_px": 200}


class NotFinite(RuntimeError):
    pass


def compile_model(spec, device="CPU"):
    import openvino as ov

    core = ov.Core()
    core.set_property({"CACHE_DIR": os.environ.get("OV_CACHE_DIR", "/tmp/ov-cache")})
    model = core.read_model(str(MODEL_DIR / spec["file"]))
    device = device.upper()
    if device == "AUTO":
        device = "GPU" if "GPU" in core.available_devices else "CPU"
    if device == "GPU":
        try:
            return core.compile_model(model, "GPU", {"INFERENCE_PRECISION_HINT": "f16"}), "GPU"
        except RuntimeError:
            device = "CPU"
    return core.compile_model(model, "CPU", {"INFERENCE_PRECISION_HINT": "f32", "INFERENCE_NUM_THREADS": "4"}), "CPU"


def origins(extent, tile, step):
    out, p = [], 0
    while p + tile < extent:
        out.append(p)
        p += step
    out.append(max(0, extent - tile))
    return out


def _pad(x, before, after):
    widths = ((0, 0), before, after)
    small = any(b >= x.shape[i + 1] or a >= x.shape[i + 1] for i, (b, a) in enumerate((before, after)))
    return np.pad(x, widths, mode="symmetric" if small else "reflect")


def run_tiled(infer, x, tile, overlap, scale=1, c_out=None):
    c, h0, w0 = x.shape
    x = _pad(x, (overlap, overlap), (overlap, overlap))
    x = np.pad(x, ((0, 0), (0, max(0, tile - x.shape[1])), (0, max(0, tile - x.shape[2]))), mode="edge")
    _, h, w = x.shape
    out = np.zeros((c_out or c, h * scale, w * scale), np.float32)
    step = tile - 2 * overlap
    ys, xs = origins(h, tile, step), origins(w, tile, step)
    for ty in ys:
        for tx in xs:
            y = infer(np.ascontiguousarray(x[None, :, ty:ty + tile, tx:tx + tile], dtype=np.float32))
            cy = 0 if ty == 0 else overlap * scale
            cx = 0 if tx == 0 else overlap * scale
            ey = tile * scale if ty + tile >= h else (tile - overlap) * scale
            ex = tile * scale if tx + tile >= w else (tile - overlap) * scale
            out[:, ty * scale + cy:ty * scale + ey, tx * scale + cx:tx * scale + ex] = y[:, cy:ey, cx:ex]
    o = overlap * scale
    return out[:, o:o + h0 * scale, o:o + w0 * scale], len(ys) * len(xs)


def _infer(compiled):
    req = compiled.create_infer_request()
    return lambda batch: req.infer({0: batch})[0][0]


def demosaic_ref(cfa16):
    return cv2.cvtColor(cfa16, cv2.COLOR_BayerBG2RGB_EA).astype(np.float32) / 65535


def fit_color(ref_rgb, out_rgb):
    a = cv2.resize(ref_rgb, None, fx=1 / 16, fy=1 / 16, interpolation=cv2.INTER_AREA).reshape(-1, 3)
    b = cv2.resize(out_rgb, None, fx=1 / 16, fy=1 / 16, interpolation=cv2.INTER_AREA).reshape(-1, 3)
    ok = (a.max(axis=1) < 0.9) & (a.min(axis=1) > 0.001)
    if ok.sum() < 12:
        return np.eye(3, dtype=np.float32)
    m, *_ = np.linalg.lstsq(b[ok], a[ok], rcond=None)
    return m.astype(np.float32)


def rawnind(cfa16, pattern, neutral, infer=None):
    if pattern != "RGGB":
        raise ValueError(f"rawdenoise-nind needs RGGB, got {pattern}")
    t0 = time.monotonic()
    device = "given"
    if infer is None:
        compiled, device = compile_model(RAWNIND, "CPU")
        infer = _infer(compiled)
    planes = merge.split(cfa16.astype(np.float32) / 65535)
    wb = np.array([1 / neutral[0], 1, 1, 1 / neutral[2]], np.float32)
    packed = planes * wb[:, None, None]
    del planes
    in_mean = float(packed.mean())
    out, tiles = run_tiled(infer, packed, RAWNIND["tile"], RAWNIND["overlap"], RAWNIND["scale"], RAWNIND["out"])
    del packed
    if not np.isfinite(out).all():
        raise NotFinite("rawdenoise-nind returned NaN or inf")
    out *= in_mean / max(float(out.mean()), 1e-8)
    rgb = out.transpose(1, 2, 0) / wb[[0, 1, 3]]
    del out
    m = fit_color(demosaic_ref(cfa16), rgb)
    rgb = (rgb.reshape(-1, 3) @ m).reshape(rgb.shape)
    return rgb, {"rawnind_s": round(time.monotonic() - t0, 2), "rawnind_device": device, "rawnind_tiles": tiles,
                 "color_fit": np.round(m, 3).tolist()}


def nind(rgb, device="AUTO", infer=None):
    t0 = time.monotonic()
    used = "given"
    if infer is None:
        compiled, used = compile_model(NIND, device)
        infer = _infer(compiled)
    x = np.ascontiguousarray(rgb.transpose(2, 0, 1), dtype=np.float32)
    out, tiles = run_tiled(infer, x, NIND["tile"], NIND["overlap"])
    if not np.isfinite(out).all():
        if used != "GPU":
            raise NotFinite("denoise-nind returned NaN or inf")
        compiled, used = compile_model(NIND, "CPU")
        out, tiles = run_tiled(_infer(compiled), x, NIND["tile"], NIND["overlap"])
        if not np.isfinite(out).all():
            raise NotFinite("denoise-nind returned NaN or inf on the CPU too")
    return out.transpose(1, 2, 0), {"nind_s": round(time.monotonic() - t0, 2), "nind_device": used, "nind_tiles": tiles}


def _lab(bgr8, side):
    s = side / max(bgr8.shape[:2])
    small = cv2.resize(bgr8, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else bgr8
    return cv2.cvtColor(small.astype(np.float32) / 255, cv2.COLOR_BGR2Lab)


def color_guard(result_bgr8, ref_bgr8, limits=None):
    lim = {**GUARD, **(limits or {})}
    rh, rw = result_bgr8.shape[:2]
    fh, fw = ref_bgr8.shape[:2]
    if abs(rh / rw - fh / fw) > 0.02:
        return {"ok": False, "why": f"shape {rh}x{rw} does not match reference {fh}x{fw}"}
    ref = _lab(ref_bgr8, lim["side"])
    out = cv2.resize(_lab(result_bgr8, lim["side"]), (ref.shape[1], ref.shape[0]), interpolation=cv2.INTER_AREA)
    de = np.sqrt(((out - ref) ** 2).sum(axis=2))
    chroma = np.hypot(ref[..., 1], ref[..., 2])
    blue = (ref[..., 2] < -12) & (chroma > 18)
    rep = {"mean_de": round(float(de.mean()), 2), "p95_de": round(float(np.percentile(de, 95)), 2),
           "blue_px": int(blue.sum())}
    why = []
    if rep["p95_de"] > lim["p95_de"]:
        why.append(f"p95 dE {rep['p95_de']} > {lim['p95_de']}")
    if rep["blue_px"] >= lim["blue_min_px"]:
        rep["blue_db"] = round(float((out[..., 2] - ref[..., 2])[blue].mean()), 2)
        rep["blue_chroma_change"] = round(float(np.hypot(out[..., 1], out[..., 2])[blue].mean() /
                                                chroma[blue].mean() - 1), 3)
        if rep["blue_db"] > lim["blue_db"]:
            why.append(f"blue b* drift {rep['blue_db']} > {lim['blue_db']}")
        if -rep["blue_chroma_change"] > lim["blue_chroma_loss"]:
            why.append(f"blue chroma loss {-rep['blue_chroma_change']:.0%} > {lim['blue_chroma_loss']:.0%}")
    rep["ok"] = not why
    if why:
        rep["why"] = "; ".join(why)
    return rep
