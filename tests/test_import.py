"""Importing a narrator from the ElevenLabs history. No network; paid replies are simulated."""

import base64
import json
import stat
from dataclasses import asdict

import httpx
import numpy as np
import pytest
import yaml
from conftest import SAMPLE

from daily_notes import cli, config
from daily_notes.config import Delivery, Loudness, Narrator, Settings, load_narrator
from daily_notes.errors import ConfigError, SpeechError
from daily_notes.media import SAMPLE_RATE
from daily_notes.speech.audio import normalize_loudness
from daily_notes.speech.base import SpeechRequest
from daily_notes.speech.elevenlabs import BASE_URL, ElevenLabsProvider
from daily_notes.speech.importer import disable_env_voice, import_narrator, save_narrator
from daily_notes.speech.mock import MockProvider

YAML = """\
# My narrator
provider: elevenlabs
voice_id: ""
model: eleven_multilingual_v2

delivery:
  stability: 0.5          # lower = more range
  similarity: 0.75
  speed: 0.92
  seed: 7                 # repeatability

pauses:
  sentence: 0.0
  line_break: 0.0
  paragraph: 0.0
audition:
  text: |-
    You don't have to have everything figured out.

    Sometimes, taking the next step is enough.
"""


def raw_item(item_id="gen1", **changes):
    return {
        "history_item_id": item_id,
        "date_unix": 1_780_000_000,
        "voice_id": "web-voice",
        "voice_name": "Willow",
        "model_id": "eleven_v4",
        "text": "Hello there",
        "settings": {
            "stability": 0.31,
            "similarity_boost": 0.88,
            "style": 0,
            "use_speaker_boost": True,
            "speed": None,
        },
        "content_type": "audio/mpeg",
        "source": "TTS",
    } | changes


class Server:
    """Enough of ElevenLabs for the whole workflow."""

    def __init__(self, items):
        self.items, self.requests = items, []

    def __call__(self, request):
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/history":
            after = request.url.params.get("start_after_history_item_id")
            ids = [i["history_item_id"] for i in self.items]
            at = ids.index(after) + 1 if after else 0
            size = int(request.url.params["page_size"])
            batch = self.items[at : at + size]
            more = at + size < len(self.items)
            return httpx.Response(
                200,
                json={
                    "history": batch,
                    "has_more": more,
                    "last_history_item_id": batch[-1]["history_item_id"] if batch else None,
                },
            )
        if path.endswith("/audio"):
            return httpx.Response(200, content=b"existing audio")
        if path.startswith("/v1/history/"):
            return httpx.Response(
                200, json=next(i for i in self.items if path.endswith(i["history_item_id"]))
            )
        text = json.loads(request.content)["text"]
        made = MockProvider().synthesize(SpeechRequest(text, "", "", "", Delivery()))
        timings = asdict(made.timings)
        return httpx.Response(
            200,
            json={
                "audio_base64": base64.b64encode(made.audio).decode(),
                "alignment": {
                    "characters": timings["characters"],
                    "character_start_times_seconds": timings["starts"],
                    "character_end_times_seconds": timings["ends"],
                },
            },
        )

    @property
    def paid(self):
        return [r for r in self.requests if r.method == "POST"]

    def provider(self):
        client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(self))
        return ElevenLabsProvider("secret-key", client=client, sleep=lambda _: None)


def parsed(**changes):
    return Server([raw_item(**changes)]).provider().history_item("gen1")


@pytest.fixture
def app(tmp_path, monkeypatch):
    """Runs `voices ...` against a fake account, in a throwaway project, with typed answers."""
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "narrator.yaml").write_text(YAML)
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("ELEVENLABS_VOICE_ID", raising=False)

    class App:
        root = tmp_path
        server = Server([raw_item("gen1"), raw_item("gen2", voice_id="second", voice_name="Oak")])

        def settings(self):
            return Settings(_env_file=tmp_path / ".env", elevenlabs_api_key="secret-key")

        def narrator(self):
            return load_narrator(self.settings())

        def run(self, *args, answers=()):
            replies = iter(answers)
            monkeypatch.setattr("builtins.input", lambda _: next(replies))
            code = cli.main(["voices", *args])
            assert next(replies, None) is None, "not every answer was asked for"
            return code

    app = App()
    monkeypatch.setattr(cli, "load_settings", app.settings)
    monkeypatch.setattr(cli, "make_provider", lambda *_: app.server.provider())
    return app


