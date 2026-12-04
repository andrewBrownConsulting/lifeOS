import json
import os
from pathlib import Path

import cv2
import numpy as np
import pytest

from enhancer import dng, merge, superres
from tests import demosaic as dm, metrics, synth

OUT = Path(os.environ.get("TEST_OUT", "/tmp/test-out"))


def demosaic(cfa):
    return dm.opencv(cfa, cv2.COLOR_BayerBG2RGB_EA)


@pytest.fixture(scope="module")
def lowres(tmp_path_factory):
    d = tmp_path_factory.mktemp("lowres")
    truth = synth.truth_rgb(denoise_sigma=0.6)[1100:1700, 1200:2320].copy()
    paths = synth.make_lowres_burst(d, truth, n=8)
    return d, truth, [dng.read_dng(p) for p in paths]


def test_demosaic_helper_matches_rggb():
    rgb = np.zeros((8, 8, 3), np.float32)
    rgb[..., 0] = 0.8
    rgb[..., 2] = 0.1
    out = demosaic(synth.mosaic(rgb))
    assert abs(out[4, 4, 0] - 0.8) < 0.01 and abs(out[4, 4, 2] - 0.1) < 0.01


def test_mhc_demosaic_reconstructs_a_smooth_image():
    yy, xx = np.mgrid[0:64, 0:64].astype(np.float32) / 64
    rgb = np.stack([0.2 + 0.5 * xx, 0.3 + 0.4 * yy, 0.6 - 0.3 * xx * yy], -1)
    for name, out in dm.all_rggb(synth.mosaic(rgb)).items():
        assert np.abs(out[8:-8, 8:-8] - rgb[8:-8, 8:-8]).max() < 0.02, name


def test_superres_beats_upsampling_a_single_frame(lowres):
    d, truth, frames = lowres
    sr, report = superres.superres(frames, scale=2.0)
    ref = report["reference"]
    gt = synth.lowres_truth(d, truth, ref)
    h, w = sr.shape[:2]
    assert gt.shape[:2] == (h, w)
    wb = truth.reshape(-1, 3).mean(0)
    wb = wb / wb[1]
    disp = lambda x: np.clip(x / wb / 0.6, 0, 1) ** (1 / 2.2)
    up = lambda x, m: np.clip(cv2.resize(x, (w, h), interpolation=m), 0, 1)
    best = lambda cfa: max(dm.all_rggb(np.clip(cfa, 0, 1)).values(),
                           key=lambda x: metrics.psnr(disp(up(x, cv2.INTER_LANCZOS4)), disp(gt)))
    single = best(frames[ref].normalised())
    planes, _ = merge.merge(frames)
    merged = best(merge.join(planes))
    scores = {
        "single_bicubic": metrics.psnr(disp(up(single, cv2.INTER_CUBIC)), disp(gt)),
        "single_lanczos": metrics.psnr(disp(up(single, cv2.INTER_LANCZOS4)), disp(gt)),
        "merged_lanczos": metrics.psnr(disp(up(merged, cv2.INTER_LANCZOS4)), disp(gt)),
        "superres": metrics.psnr(disp(sr), disp(gt)),
        "superres_ssim": metrics.ssim(disp(sr), disp(gt)),
        "merged_lanczos_ssim": metrics.ssim(disp(up(merged, cv2.INTER_LANCZOS4)), disp(gt)),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "superres_unit.json").write_text(json.dumps({**scores, "report": report}, indent=2, default=str))
    assert scores["superres"] > scores["single_lanczos"] + 1.0
    assert scores["superres"] > scores["single_bicubic"] + 1.0
    assert scores["superres"] > scores["merged_lanczos"]
    assert scores["superres_ssim"] > scores["merged_lanczos_ssim"]
    assert min(report["robustness_mean"]) > 0.6


def test_single_frame_superres_is_a_plain_demosaic(lowres):
    _, _, frames = lowres
    sr, report = superres.superres(frames[:1], scale=2.0)
    assert report["frames"] == 1 and sr.shape[:2] == (frames[0].cfa.shape[0] * 2, frames[0].cfa.shape[1] * 2)
    assert np.isfinite(sr).all() and 0 <= sr.min() and sr.max() <= 1


def test_linear_dng_roundtrip(tmp_path):
    import tifffile

    rgb = (np.random.default_rng(0).random((40, 60, 3)) * 65535).astype(np.uint16)
    dng.write_linear_dng(tmp_path / "l.dng", rgb, neutral=(0.5, 1, 0.7), color_matrix=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                         orientation=6, datetime_original="2026:11:30 12:00:00")
    with tifffile.TiffFile(tmp_path / "l.dng") as t:
        p = t.pages[0]
        assert p.photometric == 34892 and p.samplesperpixel == 3
        assert np.array_equal(p.asarray(), rgb)
        assert p.tags[274].value == 6 and len(p.tags[50728].value) == 6 and len(p.tags[50717].value) == 3


def test_tiled_develop_matches_whole_develop(lowres, tmp_path):
    from enhancer import pipeline

    _, _, frames = lowres
    rgb, report = superres.superres(frames, 2.0, out_dtype=np.uint16)
    cfg = pipeline.color_config()
    meta = dict(neutral=[0.45, 1.0, 0.68], color_matrix=cfg["color_matrix"], orientation=6,
                datetime_original="2026:11:30 12:00:00")
    whole = pipeline.develop_linear(rgb, meta, tmp_path / "whole.jpg", max_mp=10, quality=98)
    tiled = pipeline.develop_linear(rgb, meta, tmp_path / "tiled.jpg", max_mp=0.5, overlap=64, quality=98)
    a = cv2.imread(str(tmp_path / "whole.jpg"))
    b = cv2.imread(str(tmp_path / "tiled.jpg"))
    assert whole["tiles"] == 1 and tiled["tiles"] == 2
    assert a.shape == b.shape == (rgb.shape[1], rgb.shape[0], 3)
    diff = np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "tiled_develop.json").write_text(json.dumps({"whole": whole, "tiled": tiled, "mean_abs_diff": float(diff)}))
    assert diff < 3
    assert (tmp_path / "tiled.jpg").read_bytes().find(b"ICC_PROFILE") > 0
