import cv2
import numpy as np


def to_float(img):
    img = np.asarray(img)
    if img.dtype == np.uint8:
        return img.astype(np.float32) / 255
    if img.dtype == np.uint16:
        return img.astype(np.float32) / 65535
    return img.astype(np.float32)


def luma(img):
    img = to_float(img)
    return img if img.ndim == 2 else img @ np.float32([0.299, 0.587, 0.114])


def psnr(a, b, border=16):
    a, b = to_float(a), to_float(b)
    if border:
        a, b = a[border:-border, border:-border], b[border:-border, border:-border]
    mse = float(np.mean((a - b) ** 2))
    return 99.0 if mse == 0 else float(10 * np.log10(1.0 / mse))


def ssim(a, b, border=16):
    a, b = luma(a), luma(b)
    if border:
        a, b = a[border:-border, border:-border], b[border:-border, border:-border]
    c1, c2 = 0.01 ** 2, 0.03 ** 2
    blur = lambda x: cv2.GaussianBlur(x, (11, 11), 1.5)
    ma, mb = blur(a), blur(b)
    va, vb, cov = blur(a * a) - ma * ma, blur(b * b) - mb * mb, blur(a * b) - ma * mb
    s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    return float(s.mean())


def detail(img, ref, border=16):
    a, r = luma(img), luma(ref)
    if border:
        a, r = a[border:-border, border:-border], r[border:-border, border:-border]
    hp = lambda x: x - cv2.GaussianBlur(x, (0, 0), 1.5)
    ha, hr = hp(a), hp(r)
    return {
        "hf_energy_ratio": float(np.sum(ha ** 2) / np.sum(hr ** 2)),
        "hf_correlation": float(np.sum(ha * hr) / np.sqrt(np.sum(ha ** 2) * np.sum(hr ** 2))),
        "laplacian_var": float(cv2.Laplacian(a, cv2.CV_32F).var()),
    }


def all_metrics(img, ref, border=16):
    return {"psnr": psnr(img, ref, border), "ssim": ssim(img, ref, border), **detail(img, ref, border)}