def test_history_is_filtered_to_speech_and_paginated():
    server = Server([raw_item("a"), raw_item("b")])
    first = server.provider().history(limit=1, search="calm")
    assert [i.item_id for i in first.items] == ["a"] and first.next_cursor == "a"
    second = server.provider().history(limit=1, after=first.next_cursor)
    assert [i.item_id for i in second.items] == ["b"] and second.next_cursor is None
    sent = server.requests[0].url.params
    assert (sent["source"], sent["search"]) == ("TTS", "calm")


def test_missing_history_permission_is_explained():
    # The reply ElevenLabs really gives: the useful name is in "status", not "code".
    reply = httpx.Response(
        401,
        json={
            "detail": {
                "code": "unauthorized",
                "status": "missing_permissions",
                "message": "The API key you used is missing the permission speech_history_read",
            }
        },
    )
    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(lambda _: reply))
    with pytest.raises(SpeechError, match="needs History read access"):
        ElevenLabsProvider("k", client=client).history()


def test_reading_history_is_retried_after_a_timeout():
    replies = [httpx.ReadTimeout("slow"), httpx.Response(200, content=b"audio")]

    def handle(_):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(handle))
    api = ElevenLabsProvider("k", client=client, sleep=lambda _: None)
    assert api.history_audio("x") == b"audio"


def test_unrecorded_settings_use_elevenlabs_defaults_not_the_old_config():
    base = Narrator(delivery=Delivery(stability=0.9, speed=0.8, style=0.4, seed=7))
    imported = import_narrator(parsed(settings={"stability": 0.31, "novel": 2}), base)
    assert imported.narrator.delivery == Delivery(stability=0.31, seed=7)
    assert imported.unknown == {"novel": 2}


def test_only_settings_the_model_supports_are_sent():
    api = Server([]).provider()

    def sent(model):
        delivery = Delivery(stability=0.3, style=0.2, speed=0.9, clone_strength=0.5)
        request = SpeechRequest("Hi", "v", model, "mp3_44100_128", delivery)
        return set(api.effective_settings(request)["voice_settings"])

    common = {"stability", "similarity_boost"}
    assert sent("eleven_v4") == common | {"clone_strength"}
    assert sent("eleven_v3") == common
    assert sent("eleven_multilingual_v2") == common | {"style", "speed", "use_speaker_boost"}


@pytest.mark.parametrize("gap", [{"voice_id": None}, {"settings": None}, {"model_id": None}])
def test_generations_without_a_single_voice_and_settings_are_refused(gap):
    with pytest.raises(ConfigError, match="single-voice"):
        import_narrator(parsed(**gap), Narrator())


def test_out_of_range_settings_are_reported():
    with pytest.raises(ConfigError, match="speed"):
        import_narrator(parsed(settings={"speed": 3}), Narrator())


def test_saving_keeps_comments_and_everything_not_imported(tmp_path):
    path = tmp_path / "narrator.yaml"
    path.write_text(YAML)
    base = Narrator.model_validate(yaml.safe_load(YAML))
    imported = import_narrator(
        parsed(settings={"stability": 0.31, "clone_strength": 0.5}, voice_name="A\nmodel: x"), base
    )
    save_narrator(imported, path)
    text = path.read_text()
    assert Narrator.model_validate(yaml.safe_load(text)) == imported.narrator
    assert "# My narrator" in text
    assert "stability: 0.31          # lower = more range" in text
    assert "seed: 7                 # repeatability" in text

    # A later import without clone_strength must not leave the old one behind.
    save_narrator(import_narrator(parsed(), imported.narrator), path)
    assert Narrator.model_validate(yaml.safe_load(path.read_text())).delivery.clone_strength is None


def test_a_file_that_cannot_be_edited_safely_is_left_alone(tmp_path):
    path = tmp_path / "narrator.yaml"
    path.write_text("voice_id: x\ndelivery: {stability: 0.9, seed: 7}\n")
    before = path.read_text()
    base = Narrator.model_validate(yaml.safe_load(before))
    with pytest.raises(ConfigError, match="Set these yourself"):
        save_narrator(import_narrator(parsed(), base), path)
    assert path.read_text() == before


