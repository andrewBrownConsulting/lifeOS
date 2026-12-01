import math
import os
import time

import cv2
import numba as nb
import numpy as np

from . import merge

PARAMS = {
    "k_detail": float(os.environ.get("SR_K_DETAIL", "0.22")),
    "k_denoise": float(os.environ.get("SR_K_DENOISE", "2.5")),
    "k_stretch": float(os.environ.get("SR_K_STRETCH", "2.0")),
    "k_shrink": float(os.environ.get("SR_K_SHRINK", "1.4")),
    "d_lo": float(os.environ.get("SR_D_LO", "3.0")),
    "d_hi": float(os.environ.get("SR_D_HI", "10.0")),
    "t_full": float(os.environ.get("SR_T_FULL", "4.0")),
    "t_zero": float(os.environ.get("SR_T_ZERO", "12.0")),
    "local_lo": 0.4,
    "local_hi": 1.0,
}


def global_flow(ref_gray, flow, step=8):
    h, w = ref_gray.shape
    g = cv2.GaussianBlur(ref_gray, (0, 0), 1.0)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    jxx, jxy, jyy = (cv2.GaussianBlur(a, (0, 0), 3) for a in (gx * gx, gx * gy, gy * gy))
    lmin = (jxx + jyy) / 2 - np.sqrt(((jxx - jyy) / 2) ** 2 + jxy ** 2)
    ys, xs = np.mgrid[step // 2:h:step, step // 2:w:step]
    score = lmin[ys, xs]
    keep = score > np.quantile(score, 0.5)
    src = np.stack([xs[keep], ys[keep]], -1).astype(np.float32)
    dst = src + flow[ys[keep], xs[keep]]
    if len(src) < 12:
        return None
    m, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 0.25, maxIters=4000, confidence=0.999)
    if m is None or inliers.mean() < 0.3:
        return None
    return m, float(inliers.mean())


def ecc_refine(ref_gray, gray, h0, scale, iters=60):
    a = np.sqrt(np.clip(ref_gray / scale, 0, 1)).astype(np.float32)
    b = np.sqrt(np.clip(gray / scale, 0, 1)).astype(np.float32)
    m = (h0 / h0[2, 2]).astype(np.float32)
    try:
        _, m = cv2.findTransformECC(a, b, m, cv2.MOTION_HOMOGRAPHY,
                                    (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, iters, 1e-6), None, 3)
    except cv2.error:
        return h0
    return m


def homography_flow(m, shape):
    h, w = shape
    gxs, gys = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    pts = cv2.perspectiveTransform(np.stack([gxs, gys], -1).reshape(-1, 1, 2), m.astype(np.float64)).reshape(h, w, 2)
    return (pts - np.stack([gxs, gys], -1)).astype(np.float32)


def align(ref_gray, gray, scale, params=PARAMS):
    flow = merge.flow_to(ref_gray, gray, scale)
    fit = global_flow(ref_gray, flow)
    if fit is None:
        return flow, 0.0
    m, inliers = fit
    m = ecc_refine(ref_gray, gray, m, scale)
    model = homography_flow(m, ref_gray.shape)
    diff = cv2.GaussianBlur(np.linalg.norm(flow - model, axis=-1), (0, 0), 4)
    use_model = np.clip((params["local_hi"] - diff) / (params["local_hi"] - params["local_lo"]), 0, 1)[..., None]
    return (use_model * model + (1 - use_model) * flow).astype(np.float32), inliers


