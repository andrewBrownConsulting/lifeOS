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


def service(mock, tmp_path, **kw):
    cfg = Config(url=mock.url, api_key="test-key", data_dir=tmp_path / "data", **kw)
    return Service(cfg, now=LATER)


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
    assert trash == [("trash", ids, False)]
    assert names.index("trash") > names.index("stack") > max(i for i, n in enumerate(names) if n == "upload")
    assert "PERMANENT-DELETE" not in names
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
    res = service(mock, tmp_path).run_once()
    assert list(res.values()) == ["failed"]
    assert "trash" not in mock.names()
    assert not any(mock.assets[i]["isTrashed"] for i in ids)


def test_single_unstacked_frame(mock, frames, tmp_path):
    ids = burst(mock, frames[:1], stacked=False)
    res = service(mock, tmp_path).run_once()
    assert list(res.values()) == ["done"]
    assert [e for e in mock.events if e[0] == "trash"] == [("trash", ids, False)]


def test_recent_bursts_wait_to_settle(mock, frames, tmp_path):
    burst(mock, frames[:2], created="2026-11-30T12:58:00.000Z")
    assert service(mock, tmp_path).run_once() == {}
    assert mock.events == []


def test_dry_run_never_writes(mock, frames, tmp_path):
    ids = burst(mock, frames[:3])
    res = service(mock, tmp_path, dry_run=True).run_once()
    assert list(res.values()) == ["dry-run"]
    assert set(mock.names()) == {"download"}
    assert not any(mock.assets[i]["isTrashed"] for i in ids)
    assert list((tmp_path / "data" / "dry-run").rglob("*.jpg"))
