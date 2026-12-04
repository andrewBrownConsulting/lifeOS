import json
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from enhancer import pipeline
from enhancer.listener import Listener
from enhancer.service import Config, LowMemory, Service
from tests import synth
from tests.mock_immich import MockImmich
from tests.test_e2e import CAPTURED, LATER, UPLOADED, Killed, burst, retry_now, trashes

NAME = "PhoneOS-20261130-120000"


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    return synth.make_burst(tmp_path_factory.mktemp("frames"), n=4, crop=(400, 600), seed=9)


@pytest.fixture
def mock():
    m = MockImmich().start()
    yield m
    m.stop()


class Fakes:
    def __init__(self, monkeypatch):
        self.fail = {"superres": 0, "upscaled": 0}
        self.kill = set()
        self.calls = {"superres": 0, "upscaled": 0}
        self.before_gate = lambda: None
        self.rng = np.random.default_rng(1)
        monkeypatch.setattr(pipeline, "make_superres", self.superres)
        monkeypatch.setattr(pipeline, "make_upscaled", self.upscaled)

    def _jpeg(self, kind, work_dir, name):
        self.calls[kind] += 1
        if kind in self.kill:
            self.kill.discard(kind)
            raise Killed()
        if self.fail[kind]:
            self.fail[kind] -= 1
            raise RuntimeError(f"{kind} exploded")
        Path(work_dir).mkdir(parents=True, exist_ok=True)
        out = Path(work_dir) / f"{name}-{kind}.jpg"
        cv2.imwrite(str(out), self.rng.integers(0, 255, (32, 48, 3), dtype=np.uint8))
        return out, {"fake": True}

    def superres(self, paths, work_dir, name, scale=2.0, neutral=None, gate=None):
        assert len(paths) == 4 and all(Path(p).exists() for p in paths)
        assert neutral and len(neutral) == 3
        self.before_gate()
        gate()
        return self._jpeg("superres", work_dir, name)

    def upscaled(self, enhanced_jpg, work_dir, name, factor=2.0):
        assert Path(enhanced_jpg).read_bytes()[:2] == b"\xff\xd8"
        return self._jpeg("upscaled", work_dir, name)


@pytest.fixture
def fakes(monkeypatch):
    return Fakes(monkeypatch)


def service(mock, tmp_path, **kw):
    cfg = Config(url=mock.url, api_key="test-key", data_dir=tmp_path / "data", **{"denoise": "off", **kw})
    return Service(cfg, now=LATER, mem_available=lambda: None)


def uploaded(mock):
    return {e[1].removeprefix(NAME + "-"): e[2] for e in mock.events if e[0] == "upload"}


def upload_names(mock):
    return [e[1].removeprefix(NAME + "-") for e in mock.events if e[0] == "upload"]


def output_stack(mock):
    up = uploaded(mock)
    sid = mock.assets[up["enhanced.jpg"]]["stack"]["id"]
    s = mock.stacks[sid]
    names = {v: k for k, v in up.items()}
    return s["primaryAssetId"] == up["enhanced.jpg"], [names[a] for a in s["assetIds"]]


ALL = ["enhanced.jpg", "superres.jpg", "upscaled.jpg", "merged.dng"]


def test_four_outputs_in_one_stack_enhanced_first(mock, frames, tmp_path, fakes):
    ids = burst(mock, frames)
    svc = service(mock, tmp_path)
    res = svc.run_once()
    assert list(res.values()) == ["done"]
    assert upload_names(mock) == ["enhanced.jpg", "merged.dng", "superres.jpg", "upscaled.jpg"]
    assert all(e[3] == CAPTURED for e in mock.events if e[0] == "upload")
    assert output_stack(mock) == (True, ALL)
    stacks = [e[1] for e in mock.events if e[0] == "stack"]
    up = uploaded(mock)
    assert stacks[-1] == [up[k] for k in ALL]
    assert trashes(mock) == [("trash", ids, True)]
    assert mock.names().index("trash") > max(i for i, e in enumerate(mock.events) if e[0] == "stack")
    row = svc.state.get(next(iter(res)))
    assert row["status"] == "done" and row["outputs"]["missing"] == []
    assert service(mock, tmp_path).run_once() == {}


