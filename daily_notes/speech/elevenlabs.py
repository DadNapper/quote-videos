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
from typing import Any
from urllib.parse import quote

import httpx

from ..errors import SpeechError
from .base import CharacterTimings, SpeechAudio, SpeechProvider, SpeechRequest, Voice

log = logging.getLogger(__name__)

BASE_URL = "https://api.elevenlabs.io"
# These models only take stability and similarity (documented for v4; v3 treated alike).
_NO_STYLE_OR_SPEED = ("eleven_v3", "eleven_v4")

_HELP = {
    "invalid_api_key": "ElevenLabs rejected the API key. Check ELEVENLABS_API_KEY in .env.",
    "missing_permissions": "The ElevenLabs API key lacks a permission. Enable Text to Speech "
    "access and Voices read access for it.",
    "voice_not_found": "ElevenLabs does not know this voice ID. "
    "Run `daily-notes voices list` to see the voices available to your account.",
    "quota_exceeded": "The ElevenLabs account has too few credits left for this narration.",
    "insufficient_credits": "The ElevenLabs account has too few credits left for this narration.",
}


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
        voice: dict[str, Any] = {"stability": d.stability, "similarity_boost": d.similarity}
        if not request.model.startswith(_NO_STYLE_OR_SPEED):
            voice |= {"style": d.style, "speed": d.speed, "use_speaker_boost": d.speaker_boost}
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

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        for attempt in range(1, self._attempts + 1):
            wait = min(2.0**attempt, 20) + random.random()
            try:
                response = self._client.request(method, url, headers=self._headers, **kwargs)
            except (httpx.ConnectError, httpx.ConnectTimeout) as error:
                failure = SpeechError(f"Could not reach ElevenLabs: {error}", retryable=True)
            except httpx.HTTPError as error:
                # The request may have been processed and billed, so do not repeat it blindly.
                raise SpeechError(
                    f"The connection to ElevenLabs failed mid-request ({type(error).__name__}). "
                    "The narration may already have been billed; run the command again to retry."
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


def _error_from(response: httpx.Response) -> SpeechError:
    code = message = ""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        detail = None
    if isinstance(detail, dict):
        code = str(detail.get("code") or detail.get("status") or "")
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
