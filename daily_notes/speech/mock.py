"""A free stand-in narrator for development.

It hums one soft tone burst per word, with timings shaped like the ElevenLabs response, so
layout, animation and sync can be worked on without spending credits. It is not speech.
"""

from __future__ import annotations

import io
import wave
from typing import Any

import numpy as np

from .base import CharacterTimings, SpeechAudio, SpeechProvider, SpeechRequest, Voice

RATE = 44_100
_PAUSE = {",": 0.16, ";": 0.2, ":": 0.2, "—": 0.2, "–": 0.2, ".": 0.4, "!": 0.4, "?": 0.4, "…": 0.5}


class MockProvider(SpeechProvider):
    name = "mock"
    paid = False

    def effective_settings(self, request: SpeechRequest) -> dict[str, Any]:
        return {"speed": request.delivery.speed, "version": 1}

    def synthesize(self, request: SpeechRequest) -> SpeechAudio:
        speed = request.delivery.speed
        t = 0.08
        starts, ends = [], []
        for c in request.text:
            starts.append(t)
            t += (0.072 if c.isalnum() else _PAUSE.get(c, 0.045)) / speed
            ends.append(t)
        samples = np.zeros(int((t + 0.12) * RATE), dtype=np.float32)

        pitch = 0
        for start, end in _bursts(request.text, starts, ends):
            n = np.arange(int((end - start) * RATE)) / RATE
            hz = 150 + 14 * ((pitch * 5) % 7)
            tone = sum(np.sin(2 * np.pi * hz * k * n) / k**1.6 for k in (1, 2, 3, 4))
            envelope = np.minimum(1, np.minimum(n / 0.015, (end - start - n) / 0.05))
            at = int(start * RATE)
            samples[at : at + len(n)] += 0.16 * tone * envelope
            pitch += 1

        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(RATE)
            out.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
        timings = CharacterTimings(list(request.text), starts, ends)
        return SpeechAudio(buffer.getvalue(), "wav", timings, billed_characters=0)

    def voices(self) -> list[Voice]:
        return [Voice("mock", "Mock tones", "Development placeholder, not speech")]


def _bursts(text: str, starts: list[float], ends: list[float]):
    begin = None
    for i, c in enumerate(text + " "):
        voiced = c.isalnum() or c in "'’-"
        if voiced and begin is None:
            begin = i
        elif not voiced and begin is not None:
            yield starts[begin], ends[i - 1]
            begin = None
