import fcntl
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from enhancer.service import Config, Service
from tests import synth
from tests.mock_immich import MockImmich

CAPTURED = "2026-11-30T12:00:00.000Z"
UPLOADED = "2026-11-30T12:05:00.000Z"
LATER = lambda: datetime(2026, 11, 30, 13, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    return synth.make_burst(tmp_path_factory.mktemp("frames"), n=8, crop=(800, 1200), seed=3)


@pytest.fixture
def mock():
    m = MockImmich().start()
    yield m
    m.stop()


def burst(mock, frames, stacked=True, created=UPLOADED):
    ids = [mock.add_asset(p, CAPTURED, created=created) for p in frames]
    if stacked and len(ids) > 1:
        mock.make_stack(ids)
    return ids


class Killed(BaseException):
    pass


def service(mock, tmp_path, mem=lambda: None, **kw):
    kw = {"output_superres": False, "output_upscaled": False, "denoise": "off", **kw}
    cfg = Config(url=mock.url, api_key="test-key", data_dir=tmp_path / "data", **kw)
    return Service(cfg, now=LATER, mem_available=mem)


def retry_now(svc):
    svc.state.db.execute("update bursts set next_try=0")
    svc.state.db.commit()


def uploads(mock, suffix):
    return [e for e in mock.events if e[0] == "upload" and e[1].endswith(suffix)]


def trashes(mock):
    return [e for e in mock.events if e[0] == "trash"]


def test_happy_path_uploads_stacks_then_trashes(mock, frames, tmp_path):
    ids = burst(mock, frames)
    other = mock.add_asset(frames[0].parent / "motions.json", CAPTURED)
    res = service(mock, tmp_path).run_once()
    assert list(res.values()) == ["done"]
    names = mock.names()
    assert names.count("download") == 8
    uploads = [e for e in mock.events if e[0] == "upload"]
    assert [u[1] for u in uploads] == ["PhoneOS-20261130-120000-enhanced.jpg", "PhoneOS-20261130-120000-merged.dng"]
    assert all(u[3] == CAPTURED for u in uploads)
    jpg_id, dng_id = uploads[0][2], uploads[1][2]
    assert mock.blobs[jpg_id][:2] == b"\xff\xd8"
    assert mock.blobs[dng_id][:4] in (b"II*\x00", b"MM\x00*")
    stack = next(e for e in mock.events if e[0] == "stack")
    assert stack[1] == [jpg_id, dng_id]
    trash = [e for e in mock.events if e[0] == "trash"]
    assert trash == [("trash", ids, True)]
    assert names.index("trash") > names.index("stack") > max(i for i, n in enumerate(names) if n == "upload")
    assert [e for e in mock.events if e[0] == "PERMANENT-DELETE"] == [("PERMANENT-DELETE", ids)]
    assert mock.deleted == set(ids)
    assert all(mock.assets[i]["isTrashed"] for i in ids)
    assert not mock.assets[other]["isTrashed"]
    assert not (tmp_path / "data" / "work").exists() or not any((tmp_path / "data" / "work").iterdir())
    assert service(mock, tmp_path).run_once() == {}


def test_failed_upload_trashes_nothing_and_keeps_files(mock, frames, tmp_path):
    ids = burst(mock, frames)
    mock.fail_upload = True
    svc = service(mock, tmp_path)
    res = svc.run_once()
    assert list(res.values()) == ["failed"]
    assert "trash" not in mock.names() and "stack" not in mock.names()
    assert not any(mock.assets[i]["isTrashed"] for i in ids)
    work = next((tmp_path / "data" / "work").iterdir())
    assert len(list(work.glob("frame-*.dng"))) == 8
    assert len(list((work / "out").glob("*"))) == 2
    assert svc.state.get(next(iter(res)))["status"] == "failed"
    assert svc.run_once() == {}


def test_disabled_trash_refuses_to_delete(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    mock.trash_days = 0
    res = service(mock, tmp_path, delete_frames="trash").run_once()
    assert list(res.values()) == ["failed"]
    assert "trash" not in mock.names()
    assert not any(mock.assets[i]["isTrashed"] for i in ids)


def test_single_unstacked_frame(mock, frames, tmp_path):
    ids = burst(mock, frames[:1], stacked=False)
    assert service(mock, tmp_path).run_once() == {}
    res = service(mock, tmp_path, lone_settle_seconds=600).run_once()
    assert list(res.values()) == ["done"]
    assert [e for e in mock.events if e[0] == "trash"] == [("trash", ids, True)]


def test_recent_bursts_wait_to_settle(mock, frames, tmp_path):
    burst(mock, frames[:2], created="2026-11-30T12:59:45.000Z")
    svc = service(mock, tmp_path)
    assert svc.run_once() == {}
    assert mock.events == []
    assert svc.next_wake == datetime(2026, 11, 30, 13, 0, 15, tzinfo=timezone.utc)


def test_lone_frame_and_failed_burst_set_next_wake(mock, frames, tmp_path):
    burst(mock, frames[:1], stacked=False, created="2026-11-30T12:30:00.000Z")
    svc = service(mock, tmp_path)
    assert svc.run_once() == {}
    assert svc.waiting and svc.next_wake == datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc)
    mock2_ids = burst(mock, frames[1:3])
    mock.fail_upload = True
    res = svc.run_once()
    assert list(res.values()) == ["failed"]
    retry = datetime.fromtimestamp(svc.state.get(next(iter(res)))["next_try"], timezone.utc)
    assert svc.next_wake == min(retry, datetime(2026, 11, 30, 18, 30, tzinfo=timezone.utc))
    assert not any(mock.assets[i]["isTrashed"] for i in mock2_ids)


def test_dry_run_never_writes(mock, frames, tmp_path):
    ids = burst(mock, frames[:3])
    res = service(mock, tmp_path, dry_run=True).run_once()
    assert list(res.values()) == ["dry-run"]
    assert set(mock.names()) == {"download"}
    assert not any(mock.assets[i]["isTrashed"] for i in ids)
    assert list((tmp_path / "data" / "dry-run").rglob("*.jpg"))


def test_search_hits_carry_no_stack_but_burst_is_found(mock, frames, tmp_path):
    ids = burst(mock, frames[:4])
    svc = service(mock, tmp_path)
    hits = list(svc.client.search({"originalFileName": "frame-", "size": 250}))
    assert hits and all(h["stack"] is None for h in hits)
    res = svc.run_once()
    assert list(res) == [f"stack:{mock.assets[ids[0]]['stack']['id']}"]
    assert len(uploads(mock, ".jpg")) == 1 and trashes(mock) == [("trash", ids, True)]


def test_trash_feature_off_refuses_even_with_trash_days(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    mock.trash_enabled = False
    res = service(mock, tmp_path, delete_frames="trash").run_once()
    assert list(res.values()) == ["failed"]
    assert trashes(mock) == [] and "PERMANENT-DELETE" not in mock.names()
    assert not any(mock.assets[i]["isTrashed"] for i in ids)


def test_dry_run_then_real_run_processes(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    assert list(service(mock, tmp_path, dry_run=True).run_once().values()) == ["dry-run"]
    assert service(mock, tmp_path, dry_run=True).run_once() == {}
    assert list(service(mock, tmp_path).run_once().values()) == ["done"]
    assert trashes(mock) == [("trash", ids, True)]


def test_frames_without_camera_model_are_ignored(mock, frames, tmp_path):
    ids = [mock.add_asset(p, CAPTURED, created=UPLOADED, exif={}) for p in frames[:2]]
    mock.make_stack(ids)
    assert service(mock, tmp_path).run_once() == {}
    assert trashes(mock) == [] and "download" not in mock.names()


def test_unstacked_partial_burst_waits_for_stack(mock, frames, tmp_path):
    ids = burst(mock, frames[:3], stacked=False)
    assert service(mock, tmp_path, lone_settle_seconds=0).run_once() == {}
    assert trashes(mock) == [] and "download" not in mock.names()
    assert not any(mock.assets[i]["isTrashed"] for i in ids)


def test_low_memory_defers_without_touching_anything(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    svc = service(mock, tmp_path, mem=lambda: 1000)
    assert list(svc.run_once().values()) == ["low-memory"]
    assert svc.next_wake == LATER() + timedelta(seconds=300)
    assert mock.events == []
    assert svc.state.get(f"stack:{mock.assets[ids[0]]['stack']['id']}") is None
    assert list(service(mock, tmp_path, mem=lambda: 8000).run_once().values()) == ["done"]


def test_kill_between_upload_and_stack_resumes_without_reupload(mock, frames, tmp_path):
    ids = burst(mock, frames[:3])
    svc = service(mock, tmp_path)
    svc.client.create_stack = lambda ids: (_ for _ in ()).throw(Killed())
    with pytest.raises(Killed):
        svc.run_once()
    assert trashes(mock) == []
    res = service(mock, tmp_path).run_once()
    assert list(res.values()) == ["done"]
    assert len(uploads(mock, ".jpg")) == 1 and len(uploads(mock, ".dng")) == 1
    assert trashes(mock) == [("trash", ids, True)]
    assert not any((tmp_path / "data" / "work").iterdir())


def test_kill_after_trash_is_marked_done(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    svc = service(mock, tmp_path)
    real = svc.client.delete_permanently

    def delete_then_die(asset_ids):
        real(asset_ids)
        raise Killed()

    svc.client.delete_permanently = delete_then_die
    with pytest.raises(Killed):
        svc.run_once()
    svc2 = service(mock, tmp_path)
    assert svc2.run_once() == {}
    key = f"stack:{mock.assets[ids[0]]['stack']['id']}"
    assert svc2.state.get(key)["status"] == "done"
    assert not any((tmp_path / "data" / "work").iterdir())


def test_second_upload_fails_then_retry_leaves_no_orphan_jpeg(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    mock.fail_upload_names = {"PhoneOS-20261130-120000-merged.dng"}
    svc = service(mock, tmp_path)
    assert list(svc.run_once().values()) == ["failed"]
    mock.fail_upload_names = set()
    retry_now(svc)
    assert list(svc.run_once().values()) == ["done"]
    assert len(uploads(mock, ".jpg")) == 1
    assert sum(1 for a in mock.assets.values() if a["originalFileName"].endswith(".jpg")) == 1
    assert trashes(mock) == [("trash", ids, True)]


def test_stack_fails_then_retry_reuses_uploads(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    mock.fail_stack = 1
    svc = service(mock, tmp_path)
    assert list(svc.run_once().values()) == ["failed"]
    assert trashes(mock) == []
    retry_now(svc)
    assert list(svc.run_once().values()) == ["done"]
    assert len(uploads(mock, ".jpg")) == 1 and len(uploads(mock, ".dng")) == 1
    assert "upload-duplicate" not in mock.names()
    assert trashes(mock) == [("trash", ids, True)]


def test_second_process_is_locked_out(mock, frames, tmp_path):
    burst(mock, frames[:2])
    svc = service(mock, tmp_path)
    with open(tmp_path / "data" / "enhancer.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert service(mock, tmp_path).run_once() == {}
        assert mock.events == []
    assert list(svc.run_once().values()) == ["done"]


def test_frames_are_deleted_permanently_after_outputs_confirmed(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    res = service(mock, tmp_path).run_once()
    assert list(res.values()) == ["done"]
    assert trashes(mock) == [("trash", ids, True)]
    assert set(ids) <= mock.deleted
    names = mock.names()
    assert names.index("trash") > names.index("stack")


def test_trash_mode_keeps_soft_delete(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    res = service(mock, tmp_path, delete_frames="trash").run_once()
    assert list(res.values()) == ["done"]
    assert trashes(mock) == [("trash", ids, False)] and not mock.deleted


def test_unknown_delete_mode_deletes_nothing(mock, frames, tmp_path):
    burst(mock, frames[:2])
    res = service(mock, tmp_path, delete_frames="purge").run_once()
    assert list(res.values()) == ["failed"]
    assert trashes(mock) == [] and not mock.deleted


def test_output_trashed_before_delete_keeps_frames(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    svc = service(mock, tmp_path)
    real = svc._stack

    def stack_then_user_trashes_jpeg(ids):
        sid = real(ids)
        mock.assets[ids[0]]["isTrashed"] = True
        return sid

    svc._stack = stack_then_user_trashes_jpeg
    res = svc.run_once()
    assert list(res.values()) == ["failed"]
    assert trashes(mock) == [] and not mock.deleted
    assert not any(mock.assets[i]["isTrashed"] for i in ids)


def test_keep_mode_leaves_frames_untouched(mock, frames, tmp_path):
    ids = burst(mock, frames[:2])
    res = service(mock, tmp_path, delete_frames="keep").run_once()
    assert list(res.values()) == ["done"]
    assert trashes(mock) == [] and not mock.deleted
    assert not any(mock.assets[i]["isTrashed"] for i in ids)
    assert service(mock, tmp_path, delete_frames="keep").run_once() == {}


def test_phoneos_named_frames_are_a_burst_in_frame_order(mock, frames, tmp_path):
    named = []
    for i, p in enumerate(reversed(frames), 1):
        dest = tmp_path / f"PhoneOS-20261201-070435-frame-{len(frames) - i + 1:02d}.dng"
        dest.write_bytes(p.read_bytes())
        named.append(dest)
    ids = [mock.add_asset(p, CAPTURED, created=UPLOADED) for p in named]
    mock.make_stack(ids)
    svc = service(mock, tmp_path, delete_frames="keep")
    bursts = svc.discover()
    assert len(bursts) == 1
    assert [a["originalFileName"][-12:] for a in bursts[0].assets] == [f"frame-{n:02d}.dng" for n in range(1, len(frames) + 1)]
