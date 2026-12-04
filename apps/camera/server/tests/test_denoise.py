from pathlib import Path

import cv2
import numpy as np
import pytest
import tifffile

from enhancer import denoise, dng, pipeline
from enhancer.pipeline import LowMemory, OutOfMemory


def scene(h, w):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    bgr = np.stack([0.3 + 0.2 * x / w, 0.4 + 0.2 * y / h, 0.5 - 0.2 * x / w], axis=2)
    bgr[h // 4:h // 2, w // 4:w // 2] = (0.85, 0.35, 0.10)
    return bgr


def write_cfa(path, h=300, w=400, dead_rows=0, black=0, orientation=1, seed=0):
    rng = np.random.default_rng(seed)
    cfa = rng.integers(black + 2000, black + 30000, (h, w), dtype=np.uint16)
    if dead_rows:
        cfa[-dead_rows:] = 0
    dng.write_dng(path, cfa, "RGGB", white=65535, black=black, neutral=[0.6, 1.0, 0.4],
                  color_matrix=[[1, 0, 0], [0, 1, 0], [0, 0, 1]], orientation=orientation, make="OnePlus",
                  model="OnePlus 6 IMX371")
    return path


def test_run_tiled_is_seamless_for_identity_and_2x():
    rng = np.random.default_rng(1)
    x = rng.random((3, 700, 1100), dtype=np.float32)
    out, tiles = denoise.run_tiled(lambda b: b[0], x, 256, 32)
    assert tiles > 4 and np.array_equal(out, x)
    up = lambda b: np.repeat(np.repeat(b[0, :3], 2, axis=1), 2, axis=2)
    out, _ = denoise.run_tiled(up, x, 128, 16, scale=2, c_out=3)
    assert np.array_equal(out, np.repeat(np.repeat(x, 2, axis=1), 2, axis=2))


def test_run_tiled_pads_images_smaller_than_one_tile():
    x = np.random.default_rng(2).random((4, 40, 70), dtype=np.float32)
    seen = []
    out, tiles = denoise.run_tiled(lambda b: seen.append(b.shape) or b[0, :3], x, 512, 32, c_out=3)
    assert tiles == 1 and seen == [(1, 4, 512, 512)]
    assert np.array_equal(out, x[:3])


def test_fit_color_recovers_a_known_matrix():
    rng = np.random.default_rng(3)
    ref = rng.uniform(0.05, 0.8, (256, 256, 3)).astype(np.float32)
    m = np.array([[0.9, 0.1, 0.0], [0.05, 0.85, 0.02], [-0.08, 0.3, 0.95]], np.float32)
    seen = (ref.reshape(-1, 3) @ np.linalg.inv(m)).reshape(ref.shape).astype(np.float32)
    assert np.allclose(denoise.fit_color(ref, seen), m, atol=0.02)


def fake_rawnind(batch):
    x = batch[0]
    rgb = np.stack([x[0], (x[1] + x[2]) / 2, x[3]])
    return np.repeat(np.repeat(rgb, 2, axis=1), 2, axis=2)


def test_rawnind_packs_rggb_with_white_balance_and_returns_full_res(tmp_path):
    rgb = scene(240, 320)[..., ::-1]
    neutral = [0.6, 1.0, 0.4]
    cfa = np.zeros((240, 320), np.float32)
    cfa[0::2, 0::2] = rgb[0::2, 0::2, 0] * neutral[0]
    cfa[0::2, 1::2] = rgb[0::2, 1::2, 1]
    cfa[1::2, 0::2] = rgb[1::2, 0::2, 1]
    cfa[1::2, 1::2] = rgb[1::2, 1::2, 2] * neutral[2]
    cfa16 = np.rint(cfa * 65535).astype(np.uint16)
    seen = []
    out, rep = denoise.rawnind(cfa16, "RGGB", neutral, infer=lambda b: seen.append(b.copy()) or fake_rawnind(b))
    assert out.shape == (240, 320, 3) and np.isfinite(out).all()
    packed = seen[0][0, :, 32:152, 32:192]
    assert np.allclose(packed[0], rgb[0::2, 0::2, 0], atol=1e-3)
    assert np.allclose(packed[3], rgb[1::2, 1::2, 2], atol=1e-3)
    ref = denoise.demosaic_ref(cfa16)
    assert abs(float(out.mean()) - float(ref.mean())) < 0.02
    assert rep["rawnind_tiles"] == 1 and len(rep["color_fit"]) == 3
    with pytest.raises(ValueError):
        denoise.rawnind(cfa16, "BGGR", neutral, infer=fake_rawnind)
    with pytest.raises(denoise.NotFinite):
        denoise.rawnind(cfa16, "RGGB", neutral, infer=lambda b: fake_rawnind(b) * np.nan)


def to8(bgr):
    return np.clip(bgr * 255 + 0.5, 0, 255).astype(np.uint8)


def teal(bgr):
    out = bgr.copy()
    blue = (out[..., 0] > 0.7) & (out[..., 2] < 0.2)
    out[blue] = (0.6, 0.55, 0.2)
    return out


def test_colour_guard_passes_noise_and_catches_teal_jacket():
    ref = scene(600, 800)
    noisy = np.clip(ref + np.random.default_rng(4).normal(0, 0.02, ref.shape), 0, 1)
    ok = denoise.color_guard(to8(noisy), to8(cv2.resize(ref, (400, 300), interpolation=cv2.INTER_AREA)))
    assert ok["ok"] and ok["blue_px"] > 200, ok
    bad = denoise.color_guard(to8(teal(ref)), to8(ref))
    assert not bad["ok"] and "blue" in bad["why"], bad
    rotated = denoise.color_guard(to8(ref.transpose(1, 0, 2)), to8(ref))
    assert not rotated["ok"] and "shape" in rotated["why"]


class FakeCompiled:
    def __init__(self, fn):
        self.fn = fn

    def create_infer_request(self):
        return self

    def infer(self, inputs):
        return [self.fn(inputs[0])[None]]


class FakeDarktable:
    def __init__(self, fail_styles=()):
        self.calls = []
        self.fail_styles = set(fail_styles)

    def __call__(self, in_path, out_path, style="pretty", quality=92, max_side=None, timeout=1800):
        self.calls.append((Path(in_path).suffix, Path(out_path).suffix, style, max_side))
        if style in self.fail_styles:
            raise RuntimeError(f"darktable-cli failed (1): style {style}")
        h, w = tifffile.imread(in_path).shape[:2]
        img = scene(h, w)
        if max_side:
            s = max_side / max(h, w)
            img = cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
        if Path(out_path).suffix == ".tif":
            cv2.imwrite(str(out_path), np.rint(img * 65535).astype(np.uint16))
        else:
            cv2.imwrite(str(out_path), to8(img))
        return {"s": 0.01, "rss_mb": 1}

    def styles(self):
        return [c[2] for c in self.calls if c[3] is None and c[1] == ".jpg"]


@pytest.fixture
def fake_models(monkeypatch):
    state = {"nind": lambda b: b[0]}

    def compile_model(spec, device="CPU"):
        if spec is denoise.RAWNIND:
            return FakeCompiled(fake_rawnind), "CPU"
        return FakeCompiled(lambda b: state["nind"](b)), "GPU"

    monkeypatch.setattr(denoise, "compile_model", compile_model)
    monkeypatch.setattr(pipeline, "in_child", lambda fn, *args: fn(*args))
    return state


def test_nind_path_develops_reference_rawnind_16bit_then_nind(tmp_path, monkeypatch, fake_models):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)
    merged = write_cfa(tmp_path / "b-merged.dng")
    out = tmp_path / "b-enhanced.jpg"
    rep = pipeline.develop_enhanced(merged, out, "nind")
    assert rep["path"] == "nind" and rep["guard"]["ok"], rep
    assert dt.calls == [(".dng", ".jpg", "pretty", pipeline.GUARD_REF_SIDE), (".dng", ".tif", "pretty", None)]
    assert rep["rawnind"]["rawnind_device"] == "CPU" and rep["nind"]["nind_device"] == "GPU"
    assert cv2.imread(str(out)).shape[:2] == (300, 400)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["b-enhanced.jpg", "b-merged.dng"]