@pytest.mark.parametrize("broken,other", [("superres", "upscaled"), ("upscaled", "superres")])
def test_failed_extra_ships_the_rest_and_is_retried_later(mock, frames, tmp_path, fakes, broken, other):
    ids = burst(mock, frames)
    fakes.fail[broken] = 1
    svc = service(mock, tmp_path)
    res = svc.run_once()
    key = next(iter(res))
    assert list(res.values()) == ["partial"]
    row = svc.state.get(key)
    assert row["status"] == "partial" and row["outputs"]["missing"] == [broken]
    assert row["outputs"]["extras"][broken]["attempts"] == 1
    assert row["next_try"] > time.time() + 600
    expect = [k for k in ALL if not k.startswith(broken)]
    assert sorted(upload_names(mock)) == sorted(expect)
    assert output_stack(mock) == (True, expect)
    assert trashes(mock) == [] and not mock.deleted
    assert service(mock, tmp_path).run_once() == {}
    retry_now(svc)
    assert list(service(mock, tmp_path).run_once().values()) == ["done"]
    names = upload_names(mock)
    assert sorted(names) == sorted(ALL) and len(names) == 4
    assert names[-1] == f"{broken}.jpg"
    assert fakes.calls[other] == 1 and fakes.calls[broken] == 2
    assert output_stack(mock) == (True, ALL)
    assert trashes(mock) == [("trash", ids, True)]
    assert "upload-duplicate" not in mock.names()


def test_extra_gives_up_after_max_attempts(mock, frames, tmp_path, fakes):
    ids = burst(mock, frames)
    fakes.fail["superres"] = 99
    svc = service(mock, tmp_path, extra_max_attempts=2)
    assert list(svc.run_once().values()) == ["partial"]
    retry_now(svc)
    res = svc.run_once()
    assert list(res.values()) == ["done"]
    assert fakes.calls["superres"] == 2 and fakes.calls["upscaled"] == 1
    row = svc.state.get(next(iter(res)))
    assert row["outputs"]["missing"] == ["superres"]
    assert "exploded" in row["outputs"]["extras"]["superres"]["error"]
    assert output_stack(mock) == (True, ["enhanced.jpg", "upscaled.jpg", "merged.dng"])
    assert trashes(mock) == [("trash", ids, True)]
    assert service(mock, tmp_path).run_once() == {}


def test_kill_during_extra_counts_an_attempt(mock, frames, tmp_path, fakes):
    burst(mock, frames)
    fakes.kill = {"superres"}
    svc = service(mock, tmp_path, extra_max_attempts=1)
    with pytest.raises(Killed):
        svc.run_once()
    assert output_stack(mock) == (True, ["enhanced.jpg", "merged.dng"])
    res = service(mock, tmp_path, extra_max_attempts=1).run_once()
    assert list(res.values()) == ["done"]
    assert fakes.calls["superres"] == 1
    assert upload_names(mock) == ["enhanced.jpg", "merged.dng", "upscaled.jpg"]


def test_kill_after_extra_upload_restacks_without_reupload(mock, frames, tmp_path, fakes):
    burst(mock, frames)
    svc = service(mock, tmp_path)
    real = svc.client.create_stack
    calls = {"n": 0}

    def second_stack_dies(ids):
        calls["n"] += 1
        if calls["n"] == 2:
            raise Killed()
        return real(ids)

    svc.client.create_stack = second_stack_dies
    with pytest.raises(Killed):
        svc.run_once()
    assert list(service(mock, tmp_path).run_once().values()) == ["done"]
    assert sorted(upload_names(mock)) == sorted(ALL) and len(upload_names(mock)) == 4
    assert output_stack(mock) == (True, ALL)


