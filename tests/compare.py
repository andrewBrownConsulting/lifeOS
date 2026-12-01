import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cv2
import numpy as np

from enhancer import dng, merge, pipeline, superres, upscale
from tests import demosaic, metrics, synth

CROP = (slice(1300, 1600), slice(1500, 1940))
OP6_DENOISE_SIGMA = 0.6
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
    rep = value[-1] if isinstance(value, tuple) and isinstance(value[-1], dict) else {}
    if "compute_peak_rss_mb" in rep:
        results[name]["child_peak_rss_mb"] = rep["compute_peak_rss_mb"]
    return value


def read_rgb(path):
    return cv2.imread(str(path), cv2.IMREAD_COLOR)[..., ::-1]


def label(img, text):
    img = np.ascontiguousarray(img[..., ::-1])
    cv2.rectangle(img, (0, 0), (img.shape[1], 26), (0, 0, 0), -1)
    cv2.putText(img, text, (6, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    return img


def detailed_crop(img, h=300, w=440, step=20):
    lap = np.abs(cv2.Laplacian(metrics.luma(img), cv2.CV_32F))
    box = cv2.boxFilter(lap, -1, (w, h), normalize=True, borderType=cv2.BORDER_CONSTANT)
    H, W = lap.shape
    best = max(((box[y + h // 2, x + w // 2], y, x) for y in range(32, H - h - 32, step)
                for x in range(32, W - w - 32, step)))
    return slice(best[1], best[1] + h), slice(best[2], best[2] + w)


def grid(panels, cols=4):
    blank = np.zeros_like(panels[0])
    panels = panels + [blank] * (-len(panels) % cols)
    return np.vstack([np.hstack(panels[i:i + cols]) for i in range(0, len(panels), cols)])


def rounded(d):
    return {k: round(v, 4) for k, v in d.items()}


def scene(name, truth, work_dir, out_dir, crop=None, plksr=False, keep_full=False):
    work = work_dir / name
    frames_dir = work / "frames"
    paths = synth.make_lowres_burst(frames_dir, truth, n=8)
    timings = {}
    jpg_a, _, rep_a = stage(timings, "A_merge_and_develop", lambda: pipeline.enhance(paths, work, "cmp"))
    ref, neutral = rep_a["reference"], rep_a["neutral"]
    jpg_b, rep_b = stage(timings, "B_superres_and_develop",
                         lambda: pipeline.make_superres(paths, work, "cmp", 2.0, neutral))
    jpg_c, rep_c = stage(timings, "C_upscale", lambda: pipeline.make_upscaled(jpg_a, work, "cmp"))
    a_img, b_img = read_rgb(jpg_a), read_rgb(jpg_b)
    h, w = b_img.shape[:2]
    gt_lin = synth.lowres_truth(frames_dir, truth, ref)[:h, :w]
    cfg = pipeline.color_config()
    meta = dict(neutral=neutral, color_matrix=cfg["color_matrix"], illuminant=cfg.get("calibration_illuminant", 21),
                unique_model=cfg.get("unique_camera_model", "photo-enhancer"))
    to16 = lambda x: np.rint(np.clip(x, 0, 1) * 65535).astype(np.uint16)
    stage(timings, "truth_develop", lambda: pipeline.develop_linear(to16(gt_lin), meta, work / "truth.jpg"))
    gt = read_rgb(work / "truth.jpg")

    frames = [dng.read_dng(p) for p in paths]
    planes, _ = merge.merge(frames)
    cfa = np.clip(merge.join(planes), 0, 1)
    up = lambda x: np.clip(cv2.resize(x, (w, h), interpolation=cv2.INTER_LANCZOS4), 0, 1)
    a_lin = {k: up(v) for k, v in demosaic.all_rggb(cfa).items()}
    sr_lin, _ = superres.superres(frames, 2.0)
    wb = np.float32(neutral)
    disp = lambda x: np.clip(np.clip(x, 0, 1) / wb / 0.6, 0, 1) ** (1 / 2.2)
    linear = {f"A_merged_{k}_lanczos2x": rounded(metrics.all_metrics(disp(v), disp(gt_lin))) for k, v in a_lin.items()}
    linear["B_superres"] = rounded(metrics.all_metrics(disp(sr_lin[:h, :w]), disp(gt_lin)))
    best = max(a_lin, key=lambda k: linear[f"A_merged_{k}_lanczos2x"]["psnr"])
    stage(timings, "A_prime_develop", lambda: pipeline.develop_linear(to16(a_lin[best]), meta, work / "aprime.jpg"))

    single = work / "single.dng"
    pipeline.merge_burst([paths[ref]], single)
    pipeline.develop(single, work / "single.jpg")
    lanczos = lambda img: cv2.resize(img, (w, h), interpolation=cv2.INTER_LANCZOS4)
    images = {
        "A_enhanced_lanczos2x": lanczos(a_img),
        f"A_prime_merged_{best}_lanczos2x_linear_same_develop_as_B": read_rgb(work / "aprime.jpg"),
        "B_superres": b_img,
        "C_upscaled_realesr_general_x4v3": read_rgb(jpg_c),
        "single_frame_lanczos2x": lanczos(read_rgb(work / "single.jpg")),
    }
    if plksr:
        images["C_alt_realplksr"] = stage(timings, "C_alt_realplksr_upscale", lambda: upscale.upscale_rgb(
            np.ascontiguousarray(a_img), 2.0, "realplksr"))[0]
    developed = {k: rounded(metrics.all_metrics(img, gt)) for k, img in images.items()}
    developed["truth"] = {"laplacian_var": round(metrics.detail(gt, gt)["laplacian_var"], 5)}

    crop = crop or detailed_crop(gt)
    titles = {"A_enhanced_lanczos2x": "A enhanced + Lanczos 2x",
              f"A_prime_merged_{best}_lanczos2x_linear_same_develop_as_B": f"A' merged {best} + Lanczos, LinearRaw",
              "B_superres": "B multi-frame super-res", "C_upscaled_realesr_general_x4v3": "C Real-ESRGAN x4v3 (2x)",
              "C_alt_realplksr": "C alt: RealPLKSR 2x", "single_frame_lanczos2x": "one frame + Lanczos 2x"}
    panels = [label(gt[crop], "ground truth")] + [label(images[k][crop], titles[k]) for k in images]
    crop_file = "compare_crops.jpg" if keep_full else f"compare_crops_{name}.jpg"
    cv2.imwrite(str(out_dir / crop_file), grid(panels), [cv2.IMWRITE_JPEG_QUALITY, 95])
    if keep_full:
        for src, fname in ((jpg_a, "compare_enhanced.jpg"), (jpg_b, "compare_superres.jpg"),
                           (jpg_c, "compare_upscaled.jpg"), (work / "aprime.jpg", "compare_enhanced_prime.jpg"),
                           (work / "truth.jpg", "compare_truth.jpg")):
            (out_dir / fname).write_bytes(Path(src).read_bytes())
    return {
        "reference_frame": ref,
        "compared_at": f"{w}x{h}",
        "crop": [crop[0].start, crop[0].stop, crop[1].start, crop[1].stop],
        "crop_file": crop_file,
        "a_prime_demosaic": best,
        "linear_before_darktable_vs_truth": linear,
        "developed_vs_truth": developed,
        "timings_and_memory": timings,
        "reports": {"A": {k: rep_a[k] for k in ("reference", "neutral", "merge_s", "develop_s")}, "B": rep_b,
                    "C": rep_c},
    }


def main(out_dir, work_dir, *bench_jsons):
    out_dir, work_dir = Path(out_dir), Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pipeline.subprocess = _Subprocess()
    scenes = {
        "op6_tuning_scene": scene("op6", synth.truth_rgb(denoise_sigma=OP6_DENOISE_SIGMA), work_dir, out_dir, CROP,
                                  plksr=True, keep_full=True),
    }
    if Path(synth.HELDOUT).exists():
        scenes["iphone_heldout_scene"] = scene("heldout", synth.linear_raw_truth(), work_dir, out_dir)
    result = {
        "setup": {
            "op6_tuning_scene": f"op6.dng (OnePlus 6) collapsed 2x2 -> 2328x1748 linear RGB, then Gaussian sigma "
                                f"{OP6_DENOISE_SIGMA} so the truth carries less sensor noise. The SR parameters were "
                                f"tuned on this scene, so it favours B.",
            "iphone_heldout_scene": "iPhone 14 Pro ProRAW (LinearRaw, LinearizationTable applied), area-downscaled 2x "
                                    "to 2016x1512 and exposure-normalised. Never used for tuning.",
            "burst": "8 frames per scene: truth warped by random shift (+-6 px) and rotation (+-0.15 deg), "
                     "box-downsampled 2x, RGGB mosaic, shot+read noise (gain 1.5, read 4 DN at 10 bit). Global "
                     "affine motion only: easier than a real handheld burst, and no moving subjects.",
            "variants": "A = the real pipeline (CFA DNG through darktable demosaic at 1x, then Lanczos 2x on the "
                        "JPEG). A' = the merged CFA demosaiced in Python (best of Malvar-He-Cutler / OpenCV EA by "
                        "linear PSNR, chosen per scene), Lanczos 2x in linear light, then the same LinearRaw develop "
                        "as B and the truth, so A', B and the truth differ only in how the 2x linear image was made.",
            "primary_metric": "linear_before_darktable_vs_truth. The developed numbers go through style 'pretty' "
                              "(sharpening and local contrast) and mostly measure how much leftover noise it "
                              "amplifies; they cannot rank the methods on their own.",
            "metrics": "PSNR over RGB, SSIM on luma, hf_energy_ratio = high-pass energy vs truth, hf_correlation = "
                       "correlation of high-pass with truth (fake detail lowers it)",
        },
        "scenes": scenes,
        "darktable_runs": DT_RUNS,
    }
    for bench in bench_jsons:
        if Path(bench).exists():
            result[Path(bench).stem] = json.loads(Path(bench).read_text())
    (out_dir / "compare.json").write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps({k: {"linear": v["linear_before_darktable_vs_truth"], "developed": v["developed_vs_truth"],
                          "timings": v["timings_and_memory"]} for k, v in scenes.items()}, indent=2, default=str))


if __name__ == "__main__":
    main(*sys.argv[1:])
