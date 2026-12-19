import base64
import json
import unittest

import numpy as np

from preferences import DEFAULTS, validate_settings
from ws_recognizer import WsRecognizer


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


class WsRecognizerTest(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(DEFAULTS["recognize_mode"], "local")
        self.assertEqual(DEFAULTS["ws_url"], "ws://127.0.0.1:6016")
        settings = {**DEFAULTS, "hotwords": {}, "quicker_actions": {}}
        validate_settings(settings)
        settings["recognize_mode"] = "server"
        settings["ws_url"] = "ws://192.168.1.10:6016"
        validate_settings(settings)
        settings["ws_url"] = "http://127.0.0.1:6016"
        with self.assertRaises(ValueError):
            validate_settings(settings)
        settings["ws_url"] = "ws://127.0.0.1:6016"
        settings["recognize_mode"] = "cloud"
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

    def test_short_audio_and_connect_failure(self):
        rec = WsRecognizer(connect=lambda url: (_ for _ in ()).throw(OSError("refused")))
        self.assertEqual(rec.transcribe(np.zeros(100, dtype=np.float32)), "")
        with self.assertRaises(ConnectionError) as ctx:
            rec.transcribe(np.zeros(16000, dtype=np.float32))
        self.assertIn("start_server.exe", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
