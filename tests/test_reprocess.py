from datetime import datetime, timezone
from pathlib import Path

import cv2
import numpy as np
import pytest

from enhancer import pipeline
from enhancer.service import Config, Service
from tests import synth
from tests.mock_immich import MockImmich
from tests.test_e2e import LATER, Killed, burst
from tests.test_outputs import Fakes

NAME = "PhoneOS-20261130-120000"


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    return synth.make_burst(tmp_path_factory.mktemp("frames"), n=4, crop=(400, 600), seed=21)


@pytest.fixture
def mock():
    m = MockImmich().start()
    yield m
    m.stop()


class FakeDevelop:
    def __init__(self):
        self.calls = []
        self.kill = False
        self.rng = np.random.default_rng(5)

    def __call__(self, merged_dng, out_jpg, mode="nind", gate=None):
        gate()
        self.calls.append((Path(merged_dng).name, mode))
        if self.kill:
            self.kill = False
            raise Killed()
        Path(out_jpg).parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out_jpg), self.rng.integers(0, 255, (24, 36, 3), dtype=np.uint8))
        return {"requested": mode, "path": mode}


@pytest.fixture
def done(mock, frames, tmp_path, monkeypatch):
    fakes = Fakes(monkeypatch)
    frame_ids = burst(mock, frames)
    svc = make(mock, tmp_path, denoise="off")
    assert list(svc.run_once().values()) == ["done"]
    fake = FakeDevelop()
    monkeypatch.setattr(pipeline, "develop_enhanced", fake)
    mock.events.clear()
    return {"frames": frame_ids, "dev": fake, "fakes": fakes, "before": dict(outputs(svc))}


def make(mock, tmp_path, **kw):
    cfg = Config(url=mock.url, api_key="test-key", data_dir=tmp_path / "data",
                 **{"denoise": "nind", "delete_frames": "keep", **kw})
    return Service(cfg, now=LATER, mem_available=lambda: None)


def outputs(svc):
    key = svc.state.with_status("done")[0]
    return svc.state.get(key)["outputs"]


def ids_named(mock, suffix):
    return [a["id"] for a in mock.assets.values() if a["originalFileName"] == f"{NAME}-{suffix}"]


def check_final(mock, svc, ctx):
    before, after = ctx["before"], outputs(svc)
    new_a, new_c = after["jpeg"]["id"], after["upscaled"]["id"]
    assert new_a != before["jpeg"]["id"] and new_c != before["upscaled"]["id"]
    assert after["reprocess"]["done"] and after["reprocess"]["old"]["jpeg"] == before["jpeg"]
    stack = mock.stacks[mock.assets[new_a]["stack"]["id"]]
    live = [a for a in stack["assetIds"] if not mock.assets[a]["isTrashed"]]
    assert stack["primaryAssetId"] == new_a
    assert live == [new_a, before["superres"]["id"], new_c, before["dng"]["id"]]
    trashed = {a for a, v in mock.assets.items() if v["isTrashed"]}
    assert trashed == {before["jpeg"]["id"], before["upscaled"]["id"]}
    assert not mock.deleted and not any(e[0] == "PERMANENT-DELETE" for e in mock.events)
    assert all(e[2] is False for e in mock.events if e[0] == "trash")
    assert len(ids_named(mock, "enhanced.jpg")) == 2 and len(ids_named(mock, "upscaled.jpg")) == 2
    assert not (svc.cfg.data_dir / "work").exists() or not any((svc.cfg.data_dir / "work").rglob("*.jpg"))


