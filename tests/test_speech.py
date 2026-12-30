import base64
import json

import httpx
import pytest

from daily_notes.config import Delivery, Narrator, Settings, load_narrator
from daily_notes.errors import BudgetError, ConfigError, SpeechError
from daily_notes.speech.base import SpeechRequest
from daily_notes.speech.elevenlabs import BASE_URL, ElevenLabsProvider
from daily_notes.speech.service import SpeechService, make_provider
from daily_notes.storage.usage import UsageLedger

OK = {
    "audio_base64": base64.b64encode(b"ID3audio").decode(),
    "alignment": {
        "characters": ["H", "i"],
        "character_start_times_seconds": [0.0, 0.1],
        "character_end_times_seconds": [0.1, 0.2],
    },
    "normalized_alignment": None,
}


def provider(*responses, waits=None):
    """An ElevenLabs client whose server replies with the given responses in turn."""
    queue, seen = list(responses), []

    def handle(request):
        seen.append(request)
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handle))
    waits = waits if waits is not None else []
    return ElevenLabsProvider("secret-key", client=client, sleep=waits.append), seen


def request(model="eleven_multilingual_v2"):
    return SpeechRequest("Hi", "voice-1", model, "mp3_44100_128", Delivery(speed=0.9, seed=3))


def failure(status, code, message="details"):
    return httpx.Response(status, json={"detail": {"code": code, "message": message}})


def test_request_and_response():
    api, seen = provider(httpx.Response(200, json=OK, headers={"request-id": "r1"}))
    result = api.synthesize(request())
    sent = seen[0]
    assert sent.url.path == "/v1/text-to-speech/voice-1/with-timestamps"
    assert sent.url.params["output_format"] == "mp3_44100_128"
    assert sent.headers["xi-api-key"] == "secret-key"
    body = json.loads(sent.content)
    assert body["text"] == "Hi" and body["seed"] == 3
    assert body["voice_settings"]["speed"] == 0.9
    assert result.audio == b"ID3audio" and result.extension == "mp3"
    assert result.timings.starts == [0.0, 0.1]
    assert (result.billed_characters, result.request_id) == (2, "r1")


def test_newer_models_are_not_sent_settings_they_ignore():
    api, _ = provider()
    sent = api.effective_settings(request("eleven_v4"))["voice_settings"]
    assert set(sent) == {"stability", "similarity_boost"}


def test_temporary_failures_are_retried_with_growing_waits():
    waits = []
    api, seen = provider(
        failure(429, "rate_limit_exceeded"),
        httpx.Response(503),
        httpx.ConnectError("down"),
        httpx.Response(200, json=OK),
        waits=waits,
    )
    api.synthesize(request())
    assert len(seen) == 4 and waits == sorted(waits)


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (failure(401, "invalid_api_key"), "ELEVENLABS_API_KEY"),
        (failure(402, "insufficient_credits"), "too few credits"),
        (failure(404, "voice_not_found"), "voices list"),
        (httpx.Response(422, json={"detail": [{"msg": "field required"}]}), "field required"),
        (httpx.Response(200, json={"audio_base64": "!"}), "unreadable"),
    ],
)
def test_permanent_failures_are_explained_and_not_retried(reply, expected):
    api, seen = provider(reply)
    with pytest.raises(SpeechError, match=expected) as error:
        api.synthesize(request())
    assert len(seen) == 1 and "secret-key" not in str(error.value)


def test_a_timeout_after_sending_is_not_repeated():
    api, seen = provider(httpx.ReadTimeout("slow"))
    with pytest.raises(SpeechError, match="may already have been billed"):
        api.synthesize(request())
    assert len(seen) == 1


def test_voices_are_paginated():
    api, seen = provider(
        httpx.Response(
            200,
            json={
                "voices": [{"voice_id": "a", "name": "A"}],
                "has_more": True,
                "next_page_token": "t",
            },
        ),
        httpx.Response(200, json={"voices": [{"voice_id": "b", "name": "B"}], "has_more": False}),
    )
    assert [v.name for v in api.voices()] == ["A", "B"]
    assert seen[1].url.params["next_page_token"] == "t"


def service(tmp_path, api, limit=0):
    return SpeechService(api, tmp_path / "cache", UsageLedger(tmp_path / "u.db", limit))


def test_repeated_narration_is_cached_and_billed_once(tmp_path, narrator):
    api, seen = provider(httpx.Response(200, json=OK))
    first = service(tmp_path, api).narrate("Hi", narrator)
    again = service(tmp_path, api).narrate("Hi", narrator)  # a new instance, as after a restart
    assert len(seen) == 1
    assert (first.cached, again.cached, again.billed_characters) == (False, True, 0)
    assert again.timings == first.timings
    assert UsageLedger(tmp_path / "u.db").used_this_month() == 2


def test_changed_delivery_makes_new_narration(tmp_path, narrator):
    api, seen = provider(httpx.Response(200, json=OK), httpx.Response(200, json=OK))
    speech = service(tmp_path, api)
    speech.narrate("Hi", narrator)
    speech.narrate("Hi", narrator.model_copy(update={"delivery": Delivery(stability=0.9)}))
    assert len(seen) == 2


def test_monthly_limit_stops_before_spending(tmp_path, narrator):
    api, seen = provider()
    with pytest.raises(BudgetError, match="ELEVENLABS_MONTHLY_CHARACTER_LIMIT"):
        service(tmp_path, api, limit=1).narrate("Hi", narrator)
    assert not seen


def test_missing_voice_and_key_are_explained(tmp_path):
    api, _ = provider()
    with pytest.raises(ConfigError, match="ELEVENLABS_VOICE_ID"):
        service(tmp_path, api).narrate("Hi", Narrator())
    with pytest.raises(ConfigError, match="ELEVENLABS_API_KEY"):
        make_provider("elevenlabs", Settings(_env_file=None, elevenlabs_api_key=None))


def test_shipped_narrator_config_is_valid_and_env_voice_wins():
    settings = Settings(_env_file=None, elevenlabs_voice_id="from-env")
    assert load_narrator(settings).voice_id == "from-env"
