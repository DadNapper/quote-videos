import numpy as np
import pytest
from conftest import SAMPLE

from daily_notes.alignment.words import WordTiming, word_timings
from daily_notes.config import Pauses
from daily_notes.content.message import parse_message
from daily_notes.errors import AlignmentError
from daily_notes.media import SAMPLE_RATE
from daily_notes.pipeline import page_turns, with_authors
from daily_notes.renderer.animation import Reveal, plan_reveals
from daily_notes.renderer.layout import compute_layout
from daily_notes.speech.audio import extend_pauses
from daily_notes.speech.base import CharacterTimings
from daily_notes.speech.service import spoken_text
from daily_notes.templates import Animation, load_template


def even(text: str, step: float = 0.1) -> CharacterTimings:
    return CharacterTimings(
        list(text), [i * step for i in range(len(text))], [(i + 1) * step for i in range(len(text))]
    )


def test_words_are_timed_by_their_letters_not_their_punctuation():
    spoken = spoken_text(parse_message("“Go on.” Now"), {})
    words = word_timings(spoken, even(spoken.text))
    assert [(round(w.start, 3), round(w.end, 3)) for w in words] == [
        (0.1, 0.3),
        (0.4, 0.6),
        (0.9, 1.2),
    ]


def test_pronunciation_changes_the_speech_but_not_the_words():
    message = parse_message("Ask Siobhan, today")
    spoken = spoken_text(message, {"siobhan": "Shi vawn"})
    assert spoken.text == "Ask Shi vawn, today"
    words = word_timings(spoken, even(spoken.text))
    assert len(words) == 3
    assert (round(words[1].start, 3), round(words[1].end, 3)) == (0.4, 1.2)
    assert message.words[1].text == "Siobhan,"


def test_slightly_different_provider_characters_still_align():
    spoken = spoken_text(parse_message("One\n\ntwo"), {})
    words = word_timings(spoken, even("One two"))
    assert round(words[1].start, 3) == 0.4


def test_unrelated_timing_is_an_error():
    spoken = spoken_text(parse_message("hello"), {})
    with pytest.raises(AlignmentError):
        word_timings(spoken, even("12345"))


def test_backwards_timing_is_an_error():
    with pytest.raises(AlignmentError):
        word_timings(
            spoken_text(parse_message("ab"), {}), CharacterTimings(["a", "b"], [0, 1], [0.5, 0.5])
        )


def speech(*segments: tuple[float, bool]) -> np.ndarray:
    parts = []
    for seconds, voiced in segments:
        n = np.arange(int(seconds * SAMPLE_RATE))
        parts.append(0.3 * np.sin(n * 0.05) if voiced else np.zeros(len(n)))
    return np.concatenate(parts).astype(np.float32)


def test_short_pauses_are_extended_and_following_words_move_with_them():
    message = parse_message("One. Two")
    audio = speech((0.5, True), (0.2, False), (0.5, True))
    # The provider reports "Two" early, inside the silence.
    words = [WordTiming(0, 0.0, 0.5), WordTiming(1, 0.6, 1.2)]
    out, moved = extend_pauses(audio, message, words, Pauses(sentence=0.6))
    assert len(out) / SAMPLE_RATE == pytest.approx(1.6, abs=0.03)
    onset = np.flatnonzero(np.abs(out[int(0.55 * SAMPLE_RATE) :]) > 0.05)[0] / SAMPLE_RATE + 0.55
    assert moved[1].start == pytest.approx(onset, abs=0.02)


def test_long_pauses_and_mid_sentence_gaps_are_left_alone():
    audio = speech((0.5, True), (0.9, False), (0.5, True))
    words = [WordTiming(0, 0.0, 0.5), WordTiming(1, 1.4, 1.9)]
    out, moved = extend_pauses(audio, parse_message("One. Two"), words, Pauses(sentence=0.6))
    assert len(out) == len(audio) and moved[1].start == pytest.approx(1.4, abs=0.02)
    out, _ = extend_pauses(audio, parse_message("One two"), words, Pauses(sentence=3))
    assert len(out) == len(audio)


