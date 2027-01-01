"""Background music: a quiet bed under the narration.

Its level follows the narrator's measured loudness, so the balance is the same in every video.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Music
from .errors import ConfigError, MediaError
from .media import SAMPLE_RATE, MediaTools
from .speech.audio import measure_lufs
from .validation.checks import SHORTS_LIMIT

# Anything quieter is silence; raising it to an audible level would only amplify noise.
_SILENT_LUFS = -50.0


@dataclass(frozen=True)
class MusicBed:
    samples: np.ndarray  # stereo, exactly as long as the video
    lufs: float

    def peak_db(self, start: float, end: float) -> float:
        """The loudest moment between two times, in mono as validation measures it."""
        part = self.samples[int(start * SAMPLE_RATE) : int(end * SAMPLE_RATE)]
        peak = float(np.abs(part.sum(axis=1)).max(initial=0)) * 0.5**0.5
        return 20 * float(np.log10(max(peak, 1e-6)))


def load_music(media: MediaTools, music: Music) -> np.ndarray | None:
    """As much of the track as any Short can use, or None when no music is configured."""
    if music.path is None:
        return None
    if not music.path.is_file():
        raise ConfigError(f"The music file in music.yaml was not found: {music.path}")
    try:
        track = media.decode_audio(
            music.path, channels=2, start=music.start, duration=SHORTS_LIMIT + 1
        )
    except MediaError as error:
        raise ConfigError(f"{music.path.name} cannot be used as music: {error}") from None
    if len(track) < SAMPLE_RATE:
        raise ConfigError(
            f"{music.path.name} has less than a second of sound after start: {music.start:g}."
        )
    return track


def make_bed(
    media: MediaTools, track: np.ndarray, music: Music, voice_lufs: float, duration: float
) -> MusicBed:
    """The track cut (or repeated) to the video's length, levelled and faded."""
    count = round(duration * SAMPLE_RATE)
    bed = np.resize(track, (count, 2)).astype(np.float32)
    measured = measure_lufs(media, bed)
    if measured < _SILENT_LUFS:
        raise ConfigError(f"The music is silent from {music.start:g}s. Change start in music.yaml.")
    lufs = voice_lufs - music.below_voice
    bed *= 10 ** ((lufs - measured) / 20)
    for seconds, part in ((music.fade_in, bed), (music.fade_out, bed[::-1])):
        size = min(round(seconds * SAMPLE_RATE), count)
        part[:size] *= np.linspace(0, 1, size, dtype=np.float32)[:, None]
    return MusicBed(bed, lufs)
