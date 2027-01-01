"""End-to-end renders with the free mock narrator. These need FFmpeg."""

import json

import numpy as np
import pytest
from conftest import SAMPLE

from daily_notes.cli import main
from daily_notes.errors import LayoutError
from daily_notes.pipeline import render_short, validate_video
from daily_notes.templates import FPS, HEIGHT, WIDTH, load_template


@pytest.fixture(scope="module")
def rendered(media, tmp_path_factory):
    from daily_notes.config import Narrator
    from daily_notes.speech.mock import MockProvider
    from daily_notes.speech.service import SpeechService
    from daily_notes.storage.usage import UsageLedger

    folder = tmp_path_factory.mktemp("video")
    speech = SpeechService(MockProvider(), folder / "cache", UsageLedger(folder / "u.db"))
    result = render_short(
        SAMPLE,
        template=load_template("sticky-note"),
        narrator=Narrator(),
        speech=speech,
        media=media,
        output_dir=folder,
    )
    return result, json.loads(result.manifest.read_text("utf-8"))


def test_finished_video_passes_validation(rendered):
    result, manifest = rendered
    assert result.report.passed, result.report.failures
    assert manifest["message"] == SAMPLE
    assert abs(manifest["narration"]["loudness_lufs"] - -14) < 1
    assert not list(result.video.parent.glob(".render-*"))


def test_placeholder_narration_is_never_publishable(rendered):
    assert rendered[1]["publishable"] is False


def test_each_word_appears_on_time_and_stays(rendered, media):
    result, manifest = rendered
    size = (WIDTH, HEIGHT)
    blank = media.frame_at(result.video, 0, size).astype(int)
    final = media.frame_at(result.video, result.duration - 0.2, size).astype(int)

    def drawn(frame, word):
        x0, y0, x1, y1 = (round(v) for v in word["box"])
        return (np.abs(frame - blank)[y0:y1, x0:x1].max(axis=2) > 40).mean()

    for word in (manifest["words"][i] for i in (0, 5, 8, 14)):
        before = media.frame_at(result.video, word["start"] - 3 / FPS, size).astype(int)
        after = media.frame_at(result.video, word["start"] + 0.6, size).astype(int)
        assert drawn(before, word) < 0.005
        assert drawn(after, word) == pytest.approx(drawn(final, word), abs=0.01)
        assert drawn(final, word) > 0.05


def test_sound_starts_with_the_first_word(rendered, media):
    result, manifest = rendered
    samples = media.decode_audio(result.video)
    onset = np.flatnonzero(np.abs(samples) > 0.03)[0] / 48_000
    assert onset == pytest.approx(manifest["words"][0]["start"], abs=0.04)


def test_tampered_manifest_and_damaged_file_fail_validation(rendered, media, tmp_path):
    result, manifest = rendered
    missing = json.loads(json.dumps(manifest))
    missing["words"][-1]["box"] = [60, 1300, 200, 1400]  # nothing is written there
    assert any("text visible" in f for f in validate_video(media, result.video, missing).failures)

    damaged = tmp_path / "damaged.mp4"
    damaged.write_bytes(result.video.read_bytes()[:5000])
    assert not validate_video(media, damaged, None).passed
    assert not validate_video(media, tmp_path / "absent.mp4", None).passed


def test_layout_failure_spends_nothing(media, narrator, tmp_path):
    class Untouchable:
        provider = None

        def narrate(self, *_):
            raise AssertionError("narration was requested")

    with pytest.raises(LayoutError):
        render_short(
            "word " * 200,
            template=load_template("journal"),
            narrator=narrator,
            speech=Untouchable(),
            media=media,
            output_dir=tmp_path,
        )


def test_cli_reports_errors_plainly(capsys, tmp_path):
    assert main(["preview", "--text", "  "]) == 1
    assert capsys.readouterr().err == "Error: The message is empty.\n"
    assert main(["preview", "--input", str(tmp_path / "none.txt")]) == 1
    assert "Cannot read" in capsys.readouterr().err


def test_author_appears_silently_after_the_narration(media, mock_speech, narrator, tmp_path):
    result = render_short(
        "Go on.\n— Ann Lee",
        template=load_template("sticky-note"),
        narrator=narrator,
        speech=mock_speech,
        media=media,
        output_dir=tmp_path,
    )
    assert result.report.passed, result.report.failures
    manifest = json.loads(result.manifest.read_text("utf-8"))
    speech_end = manifest["timeline"]["speech_end"]
    author = [w for w in manifest["words"] if not w["spoken"]]
    assert [w["text"] for w in author] == ["—", "Ann", "Lee"]
    assert author[0]["start"] > speech_end
    assert result.duration >= author[-1]["end"] + manifest["timeline"]["hold"]
    samples = media.decode_audio(result.video)
    assert np.abs(samples[int((speech_end + 0.1) * 48_000) :]).max() < 0.01


def test_a_quotation_fades_into_its_reflection(media, mock_speech, narrator, tmp_path):
    result = render_short(
        "Be still.\n\n— Psalm 46:10\n\n---\n\nSit down for a minute.",
        template=load_template("sticky-note"),
        narrator=narrator,
        speech=mock_speech,
        media=media,
        output_dir=tmp_path,
    )
    assert result.report.passed, result.report.failures
    manifest = json.loads(result.manifest.read_text("utf-8"))
    quote, reflection = manifest["pages"]
    size = (WIDTH, HEIGHT)
    written, turned, final = (
        media.frame_at(result.video, at, size).astype(int)
        for at in (quote["full_at"], reflection["empty_at"], reflection["full_at"])
    )
    x0, y0, x1, y1 = (round(v) for v in manifest["words"][1]["box"])
    first = (slice(y0, y1), slice(x0, x1))
    # The quotation has gone before the reflection starts, and the quotation is validated too.
    assert (np.abs(written - turned)[first].max(axis=2) > 40).mean() > 0.05
    assert np.abs(final - turned).max() > 40
    lost = json.loads(json.dumps(manifest))
    lost["words"][0]["box"] = [60, 1300, 200, 1400]
    assert any("text visible" in f for f in validate_video(media, result.video, lost).failures)
