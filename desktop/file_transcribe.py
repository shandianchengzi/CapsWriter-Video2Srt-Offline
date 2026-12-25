"""Transcribe audio files (m4a/mp3/wav/...) via the existing CapsWriter Server.

Decoding: WAV is read natively; other formats are decoded to 16kHz mono
float32 PCM with ffmpeg (found on PATH or next to the executable). No new
Python dependency is introduced. Audio is sent to the Server in segments
so long recordings do not need one giant WebSocket message.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
SEGMENT_SECONDS = 60
AUDIO_EXTENSIONS = {".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus",
                    ".aac", ".wma", ".mp4", ".mov", ".mkv", ".webm"}


def find_ffmpeg():
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = []
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent)
    candidates.append(Path(__file__).parent)
    for folder in candidates:
        for name in ("ffmpeg.exe", "ffmpeg"):
            exe = folder / name
            if exe.exists():
                return str(exe)
    return None


def _decode_wav(path):
    with wave.open(str(path), "rb") as handle:
        channels = handle.getnchannels()
        width = handle.getsampwidth()
        rate = handle.getframerate()
        frames = handle.readframes(handle.getnframes())
    if width == 2:
        samples = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    elif width == 4:
        samples = np.frombuffer(frames, dtype=np.int32).astype(np.float32) / 2147483648.0
    elif width == 1:
        samples = (np.frombuffer(frames, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    else:
        raise ValueError(f"不支持的 WAV 位宽：{width * 8} bit")
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    return _resample(samples, rate)


def _resample(samples, rate):
    if rate == SAMPLE_RATE or samples.size == 0:
        return np.ascontiguousarray(samples, dtype=np.float32)
    target = int(round(samples.size * SAMPLE_RATE / rate))
    positions = np.linspace(0, samples.size - 1, target)
    return np.interp(positions, np.arange(samples.size), samples).astype(np.float32)


def _decode_with_ffmpeg(path, ffmpeg):
    command = [ffmpeg, "-v", "error", "-i", str(path),
               "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "f32le", "-"]
    result = subprocess.run(command, capture_output=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0 or not result.stdout:
        detail = result.stderr.decode("utf-8", "ignore").strip()[-300:]
        raise ValueError(f"ffmpeg 解码失败：{path.name} {detail}")
    return np.frombuffer(result.stdout, dtype=np.float32).copy()


def decode_audio(path, ffmpeg=None):
    path = Path(path)
    if path.suffix.lower() == ".wav":
        try:
            return _decode_wav(path)
        except Exception:
            pass  # fall through to ffmpeg for exotic WAV encodings
    ffmpeg = ffmpeg or find_ffmpeg()
    if not ffmpeg:
        raise ValueError(
            "解码 m4a 等格式需要 ffmpeg：请安装 ffmpeg 并加入 PATH，"
            "或把 ffmpeg.exe 放到 CapsWriter Lite 程序目录下。")
    return _decode_with_ffmpeg(path, ffmpeg)


def segment_audio(samples, segment_seconds=SEGMENT_SECONDS):
    step = int(segment_seconds * SAMPLE_RATE)
    return [samples[i:i + step] for i in range(0, samples.size, step)] or []


def format_timestamp(seconds):
    seconds = int(seconds)
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def transcribe_file(path, recognizer, settings=None, progress=None):
    """Transcribe one file; write <name>.md beside it; return output Path."""
    path = Path(path)
    samples = decode_audio(path)
    segments = segment_audio(samples)
    lines = [f"# {path.name} 转写", ""]
    for index, segment in enumerate(segments):
        if progress:
            progress(f"正在转写 {path.name}（{index + 1}/{len(segments)}）…")
        text = recognizer.transcribe(segment, settings)
        if text:
            lines.append(f"[{format_timestamp(index * SEGMENT_SECONDS)}] {text}")
            lines.append("")
    output = path.with_suffix(".md")
    if output.exists():
        output = path.with_name(path.stem + ".transcript.md")
    output.write_text("\n".join(lines), encoding="utf-8")
    return output


def is_audio_file(path):
    return Path(path).suffix.lower() in AUDIO_EXTENSIONS and Path(path).is_file()
