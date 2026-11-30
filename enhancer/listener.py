import logging
import threading
import time
from datetime import datetime, timezone

import socketio

log = logging.getLogger("enhancer")


class Listener:
    def __init__(self, svc, cfg, socket_url=None):
        self.svc = svc
        self.cfg = cfg
        self.socket_url = socket_url or cfg.url
        self.cond = threading.Condition()
        self.stopping = threading.Event()
        self.requested = None
        self.debounce = None
        self.wake_timer = None
        self.last_relevant = 0.0
        self.scan_started = 0.0
        self.last_scan = 0.0
        self.scans = []
        self.connects = 0
        self.authed = False
        self.auth_refused = False
        self.sio = None

    def start(self):
        threading.Thread(target=self.run, name="listener", daemon=True).start()
        return self

    def stop(self):
        self.stopping.set()
        for t in (self.debounce, self.wake_timer):
            if t:
                t.cancel()
        with self.cond:
            self.cond.notify_all()
        if self.sio:
            try:
                self.sio.disconnect()
            except Exception:
                pass

    def request_scan(self, reason):
        with self.cond:
            if self.requested is None:
                self.requested = reason
            self.cond.notify_all()

    def _waiting(self):
        return self.svc.waiting or self.last_relevant > self.scan_started

    def _arm_debounce(self):
        with self.cond:
            if self.debounce:
                self.debounce.cancel()
            self.debounce = threading.Timer(self.cfg.quiet_seconds, self._quiet)
            self.debounce.daemon = True
            self.debounce.start()

    def _quiet(self):
        if self._waiting():
            self.request_scan("burst")
        else:
            log.debug("quiet period over, nothing waiting")

    def _schedule_wake(self, when):
        with self.cond:
            if self.wake_timer:
                self.wake_timer.cancel()
                self.wake_timer = None
            if when is None or self.stopping.is_set():
                return
            delay = max(0.0, (when - datetime.now(timezone.utc)).total_seconds()) + 1
            self.wake_timer = threading.Timer(delay, self.request_scan, ("timer",))
            self.wake_timer.daemon = True
            self.wake_timer.start()
        log.info("next timed check at %s", when.isoformat(timespec="seconds"))

    def _worker(self):
        while not self.stopping.is_set():
            with self.cond:
                while self.requested is None and not self.stopping.is_set():
                    self.cond.wait()
                reason, self.requested = self.requested, None
            if reason is None:
                return
            self.scan_started = time.time()
            try:
                res = self.svc.run_once()
                log.info("%s scan: %s", reason, res or "nothing to do")
            except Exception:
                log.exception("%s scan failed", reason)
            self.last_scan = time.time()
            self.scans.append(reason)
            self._schedule_wake(self.svc.next_wake)

    def on_server_version(self, version=None):
        self.authed = True
        self.auth_refused = False
        self.connects += 1
        v = version or {}
        log.info("socket connected to Immich %s.%s.%s; catch-up scan", v.get("major"), v.get("minor"), v.get("patch"))
        self.request_scan("catch-up")

    def on_upload_success(self, asset=None, *_):
        if self.svc.may_be_frame(asset):
            self.last_relevant = time.time()
            log.info("frame uploaded: %s %s", asset.get("originalFileName"), asset.get("id"))
            self._arm_debounce()

    def on_stack_update(self, *_):
        if self._waiting():
            log.info("stack changed while frames wait; checking after %ss quiet", self.cfg.quiet_seconds)
            self._arm_debounce()

    def on_error(self, *args):
        if args and args[0] == "unauthorized":
            self.auth_refused = True
            log.error("Immich refused the websocket (unauthorized); the API key needs the 'all' permission for "
                      "/api/socket.io. Falling back to a catch-up scan every %ss", int(self.cfg.fallback_scan_seconds))

    def _client(self):
        sio = socketio.Client(reconnection=False)
        sio.on("on_server_version", self.on_server_version)
        sio.on("on_upload_success", self.on_upload_success)
        sio.on("on_asset_stack_update", self.on_stack_update)
        sio.on("error", self.on_error)
        return sio

    def _session(self):
        self.authed = False
        self.sio = self._client()
        try:
            self.sio.connect(self.socket_url, headers={"x-api-key": self.cfg.api_key}, transports=["websocket"],
                             socketio_path="/api/socket.io", wait_timeout=15)
            self.sio.wait()
        except Exception as e:
            log.warning("socket connection failed: %s", e)
        finally:
            try:
                self.sio.disconnect()
            except Exception:
                pass

    def run(self):
        threading.Thread(target=self._worker, name="worker", daemon=True).start()
        delay = 1.0
        while not self.stopping.is_set():
            self._session()
            if self.stopping.is_set():
                break
            if self.authed:
                delay = 1.0
                log.warning("socket disconnected; reconnecting")
            elif self.auth_refused:
                delay = self.cfg.fallback_scan_seconds
            else:
                delay = min(delay * 2, self.cfg.reconnect_max_seconds)
            if not self.authed and time.time() - self.last_scan >= self.cfg.fallback_scan_seconds:
                self.request_scan("fallback")
            self.stopping.wait(delay)