def test_pauses_in_continuous_speech_never_cut_into_it():
    audio = speech((1.0, True))
    words = [WordTiming(0, 0.0, 0.5), WordTiming(1, 0.5, 1.0)]
    out, moved = extend_pauses(audio, parse_message("One. Two"), words, Pauses())
    assert np.array_equal(out, audio) and moved == words


@pytest.fixture(scope="module")
def planned():
    message = parse_message(SAMPLE)
    layout = compute_layout(message, load_template("sticky-note"))
    spoken = spoken_text(message, {})
    return message, layout, word_timings(spoken, even(spoken.text))


def test_word_mode_starts_each_word_when_it_is_spoken(planned):
    message, layout, words = planned
    style = Animation(mode="word", lead=0.0)
    for reveal, word in zip(plan_reveals(message, layout.words, words, style), words, strict=True):
        assert reveal.start == word.start
        assert reveal.progress(word.start - 0.01) == 0
        assert reveal.progress(word.start + style.max_reveal) == 1


def test_phrase_and_line_modes_reveal_groups_together(planned):
    message, layout, words = planned
    phrases = plan_reveals(message, layout.words, words, Animation(mode="phrase"))
    assert len({r.start for r in phrases}) == 3  # "...out." / "Sometimes," / "...enough."
    lines = plan_reveals(message, layout.words, words, Animation(mode="line"))
    assert len({r.start for r in lines}) == len(layout.baselines)


def test_character_mode_follows_character_times(planned):
    message, layout, words = planned
    reveal = plan_reveals(message, layout.words, words, Animation(mode="character", lead=0))[5]
    assert message.words[5].text == "everything"
    assert reveal.progress(words[5].start + 0.45) == pytest.approx(0.5)
    assert reveal.progress(words[5].end) == 1


def test_progress_never_goes_backwards():
    reveal = Reveal(0, 1.0, 2.0)
    values = [reveal.progress(t / 10) for t in range(30)]
    assert values == sorted(values) and values[0] == 0 and values[-1] == 1


def test_the_author_is_written_after_the_quote_and_never_spoken():
    message = parse_message('"Do not fear."\n\n— Isaiah 41:10')
    spoken = spoken_text(message, {})
    assert spoken.text == '"Do not fear."'
    said = word_timings(spoken, even(spoken.text))
    assert len(said) == 3
    words = with_authors(message, said, 5.0)
    assert [w.index for w in words] == list(range(6)) and words[:3] == said
    assert 5.0 < words[3].start < words[4].start < words[5].start


QUOTED = parse_message("Be still.\n\n— Psalm 46:10\n\n---\n\nSit down.")


@pytest.mark.parametrize("gap", [0.5, 0.0])
def test_a_page_turn_always_gets_its_pause(gap):
    audio = speech((1.0, True), (gap, False), (1.0, True))
    words = [
        WordTiming(0, 0.0, 0.5),
        WordTiming(1, 0.5, 1.0),
        WordTiming(5, 1.0 + gap, 1.5 + gap),
        WordTiming(6, 1.5 + gap, 2.0 + gap),
    ]
    _, moved = extend_pauses(audio, QUOTED, words, Pauses(sentence=0, paragraph=0, page=2.5))
    assert moved[2].start - moved[1].end == pytest.approx(2.5, abs=0.06)
    assert [w.index for w in moved] == [0, 1, 5, 6]


def test_the_credit_is_written_and_seen_before_the_page_turns():
    template = load_template("sticky-note")
    said = [
        WordTiming(0, 0, 0.5),
        WordTiming(1, 0.5, 1),
        WordTiming(5, 3.8, 4),
        WordTiming(6, 4, 5),
    ]
    words = with_authors(QUOTED, said, 5.0)
    assert [w.index for w in words] == list(range(7))
    assert words[1].end < words[2].start < words[4].start
    ((begin, end),) = page_turns(QUOTED, words, template)
    assert words[4].end + 0.5 < begin < end < words[5].start
