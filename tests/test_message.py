import pytest

from daily_notes.content.message import normalize, parse_message
from daily_notes.errors import MessageError


def test_words_keep_their_exact_text_and_position():
    message = parse_message("Wait — “really?” Yes,\nreally.")
    assert [w.text for w in message.words] == ["Wait", "—", "“really?”", "Yes,", "really."]
    assert all(message.text[w.start : w.end] == w.text for w in message.words)


def test_only_whitespace_is_tidied():
    assert normalize("  One\t two \r\n\r\n\r\n\r\nthree… \u200b") == "One two\n\nthree…"


def test_lines_and_paragraphs():
    message = parse_message("a b\nc\n\nd")
    assert [w.line for w in message.words] == [0, 0, 1, 2]
    assert [w.paragraph for w in message.words] == [0, 0, 0, 1]


def test_boundaries():
    message = parse_message("One. Two\nthree.\n\n“Four.” Five")
    kinds = [message.boundary_after(i) for i in range(len(message.words))]
    assert kinds == ["sentence", "line_break", "paragraph", "sentence", None]


def test_composed_and_decomposed_unicode_are_the_same_message():
    assert parse_message("cafe\u0301").text == parse_message("café").text


@pytest.mark.parametrize("bad", ["", "  \n ", "...", "a\x07b", "x" * 3000])
def test_unusable_messages_are_rejected(bad):
    with pytest.raises(MessageError):
        parse_message(bad)
