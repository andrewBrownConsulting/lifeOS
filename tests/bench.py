import json
import resource
import shutil
import sys
import time
from pathlib import Path

from enhancer import pipeline
from tests import synth


def cgroup_peak():
    for p in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        try:
            return int(Path(p).read_text()) / 2 ** 20
        except (OSError, ValueError):
            pass
    return None


def generate(work):
    work = Path(work)
    shutil.rmtree(work, ignore_errors=True)
    t0 = time.monotonic()
    synth.make_burst(work / "frames", n=8)
    print(f"generated 8 frames in {time.monotonic() - t0:.1f}s")


def run(work, out):
    work, out = Path(work), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    frames = sorted((work / "frames").glob("frame-*.dng"))
    base = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024

    t0 = time.monotonic()
    report = pipeline.merge_burst(frames, work / "merged.dng")
    merge_total = time.monotonic() - t0
    merge_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    develop_s = pipeline.develop(work / "merged.dng", out / "burst_merged.jpg")
    dt_rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024

    t0 = time.monotonic()
    pipeline.merge_burst([frames[report["reference"]]], work / "single.dng")
    single_merge = time.monotonic() - t0
    single_dev = pipeline.develop(work / "single.dng", out / "burst_single.jpg")

    t0 = time.monotonic()
    sr_jpg, sr_report = pipeline.make_superres(frames, work, "bench", 2.0, report["neutral"])
    superres_total = time.monotonic() - t0
    sr_dt_rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024
    sr_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    t0 = time.monotonic()
    up_jpg, up_report = pipeline.make_upscaled(out / "burst_merged.jpg", work, "bench")
    upscaled_total = time.monotonic() - t0
    shutil.copy2(sr_jpg, out / "burst_superres.jpg")
    shutil.copy2(up_jpg, out / "burst_upscaled.jpg")

    result = {
        "frames": 8,
        "size": "4656x3496",
        "read_s": round(report["read_s"], 1),
        "align_merge_s": round(report["merge_s"], 1),
        "write_dng_s": round(report["write_s"], 1),
        "merge_stage_total_s": round(merge_total, 1),
        "darktable_develop_s": round(develop_s, 1),
        "burst_total_s": round(merge_total + develop_s, 1),
        "single_frame_total_s": round(single_merge + single_dev, 1),
        "peak_rss_python_mb_before_merge": round(base),
        "peak_rss_python_merge_mb": round(merge_rss),
        "peak_rss_darktable_mb": round(dt_rss),
        "container_memory_peak_mb": cgroup_peak(),
        "superres_total_s": round(superres_total, 1),
        "superres_compute_s": round(sr_report["superres_s"], 1),
        "superres_develop_s": round(sr_report["develop_s"], 1),
        "superres_tiles": sr_report["tiles"],
        "superres_overlap_mismatch_8bit": sr_report.get("overlap_mismatch_mean_8bit"),
        "peak_rss_python_after_superres_mb": round(sr_rss),
        "peak_rss_darktable_any_mb": round(sr_dt_rss),
        "upscaled_total_s": round(upscaled_total, 1),
        "upscaler": {k: up_report[k] for k in ("model", "device")},
        "three_outputs_total_s": round(merge_total + develop_s + superres_total + upscaled_total, 1),
        "reference_frame": report["reference"],
        "neutral": report["neutral"],
        "weights_mean": report["weights"],
    }
    (out / "bench.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    {"generate": generate, "run": run}[sys.argv[1]](*sys.argv[2:])