def kernels(ref_gray, model, params=PARAMS):
    a_n, b_n = model
    g = cv2.GaussianBlur(ref_gray, (0, 0), 0.6)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3) / 8
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3) / 8
    jxx = cv2.GaussianBlur(gx * gx, (0, 0), 1.2)
    jxy = cv2.GaussianBlur(gx * gy, (0, 0), 1.2)
    jyy = cv2.GaussianBlur(gy * gy, (0, 0), 1.2)
    tr = jxx + jyy
    root = np.sqrt((jxx - jyy) ** 2 + 4 * jxy ** 2)
    l1, l2 = (tr + root) / 2, np.maximum((tr - root) / 2, 0)
    aniso = 1 + np.sqrt(np.clip((l1 - l2) / (l1 + l2 + 1e-12), 0, 1))
    sigma = np.sqrt(np.maximum(a_n * np.clip(cv2.blur(ref_gray, (5, 5)), 0, None) + b_n, 1e-12))
    strength = np.sqrt(l1) / sigma
    flat = np.clip((params["d_hi"] - strength) / (params["d_hi"] - params["d_lo"]), 0, 1)
    kd = params["k_detail"]
    along = ((1 - flat) * kd * params["k_stretch"] * aniso + flat * kd * params["k_denoise"]) ** 2
    across = ((1 - flat) * kd / (params["k_shrink"] * aniso) + flat * kd * params["k_denoise"]) ** 2
    theta = 0.5 * np.arctan2(2 * jxy, jxx - jyy)
    c, s = np.cos(theta), np.sin(theta)
    inv = np.stack([c * c / across + s * s / along, c * s * (1 / across - 1 / along),
                    s * s / across + c * c / along], -1)
    return inv.astype(np.float32), float(flat.mean())


def robustness(ref_gray, aligned_gray, model, t_full, t_zero, window=7):
    a, b = model
    level = np.clip(cv2.blur(ref_gray, (window, window)), 0, None)
    dist = cv2.blur((aligned_gray - ref_gray) ** 2, (window, window)) / (2 * (a * level + b))
    w = np.clip((t_zero - dist) / (t_zero - t_full), 0, 1).astype(np.float32)
    return cv2.erode(w, np.ones((3, 3), np.uint8))


@nb.njit(parallel=True, fastmath=True, cache=True)
def _accumulate(cfas, color, flows, robust, inv, scale, out, maxval):
    n, h, w = cfas.shape
    gh, gw = robust.shape[1], robust.shape[2]
    oh, ow = out.shape[0], out.shape[1]
    rnd = 0.5 if maxval > 1.0 else 0.0
    for yo in nb.prange(oh):
        y = (yo + 0.5) / scale - 0.5
        iy = min(max(int(math.floor((y - 0.5) / 2 + 0.5)), 0), gh - 1)
        for xo in range(ow):
            x = (xo + 0.5) / scale - 0.5
            ix = min(max(int(math.floor((x - 0.5) / 2 + 0.5)), 0), gw - 1)
            qa = inv[iy, ix, 0]
            qb = inv[iy, ix, 1]
            qc = inv[iy, ix, 2]
            n0 = n1 = n2 = 0.0
            d0 = d1 = d2 = 0.0
            for k in range(n):
                rk = robust[k, iy, ix]
                if rk <= 0.0:
                    continue
                fx = x + flows[k, iy, ix, 0]
                fy = y + flows[k, iy, ix, 1]
                cx = int(math.floor(fx + 0.5))
                cy = int(math.floor(fy + 0.5))
                for dy in range(-1, 2):
                    qy = cy + dy
                    if qy < 0 or qy >= h:
                        continue
                    ey = qy - fy
                    for dx in range(-1, 2):
                        qx = cx + dx
                        if qx < 0 or qx >= w:
                            continue
                        ex = qx - fx
                        wt = rk * math.exp(-0.5 * (qa * ex * ex + 2.0 * qb * ex * ey + qc * ey * ey))
                        v = cfas[k, qy, qx]
                        ch = color[qy & 1, qx & 1]
                        if ch == 0:
                            n0 += wt * v
                            d0 += wt
                        elif ch == 1:
                            n1 += wt * v
                            d1 += wt
                        else:
                            n2 += wt * v
                            d2 += wt
            if d0 < 1e-3 or d1 < 1e-3 or d2 < 1e-3:
                cx = int(math.floor(x + 0.5))
                cy = int(math.floor(y + 0.5))
                for qy in range(max(cy - 2, 0), min(cy + 3, h)):
                    for qx in range(max(cx - 2, 0), min(cx + 3, w)):
                        ex = qx - x
                        ey = qy - y
                        wt = 1e-3 * math.exp(-0.5 * (ex * ex + ey * ey))
                        v = cfas[0, qy, qx]
                        ch = color[qy & 1, qx & 1]
                        if ch == 0:
                            n0 += wt * v
                            d0 += wt
                        elif ch == 1:
                            n1 += wt * v
                            d1 += wt
                        else:
                            n2 += wt * v
                            d2 += wt
            out[yo, xo, 0] = min(max(n0 / max(d0, 1e-12), 0.0), 1.0) * maxval + rnd
            out[yo, xo, 1] = min(max(n1 / max(d1, 1e-12), 0.0), 1.0) * maxval + rnd
            out[yo, xo, 2] = min(max(n2 / max(d2, 1e-12), 0.0), 1.0) * maxval + rnd


