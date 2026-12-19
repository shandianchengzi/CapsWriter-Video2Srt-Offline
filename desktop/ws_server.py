"""Built-in CapsWriter WebSocket server for Lite.

start_server.exe is not bundled with the downloadable model, so Lite carries
the server itself: given a model folder it loads FullRecognizer once and
serves the same protocol as util/server_ws_recv.py + server_ws_send.py
(JSON task_id/seg_duration/seg_overlap/is_final/time_start/time_frame/
source/data, data = base64 float32 16kHz mono; replies carry task_id,
duration, time_start, time_submit, time_complete, tokens, timestamps,
text, is_final). Other clients (loopback-scribe, legacy client) can share it.

Runs in a background thread with its own asyncio loop in the same process:
the model is loaded exactly once, no external exe or extra process to
manage, and it dies with Lite. Recognition itself is CPU work and runs in
a thread executor so the socket loop stays responsive.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import numpy as np

# recognizer.py imports util.* from the repository root.
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def parse_ws_url(ws_url):
    parsed = urlparse(ws_url)
    if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
        raise ValueError(f"无效的 WebSocket 地址：{ws_url}")
    return parsed.hostname, parsed.port or (443 if parsed.scheme == "wss" else 80)


def _default_recognizer_factory(model_dir, num_threads=4):
    from model_store import normalize_model_path
    from recognizer import FullRecognizer
    return FullRecognizer(normalize_model_path(model_dir),
                          progress=logging.info, num_threads=num_threads)


class BuiltinWsServer:
    """Load the model, then serve; connectable means ready to recognize."""

    def __init__(self, model_dir, ws_url="ws://127.0.0.1:6016",
                 recognizer_factory=None, num_threads=4):
        self.model_dir = str(model_dir)
        self.ws_url = ws_url
        self.host, self.port = parse_ws_url(ws_url)
        self._factory = recognizer_factory or (
            lambda d: _default_recognizer_factory(d, num_threads))
        self.recognizer = None
        self.error = None
        self.ready = threading.Event()
        self._loop = None
        self._server = None
        self._thread = None

    def start(self):
        if self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name="builtin-ws-server")
        self._thread.start()
        return self

    def _run(self):
        try:
            # Load first (~60s): clients polling the port only connect
            # once recognition is actually available.
            self.recognizer = self._factory(self.model_dir)
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            self._loop.run_until_complete(self._serve())
            self.ready.set()
            self._loop.run_forever()
        except Exception as exc:  # model load or bind failure
            self.error = exc
            logging.exception("内置 WebSocket Server 启动失败")
            self.ready.set()
        finally:
            if self._loop is not None:
                try:
                    self._loop.close()
                except Exception:
                    pass

    async def _serve(self):
        try:
            from websockets.asyncio.server import serve
        except ModuleNotFoundError:  # websockets 12 (requirements pin)
            from websockets.server import serve
        self._server = await serve(self._handle, self.host, self.port,
                                   max_size=None)
        logging.info("内置 CapsWriter Server 已监听 %s", self.ws_url)

    async def _handle(self, websocket, path=None):
        chunks = b""
        async for raw in websocket:
            try:
                message = json.loads(raw)
                data = base64.b64decode(message["data"])
            except Exception:
                continue
            chunks += data
            if not message.get("is_final"):
                continue  # buffer until final, like server_ws_recv Cache
            audio, chunks = chunks, b""
            reply = await asyncio.get_running_loop().run_in_executor(
                None, self._recognize, message, audio)
            await websocket.send(json.dumps(reply, ensure_ascii=False))

    def _recognize(self, message, audio_bytes):
        samples = np.frombuffer(audio_bytes, dtype=np.float32)
        settings = {
            "mic_seg_duration": int(message.get("seg_duration", 25)),
            "mic_seg_overlap": int(message.get("seg_overlap", 2)),
            "format_num": True, "format_punc": True, "format_spell": True,
        }
        text = self.recognizer.transcribe(samples, settings) or ""
        return {
            "task_id": message.get("task_id"),
            "duration": len(samples) / 16000,
            "time_start": message.get("time_start"),
            "time_submit": message.get("time_frame"),
            "time_complete": time.time(),
            "tokens": [],
            "timestamps": [],
            "text": text,
            "is_final": True,
        }

    def stop(self):
        if self._loop is not None and self._server is not None:
            async def _close():
                self._server.close()
                await self._server.wait_closed()
                self._loop.stop()
            asyncio.run_coroutine_threadsafe(_close(), self._loop)