def test_reprocess_replaces_a_and_c_and_trashes_only_the_old_ones(mock, tmp_path, done):
    svc = make(mock, tmp_path)
    assert svc.reprocess() == {NAME: "nind"}
    check_final(mock, svc, done)
    assert done["dev"].calls == [(f"{NAME}-source.dng", "nind")]
    assert done["fakes"].calls["upscaled"] == 2 and done["fakes"].calls["superres"] == 1
    assert [e[1] for e in mock.events if e[0] == "upload"] == [f"{NAME}-enhanced.jpg", f"{NAME}-upscaled.jpg"]
    assert {e[1] for e in mock.events if e[0] == "download"} == set(done["frames"])
    assert outputs(svc)["reprocess"]["source"]["from"] == "frames"


def test_without_frames_it_works_from_the_dng_and_trims_a_margin(mock, tmp_path, done):
    for i in done["frames"]:
        del mock.assets[i]
    svc = make(mock, tmp_path)
    assert svc.reprocess() == {NAME: "nind"}
    check_final(mock, svc, done)
    assert ("download", done["before"]["dng"]["id"]) in mock.events
    assert not [e for e in mock.events if e[0] == "download" and e[1] in done["frames"]]
    assert outputs(svc)["reprocess"]["source"]["from"] == "dng"


def test_bursts_already_made_with_the_current_mode_are_skipped_unless_forced(mock, tmp_path, done):
    assert make(mock, tmp_path, denoise="off").reprocess() == {NAME: "already"}
    assert done["dev"].calls == [] and not [e for e in mock.events if e[0] in ("upload", "stack", "trash")]
    assert make(mock, tmp_path, denoise="off").reprocess(force=True) == {NAME: "off"}
    assert done["dev"].calls == [(f"{NAME}-source.dng", "off")]
    check_final(mock, make(mock, tmp_path), done)


def test_a_new_mode_redoes_a_reprocessed_burst_and_trashes_the_first_redo(mock, tmp_path, done):
    assert make(mock, tmp_path).reprocess() == {NAME: "nind"}
    first = outputs(make(mock, tmp_path))
    assert make(mock, tmp_path).reprocess() == {NAME: "already"}
    assert make(mock, tmp_path, denoise="darktable").reprocess() == {NAME: "darktable"}
    after = outputs(make(mock, tmp_path))
    assert after["jpeg"]["id"] != first["jpeg"]["id"] and after["reprocess"]["version"].endswith(":darktable")
    trashed = {a for a, v in mock.assets.items() if v["isTrashed"]}
    assert trashed == {done["before"]["jpeg"]["id"], done["before"]["upscaled"]["id"], first["jpeg"]["id"],
                       first["upscaled"]["id"]}
    assert make(mock, tmp_path, denoise="darktable").reprocess() == {NAME: "already"}


def test_old_outputs_missing_from_state_are_found_in_the_stack(mock, tmp_path, done):
    svc = make(mock, tmp_path)
    key = svc.state.with_status("done")[0]
    old_c = tmp_path / f"{NAME}-upscaled.jpg"
    old_c.write_bytes(b"an older C that never made it into state")
    stray = mock.add_asset(old_c, "2026-11-30T12:00:00.000Z")
    mock.make_stack([done["before"]["jpeg"]["id"], stray], emit=False)
    assert mock.assets[done["before"]["dng"]["id"]]["stack"]["id"] == mock.assets[stray]["stack"]["id"]
    assert svc.reprocess() == {NAME: "nind"}
    assert mock.assets[stray]["isTrashed"]
    assert not mock.assets[done["before"]["dng"]["id"]]["isTrashed"]
    assert not any(mock.assets[i]["isTrashed"] for i in done["frames"])
    assert svc.state.get(key)["status"] == "done"


def test_reprocess_twice_does_nothing_the_second_time(mock, tmp_path, done):
    assert make(mock, tmp_path).reprocess() == {NAME: "nind"}
    mock.events.clear()
    assert make(mock, tmp_path).reprocess() == {NAME: "already"}
    assert [e for e in mock.events if e[0] not in ("download",)] == []
    assert len(done["dev"].calls) == 1


