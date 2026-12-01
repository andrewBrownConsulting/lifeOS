import json
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from enhancer import pipeline

REAL = Path(os.environ.get("REAL_BURSTS", "/real-bursts"))
BURST = os.environ.get("REAL_BURST", "PhoneOS-20261201-085751")


@pytest.mark.skipif(not (REAL / BURST).is_dir(), reason="no cached real burst mounted")
def test_real_burst_goes_through_rawnind_then_nind(tmp_path):
    paths = sorted((REAL / BURST).glob("*-frame-*.dng"))
    assert len(paths) >= 2
    jpg, _, report = pipeline.enhance(paths, tmp_path, BURST, denoise_mode="nind")
    den = report["denoise"]
    assert den["requested"] == "nind" and den["path"] in ("nind", "darktable"), den
    assert den["rawnind"]["rawnind_device"] == "CPU" and "guard" in den, den
    img = cv2.imread(str(jpg))
    assert img.shape[:2] == (2328, 1728)
    gray = img.astype(np.float32).mean(axis=2)
    assert gray[:, -4:].mean() > 0.6 * gray[:, -40:-20].mean(), (gray[:, -4:].mean(), gray[:, -40:-20].mean())
    assert jpg.read_bytes().find(b"ICC_PROFILE") > 0
    out = os.environ.get("TEST_OUT")
    if out:
        Path(out, "real_burst.json").write_text(json.dumps(
            {k: v for k, v in report.items() if k != "sharpness"}, indent=1, default=float))
