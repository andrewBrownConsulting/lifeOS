import cv2
import numpy as np

_G_AT_RB = np.float32([[0, 0, -1, 0, 0], [0, 0, 2, 0, 0], [-1, 2, 4, 2, -1], [0, 0, 2, 0, 0], [0, 0, -1, 0, 0]]) / 8
_ROW = np.float32([[0, 0, .5, 0, 0], [0, -1, 0, -1, 0], [-1, 4, 5, 4, -1], [0, -1, 0, -1, 0], [0, 0, .5, 0, 0]]) / 8
_COL = _ROW.T.copy()
_DIAG = np.float32([[0, 0, -1.5, 0, 0], [0, 2, 0, 2, 0], [-1.5, 0, 6, 0, -1.5], [0, 2, 0, 2, 0], [0, 0, -1.5, 0, 0]]) / 8


def mhc(cfa):
    cfa = np.asarray(cfa, np.float32)
    f = lambda k: cv2.filter2D(cfa, -1, k, borderType=cv2.BORDER_REFLECT_101)
    g_rb, row, col, diag = f(_G_AT_RB), f(_ROW), f(_COL), f(_DIAG)
    r, g, b = cfa.copy(), cfa.copy(), cfa.copy()
    for img, (sy, sx) in ((g, (0, 0)), (g, (1, 1))):
        img[sy::2, sx::2] = g_rb[sy::2, sx::2]
    r[0::2, 1::2], r[1::2, 0::2], r[1::2, 1::2] = row[0::2, 1::2], col[1::2, 0::2], diag[1::2, 1::2]
    b[1::2, 0::2], b[0::2, 1::2], b[0::2, 0::2] = row[1::2, 0::2], col[0::2, 1::2], diag[0::2, 0::2]
    return np.stack([r, g, b], -1)


def opencv(cfa, code):
    raw = (np.clip(cfa, 0, 1) * 65535).astype(np.uint16)
    return cv2.cvtColor(raw, code).astype(np.float32) / 65535


def all_rggb(cfa):
    return {"mhc": np.clip(mhc(cfa), 0, 1), "opencv_ea": opencv(cfa, cv2.COLOR_BayerBG2RGB_EA)}
