"""Server-only recognizer: this process is only a CapsWriter WebSocket client.

The model lives in a separately started CapsWriter Server (start_server.exe).
Lite sends each utterance as one AudioMessage and waits for the final
RecognitionMessage. If connecting fails and a model folder containing
start_server.exe is configured, the server is started automatically and the
connection is retried while the model loads (~60s).
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import numpy as np

ERROR_MESSAGE = "请检查websocket地址端口是否正确或模型文件夹"


class WsRecognizer:
    def __init__(self, ws_url="ws://127.0.0.1:6016", model_dir="", timeout=120,
                 connect=None, popen=None, wait_timeout=90, poll_interval=2,
                 sleep=time.sleep):
        self.ws_url = ws_url
        self.model_dir = model_dir or ""
        self.timeout = timeout
        self._connect = connect  # injectable for tests
        self._popen = popen or subprocess.Popen
        self.wait_timeout = wait_timeout
        self.poll_interval = poll_interval
        self._sleep = sleep
        self._lock = threading.Lock()

    def _open(self):
        if self._connect is not None:
            return self._connect(self.ws_url)
        from websockets.sync.client import connect
        return connect(self.ws_url, open_timeout=10, max_size=None)

    def _start_server_and_wait(self):
        """Start start_server.exe in the model folder; poll until connectable."""
        folder = (self.model_dir or "").strip()
        exe = Path(folder) / "start_server.exe" if folder else None
        if exe is None or not exe.is_file():
            raise ConnectionError(ERROR_MESSAGE)
        kwargs = {"cwd": folder}
        if sys.platform == "win32":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            self._popen([str(exe)], **kwargs)
        except OSError as exc:
            raise ConnectionError(ERROR_MESSAGE) from exc
        deadline = time.monotonic() + self.wait_timeout
        while True:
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
            return self._start_server_and_wait()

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
