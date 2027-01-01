"""Locating and running ffmpeg / ffprobe."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import ROOT, Settings
from .errors import ConfigError, MediaError

SAMPLE_RATE = 48_000


@dataclass(frozen=True)
class MediaTools:
    ffmpeg: str
    ffprobe: str

    @classmethod
    def locate(cls, settings: Settings) -> MediaTools:
        suffix = ".exe" if sys.platform == "win32" else ""
        found = []
        for tool in ("ffmpeg", "ffprobe"):
            local = (settings.ffmpeg_dir or ROOT / ".tools" / "ffmpeg") / (tool + suffix)
            resolved = str(local) if local.exists() else shutil.which(tool)
            if not resolved:
                raise ConfigError(
                    f"{tool} was not found. Install FFmpeg (macOS: brew install ffmpeg, Ubuntu: "
                    "apt install ffmpeg, Windows: winget install ffmpeg) or set FFMPEG_DIR in .env."
                )
            found.append(resolved)
        return cls(*found)

    def run(self, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess[bytes]:
        command = [self.ffmpeg, "-hide_banner", "-nostdin", "-y", *args]
        if stdin is not None:
            command.remove("-nostdin")
        done = subprocess.run(command, input=stdin, capture_output=True)
        if done.returncode:
            raise MediaError(f"ffmpeg failed: {tail(done.stderr)}")
        return done

    def probe(self, path: Path) -> dict[str, Any]:
        done = subprocess.run(
            [self.ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json"]
            + [str(path)],
            capture_output=True,
        )
        if done.returncode:
            raise MediaError(f"ffprobe cannot read {path.name}: {tail(done.stderr)}")
        return json.loads(done.stdout)

    def decode_audio(
        self, path: Path, *, channels: int = 1, start: float = 0, duration: float | None = None
    ) -> np.ndarray:
        """Any audio (or video) file as float32 at 48 kHz. More than one channel gives columns."""
        done = self.run(
            *(("-ss", f"{start:.3f}") if start else ()),
            *(("-t", f"{duration:.3f}") if duration else ()),
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-ac",
            str(channels),
            "-ar",
            str(SAMPLE_RATE),
            "-f",
            "f32le",
            "-",
        )
        samples = np.frombuffer(done.stdout, dtype="<f4").copy()
        return samples if channels == 1 else samples.reshape(-1, channels)

    def frame_at(self, path: Path, seconds: float, size: tuple[int, int]) -> np.ndarray:
        done = self.run(
            "-ss",
            f"{max(seconds, 0):.3f}",
            "-i",
            str(path),
            "-frames:v",
            "1",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-",
        )
        width, height = size
        if len(done.stdout) != width * height * 3:
            raise MediaError(f"No video frame could be decoded at {seconds:.2f}s.")
        return np.frombuffer(done.stdout, dtype=np.uint8).reshape(height, width, 3)


def tail(stderr: bytes, lines: int = 4) -> str:
    return " | ".join(stderr.decode(errors="replace").strip().splitlines()[-lines:])
