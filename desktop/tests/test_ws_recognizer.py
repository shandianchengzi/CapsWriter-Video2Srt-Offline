import base64
import json
import socket
import tempfile
import unittest

import numpy as np

from preferences import DEFAULTS, validate_settings
import ws_recognizer
from ws_recognizer import ERROR_MESSAGE, WsRecognizer
from ws_server import BuiltinWsServer


class FakeWs:
    def __init__(self, replies):
        self.sent = []
        self.replies = list(replies)
        self.closed = False

    def send(self, raw):
        self.sent.append(json.loads(raw))
        task_id = self.sent[-1]["task_id"]
        self.replies = [json.dumps({**json.loads(r), "task_id": task_id})
                        if json.loads(r).get("task_id") == "SAME" else r
                        for r in self.replies]

    def recv(self, timeout=None):
        return self.replies.pop(0)

    def close(self):
        self.closed = True


class FakeRecognizer:
    def transcribe(self, audio, settings=None):
        assert len(audio) == 16000
        return "内置服务识别。"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class WsRecognizerTest(unittest.TestCase):
    def setUp(self):
        ws_recognizer._builtin_server = None

    def tearDown(self):
        if ws_recognizer._builtin_server:
            ws_recognizer._builtin_server[2].stop()
            ws_recognizer._builtin_server = None

    def test_defaults(self):
        self.assertNotIn("recognize_mode", DEFAULTS)
        self.assertEqual(DEFAULTS["ws_url"], "ws://127.0.0.1:6016")
        self.assertEqual(DEFAULTS["model_dir"], "")
        settings = {**DEFAULTS, "hotwords": {}, "quicker_actions": {}}
        validate_settings(settings)  # empty model_dir is allowed
        settings["ws_url"] = "ws://192.168.1.10:6016"
        settings["model_dir"] = "D:/CapsWriter/models"
        validate_settings(settings)
        settings["ws_url"] = "http://127.0.0.1:6016"
        with self.assertRaises(ValueError):
            validate_settings(settings)

    def test_protocol_and_response(self):
        fake = FakeWs([
            json.dumps({"task_id": "other", "is_final": True, "text": "忽略"}),
            json.dumps({"task_id": "SAME", "is_final": False, "text": "中间"}),
            json.dumps({"task_id": "SAME", "is_final": True, "text": " 你好世界。 "}),
        ])
        rec = WsRecognizer("ws://127.0.0.1:6016", connect=lambda url: fake)
        audio = np.linspace(-0.5, 0.5, 16000, dtype=np.float32)
        text = rec.transcribe(audio, {"mic_seg_duration": 25, "mic_seg_overlap": 2})
        self.assertEqual(text, "你好世界。")
        self.assertTrue(fake.closed)
        msg = fake.sent[0]
        self.assertTrue(msg["is_final"])
        self.assertEqual(msg["source"], "mic")
        self.assertEqual(msg["seg_duration"], 25)
        self.assertEqual(msg["seg_overlap"], 2)
        decoded = np.frombuffer(base64.b64decode(msg["data"]), dtype=np.float32)
        np.testing.assert_allclose(decoded, audio)
        self.assertIn("time_start", msg)
        self.assertIn("time_frame", msg)

    def test_short_audio_and_no_folder_error(self):
        rec = WsRecognizer(connect=lambda url: (_ for _ in ()).throw(OSError("refused")))
        self.assertEqual(rec.transcribe(np.zeros(100, dtype=np.float32)), "")
        with self.assertRaises(ConnectionError) as ctx:
            rec.transcribe(np.zeros(16000, dtype=np.float32))
        self.assertEqual(str(ctx.exception), "请检查websocket地址端口是否正确或模型文件夹")
        self.assertEqual(ERROR_MESSAGE, str(ctx.exception))

    def test_invalid_model_dir_error(self):
        with tempfile.TemporaryDirectory() as d:  # empty folder, no model
            rec = WsRecognizer(model_dir=d,
                               connect=lambda url: (_ for _ in ()).throw(OSError("refused")),
                               server_factory=lambda *a: self.fail("should not start"))
            with self.assertRaises(ConnectionError) as ctx:
                rec.transcribe(np.zeros(16000, dtype=np.float32))
            self.assertEqual(str(ctx.exception), ERROR_MESSAGE)

    def test_builtin_server_end_to_end(self):
        # Nothing listening: WsRecognizer must start the built-in server
        # (mock FullRecognizer) from model_dir and recognize through it.
        url = f"ws://127.0.0.1:{free_port()}"
        started = []
        def factory(model_dir, ws_url):
            server = BuiltinWsServer(
                model_dir, ws_url,
                recognizer_factory=lambda d: FakeRecognizer()).start()
            started.append(server)
            return server
        with tempfile.TemporaryDirectory() as d:
            rec = WsRecognizer(url, model_dir=d, server_factory=factory,
                               model_validator=lambda folder: True,
                               poll_interval=0.1)
            text = rec.transcribe(np.zeros(16000, dtype=np.float32))
            self.assertEqual(text, "内置服务识别。")
            self.assertEqual(len(started), 1)
            # Second utterance reuses the same built-in server/model.
            self.assertEqual(rec.transcribe(np.zeros(16000, dtype=np.float32)),
                             "内置服务识别。")
            self.assertEqual(len(started), 1)


if __name__ == "__main__":
    unittest.main()