def die_on(mock, svc, method, nth=1):
    real = getattr(svc.client, method)
    seen = {"n": 0}

    def wrapped(*a, **k):
        seen["n"] += 1
        if seen["n"] == nth:
            if method == "upload":
                real(*a, **k)
            raise Killed()
        return real(*a, **k)

    setattr(svc.client, method, wrapped)


@pytest.mark.parametrize("where", ["develop", "upload-1", "upload-2", "create_stack", "trash"])
def test_killed_anywhere_resumes_without_duplicates(mock, tmp_path, done, where):
    svc = make(mock, tmp_path)
    if where == "develop":
        done["dev"].kill = True
    else:
        method, _, nth = where.partition("-")
        die_on(mock, svc, method, int(nth or 1))
    with pytest.raises(Killed):
        svc.reprocess()
    assert {a for a, v in mock.assets.items() if v["isTrashed"]} <= {done["before"]["jpeg"]["id"],
                                                                     done["before"]["upscaled"]["id"]}
    assert make(mock, tmp_path).reprocess() == {NAME: "nind"}
    check_final(mock, make(mock, tmp_path), done)
    assert len([e for e in mock.events if e[0] == "upload"]) == 2


def test_trash_off_refuses_before_touching_immich(mock, tmp_path, done):
    mock.trash_enabled = False
    res = make(mock, tmp_path).reprocess()
    assert res[NAME].startswith("failed") and "trash" in res[NAME]
    assert not [e for e in mock.events if e[0] in ("upload", "stack", "trash")]
    mock.trash_enabled = True
    assert make(mock, tmp_path).reprocess() == {NAME: "nind"}
    check_final(mock, make(mock, tmp_path), done)
    assert len(done["dev"].calls) == 1


def test_filters_by_name_and_time(mock, tmp_path, done):
    svc = make(mock, tmp_path)
    assert svc.reprocess(["PhoneOS-20990101-000000"]) == {}
    assert svc.reprocess(since=datetime(2026, 12, 1, tzinfo=timezone.utc)) == {}
    assert mock.events == [] or all(e[0] == "download" for e in mock.events)
    assert svc.reprocess([NAME], since=datetime(2026, 11, 30, tzinfo=timezone.utc)) == {NAME: "nind"}


def test_dry_run_writes_previews_only(mock, tmp_path, done):
    svc = make(mock, tmp_path, dry_run=True)
    assert svc.reprocess() == {NAME: "dry-run"}
    assert {e[0] for e in mock.events} <= {"download"}
    kept = sorted(p.name for p in (tmp_path / "data" / "dry-run" / "reprocess" / NAME).iterdir())
    assert kept == [f"{NAME}-enhanced.jpg", f"{NAME}-upscaled.jpg"]
    assert make(mock, tmp_path).reprocess() == {NAME: "nind"}
    assert len(done["dev"].calls) == 1


def test_upscaled_off_replaces_a_and_trashes_the_stale_c(mock, tmp_path, done):
    svc = make(mock, tmp_path, output_upscaled=False)
    assert svc.reprocess() == {NAME: "nind"}
    before = done["before"]
    assert {a for a, v in mock.assets.items() if v["isTrashed"]} == {before["jpeg"]["id"], before["upscaled"]["id"]}
    new_a = outputs(svc)["jpeg"]["id"]
    stack = mock.stacks[mock.assets[new_a]["stack"]["id"]]
    live = [a for a in stack["assetIds"] if not mock.assets[a]["isTrashed"]]
    assert stack["primaryAssetId"] == new_a and live == [new_a, before["superres"]["id"], before["dng"]["id"]]
    assert outputs(svc)["upscaled"] is None
    assert make(mock, tmp_path, output_upscaled=False).reprocess() == {NAME: "already"}


def test_a_lost_dng_skips_the_burst(mock, tmp_path, done):
    mock.assets[done["before"]["dng"]["id"]]["isTrashed"] = True
    assert make(mock, tmp_path).reprocess() == {}
    assert done["dev"].calls == []
