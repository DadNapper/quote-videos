"""What every narration provider must supply."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..config import Delivery


@dataclass(frozen=True)
class CharacterTimings:
    """Parallel arrays: when each character of the spoken text is heard, in seconds."""

    characters: list[str]
    starts: list[float]
    ends: list[float]


@dataclass(frozen=True)
class SpeechRequest:
    text: str
    voice_id: str
    model: str
    output_format: str
    delivery: Delivery


@dataclass(frozen=True)
class SpeechAudio:
    audio: bytes
    extension: str
    # None when the provider has no native timing; a separate aligner must then supply it.
    timings: CharacterTimings | None
    billed_characters: int
    request_id: str = ""


@dataclass(frozen=True)
class Voice:
    voice_id: str
    name: str
    description: str = ""
    labels: dict[str, str] = field(default_factory=dict)
    preview_url: str = ""
    category: str = ""


class SpeechProvider(ABC):
    name: str
    paid: bool

    @abstractmethod
    def effective_settings(self, request: SpeechRequest) -> dict[str, Any]:
        """The parameters that will really be sent. They identify cached audio."""

    @abstractmethod
    def synthesize(self, request: SpeechRequest) -> SpeechAudio: ...

    @abstractmethod
    def voices(self) -> list[Voice]: ...
