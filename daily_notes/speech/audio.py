"""Finishing the narration: sentence pauses, loudness, and the silence around it.

All of this is local and free, so it can be retuned without buying the narration again.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from ..alignment.words import WordTiming
from ..config import Loudness, Pauses
from ..content.message import Message
from ..errors import SpeechError
from ..media import SAMPLE_RATE, MediaTools

log = logging.getLogger(__name__)

_HOP = SAMPLE_RATE // 100  # 10 ms analysis frames


@dataclass(frozen=True)
class FinishedNarration:
    samples: np.ndarray
    words: list[WordTiming]
    speech_end: float
    lufs: float
    peak_db: float
    ends_quietly: bool


def finish(
    media: MediaTools,
    raw: np.ndarray,
    message: Message,
    words: list[WordTiming],
    pauses: Pauses,
    loudness: Loudness,
) -> FinishedNarration:
    if raw.size < SAMPLE_RATE // 5 or np.abs(raw).max() < 1e-3:
        raise SpeechError("The narration audio is empty or silent.")
    quiet = _threshold(raw)
    ends_quietly = bool(_levels(raw)[-2:].min() < quiet * 4)

    samples, words = extend_pauses(raw, message, words, pauses)
    fade = SAMPLE_RATE // 125
    samples[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)
    samples[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
    samples, lufs = normalize_loudness(media, samples, loudness)

    audible = np.flatnonzero(_levels(samples) > _threshold(samples))
    speech_end = max((audible[-1] + 1) * _HOP / SAMPLE_RATE, words[-1].end)
    peak = 20 * np.log10(max(float(np.abs(samples).max()), 1e-6))
    return FinishedNarration(samples, words, float(speech_end), lufs, float(peak), ends_quietly)


def audible_words(samples: np.ndarray, words: list[WordTiming]) -> int:
    """How many words are timed over actual sound: a check that timings fit their audio."""
    heard = _levels(samples) > _threshold(samples)
    return sum(
        bool(heard[int(w.start * 100) : max(int(w.end * 100), int(w.start * 100) + 1)].any())
        for w in words
    )


def extend_pauses(
    samples: np.ndarray, message: Message, words: list[WordTiming], pauses: Pauses
) -> tuple[np.ndarray, list[WordTiming]]:
    """Lengthen pauses at sentence, line, paragraph and page ends to at least the configured time.

    The quiet stretch is located in the audio itself, because provider timings are vague
    about where a pause begins. The same measurement pins the next word to its real onset.
    """
    levels, quiet = _levels(samples), _threshold(samples)
    words = list(words)
    insertions: list[tuple[int, np.ndarray]] = []

    for i in range(len(words) - 1):
        here, following = words[i], words[i + 1]
        boundary = message.boundary_after(here.index, following.index)
        if not boundary:
            continue
        run = _quiet_run(
            levels, quiet, (here.start + here.end) / 2, min(following.start + 0.25, following.end)
        )
        if run is None or run[0] > following.start + 0.05:
            if boundary != "page":
                continue
            # Turning a page needs a pause even when the narrator reads straight on.
            run = (following.start, following.start)
        begin, end = run
        words[i] = replace(here, end=max(min(here.end, begin), here.start + 0.02))
        if begin <= following.start < end:
            words[i + 1] = replace(following, start=end, end=max(following.end, end + 0.02))
        missing = getattr(pauses, boundary) - (end - begin)
        if missing > 0.01:
            at = int((begin + end) / 2 * SAMPLE_RATE)
            available = int((end - begin) / 2 * SAMPLE_RATE * 0.8)
            insertions.append((at, _room_tone(samples, at, available, int(missing * SAMPLE_RATE))))

    if not insertions:
        return samples.copy(), words
    pieces, previous = [], 0
    for at, filler in insertions:
        pieces += [samples[previous:at], filler]
        previous = at
    pieces.append(samples[previous:])

    points = np.array([at / SAMPLE_RATE for at, _ in insertions])
    added = np.cumsum([0] + [len(f) / SAMPLE_RATE for _, f in insertions])
    shifted = [w.shifted(float(added[np.searchsorted(points, w.start, "right")])) for w in words]
    return np.concatenate(pieces), shifted


def _room_tone(samples: np.ndarray, at: int, available: int, length: int) -> np.ndarray:
    """Fill made by reflecting the pause's own background, so no edge is audible."""
    if available < 1:
        return np.zeros(length, dtype=np.float32)
    repeats = max(1, int(np.ceil(length / (2 * available))))
    size = max(1, length // (2 * repeats))
    piece = samples[at - size : at]
    return np.concatenate([piece[::-1], piece] * repeats)


def _levels(samples: np.ndarray) -> np.ndarray:
    count = max(len(samples) // _HOP, 1)
    padded = np.resize(samples, count * _HOP) if len(samples) < _HOP else samples[: count * _HOP]
    return np.sqrt(np.mean(padded.reshape(count, _HOP).astype(np.float64) ** 2, axis=1))


def _threshold(samples: np.ndarray) -> float:
    return max(float(np.percentile(_levels(samples), 95)) * 0.03, 1e-4)


def _quiet_run(
    levels: np.ndarray, quiet: float, start: float, stop: float
) -> tuple[float, float] | None:
    first, last = int(start * 100), min(int(np.ceil(stop * 100)), len(levels))
    best = None
    begin = None
    for i in range(first, last + 1):
        is_quiet = i < last and levels[i] < quiet
        if is_quiet and begin is None:
            begin = i
        elif not is_quiet and begin is not None:
            if best is None or i - begin > best[1] - best[0]:
                best = (begin, i)
            begin = None
    return (best[0] / 100, best[1] / 100) if best else None


def normalize_loudness(
    media: MediaTools, samples: np.ndarray, target: Loudness
) -> tuple[np.ndarray, float]:
    """Static gain plus a peak limiter that may only touch the highest peaks.

    Driving the limiter as hard as the target asks would flatten the emphasis and softness of
    the performance, so the gain stops once peaks are max_limiting_db over the ceiling.
    """
    gain, result, lufs = 0.0, samples, measure_lufs(media, samples)
    limit = 10 ** (target.peak_db / 20)
    peak = 20 * np.log10(max(float(np.abs(samples).max()), 1e-6))
    most = target.peak_db - peak + target.max_limiting_db
    for _ in range(3):
        wanted = min(gain + target.target_lufs - lufs, most)
        if abs(wanted - gain) < 0.4:
            break
        gain = wanted
        done = media.run(
            *_pcm_in(samples),
            "-i",
            "-",
            "-af",
            f"volume={gain:.2f}dB,alimiter=limit={limit:.4f}:level=0:attack=3:release=80:latency=1",
            "-f",
            "f32le",
            "-",
            stdin=samples.astype("<f4").tobytes(),
        )
        out = np.frombuffer(done.stdout, dtype="<f4").copy()
        result = np.zeros_like(samples)
        size = min(len(out), len(samples))
        result[:size] = out[:size]
        lufs = measure_lufs(media, result)
    if lufs < target.target_lufs - 1:
        log.info(
            "Narration kept at %.1f LUFS (target %.1f) to preserve its dynamics.",
            lufs,
            target.target_lufs,
        )
    return result, lufs


def _pcm_in(samples: np.ndarray) -> tuple[str, ...]:
    channels = 1 if samples.ndim == 1 else samples.shape[1]
    return ("-f", "f32le", "-ar", str(SAMPLE_RATE), "-ac", str(channels))


def measure_lufs(media: MediaTools, samples: np.ndarray) -> float:
    done = media.run(
        *_pcm_in(samples),
        "-i",
        "-",
        "-af",
        "ebur128=framelog=quiet",
        "-f",
        "null",
        "-",
        stdin=samples.astype("<f4").tobytes(),
    )
    found = re.findall(r"\bI:\s+(-?[\d.]+) LUFS", done.stderr.decode(errors="replace"))
    if not found:
        raise SpeechError("The loudness of the audio could not be measured.")
    return float(found[-1])


def write_soundtrack(
    media: MediaTools,
    samples: np.ndarray,
    path: Path,
    intro: float,
    duration: float,
    music: np.ndarray | None = None,
) -> None:
    track = np.zeros(round(duration * SAMPLE_RATE), dtype="<f4")
    at = round(intro * SAMPLE_RATE)
    size = min(len(samples), len(track) - at)
    track[at : at + size] = samples[:size]
    if music is not None:
        # Each side gets the voice 3 dB down, as ffmpeg does when it makes mono stereo, so the
        # narration is exactly as loud with music as without.
        track = (track[:, None] * 0.5**0.5 + music).astype("<f4")
    media.run(*_pcm_in(track), "-i", "-", "-c:a", "pcm_s16le", str(path), stdin=track.tobytes())
