"""ElevenLabs text-to-speech with character timestamps.

Docs: https://elevenlabs.io/docs/api-reference/text-to-speech/convert-with-timestamps
"""

from __future__ import annotations

import base64
import binascii
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import httpx

from ..errors import SpeechError
from .base import CharacterTimings, SpeechAudio, SpeechProvider, SpeechRequest, Voice

log = logging.getLogger(__name__)

BASE_URL = "https://api.elevenlabs.io"

_HELP = {
    "invalid_api_key": "ElevenLabs rejected the API key. Check ELEVENLABS_API_KEY in .env.",
    "missing_permissions": "The ElevenLabs API key lacks a permission. Edit the key at "
    "https://elevenlabs.io/app/developers/api-keys: narration needs Text to Speech access, "
    "`voices list` and `voices audition` need Voices read access, and `voices import` needs "
    "History read access (speech_history_read).",
    "voice_not_found": "ElevenLabs does not know this voice ID. "
    "Run `daily-notes voices list` to see the voices available to your account.",
    "quota_exceeded": "The ElevenLabs account has too few credits left for this narration.",
    "insufficient_credits": "The ElevenLabs account has too few credits left for this narration.",
}


@dataclass(frozen=True)
class HistoryItem:
    """A past generation, as ElevenLabs recorded it."""

    item_id: str
    created: int  # Unix time
    voice_id: str
    voice_name: str
    model: str
    text: str
    settings: dict[str, Any]
    content_type: str


@dataclass(frozen=True)
class HistoryPage:
    items: list[HistoryItem]
    next_cursor: str | None


def supported_voice_settings(model: str) -> set[str]:
    """The voice_settings worth sending to a model, by their ElevenLabs names."""
    names = {"stability", "similarity_boost"}
    if model.startswith("eleven_v4"):
        return names | {"clone_strength"}
    if model.startswith("eleven_v3"):  # not documented; treated like v4, which has no others
        return names
    return names | {"style", "speed", "use_speaker_boost"}


