import cv2
import numpy as np

cv2.setNumThreads(4)


def split(cfa):
    return np.stack([cfa[0::2, 0::2], cfa[0::2, 1::2], cfa[1::2, 0::2], cfa[1::2, 1::2]])


def join(planes):
    _, h, w = planes.shape
    out = np.empty((h * 2, w * 2), planes.dtype)
    out[0::2, 0::2], out[0::2, 1::2], out[1::2, 0::2], out[1::2, 1::2] = planes
    return out


def luma(planes):
    return planes.mean(axis=0)


def sharpness(gray):
    small = cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(small, cv2.CV_32F, ksize=3).var())


def _to8(gray, scale):
    return np.clip(np.sqrt(np.clip(gray / scale, 0, 1)) * 255, 0, 255).astype(np.uint8)


def flow_to(ref_gray, gray, scale):
    a = cv2.resize(_to8(ref_gray, scale), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    b = cv2.resize(_to8(gray, scale), None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    dis.setPatchSize(16)
    dis.setPatchStride(4)
    flow = dis.calc(a, b, None)
    flow = cv2.GaussianBlur(flow, (0, 0), 3)
    h, w = ref_gray.shape
    return cv2.resize(flow, (w, h), interpolation=cv2.INTER_LINEAR) * 2


def warp(planes, flow):
    h, w = flow.shape[:2]
    gx, gy = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    mx, my = gx + flow[..., 0], gy + flow[..., 1]
    return np.stack([cv2.remap(p, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT) for p in planes])


def noise_model(ref_gray, other_gray, bins=24):
    level = cv2.blur(ref_gray, (5, 5))
    diff2 = (other_gray - ref_gray) ** 2
    edges = np.quantile(level[::4, ::4], np.linspace(0.01, 0.97, bins + 1))
    xs, ys = [], []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (level >= lo) & (level < hi)
        if m.sum() > 500:
            xs.append(float(level[m].mean()))
            ys.append(float(np.median(diff2[m])) / 0.455 / 2)
    if len(xs) < 2:
        v = float(np.median(diff2)) / 0.455 / 2
        return 0.0, max(v, 1e-10)
    a, b = np.polyfit(xs, ys, 1)
    return max(a, 0.0), max(b, 1e-10)


def merge(frames, window=7, t_full=1.5, t_zero=4.0):
    grays = [luma(split(f.normalised())) for f in frames]
    sharp = [sharpness(g) for g in grays]
    ref_i = int(np.argmax(sharp))
    ref_planes = split(frames[ref_i].normalised())
    ref_gray = grays[ref_i]
    report = {"frames": len(frames), "reference": ref_i, "sharpness": sharp, "weights": []}
    if len(frames) == 1:
        return ref_planes, report
    scale = float(np.quantile(ref_gray[::8, ::8], 0.995)) or 1.0
    num = ref_planes.copy()
    den = np.ones(ref_gray.shape, np.float32)
    model = None
    level = np.clip(cv2.blur(ref_gray, (window, window)), 0, None)
    for i, f in enumerate(frames):
        if i == ref_i:
            continue
        flow = flow_to(ref_gray, grays[i], scale)
        aligned = warp(split(f.normalised()), flow)
        g = luma(aligned)
        if model is None:
            model = noise_model(ref_gray, g)
        a, b = model
        dist = cv2.blur((g - ref_gray) ** 2, (window, window)) / (2 * (a * level + b))
        w = np.clip((t_zero - dist) / (t_zero - t_full), 0, 1).astype(np.float32)
        num += aligned * w
        den += w
        report["weights"].append(float(w.mean()))
        del aligned, g, dist, flow
    report["noise_model"] = model
    return num / den, report


def gray_world(planes, pattern):
    valid = (planes.max(axis=0) < 0.95) & (planes.min(axis=0) > 0.002)
    if valid.sum() < 1000:
        valid = np.ones(planes.shape[1:], bool)
    means = {"R": [], "G": [], "B": []}
    for p, c in zip(planes, pattern):
        means[c].append(float(p[valid].mean()))
    r, g, b = (np.mean(means[c]) for c in "RGB")
    g = max(g, 1e-6)
    return tuple(float(np.clip(x / g, 0.1, 10)) for x in (r, g, b))
