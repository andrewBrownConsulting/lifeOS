import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

from enhancer import dng, merge, pipeline, upscale
from tests import metrics, synth

CROP = (slice(1300, 1600), slice(1500, 1940))
DT_RUNS = []


def _popen_wait4(cmd, timeout):
    t0 = time.monotonic()
    with tempfile.TemporaryFile("w+") as out, tempfile.TemporaryFile("w+") as err:
        proc = subprocess.Popen(cmd, stdout=out, stderr=err, text=True)
        _, status, usage = os.wait4(proc.pid, 0)
        proc.returncode = os.waitstatus_to_exitcode(status)
        out.seek(0)
        err.seek(0)
        res = subprocess.CompletedProcess(cmd, proc.returncode, out.read(), err.read())
    DT_RUNS.append({"s": round(time.monotonic() - t0, 1), "peak_rss_mb": round(usage.ru_maxrss / 1024)})
    return res


class _Subprocess:
    def __getattr__(self, name):
        return getattr(subprocess, name)

    @staticmethod
    def run(cmd, capture_output=True, text=True, timeout=None):
        return _popen_wait4(cmd, timeout)


def reset_peak():
    try:
        Path("/proc/self/clear_refs").write_text("5")
    except OSError:
        pass


def peak_mb():
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024)
    except OSError:
        pass
    return None


def stage(results, name, fn):
    reset_peak()
    before = len(DT_RUNS)
    t0 = time.monotonic()
    value = fn()
    runs = DT_RUNS[before:]
    results[name] = {"s": round(time.monotonic() - t0, 1), "python_peak_rss_mb": peak_mb(),
                     "darktable_runs": len(runs),
                     "darktable_peak_rss_mb": max((r["peak_rss_mb"] for r in runs), default=None)}
    return value


def read_rgb(path):
    return cv2.imread(str(path), cv2.IMREAD_COLOR)[..., ::-1]


