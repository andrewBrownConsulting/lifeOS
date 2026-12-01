import logging
import threading
import time

import pytest

from enhancer.listener import Listener
from enhancer.service import Config, Service
from tests import synth
from tests.mock_immich import MockImmich

CAPTURED = "2026-11-30T12:00:00.000Z"
QUIET = 1.0


@pytest.fixture(scope="module")
def frames(tmp_path_factory):
    return synth.make_burst(tmp_path_factory.mktemp("frames"), n=8, crop=(600, 900), seed=5)


@pytest.fixture
def mock():
    m = MockImmich().start().start_socket()
    yield m
    m.stop()


@pytest.fixture
def listen(mock, tmp_path):
    made = []

    def make(**kw):
        opts = {"settle_seconds": 0, "quiet_seconds": QUIET, "reconnect_max_seconds": 1, "output_superres": False,
                "output_upscaled": False, **kw}
        cfg = Config(url=mock.url, api_key="test-key", data_dir=tmp_path / "data", **opts)
        lst = Listener(Service(cfg, mem_available=lambda: None), cfg, socket_url=mock.socket_url).start()
        made.append(lst)
        return lst

    yield make
    for lst in made:
        lst.stop()


def until(cond, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


def trashes(mock):
    return [e for e in mock.events if e[0] == "trash"]


def jpegs(mock):
    return [e for e in mock.events if e[0] == "upload" and e[1].endswith(".jpg")]


def upload(mock, path, exif=None):
    aid = mock.add_asset(path, CAPTURED, created=time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()), exif=exif)
    mock.upload_event(aid)
    return aid


def test_frame_uploads_and_stack_event_process_one_burst(mock, frames, listen):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"], 15)
    ids = [upload(mock, p) for p in frames]
    mock.make_stack(ids)
    t0 = time.time()
    assert until(lambda: trashes(mock), 180)
    assert time.time() - t0 >= QUIET
    assert trashes(mock) == [("trash", ids, True)]
    time.sleep(QUIET * 3)
    assert lst.scans[:2] == ["catch-up", "burst"] and len(lst.scans) <= 3
    assert len(jpegs(mock)) == 1 and mock.names().count("download") == 8


def test_stack_event_waits_for_quiet_period(mock, frames, listen):
    lst = listen(quiet_seconds=3)
    assert until(lambda: lst.scans == ["catch-up"], 15)
    ids = [upload(mock, p) for p in frames[:3]]
    time.sleep(2)
    mock.make_stack(ids)
    time.sleep(2)
    assert lst.scans == ["catch-up"] and "download" not in mock.names()
    assert until(lambda: trashes(mock) == [("trash", ids, True)] and len(lst.scans) == 2, 180)
    assert lst.scans == ["catch-up", "burst"]


def test_reconnect_runs_catch_up_scan(mock, frames, listen):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"] and mock.connected() == 1, 15)
    mock.kick()
    ids = [mock.add_asset(p, CAPTURED) for p in frames[:2]]
    mock.make_stack(ids, emit=False)
    assert until(lambda: trashes(mock) == [("trash", ids, True)] and len(lst.scans) == 2, 180)
    assert lst.connects == 2 and lst.scans == ["catch-up", "catch-up"]


def test_unrelated_and_own_events_are_ignored(mock, frames, listen):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"], 15)
    photo = frames[0].parent / "motions.json"
    upload(mock, photo)
    upload(mock, frames[0], exif={"make": "Google", "model": "Pixel 8"})
    aid = mock.add_asset(frames[1], CAPTURED)
    mock.assets[aid]["originalFileName"] = "PhoneOS-20261130-120000-enhanced.jpg"
    mock.upload_event(aid)
    mock.emit("on_asset_stack_update")
    mock.emit("on_asset_trash", [aid])
    time.sleep(QUIET * 3)
    assert lst.scans in (["catch-up"], ["catch-up", "burst"])
    assert mock.events == []


def test_own_output_stack_after_burst_causes_no_more_work(mock, frames, listen):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"], 15)
    ids = [upload(mock, p) for p in frames[:2]]
    mock.make_stack(ids)
    assert until(lambda: trashes(mock), 180)
    assert "stack" in mock.names()
    events = len(mock.events)
    time.sleep(QUIET * 4)
    assert lst.scans == ["catch-up", "burst", "burst"]
    assert len(mock.events) == events and len(jpegs(mock)) == 1


def test_stack_event_without_upload_events_processes_burst(mock, frames, listen):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"], 15)
    ids = [mock.add_asset(p, CAPTURED) for p in frames[:2]]
    mock.make_stack(ids)
    assert until(lambda: trashes(mock) == [("trash", ids, True)], 180)
    assert lst.scans[:2] == ["catch-up", "burst"]


def test_stack_event_during_scan_is_not_lost(mock, frames, listen):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"], 15)
    now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
    ids = [mock.add_asset(p, CAPTURED, created=now) for p in frames]
    real_asset = lst.svc.client.asset
    gate = threading.Event()
    calls = {"n": 0}

    def slow_asset(aid):
        r = real_asset(aid)
        calls["n"] += 1
        if calls["n"] == len(ids):
            gate.set()
            time.sleep(1.0)
        return r

    lst.svc.client.asset = slow_asset
    for aid in ids:
        mock.upload_event(aid)
    assert gate.wait(30)
    mock.make_stack(ids)
    assert until(lambda: trashes(mock) == [("trash", ids, True)], QUIET * 10 + 120), \
        f"burst stuck: scans={lst.scans} waiting={lst.svc.waiting} next_wake={lst.svc.next_wake}"


def test_lone_frame_is_processed_by_one_shot_timer(mock, frames, listen):
    lst = listen(lone_settle_seconds=4)
    assert until(lambda: lst.scans == ["catch-up"], 15)
    (aid,) = [upload(mock, frames[0])]
    assert until(lambda: trashes(mock) == [("trash", [aid], True)] and len(lst.scans) >= 3, 180)
    assert lst.scans[:3] == ["catch-up", "burst", "timer"]


def test_failed_burst_is_retried_by_timer(mock, frames, listen, tmp_path):
    lst = listen()
    assert until(lambda: lst.scans == ["catch-up"], 15)
    mock.fail_stack = 1
    ids = [upload(mock, p) for p in frames[:2]]
    mock.make_stack(ids)
    assert until(lambda: "stack-failed" in mock.names(), 180)
    lst.svc.state.db.execute("update bursts set next_try=strftime('%s','now')+2")
    lst.svc.state.db.commit()
    lst.request_scan("burst")
    assert until(lambda: trashes(mock) == [("trash", ids, True)] and lst.scans[-1] == "timer", 180)
    assert "timer" in lst.scans and len(jpegs(mock)) == 1


def test_refused_socket_falls_back_to_periodic_scans(mock, frames, listen, caplog):
    mock.refuse_socket = True
    with caplog.at_level(logging.ERROR, logger="enhancer"):
        lst = listen(fallback_scan_seconds=2)
        assert until(lambda: lst.scans.count("fallback") >= 2, 20)
    assert lst.auth_refused and lst.connects == 0
    assert any("refused the websocket" in r.message for r in caplog.records)
    ids = [mock.add_asset(p, CAPTURED) for p in frames[:2]]
    mock.make_stack(ids)
    assert until(lambda: trashes(mock) == [("trash", ids, True)], 180)
