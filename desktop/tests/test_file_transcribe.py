import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from file_transcribe import (decode_audio, format_timestamp, segment_audio,
                             transcribe_file)


class FakeRecognizer:
    def transcribe(self, audio, settings=None):
        return f"段{len(audio)}"


class FileTranscribeTests(unittest.TestCase):
    def _write_wav(self, folder, rate=8000, seconds=2):
        path = Path(folder) / "sample.wav"
        samples = (np.sin(np.arange(rate * seconds) / 10) * 16000).astype(np.int16)
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(rate)
            handle.writeframes(samples.tobytes())
        return path

    def test_wav_decode_resamples_to_16k(self):
        with tempfile.TemporaryDirectory() as folder:
            samples = decode_audio(self._write_wav(folder))
            self.assertAlmostEqual(samples.size, 32000, delta=2)

    def test_segments_and_timestamp(self):
        segments = segment_audio(np.zeros(16000 * 130, dtype=np.float32))
        self.assertEqual([len(s) for s in segments], [960000, 960000, 160000])
        self.assertEqual(format_timestamp(3661), "01:01:01")

    def test_transcribe_writes_markdown_beside_file(self):
        with tempfile.TemporaryDirectory() as folder:
            output = transcribe_file(self._write_wav(folder), FakeRecognizer())
            self.assertEqual(output.name, "sample.md")
            self.assertIn("[00:00:00]", output.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