def color_index(pattern):
    return np.array([["RGB".index(pattern[0]), "RGB".index(pattern[1])],
                     ["RGB".index(pattern[2]), "RGB".index(pattern[3])]], np.int64)


def output_shape(raw_shape, scale):
    h, w = raw_shape
    return int(round(h * scale)) // 2 * 2, int(round(w * scale)) // 2 * 2


def superres(frames, scale=2.0, ref_i=None, params=PARAMS, out_dtype=np.float32):
    t0 = time.monotonic()
    grays = [merge.luma(merge.split(f.normalised())) for f in frames]
    if ref_i is None:
        ref_i = int(np.argmax([merge.sharpness(g) for g in grays]))
    order = [ref_i] + [i for i in range(len(frames)) if i != ref_i]
    ref_gray = grays[ref_i]
    norm_scale = float(np.quantile(ref_gray[::8, ::8], 0.995)) or 1.0
    gh, gw = ref_gray.shape
    n = len(frames)
    flows = np.zeros((n, gh, gw, 2), np.float32)
    robust = np.ones((n, gh, gw), np.float32)
    model = None
    global_fit = []
    gx, gy = np.meshgrid(np.arange(gw, dtype=np.float32), np.arange(gh, dtype=np.float32))
    for k, i in enumerate(order[1:], 1):
        flow, inliers = align(ref_gray, grays[i], norm_scale, params)
        global_fit.append(round(inliers, 3))
        aligned = cv2.remap(grays[i], gx + flow[..., 0], gy + flow[..., 1], cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REFLECT)
        if model is None:
            model = merge.noise_model(ref_gray, aligned)
        robust[k] = robustness(ref_gray, aligned, model, params["t_full"], params["t_zero"])
        flows[k] = flow * 2
        del aligned, flow
    if model is None:
        model = (0.0, 1e-6)
    t_align = time.monotonic()
    inv, flat = kernels(ref_gray, model, params)
    del grays, gx, gy
    cfas = np.stack([np.clip(frames[i].normalised(), 0, 1) for i in order])
    oh, ow = output_shape(cfas.shape[1:], scale)
    out = np.empty((oh, ow, 3), out_dtype)
    maxval = 65535.0 if out_dtype == np.uint16 else 1.0
    _accumulate(cfas, color_index(frames[0].pattern), flows, robust, inv, float(ow) / cfas.shape[2], out, maxval)
    report = {"frames": n, "reference": ref_i, "scale": scale, "size": [oh, ow], "noise_model": model,
              "robustness_mean": [float(r.mean()) for r in robust[1:]], "flat_fraction": flat,
              "global_inliers": global_fit,
              "align_s": t_align - t0, "accumulate_s": time.monotonic() - t_align}
    return out, report