def label(img, text):
    img = np.ascontiguousarray(img[..., ::-1])
    cv2.rectangle(img, (0, 0), (img.shape[1], 26), (0, 0, 0), -1)
    cv2.putText(img, text, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    return img


def main(out_dir, work_dir, bench_json=None):
    out_dir, work_dir = Path(out_dir), Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pipeline.subprocess = _Subprocess()
    truth = synth.truth_rgb()
    frames_dir = work_dir / "frames"
    paths = synth.make_lowres_burst(frames_dir, truth, n=8)
    timings = {}
    jpg_a, _, rep_a = stage(timings, "A_merge_and_develop", lambda: pipeline.enhance(paths, work_dir, "cmp"))
    ref = rep_a["reference"]
    neutral = rep_a["neutral"]
    jpg_b, rep_b = stage(timings, "B_superres_and_develop",
                         lambda: pipeline.make_superres(paths, work_dir, "cmp", 2.0, neutral))
    jpg_c, rep_c = stage(timings, "C_upscale", lambda: pipeline.make_upscaled(jpg_a, work_dir, "cmp"))
    a_img = read_rgb(jpg_a)
    plksr = stage(timings, "C_alt_realplksr_upscale",
                  lambda: upscale.upscale_rgb(np.ascontiguousarray(a_img), 2.0, "realplksr"))[0]
    gt_lin = synth.lowres_truth(frames_dir, truth, ref)
    b_img = read_rgb(jpg_b)
    h, w = b_img.shape[:2]
    gt_lin = gt_lin[:h, :w]
    truth_meta = dict(neutral=neutral, color_matrix=pipeline.color_config()["color_matrix"],
                      illuminant=pipeline.color_config().get("calibration_illuminant", 21),
                      unique_model=pipeline.color_config().get("unique_camera_model", "photo-enhancer"))
    stage(timings, "truth_develop", lambda: pipeline.develop_linear(
        np.rint(np.clip(gt_lin, 0, 1) * 65535).astype(np.uint16), truth_meta, work_dir / "truth.jpg"))
    gt = read_rgb(work_dir / "truth.jpg")
    single = work_dir / "single.dng"
    pipeline.merge_burst([paths[ref]], single)
    pipeline.develop(single, work_dir / "single.jpg")
    lanczos = lambda img: cv2.resize(img, (w, h), interpolation=cv2.INTER_LANCZOS4)
    images = {
        "A_enhanced_lanczos2x": lanczos(a_img),
        "B_superres": b_img,
        "C_upscaled_realesr_general_x4v3": read_rgb(jpg_c),
        "C_alt_realplksr": plksr,
        "single_frame_lanczos2x": lanczos(read_rgb(work_dir / "single.jpg")),
    }
    scores = {k: {m: round(v, 4) for m, v in metrics.all_metrics(img, gt).items()} for k, img in images.items()}
    scores["truth"] = {"laplacian_var": round(metrics.detail(gt, gt)["laplacian_var"], 5)}
    planes, _ = merge.merge([dng.read_dng(p) for p in paths])
    raw = (np.clip(merge.join(planes), 0, 1) * 65535).astype(np.uint16)
    a_lin = cv2.resize(cv2.cvtColor(raw, cv2.COLOR_BayerBG2RGB_EA).astype(np.float32) / 65535, (w, h),
                       interpolation=cv2.INTER_LANCZOS4)
    sr_lin, _ = pipeline.superres.superres([dng.read_dng(p) for p in paths], 2.0)
    wb = np.float32(neutral)
    disp = lambda x: np.clip(np.clip(x, 0, 1) / wb / 0.6, 0, 1) ** (1 / 2.2)
    linear = {"A_merge_demosaic_lanczos2x": metrics.all_metrics(disp(a_lin), disp(gt_lin)),
              "B_superres": metrics.all_metrics(disp(sr_lin[:h, :w]), disp(gt_lin))}
    crops = [label(gt[CROP], "ground truth"), label(images["A_enhanced_lanczos2x"][CROP], "A enhanced + Lanczos 2x"),
             label(images["B_superres"][CROP], "B multi-frame super-res"),
             label(images["C_upscaled_realesr_general_x4v3"][CROP], "C Real-ESRGAN general x4v3 (2x)"),
             label(images["C_alt_realplksr"][CROP], "C alt: RealPLKSR 2x"),
             label(images["single_frame_lanczos2x"][CROP], "one frame + Lanczos 2x")]
    grid = np.vstack([np.hstack(crops[:3]), np.hstack(crops[3:])])
    cv2.imwrite(str(out_dir / "compare_crops.jpg"), grid, [cv2.IMWRITE_JPEG_QUALITY, 95])
    for src, name in ((jpg_a, "compare_enhanced.jpg"), (jpg_b, "compare_superres.jpg"), (jpg_c, "compare_upscaled.jpg"),
                      (work_dir / "truth.jpg", "compare_truth.jpg")):
        (out_dir / name).write_bytes(Path(src).read_bytes())
    result = {
        "setup": {
            "ground_truth": "op6.dng (OnePlus 6, 4656x3496 Bayer) collapsed 2x2 -> 2328x1748 linear RGB",
            "burst": "8 frames: truth warped by random shift (+-6 px) and rotation (+-0.15 deg), box-downsampled 2x, "
                     "RGGB mosaic 1164x874, shot+read noise (gain 1.5, read 4 DN at 10 bit)",
            "reference_frame": ref,
            "compared_at": f"{w}x{h}, all developed by darktable with style 'pretty' (truth via the LinearRaw path)",
            "crop": [CROP[0].start, CROP[0].stop, CROP[1].start, CROP[1].stop],
            "metrics": "PSNR over RGB 8-bit, SSIM on luma, hf_energy_ratio = high-pass energy vs truth, "
                       "hf_correlation = correlation of high-pass with truth (fake detail lowers it)",
        },
        "developed_vs_truth": scores,
        "linear_before_darktable_vs_truth": {k: {m: round(v, 4) for m, v in d.items()} for k, d in linear.items()},
        "timings_and_memory_synthetic_4mp": timings,
        "reports": {"A": {k: rep_a[k] for k in ("reference", "neutral", "merge_s", "develop_s")},
                    "B": rep_b, "C": rep_c},
        "darktable_runs": DT_RUNS,
    }
    if bench_json and Path(bench_json).exists():
        result["production_size_16mp_burst"] = json.loads(Path(bench_json).read_text())
    (out_dir / "compare.json").write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps({"developed_vs_truth": scores, "linear": result["linear_before_darktable_vs_truth"],
                      "timings": timings}, indent=2, default=str))


if __name__ == "__main__":
    main(*sys.argv[1:])
