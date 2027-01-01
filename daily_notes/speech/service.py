"""Turns a message into cached narration: pronunciation, budget check, provider call, cache."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from ..config import Narrator, Settings
from ..content.message import Message
from ..errors import ConfigError
from ..storage.usage import UsageLedger
from .base import CharacterTimings, SpeechProvider, SpeechRequest
from .elevenlabs import ElevenLabsProvider
from .mock import MockProvider

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class SpokenText:
    """What the narrator reads: everything but the author lines.

    spans[i] locates message word words[i] inside text.
    """

    text: str
    words: tuple[int, ...]
    spans: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class Narration:
    audio_path: Path
    timings: CharacterTimings | None
    provider: str
    voice_id: str
    model: str
    billed_characters: int
    cached: bool


def spoken_text(message: Message, pronunciations: dict[str, str]) -> SpokenText:
    replacements = {k.casefold(): v for k, v in pronunciations.items()}
    parts: list[str] = []
    indices: list[int] = []
    spans: list[tuple[int, int]] = []
    length = previous_end = 0
    for word in message.words:
        if word.attribution:
            continue
        gap = message.text[previous_end : word.start]
        if indices and word.index > indices[-1] + 1:
            gap = "\n\n"  # in place of the author line between two pages
        core = re.fullmatch(r"(\W*)(.*?)(\W*)", word.text, re.DOTALL)
        said = word.text
        if core and (new := replacements.get(core[2].casefold())):
            said = core[1] + new + core[3]
        parts += [gap, said]
        indices.append(word.index)
        length += len(gap)
        spans.append((length, length + len(said)))
        length += len(said)
        previous_end = word.end
    return SpokenText("".join(parts), tuple(indices), tuple(spans))


def make_provider(name: str, settings: Settings) -> SpeechProvider:
    if name == "mock":
        return MockProvider()
    if name == "elevenlabs":
        if not settings.elevenlabs_api_key:
            raise ConfigError(
                "ELEVENLABS_API_KEY is not set. Add it to .env (see .env.example), or pass "
                "--provider mock to try the visuals with placeholder tones."
            )
        return ElevenLabsProvider(settings.elevenlabs_api_key.get_secret_value())
    raise ConfigError(f"Unknown speech provider '{name}'. Available: elevenlabs, mock.")


class SpeechService:
    def __init__(self, provider: SpeechProvider, cache_dir: Path, ledger: UsageLedger):
        self.provider = provider
        self._cache = cache_dir
        self._ledger = ledger

    def narrate(self, text: str, narrator: Narrator, voice_id: str | None = None) -> Narration:
        voice = voice_id or narrator.voice_id or ("mock" if self.provider.name == "mock" else "")
        if not voice:
            raise ConfigError(
                "No narrator voice is chosen. Compare some with `daily-notes voices list` and "
                "`daily-notes voices audition`, then set ELEVENLABS_VOICE_ID in .env."
            )
        request = SpeechRequest(
            text, voice, narrator.model, narrator.output_format, narrator.delivery
        )
        entry = self._cache / self._key(request)
        record = entry.with_suffix(".json")
        if record.exists():
            saved = json.loads(record.read_text(encoding="utf-8"))
            audio_path = self._cache / saved["audio"]
            if audio_path.exists():
                log.info("Using cached narration %s", audio_path.name)
                timings = CharacterTimings(**saved["timings"]) if saved["timings"] else None
                return self._narration(audio_path, timings, request, 0, cached=True)

        if self.provider.paid:
            self._ledger.check(len(text))
        result = self.provider.synthesize(request)
        # Record the charge first: it happened even if saving the audio fails.
        if self.provider.paid:
            self._ledger.record(
                self.provider.name,
                request.model,
                voice,
                result.billed_characters,
                result.request_id,
            )
        audio_path = entry.with_suffix("." + result.extension)
        _write_atomic(audio_path, result.audio)
        details = {
            "audio": audio_path.name,
            "provider": self.provider.name,
            "voice_id": voice,
            "model": request.model,
            "text": text,
            "billed_characters": result.billed_characters,
            "request_id": result.request_id,
            "timings": asdict(result.timings) if result.timings else None,
        }
        _write_atomic(record, json.dumps(details, ensure_ascii=False).encode())
        return self._narration(
            audio_path, result.timings, request, result.billed_characters, cached=False
        )

    def _narration(self, path, timings, request, billed, *, cached) -> Narration:
        return Narration(
            path,
            timings,
            self.provider.name,
            request.voice_id,
            request.model if self.provider.paid else "",
            billed,
            cached,
        )

    def _key(self, request: SpeechRequest) -> str:
        identity = {
            "provider": self.provider.name,
            "text": request.text,
            "voice": request.voice_id,
            "format": request.output_format,
            "settings": self.provider.effective_settings(request),
        }
        blob = json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()
        return hashlib.sha256(blob).hexdigest()[:32]


def _write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    with os.fdopen(fd, "wb") as out:
        out.write(data)
    os.replace(temporary, path)