class ElevenLabsProvider(SpeechProvider):
    name = "elevenlabs"
    paid = True

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        attempts: int = 4,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client = client or httpx.Client(
            base_url=BASE_URL, timeout=httpx.Timeout(120, connect=15)
        )
        self._headers = {"xi-api-key": api_key}
        self._attempts = attempts
        self._sleep = sleep

    def effective_settings(self, request: SpeechRequest) -> dict[str, Any]:
        d = request.delivery
        known = {
            "stability": d.stability,
            "similarity_boost": d.similarity,
            "style": d.style,
            "speed": d.speed,
            "use_speaker_boost": d.speaker_boost,
            "clone_strength": d.clone_strength,
        }
        supported = supported_voice_settings(request.model)
        voice = {k: v for k, v in known.items() if k in supported and v is not None}
        settings: dict[str, Any] = {"model_id": request.model, "voice_settings": voice}
        if d.seed is not None:
            settings["seed"] = d.seed
        return settings

    def synthesize(self, request: SpeechRequest) -> SpeechAudio:
        response = self._send(
            "POST",
            f"/v1/text-to-speech/{quote(request.voice_id, safe='')}/with-timestamps",
            params={"output_format": request.output_format},
            json={"text": request.text, **self.effective_settings(request)},
        )
        try:
            body = response.json()
            audio = base64.b64decode(body["audio_base64"], validate=True)
            timings = _parse_timings(body.get("alignment"))
        except (ValueError, KeyError, TypeError, binascii.Error) as error:
            raise SpeechError(f"ElevenLabs returned an unreadable response: {error!r}") from None
        if not audio:
            raise SpeechError("ElevenLabs returned empty audio.")
        cost = response.headers.get("character-cost", "")
        return SpeechAudio(
            audio=audio,
            extension=request.output_format.split("_", 1)[0],
            timings=timings,
            billed_characters=int(cost) if cost.isdigit() else len(request.text),
            request_id=response.headers.get("request-id", ""),
        )

    def voices(self) -> list[Voice]:
        found: list[Voice] = []
        params: dict[str, Any] = {"page_size": 100, "sort": "name", "sort_direction": "asc"}
        while True:
            body = self._send("GET", "/v2/voices", params=params).json()
            for v in body.get("voices", []):
                found.append(
                    Voice(
                        voice_id=v["voice_id"],
                        name=v.get("name") or "",
                        description=v.get("description") or "",
                        labels=v.get("labels") or {},
                        preview_url=v.get("preview_url") or "",
                        category=v.get("category") or "",
                    )
                )
            token = body.get("next_page_token")
            if not body.get("has_more") or not token:
                return found
            params["next_page_token"] = token

    def history(
        self, *, limit: int = 10, search: str | None = None, after: str | None = None
    ) -> HistoryPage:
        """Recent Text to Speech generations, newest first. Free."""
        params: dict[str, Any] = {"page_size": limit, "source": "TTS"}
        if search:
            params["search"] = search
        if after:
            params["start_after_history_item_id"] = after
        body = self._send("GET", "/v1/history", params=params).json()
        cursor = body.get("last_history_item_id") if body.get("has_more") else None
        return HistoryPage([_history_item(raw) for raw in body.get("history", [])], cursor)

    def history_item(self, item_id: str) -> HistoryItem:
        return _history_item(self._send("GET", f"/v1/history/{quote(item_id, safe='')}").json())

    def history_audio(self, item_id: str) -> bytes:
        """The audio that was generated at the time. Nothing is generated again."""
        return self._send("GET", f"/v1/history/{quote(item_id, safe='')}/audio").content

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(1, self._attempts + 1):
            wait = min(2.0**attempt, 20) + random.random()
            try:
                response = self._client.request(method, url, headers=self._headers, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                failure = SpeechError(f"Could not reach ElevenLabs: {error}", retryable=True)
            except httpx.HTTPError as error:
                if method == "GET":
                    failure = SpeechError(
                        f"The connection to ElevenLabs failed ({type(error).__name__}).",
                        retryable=True,
                    )
                else:
                    # The request may have been processed and billed, so do not repeat it blindly.
                    raise SpeechError(
                        "The connection to ElevenLabs failed mid-request "
                        f"({type(error).__name__}). The narration may already have been billed; "
                        "run the command again to retry."
                    ) from None
            else:
                if response.is_success:
                    return response
                failure = _error_from(response)
                retry_after = response.headers.get("retry-after", "")
                if retry_after.isdigit():
                    wait = min(int(retry_after), 60)
            if not failure.retryable or attempt == self._attempts:
                raise failure
            log.warning("%s Retrying in %.0fs (%d/%d).", failure, wait, attempt, self._attempts)
            self._sleep(wait)
        raise AssertionError("unreachable")


def _parse_timings(raw: Any) -> CharacterTimings | None:
    if raw is None:
        return None
    chars = list(raw["characters"])
    starts = [float(x) for x in raw["character_start_times_seconds"]]
    ends = [float(x) for x in raw["character_end_times_seconds"]]
    if not len(chars) == len(starts) == len(ends):
        raise ValueError("timing arrays have different lengths")
    return CharacterTimings(chars, starts, ends)


def _history_item(raw: dict[str, Any]) -> HistoryItem:
    return HistoryItem(
        item_id=raw["history_item_id"],
        created=int(raw.get("date_unix") or 0),
        voice_id=raw.get("voice_id") or "",
        voice_name=raw.get("voice_name") or "",
        model=raw.get("model_id") or "",
        text=raw.get("text") or "",
        settings=raw.get("settings") or {},
        content_type=raw.get("content_type") or "audio/mpeg",
    )


def _error_from(response: httpx.Response) -> SpeechError:
    code = message = ""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict):
        # "status" is often the specific one: {"code": "unauthorized", "status": "missing_..."}.
        names = [str(detail[k]) for k in ("code", "status") if detail.get(k)]
        code = next((n for n in names if n in _HELP), names[0] if names else "")
        message = str(detail.get("message") or "")
    elif isinstance(detail, list):
        message = "; ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail)
    elif detail:
        message = str(detail)

    status = response.status_code
    text = _HELP.get(code) or (_HELP["invalid_api_key"] if status == 401 and not message else "")
    if not text:
        text = f"ElevenLabs request failed (HTTP {status}{f', {code}' if code else ''})."
    if message and message not in text:
        text += f" ElevenLabs said: {message}"
    return SpeechError(text, retryable=status == 429 or status >= 500)
