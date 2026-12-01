import json
import resource
import shutil
import sys
import threading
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


def _cgroup_now():
    try:
        return int(Path("/sys/fs/cgroup/memory.current").read_text()) / 2 ** 20
    except (OSError, ValueError):
        return None


def _status(field):
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith(field + ":"):
            return round(int(line.split()[1]) / 1024)
    return None


def _mock_process(work, urls, stop):
    from tests.mock_immich import MockImmich

    m = MockImmich().start()
    for i, seed in enumerate((21, 22)):
        paths = synth.make_burst(Path(work) / f"svc{i}", n=8, seed=seed)
        ids = [m.add_asset(p, f"2026-11-30T12:0{i}:00.000Z", created="2026-11-30T12:10:00.000Z") for p in paths]
        m.make_stack(ids)
    urls.put(m.url)
    stop.wait()
    urls.put([e[1] for e in m.events if e[0] == "upload"])
    m.stop()


def _rss_excluding(skip):
    total = 0
    for d in Path("/proc").iterdir():
        if not d.name.isdigit() or int(d.name) in skip:
            continue
        try:
            for line in (d / "status").read_text().splitlines():
                if line.startswith("VmRSS:"):
                    total += int(line.split()[1])
        except OSError:
            pass
    return round(total / 1024)


def _cgroup_anon():
    try:
        for line in Path("/sys/fs/cgroup/memory.stat").read_text().splitlines():
            if line.startswith("anon "):
                return round(int(line.split()[1]) / 2 ** 20)
    except OSError:
        pass
    return None


def service(work, out):
    import multiprocessing

    from enhancer.service import Config, Service, mem_available_mb
    from tests import compare

    work, out = Path(work), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    compare.record_darktable()
    ctx = multiprocessing.get_context("spawn")
    urls, stop = ctx.Queue(), ctx.Event()
    mock = ctx.Process(target=_mock_process, args=(str(work), urls, stop))
    mock.start()
    url = urls.get(timeout=300)
    skip = {mock.pid}
    stages, peak = [], {"service_processes_rss_max_mb": 0, "cgroup_anon_max_mb": 0, "host_available_min_mb": None}
    current = {}
    done = threading.Event()

    def sample():
        while not done.wait(0.25):
            rss, anon, avail = _rss_excluding(skip), _cgroup_anon(), mem_available_mb()
            peak["service_processes_rss_max_mb"] = max(peak["service_processes_rss_max_mb"], rss)
            current["max"] = max(current.get("max", 0), rss)
            if anon is not None:
                peak["cgroup_anon_max_mb"] = max(peak["cgroup_anon_max_mb"], anon)
            if avail is not None:
                low = peak["host_available_min_mb"]
                peak["host_available_min_mb"] = avail if low is None else min(low, avail)

    def timed(name, fn):
        def wrapper(*a, **kw):
            n, t0 = len(compare.DT_RUNS), time.monotonic()
            current["max"] = 0
            res = fn(*a, **kw)
            runs = compare.DT_RUNS[n:]
            stages.append({"stage": name, "s": round(time.monotonic() - t0, 1), "darktable_runs": len(runs),
                           "darktable_peak_rss_mb": max((r["peak_rss_mb"] for r in runs), default=None),
                           "child_peak_rss_mb": (res[-1] if isinstance(res[-1], dict) else {}).get(
                               "compute_peak_rss_mb"),
                           "service_processes_rss_max_mb": current["max"],
                           "service_rss_after_mb": _status("VmRSS"),
                           **({"denoise": {k: res[2]["denoise"].get(k) for k in ("path", "fallback")}}
                              if name == "enhance" else {})})
            return res
        return wrapper

    for name in ("enhance", "make_superres", "make_upscaled"):
        setattr(pipeline, name, timed(name, getattr(pipeline, name)))
    threading.Thread(target=sample, daemon=True).start()
    cfg = Config(url=url, api_key="test-key", data_dir=work / "svcdata", delete_frames="keep", min_free_mb=0)
    t0 = time.monotonic()
    res = Service(cfg).run_once()
    done.set()
    stop.set()
    uploads = urls.get(timeout=60)
    mock.join(30)
    result = {"results": res, "total_s": round(time.monotonic() - t0, 1), "stages": stages, **peak,
              "service_peak_rss_mb": _status("VmHWM"), "container_memory_peak_mb_incl_page_cache_and_mock":
              cgroup_peak(), "dt_tile_mp": pipeline.os.environ.get("DT_TILE_MP", "8"), "uploads": uploads,
              "note": "service_processes_rss = the service and its darktable / child processes, without the mock "
                      "Immich (a separate process here). cgroup_anon includes the mock's in-memory uploads."}
    (out / "bench_service.json").write_text(json.dumps(result, indent=2, default=str))
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    {"generate": generate, "run": run, "service": service}[sys.argv[1]](*sys.argv[2:])
