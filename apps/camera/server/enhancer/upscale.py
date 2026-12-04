import os
import time
from pathlib import Path

import cv2
import numpy as np

MODEL_DIR = Path(os.environ.get("MODEL_DIR", Path(__file__).resolve().parent.parent / "models"))
MODELS = {
    "realesr-general-x4v3": {"file": "realesr-general-x4v3.onnx", "scale": 4},
    "realplksr": {"file": "realplksr_x2.onnx", "scale": 2},
}
TILE = 512
OVERLAP = 16

_compiled = {}


def model_name():
    return os.environ.get("UPSCALER_MODEL", "realesr-general-x4v3")


def _device(core):
    want = os.environ.get("UPSCALER_DEVICE", "auto").upper()
    if want != "AUTO":
        return want
    return "GPU" if "GPU" in core.available_devices else "CPU"


def _compile(name):
    if name in _compiled:
        return _compiled[name]
    import openvino as ov

    core = ov.Core()
    core.set_property({"CACHE_DIR": os.environ.get("OV_CACHE_DIR", "/tmp/ov-cache")})
    model = core.read_model(str(MODEL_DIR / MODELS[name]["file"]))
    model.reshape([1, 3, TILE, TILE])
    device = _device(core)
    cfg = {"INFERENCE_PRECISION_HINT": "f16"} if device == "GPU" else {"INFERENCE_NUM_THREADS": "4"}
    try:
        compiled = core.compile_model(model, device, cfg)
    except RuntimeError:
        if device == "CPU":
            raise
        device = "CPU"
        compiled = core.compile_model(model, device, {"INFERENCE_NUM_THREADS": "4"})
    _compiled[name] = (compiled, device)
    return _compiled[name]


def upscale_rgb(rgb, factor=2.0, name=None):
    name = name or model_name()
    compiled, device = _compile(name)
    req = compiled.create_infer_request()
    mscale = MODELS[name]["scale"]
    h, w = rgb.shape[:2]
    oh, ow = int(round(h * factor)), int(round(w * factor))
    step = TILE - 2 * OVERLAP
    ny, nx = -(-h // step), -(-w // step)
    pad = cv2.copyMakeBorder(rgb, OVERLAP, ny * step - h + OVERLAP, OVERLAP, nx * step - w + OVERLAP,
                             cv2.BORDER_REFLECT_101)
    ostep = int(round(step * factor))
    out = np.empty((ny * ostep, nx * ostep, 3), np.uint8)
    for ty in range(ny):
        for tx in range(nx):
            tile = pad[ty * step:ty * step + TILE, tx * step:tx * step + TILE]
            x = np.ascontiguousarray(tile.transpose(2, 0, 1)[None], dtype=np.float32) / 255
            y = req.infer({0: x})[0][0]
            core = y[:, OVERLAP * mscale:(OVERLAP + step) * mscale, OVERLAP * mscale:(OVERLAP + step) * mscale]
            core = np.clip(core.transpose(1, 2, 0) * 255 + 0.5, 0, 255).astype(np.uint8)
            if ostep != step * mscale:
                core = cv2.resize(core, (ostep, ostep), interpolation=cv2.INTER_AREA)
            out[ty * ostep:(ty + 1) * ostep, tx * ostep:(tx + 1) * ostep] = core
    out = out[:oh, :ow]
    return out, device


def jpeg_params(quality):
    return [cv2.IMWRITE_JPEG_QUALITY, quality, cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444]


def metadata_segments(jpeg):
    keep, i = [], 2
    while i + 4 <= len(jpeg) and jpeg[i] == 0xFF:
        marker, size = jpeg[i + 1], int.from_bytes(jpeg[i + 2:i + 4], "big")
        body = jpeg[i + 4:i + 16]
        exif = marker == 0xE1 and body.startswith(b"Exif\x00\x00")
        if exif or (marker == 0xE2 and body.startswith(b"ICC_PROFILE")):
            keep.append(jpeg[i:i + 2 + size])
        if marker == 0xDA:
            break
        i += 2 + size
    return b"".join(keep)


def with_metadata(encoded, segments):
    if not segments:
        return encoded
    i = 2
    if encoded[2:4] == b"\xff\xe0":
        i += 2 + int.from_bytes(encoded[4:6], "big")
    return encoded[:i] + segments + encoded[i:]


def upscale_file(in_jpg, out_jpg, factor=2.0, quality=92):
    t0 = time.monotonic()
    src = Path(in_jpg).read_bytes()
    bgr = cv2.imdecode(np.frombuffer(src, np.uint8), cv2.IMREAD_COLOR)
    if bgr is None:
        raise ValueError(f"cannot decode {in_jpg}")
    out, device = upscale_rgb(np.ascontiguousarray(bgr[..., ::-1]), factor)
    ok, enc = cv2.imencode(".jpg", np.ascontiguousarray(out[..., ::-1]), jpeg_params(quality))
    if not ok:
        raise RuntimeError("JPEG encode failed")
    data = with_metadata(enc.tobytes(), metadata_segments(src))
    tmp = Path(str(out_jpg) + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, out_jpg)
    return {"model": model_name(), "device": device, "size": list(out.shape[:2]), "upscale_s": time.monotonic() - t0}
