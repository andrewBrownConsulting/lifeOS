import json
import shutil
import sys
import time
from pathlib import Path

from enhancer import pipeline


def _merge_job(paths, out_dng):
    report = pipeline.merge_burst(paths, out_dng)
    return {"s": round(report["read_s"] + report["merge_s"] + report["write_s"], 2), "neutral": report["neutral"],
            "peak_rss_mb": pipeline.peak_rss_mb()}


def cgroup_peak_mb():
    for p in ("/sys/fs/cgroup/memory.peak", "/sys/fs/cgroup/memory/memory.max_usage_in_bytes"):
        try:
            return round(int(Path(p).read_text().split()[0]) / 2 ** 20)
        except (OSError, ValueError):
            continue
    return None


def bench(burst_dir, out_dir, work_dir):
    name = burst_dir.name
    work = work_dir / name
    work.mkdir(parents=True, exist_ok=True)
    paths = [str(p) for p in sorted(burst_dir.glob("*-frame-*.dng"))]
    merged = work / f"{name}-merged.dng"
    row = {"burst": name, "frames": len(paths)}
    row["merge"] = pipeline.in_child(_merge_job, paths, str(merged))
    row["plain_develop"] = pipeline.darktable(merged, work / f"{name}-plain.jpg")
    jpg = work / f"{name}-enhanced.jpg"
    t0 = time.monotonic()
    row["denoise"] = pipeline.develop_enhanced(merged, jpg, "nind")
    row["denoise_total_s"] = round(time.monotonic() - t0, 2)
    upscaled, row["upscale"] = pipeline.make_upscaled(jpg, work, name)
    for p in (jpg, upscaled, work / f"{name}-plain.jpg"):
        shutil.copy2(p, out_dir / p.name)
    shutil.rmtree(work, ignore_errors=True)
    return row


def main(src, out, work):
    src, out, work = Path(src), Path(out), Path(work)
    out.mkdir(parents=True, exist_ok=True)
    names = sys.argv[4:] or sorted(p.name for p in src.iterdir() if p.is_dir())
    rows = [bench(src / n, out, work) for n in names]
    result = {"bursts": rows, "container_peak_mb": cgroup_peak_mb()}
    (out / "denoise_bench.json").write_text(json.dumps(result, indent=1, default=float))
    for r in rows:
        d = r["denoise"]
        print(r["burst"], "path", d["path"], "guard", d.get("guard"), "fallback", d.get("fallback"), flush=True)
    print(json.dumps(result, default=float))
    fell_back = [r["burst"] for r in rows if r["denoise"]["path"] != "nind"]
    if fell_back:
        sys.exit(f"nind path fell back on real bursts: {', '.join(fell_back)}")


if __name__ == "__main__":
    main(*sys.argv[1:4])
