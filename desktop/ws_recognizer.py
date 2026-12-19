"""Server-only recognizer: Lite is a CapsWriter WebSocket client.

If connecting to ws_url fails and a valid model folder is configured, Lite
starts its built-in WebSocket server (ws_server.BuiltinWsServer, same
process background thread) with that model and retries while the model
loads (~60s). The downloadable model does not bundle start_server.exe, so
no external exe is involved. Without a valid model folder the exact error
below is raised.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import uuid

import numpy as np

ERROR_MESSAGE = "请检查websocket地址端口是否正确或模型文件夹"

_builtin_lock = threading.Lock()
_builtin_server = None  # (ws_url, model_dir, server); model loads once


def _default_model_validator(model_dir):
    from model_store import is_ready
    return bool(model_dir) and is_ready(model_dir)


def _default_server_factory(model_dir, ws_url):
    from ws_server import BuiltinWsServer
    return BuiltinWsServer(model_dir, ws_url).start()


class WsRecognizer:
    def __init__(self, ws_url="ws://127.0.0.1:6016", model_dir="", timeout=120,
                 connect=None, server_factory=None, model_validator=None,
                 wait_timeout=90, poll_interval=2, sleep=time.sleep):
        self.ws_url = ws_url
        self.model_dir = model_dir or ""
        self.timeout = timeout
        self._connect = connect  # injectable for tests
        self._server_factory = server_factory or _default_server_factory
        self._model_validator = model_validator or _default_model_validator
        self.wait_timeout = wait_timeout
        self.poll_interval = poll_interval
        self._sleep = sleep
        self._lock = threading.Lock()

    def _open(self):
        if self._connect is not None:
            return self._connect(self.ws_url)
        from websockets.sync.client import connect
        return connect(self.ws_url, open_timeout=10, max_size=None)

    def _start_builtin_and_wait(self):
        """Start the built-in server from model_dir; poll until connectable."""
        folder = (self.model_dir or "").strip()
        if not folder or not self._model_validator(folder):
            raise ConnectionError(ERROR_MESSAGE)
        global _builtin_server
        with _builtin_lock:
            if (_builtin_server is None or _builtin_server[0] != self.ws_url
                    or _builtin_server[1] != folder
                    or getattr(_builtin_server[2], "error", None) is not None):
                _builtin_server = (self.ws_url, folder,
                                   self._server_factory(folder, self.ws_url))
            server = _builtin_server[2]
        deadline = time.monotonic() + self.wait_timeout
        while True:
            if getattr(server, "error", None) is not None:
                raise ConnectionError(ERROR_MESSAGE)
            try:
                return self._open()
            except Exception:
                if time.monotonic() >= deadline:
                    raise ConnectionError(ERROR_MESSAGE)
                self._sleep(self.poll_interval)

    def _connect_with_autostart(self):
        try:
            return self._open()
        except Exception:
            return self._start_builtin_and_wait()

    def transcribe(self, audio, settings=None):
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size < 4800:
            return ""
        settings = settings or {}
        if settings.get("ws_url"):
            self.ws_url = settings["ws_url"]
        if "model_dir" in settings:
            self.model_dir = settings["model_dir"] or ""
        task_id = str(uuid.uuid1())
        now = time.time()
        message = {
            "task_id": task_id,
            "seg_duration": int(settings.get("mic_seg_duration", 25)),
            "seg_overlap": int(settings.get("mic_seg_overlap", 2)),
            "is_final": True,
            "time_start": now,
            "time_frame": now,
            "source": "mic",
            "data": base64.b64encode(
                np.ascontiguousarray(samples, dtype=np.float32).tobytes()
            ).decode(),
        }
        with self._lock:
            ws = self._connect_with_autostart()
            try:
                ws.send(json.dumps(message))
                deadline = time.monotonic() + self.timeout
                while time.monotonic() < deadline:
                    raw = ws.recv(timeout=max(1, deadline - time.monotonic()))
                    try:
                        resp = json.loads(raw)
                    except (ValueError, TypeError):
                        continue
                    if resp.get("task_id") == task_id and resp.get("is_final"):
                        return (resp.get("text") or "").strip()
                raise TimeoutError(
                    f"CapsWriter Server（{self.ws_url}）在 {self.timeout} 秒内未返回识别结果")
            finally:
                try:
                    ws.close()
                except Exception:
                    pass