def test_disabling_the_env_voice_touches_one_line_and_keeps_the_file_private(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ELEVENLABS_API_KEY=k\n\nexport ELEVENLABS_VOICE_ID=old\nX=1\n")
    env.chmod(0o600)
    disable_env_voice(env)
    assert env.read_text() == ("ELEVENLABS_API_KEY=k\n\n# export ELEVENLABS_VOICE_ID=old\nX=1\n")
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_choosing_listening_and_saving_costs_nothing(app, capsys):
    assert app.run("import", "--limit", "1", answers=["m", "9", "2", "y"]) == 0
    saved = app.narrator()
    assert (saved.voice_id, saved.model) == ("second", "eleven_v4")
    assert saved.delivery == Delivery(stability=0.31, similarity=0.88, seed=7)
    assert not app.server.paid
    auditions = app.root / "output" / "auditions"
    assert (auditions / "history" / "gen2.mp3").read_bytes() == b"existing audio"
    assert 'src="history/gen2.mp3"' in (auditions / "history.html").read_text()
    out = capsys.readouterr().out
    assert "not recorded; ElevenLabs default; not sent to eleven_v4" in out
    assert "Every video now uses this narrator." in out


@pytest.mark.parametrize("answers", [["q"], ["1", "n"], ["1", ""]])
def test_nothing_changes_without_approval(app, answers):
    assert app.run("import", answers=answers) == 0
    assert (app.root / "config" / "narrator.yaml").read_text() == YAML


def test_env_voice_still_wins_until_the_user_agrees(app, capsys):
    env = app.root / ".env"
    env.write_text("ELEVENLABS_VOICE_ID=old\n")
    app.run("import", "gen1", answers=["y", "n"])
    assert app.narrator().voice_id == "old" and env.read_text() == "ELEVENLABS_VOICE_ID=old\n"
    assert "Every video now" not in capsys.readouterr().out
    app.run("import", "gen1", answers=["y", "y"])
    assert app.narrator().voice_id == "web-voice"


def test_voice_set_in_the_shell_is_reported(app, monkeypatch, capsys):
    monkeypatch.setenv("ELEVENLABS_VOICE_ID", "shell")
    app.run("import", "gen1", answers=["y"])
    assert app.narrator().voice_id == "shell"
    assert "unset ELEVENLABS_VOICE_ID" in capsys.readouterr().out


def test_audition_uses_the_imported_settings_and_is_reused_by_later_ones(app, media, capsys):
    assert app.run("import", "gen1", answers=["a", "n", "a", "y", "y"]) == 0
    (sent,) = app.server.paid
    assert sent.url.path == "/v1/text-to-speech/web-voice/with-timestamps"
    body = json.loads(sent.content)
    assert body["text"] == SAMPLE and body["model_id"] == "eleven_v4"
    assert body["voice_settings"] == {"stability": 0.31, "similarity_boost": 0.88}
    assert "word sync: 15 of 15 words" in capsys.readouterr().out
    assert len(list((app.root / "output" / "auditions").glob("narrator-*"))) == 2

    assert app.run("audition", "--yes") == 0  # the configured narrator, now from the cache
    assert len(app.server.paid) == 1


def test_audition_respects_the_monthly_limit(app, media, monkeypatch, capsys):
    monkeypatch.setenv("ELEVENLABS_MONTHLY_CHARACTER_LIMIT", "10")
    assert app.run("import", "gen1", answers=["a", "y", "n"]) == 0
    assert not app.server.paid
    assert "ELEVENLABS_MONTHLY_CHARACTER_LIMIT" in capsys.readouterr().out


def test_loudness_never_flattens_peaks_beyond_the_allowance(media):
    # Quiet speech with one emphasised moment near full scale.
    n = np.arange(4 * SAMPLE_RATE)
    level = np.where((n > SAMPLE_RATE) & (n < 1.1 * SAMPLE_RATE), 0.8, 0.05)
    samples = (level * np.sin(n * 0.05)).astype(np.float32)

    def quiet_gain(allowance):
        out, _ = normalize_loudness(media, samples, Loudness(max_limiting_db=allowance))
        part = slice(3 * SAMPLE_RATE, 4 * SAMPLE_RATE)
        assert np.abs(out).max() <= 10 ** (-2 / 20) + 0.01
        return 20 * np.log10(np.abs(out[part]).max() / np.abs(samples[part]).max())

    assert quiet_gain(0) == pytest.approx(0, abs=0.1)
    assert quiet_gain(3) == pytest.approx(3, abs=0.2)