def test_colour_drift_falls_back_to_darktable_denoise(tmp_path, monkeypatch, fake_models):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)
    fake_models["nind"] = lambda b: teal(b[0].transpose(1, 2, 0)[..., ::-1])[..., ::-1].transpose(2, 0, 1)
    out = tmp_path / "b-enhanced.jpg"
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "b-merged.dng"), out, "nind")
    assert rep["path"] == "darktable" and rep["fallback"].startswith("colour guard:") and "blue" in rep["fallback"], rep
    assert dt.styles() == [pipeline.DENOISE_STYLE]
    assert out.exists() and not list(tmp_path.glob("*.nind.jpg"))


def test_nan_from_gpu_retries_nind_on_cpu(tmp_path, monkeypatch, fake_models):
    monkeypatch.setattr(pipeline, "darktable", FakeDarktable())
    devices = []

    def compile_model(spec, device="CPU"):
        if spec is denoise.RAWNIND:
            return FakeCompiled(fake_rawnind), "CPU"
        devices.append(device)
        return FakeCompiled(lambda b: b[0] * (np.nan if device != "CPU" else 1)), "GPU" if device != "CPU" else "CPU"

    monkeypatch.setattr(denoise, "compile_model", compile_model)
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "nind")
    assert rep["path"] == "nind" and rep["nind"]["nind_device"] == "CPU" and devices == ["auto", "CPU"], rep


