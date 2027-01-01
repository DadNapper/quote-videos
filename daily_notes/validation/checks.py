"""Is this file fit to publish? Technical checks for any MP4, plus content checks when the
render manifest that produced it is available."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise
from pathlib import Path

import numpy as np

from ..errors import MediaError
from ..media import SAMPLE_RATE, MediaTools
from ..templates import FPS, HEIGHT, WIDTH

SHORTS_LIMIT = 180.0
TARGET = (20.0, 35.0)


@dataclass
class Report:
    checks: list[tuple[str, bool, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append((name, bool(ok), detail))
        return bool(ok)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(ok for _, ok, _ in self.checks)

    @property
    def failures(self) -> list[str]:
        return [f"{name}: {detail}" for name, ok, detail in self.checks if not ok]

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "checks": [{"name": n, "ok": ok, "detail": d} for n, ok, d in self.checks],
            "warnings": self.warnings,
        }


def check_file(media: MediaTools, path: Path, report: Report) -> float | None:
    """Technical checks. Returns the duration, or None when the file is unusable."""
    if not report.add("file", path.is_file() and path.stat().st_size > 0, str(path)):
        return None
    try:
        info = media.probe(path)
    except MediaError as error:
        report.add("readable", False, str(error))
        return None
    video = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    audio = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    if not report.add("video stream", video is not None, "present" if video else "missing"):
        return None

    size = (video["width"], video["height"])
    report.add("resolution", size == (WIDTH, HEIGHT), f"{size[0]}x{size[1]}")
    square = video.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1")
    report.add("aspect ratio", square and size[0] * 16 == size[1] * 9, "9:16 expected")
    report.add("frame rate", video["avg_frame_rate"] == f"{FPS}/1", video["avg_frame_rate"])
    codec = (video["codec_name"], video.get("pix_fmt"))
    report.add("video codec", codec == ("h264", "yuv420p"), "/".join(map(str, codec)))
    duration = float(info["format"]["duration"])
    report.add("duration", 1 <= duration <= SHORTS_LIMIT, f"{duration:.2f}s (limit 180s)")
    if not TARGET[0] <= duration <= TARGET[1]:
        report.warnings.append(
            f"Duration {duration:.1f}s is outside the {TARGET[0]:.0f}-{TARGET[1]:.0f}s target."
        )

    if report.add("audio stream", audio is not None, "present" if audio else "missing"):
        report.add("audio codec", audio["codec_name"] == "aac", audio["codec_name"])
        # Each channel as stored: mixing them down would overstate the peaks.
        samples = media.decode_audio(path, channels=int(audio["channels"]))
        rms = float(np.sqrt(np.mean(samples**2))) if len(samples) else 0
        level = 20 * np.log10(max(rms, 1e-9))
        report.add("audible", level > -45, f"{level:.1f} dB RMS")
        peak = float(np.abs(samples).max()) if len(samples) else 0
        report.add("no clipping", peak < 0.999, f"peak {20 * np.log10(max(peak, 1e-9)):.1f} dBFS")
    return duration


def check_content(
    media: MediaTools, path: Path, manifest: dict, duration: float, report: Report
) -> None:
    """Does the video contain the whole message, in sync, for the whole narration?"""
    words, timeline = manifest["words"], manifest["timeline"]
    text = manifest["message"]
    report.add(
        "text matches message", [w["text"] for w in words] == text.split(), f"{len(words)} words"
    )
    speech_start, speech_end = timeline["intro"], timeline["speech_end"]
    ordered = all(a["start"] <= b["start"] for a, b in pairwise(words))
    spoken = [w for w in words if w.get("spoken", True)]
    inside = all(speech_start <= w["start"] < w["end"] <= speech_end + 0.05 for w in spoken)
    report.add("sync data", ordered and inside, "ordered and within the narration")

    report.add(
        "planned duration",
        abs(duration - timeline["duration"]) <= 0.1,
        f"{duration:.2f}s, planned {timeline['duration']:.2f}s",
    )
    hold = duration - max(speech_end, words[-1]["end"])
    report.add("ending hold", hold >= timeline["hold"] - 0.1, f"{hold:.2f}s")

    samples = media.decode_audio(path)
    last = spoken[-1]
    # A soft last word can be timed up to a quarter second late. Look back that far, but never
    # into the word before it, which would hide a last word that is missing.
    since = last["start"]
    if len(spoken) > 1:
        since = min(since, max(since - 0.25, spoken[-2]["end"]))
    closing = samples[int(since * SAMPLE_RATE) : int((speech_end + 0.05) * SAMPLE_RATE)]
    # Music plays here too, so the voice has to stand clearly above the music under this word.
    music = manifest.get("music")
    floor = max(0.01, 1.5 * 10 ** (music["last_word_peak_dbfs"] / 20)) if music else 0.01
    heard = len(closing) > 0 and float(np.abs(closing).max()) > floor
    report.add("narration complete", heard, f"last word audible at {last['start']:.2f}s")
    if not manifest["narration"]["ends_quietly"]:
        report.warnings.append("The narration ends abruptly. Listen to the last word.")

    safe = manifest["safe_area"]
    outside = [
        w["text"]
        for w in words
        if w["box"][0] < safe[0]
        or w["box"][1] < safe[1]
        or w["box"][2] > safe[2]
        or w["box"][3] > safe[3]
    ]
    report.add("safe area", not outside, ", ".join(outside) or "all words inside")

    # Videos made before pages existed are a single page.
    pages = manifest.get("pages") or [{"empty_at": 0, "full_at": duration - 0.2}]
    invisible = []
    for number, page in enumerate(pages):
        try:
            empty, full = (
                media.frame_at(path, page[at], (WIDTH, HEIGHT)).astype(np.int16)
                for at in ("empty_at", "full_at")
            )
        except MediaError as error:
            report.add("text visible", False, str(error))
            return
        changed = np.abs(full - empty).max(axis=2) > 40
        for word in (w for w in words if w.get("page", 0) == number):
            x0, y0, x1, y1 = (round(v) for v in word["box"])
            if changed[y0:y1, x0:x1].mean() < 0.01:
                invisible.append(word["text"])
    report.add(
        "text visible", not invisible, ", ".join(invisible) or "every word on its finished page"
    )
    for number, page in enumerate(pages[:-1]):
        written = max(w["end"] for w in words if w["page"] == number)
        seen = page["full_at"] - written
        report.add("time to read the quote", seen >= 0.3, f"{seen:.2f}s before the page turns")
