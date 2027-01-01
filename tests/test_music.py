"""Background music: level, length, fades, and that it can never stand in for the voice."""

import json

import numpy as np
import pytest

from daily_notes.config import Music, load_music_settings
from daily_notes.errors import ConfigError
from daily_notes.media import SAMPLE_RATE
from daily_notes.music import load_music, make_bed
from daily_notes.pipeline import render_short, validate_video
from daily_notes.speech.audio import measure_lufs, write_soundtrack
from daily_notes.templates import load_template

TEXT = "Go on.\n— Ann Lee"


@pytest.fixture(scope="module")
def tune(media, tmp_path_factory):
    """Four seconds of stereo, different on each side."""
    t = np.arange(4 * SAMPLE_RATE) / SAMPLE_RATE
    sides = [0.3 * np.sin(2 * np.pi * hz * t) for hz in (220, 330)]
    path = tmp_path_factory.mktemp("music") / "tune.wav"
    sound = np.stack(sides, axis=1).astype("<f4").tobytes()
    media.run(*"-f f32le -ar 48000 -ac 2 -i -".split(), str(path), stdin=sound)
    return Music(file=str(path))


@pytest.fixture
def render(media, mock_speech, narrator, tmp_path):
    def run(name, music):
        return render_short(
            TEXT,
            template=load_template("sticky-note"),
            narrator=narrator,
            speech=mock_speech,
            media=media,
            output_dir=tmp_path,
            output=tmp_path / f"{name}.mp4",
            music=music,
        )

    return run


def test_bed_follows_the_voice_and_fits_the_video(media, tune):
    bed = make_bed(media, load_music(media, tune), tune, voice_lufs=-16, duration=10)
    assert bed.samples.shape == (10 * SAMPLE_RATE, 2)  # longer than the tune, so it repeats
    middle = bed.samples[SAMPLE_RATE : 8 * SAMPLE_RATE]
    assert measure_lufs(media, middle) == pytest.approx(-16 - tune.below_voice, abs=0.3)
    assert not np.allclose(middle[:, 0], middle[:, 1])
    assert np.abs(bed.samples[[0, -1]]).max() == 0
    near_end = np.abs(bed.samples[-SAMPLE_RATE // 10 :]).max()
    assert near_end < 0.1 * np.abs(middle).max()


def test_music_plays_under_an_unchanged_voice(render, media, tune):
    plain, mixed = render("plain", None), render("mixed", tune)
    assert mixed.report.passed, mixed.report.failures
    assert mixed.duration == plain.duration
    manifest = json.loads(mixed.manifest.read_text("utf-8"))
    assert manifest["music"]["file"] == "tune.wav"
    assert json.loads(plain.manifest.read_text("utf-8"))["music"] is None

    with_music, without = (media.decode_audio(r.video) for r in (mixed, plain))
    hold = slice(int((manifest["timeline"]["speech_end"] + 0.1) * SAMPLE_RATE), -SAMPLE_RATE)
    assert np.abs(without[hold]).max() < 0.01 < np.abs(with_music[hold]).max()
    voice = np.abs(without) > 0.1
    gain = np.dot(with_music[voice], without[voice]) / np.dot(without[voice], without[voice])
    assert gain == pytest.approx(1, abs=0.03)


def test_loudest_allowed_music_still_passes_validation(render, tune):
    result = render("loudest", tune.model_copy(update={"below_voice": 6.0}))
    assert result.report.passed, result.report.failures


def test_music_cannot_hide_a_missing_voice(render, media, tune, tmp_path):
    result = render("mixed", tune)
    manifest = json.loads(result.manifest.read_text("utf-8"))
    bed = make_bed(
        media,
        load_music(media, tune),
        tune,
        manifest["narration"]["loudness_lufs"],
        result.duration,
    )
    sound, silent = tmp_path / "music-only.wav", tmp_path / "music-only.mp4"
    write_soundtrack(media, np.zeros(10), sound, 0, result.duration, bed.samples)
    media.run(
        *("-i", str(result.video), "-i", str(sound), "-map", "0:v", "-map", "1:a"),
        *("-c:v", "copy", "-c:a", "aac", "-b:a", "192k", str(silent)),
    )
    failures = validate_video(media, silent, manifest).failures
    assert [f.split(":")[0] for f in failures] == ["narration complete"]


def test_unusable_music_is_refused_before_narration_is_paid_for(media, tune, narrator, tmp_path):
    class Untouchable:
        provider = None

        def narrate(self, *_):
            raise AssertionError("narration was requested")

    broken = tmp_path / "broken.mp3"
    broken.write_bytes(b"not music")
    bad = {
        "not found": Music(file=str(tmp_path / "absent.mp3")),
        "cannot be used": Music(file=str(broken)),
        "less than a second": tune.model_copy(update={"start": 3.5}),
    }
    for reason, music in bad.items():
        with pytest.raises(ConfigError, match=reason):
            render_short(
                TEXT,
                template=load_template("sticky-note"),
                narrator=narrator,
                speech=Untouchable(),
                media=media,
                output_dir=tmp_path,
                music=music,
            )


def test_music_settings(media, tmp_path):
    assert load_music_settings().path.name == "A Quiet Hour.mp3"
    path = tmp_path / "music.yaml"
    path.write_text("file:\n")
    assert load_music(media, load_music_settings(path)) is None
    path.write_text("below_voice: 3\n")
    with pytest.raises(ConfigError, match="below_voice"):
        load_music_settings(path)
