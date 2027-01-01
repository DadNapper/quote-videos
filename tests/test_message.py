import pytest

from daily_notes.content.message import curl_quotes, normalize, parse_message
from daily_notes.errors import MessageError
from daily_notes.speech.service import spoken_text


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


@pytest.mark.parametrize(
    ("typed", "drawn"),
    [
        ("You don't. It's James' turn.", "You don’t. It’s James’ turn."),
        ('She said, "Keep going."', "She said, “Keep going.”"),
        ("\"'Rest,' they said.\"", "“‘Rest,’ they said.”"),
        ('Wait—"now"—or ("later")', "Wait—“now”—or (“later”)"),
        ('"Wait—" Then quiet.', "“Wait—” Then quiet."),
        ("'Tis the '90s, tell 'em", "’Tis the ’90s, tell ’em"),
        ("Already “curly” – it’s fine", "Already “curly” – it’s fine"),
    ],
)
def test_quotes_are_curled(typed, drawn):
    assert curl_quotes(typed) == drawn


@pytest.mark.parametrize(
    ("text", "credited"),
    [
        ('"Do not fear."\n\n— Isaiah 41:10', ["—", "Isaiah", "41:10"]),
        ("Keep going.\n-Maya Angelou", ["-Maya", "Angelou"]),
        ("— Isaiah 41:10", []),
        ("One thing\n— or two —\nmatters.", []),
        ("Wait — really?", []),
        ("Pause.\n—", []),
        ("...\n— Isaiah", []),
    ],
)
def test_a_closing_line_with_a_dash_is_the_author(text, credited):
    assert [w.text for w in parse_message(text).words if w.attribution] == credited


def test_curly_quotes_are_drawn_but_never_narrated():
    message = parse_message('"Don\'t stop."')
    assert message.text == '"Don\'t stop."'
    assert [w.text for w in message.words] == ["\"Don't", 'stop."']
    assert [w.shown for w in message.words] == ["“Don’t", "stop.”"]
    assert spoken_text(message, {}).text == message.text


def test_a_line_of_dashes_turns_the_page():
    message = parse_message("Be still.\n— Psalm 46:10\n---\nSit down.\nStay.")
    assert message.text == "Be still.\n— Psalm 46:10\n\nSit down.\nStay."
    assert [w.page for w in message.words] == [0] * 5 + [1] * 3
    assert [w.text for w in message.words if w.attribution] == ["—", "Psalm", "46:10"]
    first, second = message.pages()
    assert [w.text for w in second.words] == ["Sit", "down.", "Stay."]
    assert second.words[0].index == 5
    assert message.boundary_after(1, 5) == "page"


@pytest.mark.parametrize("bad", ["---\nWords", "Words\n---", "One\n---\n---\nTwo"])
def test_a_page_needs_words(bad):
    with pytest.raises(MessageError, match="---"):
        parse_message(bad)


def test_the_credit_between_two_pages_is_not_narrated():
    spoken = spoken_text(parse_message("Be still.\n\n— Psalm 46:10\n\n---\n\nSit down."), {})
    assert spoken.text == "Be still.\n\nSit down."
    assert spoken.words == (0, 1, 5, 6)
    assert [spoken.text[a:b] for a, b in spoken.spans] == ["Be", "still.", "Sit", "down."]