@pytest.mark.parametrize("boom", [RuntimeError("openvino died"), MemoryError(), denoise.NotFinite("nan")])
def test_any_ai_failure_falls_back_to_darktable(tmp_path, monkeypatch, boom):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)

    def broken(*a, **k):
        raise boom

    monkeypatch.setattr(pipeline, "develop_nind", broken)
    out = tmp_path / "e.jpg"
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), out, "nind")
    assert rep["path"] == "darktable" and rep["requested"] == "nind" and rep["fallback"], rep
    assert dt.styles() == [pipeline.DENOISE_STYLE] and out.exists()


def test_failed_darktable_denoise_still_ships_plain_develop(tmp_path, monkeypatch):
    dt = FakeDarktable(fail_styles={pipeline.DENOISE_STYLE})
    monkeypatch.setattr(pipeline, "darktable", dt)
    monkeypatch.setattr(pipeline, "develop_nind", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")))
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "nind")
    assert rep["path"] == "off" and "RuntimeError: x" in rep["fallback"] and "style" in rep["fallback"]
    assert dt.styles() == [pipeline.DENOISE_STYLE, "pretty"]


def test_low_memory_is_not_a_failure_to_fall_back_from(tmp_path, monkeypatch):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)

    def low():
        raise LowMemory("only 100 MB")

    with pytest.raises(LowMemory):
        pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "nind", gate=low)
    assert dt.calls == []


@pytest.mark.parametrize("mode,styles", [("off", ["pretty"]), ("darktable", [pipeline.DENOISE_STYLE])])
def test_switch_selects_the_develop(tmp_path, monkeypatch, mode, styles):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)
    monkeypatch.setattr(pipeline, "develop_nind", lambda *a, **k: pytest.fail("AI path used"))
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", mode)
    assert rep["path"] == mode and dt.styles() == styles
    with pytest.raises(ValueError):
        pipeline.develop_enhanced(tmp_path / "m.dng", tmp_path / "e.jpg", "fancy")


def test_denoise_switch_from_env(monkeypatch):
    from enhancer.service import Config

    monkeypatch.delenv("DENOISE", raising=False)
    assert Config.from_env().denoise == "nind"
    for raw, want in (("darktable", "darktable"), (" OFF ", "off"), ("bogus", "nind")):
        monkeypatch.setenv("DENOISE", raw)
        assert Config.from_env().denoise == want


def test_dead_sensor_rows_are_trimmed(tmp_path):
    f = dng.read_dng(write_cfa(tmp_path / "f.dng", 300, 400, dead_rows=20, black=256))
    assert f.cfa.shape == (280, 400) and f.neutral == pytest.approx((0.6, 1.0, 0.4))
    cfa = np.full((10, 12), 500, np.uint16)
    cfa[0], cfa[:, -3:] = 0, 0
    assert dng.dead_edges(cfa, 256) == (2, 0, 0, 4)
    assert dng.dead_edges(np.zeros((4, 4), np.uint16), 0) == (0, 0, 0, 0)


def test_rewrite_merged_trims_old_dngs_and_keeps_white_balance(tmp_path):
    old = write_cfa(tmp_path / "old.dng", 300, 400, dead_rows=20, orientation=8)
    rep = pipeline.rewrite_merged(old, tmp_path / "new.dng")
    f = dng.read_dng(tmp_path / "new.dng")
    kept = 280 - pipeline.OLD_MERGE_MARGIN
    assert rep["size"] == [kept, 400] and f.cfa.shape == (kept, 400) and f.orientation == 8
    assert rep["trimmed"] == [0, 20 + pipeline.OLD_MERGE_MARGIN, 0, 0]
    assert f.neutral == pytest.approx((0.6, 1.0, 0.4), abs=1e-4)
    with tifffile.TiffFile(tmp_path / "new.dng") as t:
        assert t.pages[0].shape == (kept, 400)


def test_rewrite_merged_drops_rows_an_old_merge_darkened_next_to_the_dead_band(tmp_path):
    cfa = np.full((300, 400), 20000, np.uint16)
    cfa[-20:] = 0
    cfa[-26:-20] = 18000
    dng.write_dng(tmp_path / "old.dng", cfa, "RGGB", neutral=[0.6, 1.0, 0.4], orientation=8)
    pipeline.rewrite_merged(tmp_path / "old.dng", tmp_path / "new.dng")
    f = dng.read_dng(tmp_path / "new.dng")
    assert f.cfa.min() == 20000 and f.cfa.shape[1] == 400
    untouched = write_cfa(tmp_path / "clean.dng", 300, 400)
    assert pipeline.rewrite_merged(untouched, tmp_path / "clean2.dng")["size"] == [300, 400]


