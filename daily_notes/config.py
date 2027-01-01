"""Settings: secrets come from the environment/.env, everything else from config/*.yaml."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from .errors import ConfigError


def project_root() -> Path:
    override = os.environ.get("DAILY_NOTES_HOME")
    return Path(override).resolve() if override else Path(__file__).resolve().parent.parent


ROOT = project_root()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore", env_ignore_empty=True)

    elevenlabs_api_key: SecretStr | None = None
    elevenlabs_voice_id: str = ""
    elevenlabs_monthly_character_limit: int = Field(20_000, ge=0)
    ffmpeg_dir: Path | None = None

    @property
    def data_dir(self) -> Path:
        return ROOT / "data"

    @property
    def output_dir(self) -> Path:
        return ROOT / "output"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Delivery(Strict):
    stability: float = Field(0.5, ge=0, le=1)
    similarity: float = Field(0.75, ge=0, le=1)
    style: float = Field(0.0, ge=0, le=1)
    speaker_boost: bool = True
    speed: float = Field(1.0, ge=0.7, le=1.2)
    # Only for professional voice clones on Eleven v4. None leaves it to ElevenLabs.
    clone_strength: float | None = Field(None, ge=0, le=1)
    seed: int | None = Field(None, ge=0, le=4_294_967_295)


class Pauses(Strict):
    sentence: float = Field(0.45, ge=0, le=3)
    line_break: float = Field(0.45, ge=0, le=3)
    paragraph: float = Field(0.85, ge=0, le=5)
    # Between a quotation and its reflection: time to write the author and turn the page.
    page: float = Field(2.8, ge=1.6, le=6)


class Loudness(Strict):
    target_lufs: float = Field(-14.0, ge=-30, le=-9)
    peak_db: float = Field(-2.0, ge=-12, le=-0.5)
    # How far peaks may be pushed down to reach target_lufs. Past this the narration stays quieter.
    max_limiting_db: float = Field(6.0, ge=0, le=24)


class Audition(Strict):
    text: str
    voices: list[str] = []


class Narrator(Strict):
    provider: str = "elevenlabs"
    voice_id: str = ""
    model: str = "eleven_multilingual_v2"
    output_format: str = "mp3_44100_128"
    delivery: Delivery = Delivery()
    pauses: Pauses = Pauses()
    loudness: Loudness = Loudness()
    pronunciations: dict[str, str] = {}
    audition: Audition = Audition(text="Sometimes, taking the next step is enough.")


class Music(Strict):
    file: str | None = None
    start: float = Field(0.0, ge=0)
    # Nearer the voice than this, music competes with the words.
    below_voice: float = Field(10.0, ge=6, le=40)
    fade_in: float = Field(0.5, ge=0, le=10)
    fade_out: float = Field(2.0, ge=0, le=10)

    @property
    def path(self) -> Path | None:
        return ROOT / self.file if self.file else None


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Configuration file not found: {path}") from None
    except yaml.YAMLError as error:
        raise ConfigError(f"{path.name} is not valid YAML: {error}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path.name} must contain a mapping of settings.")
    return data


def describe_validation(name: str, error: ValidationError) -> str:
    lines = [f"  {'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in error.errors()]
    return f"{name} has invalid settings:\n" + "\n".join(lines)


def load_settings() -> Settings:
    try:
        return Settings()
    except ValidationError as error:
        raise ConfigError(describe_validation(".env", error)) from None


def narrator_path() -> Path:
    return ROOT / "config" / "narrator.yaml"


def load_music_settings(path: Path | None = None) -> Music:
    path = path or ROOT / "config" / "music.yaml"
    try:
        return Music.model_validate(load_yaml(path))
    except ValidationError as error:
        raise ConfigError(describe_validation(path.name, error)) from None


def load_narrator(settings: Settings, path: Path | None = None) -> Narrator:
    path = path or narrator_path()
    try:
        narrator = Narrator.model_validate(load_yaml(path))
    except ValidationError as error:
        raise ConfigError(describe_validation(path.name, error)) from None
    if settings.elevenlabs_voice_id:
        narrator = narrator.model_copy(update={"voice_id": settings.elevenlabs_voice_id})
    return narrator