@pytest.mark.parametrize("sr,up,expect", [
    (False, True, ["enhanced.jpg", "upscaled.jpg", "merged.dng"]),
    (True, False, ["enhanced.jpg", "superres.jpg", "merged.dng"]),
    (False, False, ["enhanced.jpg", "merged.dng"]),
])
def test_switches(mock, frames, tmp_path, fakes, sr, up, expect):
    burst(mock, frames)
    res = service(mock, tmp_path, output_superres=sr, output_upscaled=up).run_once()
    assert list(res.values()) == ["done"]
    assert sorted(upload_names(mock)) == sorted(expect)
    assert output_stack(mock) == (True, expect)
    assert fakes.calls == {"superres": int(sr), "upscaled": int(up)}


def test_switches_from_env(monkeypatch):
    for k, v in {"OUTPUT_SUPERRES": "false", "OUTPUT_UPSCALED": "", "SR_SCALE": "1.5"}.items():
        monkeypatch.setenv(k, v)
    cfg = Config.from_env()
    assert (cfg.output_superres, cfg.output_upscaled, cfg.sr_scale, cfg.extras) == (False, True, 1.5, ["upscaled"])
    monkeypatch.delenv("OUTPUT_SUPERRES")
    assert Config.from_env().extras == ["superres", "upscaled"]


def test_keep_mode_keeps_frames_with_all_outputs(mock, frames, tmp_path, fakes):
    ids = burst(mock, frames)
    fakes.fail["superres"] = 1
    svc = service(mock, tmp_path, delete_frames="keep")
    assert list(svc.run_once().values()) == ["partial"]
    retry_now(svc)
    assert list(svc.run_once().values()) == ["done"]
    assert trashes(mock) == [] and not mock.deleted
    assert not any(mock.assets[i]["isTrashed"] for i in ids)
    assert output_stack(mock) == (True, ALL)


def test_dry_run_previews_all_outputs(mock, frames, tmp_path, fakes):
    burst(mock, frames)
    res = service(mock, tmp_path, dry_run=True).run_once()
    assert list(res.values()) == ["dry-run"]
    assert set(mock.names()) == {"download"}
    kept = sorted(p.name.removeprefix(NAME + "-") for p in (tmp_path / "data" / "dry-run").rglob("*.jpg"))
    assert kept == ["enhanced.jpg", "superres.jpg", "upscaled.jpg"]


def test_real_outputs_end_to_end(mock, frames, tmp_path):
    burst(mock, frames)
    svc = service(mock, tmp_path, denoise="nind")
    res = svc.run_once()
    assert list(res.values()) == ["done"], svc.state.rows()
    report = svc.state.get(next(iter(res)))["outputs"]["report"]["denoise"]
    assert report["requested"] == "nind" and report["path"] in ("nind", "darktable"), report
    assert "guard" in report, report
    assert output_stack(mock) == (True, ALL)
    up = uploaded(mock)
    dims = {}
    for k in ("enhanced.jpg", "superres.jpg", "upscaled.jpg"):
        img = cv2.imdecode(np.frombuffer(mock.blobs[up[k]], np.uint8), cv2.IMREAD_COLOR)
        dims[k] = img.shape[:2]
    h, w = dims["enhanced.jpg"]
    for k in ("superres.jpg", "upscaled.jpg"):
        assert abs(dims[k][0] - 2 * h) <= 16 and abs(dims[k][1] - 2 * w) <= 16, dims
    assert all(mock.blobs[up[k]].find(b"ICC_PROFILE") > 0 for k in ("superres.jpg", "upscaled.jpg"))


def test_partial_burst_is_retried_by_timer_with_no_other_events(frames, tmp_path, fakes):
    m = MockImmich().start().start_socket()
    lst = None
    try:
        ids = burst(m, frames)
        fakes.fail["superres"] = 2
        cfg = Config(url=m.url, api_key="test-key", data_dir=tmp_path / "data", settle_seconds=0, quiet_seconds=0.5,
                     reconnect_max_seconds=1, extra_retry_seconds=1, delete_frames="keep", denoise="off")
        svc = Service(cfg, mem_available=lambda: None)
        lst = Listener(svc, cfg, socket_url=m.socket_url).start()
        end = time.time() + 120
        while time.time() < end and fakes.calls["superres"] < 3:
            time.sleep(0.1)
        time.sleep(1)
        assert fakes.calls["superres"] == 3, (fakes.calls, lst.scans)
        assert lst.scans.count("timer") >= 2, lst.scans
        assert output_stack(m) == (True, ALL)
        assert sorted(upload_names(m)) == sorted(ALL) and len(upload_names(m)) == 4
        assert [r[1] for r in svc.state.rows()] == ["done"]
        assert not m.deleted and not trashes(m)
    finally:
        if lst:
            lst.stop()
        m.stop()