def test_a_burst_is_trimmed_by_the_dead_rows_every_frame_shares(tmp_path):
    paths = [write_cfa(tmp_path / "a.dng", dead_rows=20, seed=1), write_cfa(tmp_path / "b.dng", dead_rows=24, seed=2),
             tmp_path / "dark.dng"]
    dng.write_dng(paths[2], np.zeros((300, 400), np.uint16), "RGGB", neutral=[0.6, 1.0, 0.4])
    frames = pipeline.read_burst(paths)
    assert {f.cfa.shape for f in frames} == {(280, 400)}
    assert dng.common_dead_edges([dng.read_dng(paths[2], trim=False)]) == (0, 0, 0, 0)


def test_darktable_killed_by_the_kernel_is_out_of_memory_not_a_failure(tmp_path, monkeypatch):
    script = tmp_path / "dt.sh"
    script.write_text("#!/bin/sh\nkill -9 $$\n")
    script.chmod(0o755)
    monkeypatch.setenv("DARKTABLE_CLI", str(script))
    monkeypatch.setenv("DT_CONFIG_TEMPLATE", str(tmp_path))
    with pytest.raises(OutOfMemory):
        pipeline.darktable(tmp_path / "in.dng", tmp_path / "out.jpg")
    script.write_text("#!/bin/sh\nsleep 5\n")
    with pytest.raises(RuntimeError) as e:
        pipeline.darktable(tmp_path / "in.dng", tmp_path / "out.jpg", timeout=0.2)
    assert not isinstance(e.value, OutOfMemory)


def _suicide():
    import os
    import signal

    os.kill(os.getpid(), signal.SIGKILL)


def test_a_killed_child_is_out_of_memory():
    with pytest.raises(OutOfMemory):
        pipeline.in_child(_suicide)


def test_nind_out_of_memory_retries_once_then_falls_back(tmp_path, monkeypatch):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)
    runs = []

    def nind(merged, out, gate):
        runs.append(1)
        if len(runs) <= fails:
            raise OutOfMemory("killed")
        cv2.imwrite(str(out), np.zeros((8, 8, 3), np.uint8))
        return {"guard": {"ok": True}}

    monkeypatch.setattr(pipeline, "develop_nind", nind)
    fails = 1
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "nind")
    assert rep["path"] == "nind" and rep["oom_attempts"] == 1 and len(runs) == 2 and dt.calls == []
    assert "fallback" not in rep
    runs.clear()
    fails = 2
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "nind")
    assert rep["path"] == "darktable" and rep["fallback"].startswith("OutOfMemory") and len(runs) == 2
    assert dt.styles() == [pipeline.DENOISE_STYLE]


def test_out_of_memory_in_the_darktable_develop_defers_the_burst(tmp_path, monkeypatch):
    def oom(*a, **k):
        raise OutOfMemory("killed")

    monkeypatch.setattr(pipeline, "darktable", oom)
    with pytest.raises(OutOfMemory):
        pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "darktable")


def test_bursts_above_the_size_limit_skip_the_ai_path(tmp_path, monkeypatch):
    dt = FakeDarktable()
    monkeypatch.setattr(pipeline, "darktable", dt)
    monkeypatch.setattr(pipeline, "develop_nind", lambda *a, **k: pytest.fail("AI path used"))
    monkeypatch.setattr(pipeline, "NIND_MAX_MP", 0.1)
    rep = pipeline.develop_enhanced(write_cfa(tmp_path / "m.dng"), tmp_path / "e.jpg", "nind")
    assert rep["path"] == "darktable" and "NIND_MAX_MP" in rep["fallback"] and dt.styles() == [pipeline.DENOISE_STYLE]


def test_no_black_strip_on_the_right_of_a_rotated_burst(tmp_path):
    from tests import synth

    frames = synth.make_burst(tmp_path / "synth", n=3, crop=(400, 600), seed=5)
    dead = []
    for i, p in enumerate(frames):
        f = dng.read_dng(p)
        cfa = np.vstack([f.cfa, np.zeros((20, f.cfa.shape[1]), np.uint16)])
        dng.write_dng(tmp_path / f"dead-{i}.dng", cfa, "RGGB", white=synth.WHITE, black=synth.BLACK, orientation=8,
                      make="OnePlus", model="OnePlus 6 IMX371")
        dead.append(tmp_path / f"dead-{i}.dng")
    jpg, _, rep = pipeline.enhance(dead, tmp_path / "out", "strip", denoise_mode="off")
    img = cv2.imread(str(jpg)).astype(np.float32).mean(axis=2)
    assert img.shape == (600, 400)
    edge, inner = img[:, -4:].mean(), img[:, -40:-20].mean()
    assert edge > 0.6 * inner, (edge, inner)
