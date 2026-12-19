"""Server-mode recognizer: this process is only a CapsWriter WebSocket client.

The model lives in a separately started CapsWriter Server (start_server.exe);
Lite sends each utterance as one AudioMessage and waits for the final
RecognitionMessage. Interface matches recognizer.FullRecognizer.transcribe.
"""
from __future__ import annotations

import base64
import json
import threading
import time
import uuid

import numpy as np


class WsRecognizer:
    def __init__(self, ws_url="ws://127.0.0.1:6016", timeout=120, connect=None):
        self.ws_url = ws_url
        self.timeout = timeout
        self._connect = connect  # injectable for tests
        self._lock = threading.Lock()

    def _open(self):
        if self._connect is not None:
            return self._connect(self.ws_url)
        from websockets.sync.client import connect
        return connect(self.ws_url, open_timeout=10, max_size=None)

    def transcribe(self, audio, settings=None):
        samples = np.asarray(audio, dtype=np.float32).reshape(-1)
        if samples.size < 4800:
            return ""
        settings = settings or {}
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
            try:
                ws = self._open()
            except Exception as exc:
                raise ConnectionError(
                    f"无法连接 CapsWriter Server（{self.ws_url}）：{exc}。"
                    "请确认 Server 已启动（start_server.exe），或在设置中改回本地模式。"
                ) from exc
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
