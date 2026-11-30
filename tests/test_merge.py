import json
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from enhancer import dng, merge, pipeline
from tests import synth

OUT = Path(os.environ.get("TEST_OUT", "/tmp/test-out"))
FULL = os.environ.get("FULL_SIZE_MERGE", "1") == "1"


def rmse(a, b, mask=None):
    d = (a - b) ** 2
    if mask is not None:
        d = d[:, mask]
    return float(np.sqrt(d.mean()))


@pytest.fixture(scope="module")
def burst(tmp_path_factory):
    d = tmp_path_factory.mktemp("burst")
    paths = synth.make_burst(d, n=8, crop=None if FULL else (1600, 2000))
    return d, paths


def test_synthetic_frames_look_like_phoneos(burst):
    _, paths = burst
    f = dng.read_dng(paths[0])
    assert f.pattern == "RGGB" and f.white == 1023 and np.all(f.black == 64)
    assert f.cfa.dtype == np.uint16 and int(f.cfa.max()) <= 1023
    import tifffile
    with tifffile.TiffFile(paths[0]) as t:
        tags = t.pages[0].tags
        assert 50721 not in tags and 50728 not in tags


def test_merge_reduces_noise_without_ghosting(burst):
    d, paths = burst
    frames = [dng.read_dng(p) for p in paths]
    merged, report = merge.merge(frames)
    ref = report["reference"]
    single = merge.split(frames[ref].normalised())
    naive = np.mean([merge.split(f.normalised()) for f in frames], axis=0)
    clean = synth.clean_for(d, ref)
    b = 48
    crop = (slice(None), slice(b, -b), slice(b, -b))
    merged, single, naive, clean = merged[crop], single[crop], naive[crop], clean[crop]
    g = merge.luma(clean)
    grad = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
    edges = grad > np.quantile(grad, 0.95)
    hp = lambda x: x - cv2.GaussianBlur(x, (0, 0), 2)
    metrics = {
        "reference_frame": ref,
        "weights_mean": report["weights"],
        "noise_rmse_single": rmse(single, clean),
        "noise_rmse_merged": rmse(merged, clean),
        "edge_rmse_single": rmse(single, clean, edges),
        "edge_rmse_merged": rmse(merged, clean, edges),
        "edge_rmse_unaligned_average": rmse(naive, clean, edges),
        "detail_retained": float(np.sum(hp(merge.luma(merged)) * hp(g)) / np.sum(hp(g) ** 2)),
    }
    metrics["snr_gain"] = metrics["noise_rmse_single"] / metrics["noise_rmse_merged"]
    metrics["snr_gain_db"] = 20 * np.log10(metrics["snr_gain"])
    metrics["ghost_ratio"] = metrics["edge_rmse_merged"] / metrics["edge_rmse_single"]
    metrics["ghost_ratio_unaligned"] = metrics["edge_rmse_unaligned_average"] / metrics["edge_rmse_single"]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "merge_metrics.json").write_text(json.dumps(metrics, indent=2))
    print(json.dumps(metrics, indent=2))
    assert metrics["snr_gain"] >= 1.8
    assert metrics["ghost_ratio"] < 0.9
    assert metrics["ghost_ratio_unaligned"] > 1.5
    assert metrics["detail_retained"] > 0.8


def test_single_frame_burst(burst, tmp_path):
    _, paths = burst
    report = pipeline.merge_burst([paths[0]], tmp_path / "one.dng")
    assert report["frames"] == 1 and report["reference"] == 0
    out = dng.read_dng(tmp_path / "one.dng")
    assert out.white == 65535 and np.all(out.black == 0)


def test_merged_dng_tags(burst, tmp_path):
    d, _ = burst
    paths = synth.make_burst(tmp_path / "b", n=3, crop=(400, 600), orientation=6)
    out = tmp_path / "m.dng"
    report = pipeline.merge_burst(paths, out)
    import tifffile
    with tifffile.TiffFile(out) as t:
        tags = t.pages[0].tags
        assert tags[274].value == 6
        assert bytes(tags[33422].value) == b"\x00\x01\x01\x02"
        assert tags[50714].value == 0 and tags[50717].value == 65535
        assert len(tags[50721].value) == 18
        neutral = tags[50728].value
        assert len(neutral) == 6
        assert tags[36867].value == "2026:11:30 12:00:00"
    assert all(0.1 < x < 10 for x in report["neutral"])