def test_low_memory_before_a_develop_defers_without_using_an_attempt(mock, frames, tmp_path, fakes):
    burst(mock, frames)
    free = {"mb": 99999}
    cfg = Config(url=mock.url, api_key="test-key", data_dir=tmp_path / "data", min_free_mb=4000, denoise="off")
    fakes.before_gate = lambda: free.update(mb=100)
    svc = Service(cfg, now=LATER, mem_available=lambda: free["mb"])
    res = svc.run_once()
    key = next(iter(res))
    assert list(res.values()) == ["low-memory"]
    assert svc.state.get(key)["outputs"]["extras"]["superres"]["attempts"] == 0
    assert output_stack(mock) == (True, ["enhanced.jpg", "merged.dng"])
    assert svc.next_wake is not None
    fakes.before_gate = lambda: None
    free["mb"] = 99999
    assert list(Service(cfg, now=LATER, mem_available=lambda: free["mb"]).run_once().values()) == ["done"]
    assert output_stack(mock) == (True, ALL)
    assert fakes.calls["superres"] == 1


def test_develop_linear_checks_memory_before_every_strip(tmp_path, monkeypatch):
    import tifffile

    developed = []

    def fake_develop(in_dng, out_jpg, quality=92, style="pretty"):
        h, w = tifffile.imread(in_dng).shape[:2]
        developed.append((h, w))
        cv2.imwrite(str(out_jpg), np.full((h, w, 3), 128, np.uint8))

    monkeypatch.setattr(pipeline, "develop", fake_develop)
    rgb = np.full((600, 200, 3), 20000, np.uint16)
    meta = dict(neutral=[0.5, 1, 0.7], color_matrix=[[1, 0, 0], [0, 1, 0], [0, 0, 1]])
    calls = []
    rep = pipeline.develop_linear(rgb, meta, tmp_path / "ok.jpg", max_mp=0.04, overlap=32, gate=lambda: calls.append(1))
    assert rep["tiles"] == len(calls) == len(developed) > 2

    def third_strip_low():
        if len(developed) == 2:
            raise LowMemory("only 100 MB available")

    developed.clear()
    with pytest.raises(LowMemory):
        pipeline.develop_linear(rgb, meta, tmp_path / "low.jpg", max_mp=0.04, overlap=32, gate=third_strip_low)
    assert len(developed) == 2 and not (tmp_path / "low.jpg").exists()


def test_extras_run_in_a_child_so_the_service_keeps_no_model_or_jit(frames, tmp_path):
    code = """
import json, sys
from pathlib import Path
from enhancer import pipeline
paths = [Path(p) for p in json.loads(sys.argv[1])]
out = Path(sys.argv[2])
jpg, _, rep = pipeline.enhance(paths, out, "child")
pipeline.make_superres(paths, out, "child", 2.0, rep["neutral"])
pipeline.make_upscaled(jpg, out, "child")
from enhancer import upscale
print(json.dumps({"compiled": len(upscale._compiled), "openvino": "openvino" in sys.modules,
                  "numba_jit": "numba.core.registry" in sys.modules and bool(
                      __import__("enhancer.superres").superres._accumulate.signatures),
                  "npy_left": [p.name for p in out.glob("*.npy")]}))
"""
    res = subprocess.run([sys.executable, "-c", code, json.dumps([str(p) for p in frames]), str(tmp_path)],
                         capture_output=True, text=True, timeout=600)
    assert res.returncode == 0, res.stderr[-3000:]
    state = json.loads(res.stdout.strip().splitlines()[-1])
    assert state == {"compiled": 0, "openvino": False, "numba_jit": False, "npy_left": []}
    assert (tmp_path / "child-superres.jpg").exists() and (tmp_path / "child-upscaled.jpg").exists()
