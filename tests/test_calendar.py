import json
from datetime import date

import pytest

from daily_notes.cli import main
from daily_notes.content.calendar import (
    Calendar,
    Entry,
    Reference,
    Source,
    find_problems,
    load_calendar,
    outputs,
    to_markdown,
    to_records,
)
from daily_notes.content.message import parse_message
from daily_notes.content.sources import check_sources, source_problem
from daily_notes.errors import ConfigError
from daily_notes.templates import load_template

BOOK = "And so, he said, we ought to rest to-day.\nTrust GOD with the _whole_ of it. Amen."
VERSES = {
    ("JOH", 1, 5): "The light shines in the darkness, and the darkness hasn’t overcome it.",
    ("JOS", 1, 9): "Haven’t I commanded you? Be strong and courageous. Don’t be afraid.”",
}


class FakeLibrary:
    def text(self, url):
        return BOOK

    def fetch(self, url):
        return b""

    def passage(self, ref):
        book = {"JHN": "JOH"}.get(ref.book, ref.book)
        return VERSES[book, ref.chapter, ref.first]


def verse(**changes):
    values = {
        "date": date(2027, 1, 1),
        "type": "bible_verse",
        "title": "A Small Light",
        "text": "The light shines in the darkness, and the darkness hasn't overcome it.",
        "reflection": "One match is enough to find the stairs, and by then your eyes are "
        "learning the room.",
        "about": "For dark evenings.",
        "search": "John 1:5 and A. Writer on Light",
        "keywords": ("light in darkness", "John 1:5", "hope"),
        "attribution": "John 1:5",
        "theme": "Finding light in darkness",
        "verified": True,
    }
    return Entry(**values | changes)


def quote(**changes):
    values = {
        "type": "author_quote",
        "text": "Trust GOD with the whole of it.",
        "attribution": "A. Writer",
        "source": "book",
        "location": "Chapter 1",
    }
    return verse(**values | changes)


def original(**changes):
    values = {
        "type": "message",
        "title": "Seeds",
        "text": "Nobody claps for a seed.",
        "reflection": "It goes into the ground alone and comes up with company.",
        "attribution": "My Daily Grace Notes",
        "verified": False,
    }
    return verse(**values | changes)


def calendar(*entries):
    source = Source(author="A. Writer", title="Book", url="u", text_url="t", rights="Public domain")
    return Calendar(
        year=2027,
        publish_time="10:00",
        timezone="America/Los_Angeles",
        pace={"voice_id": "v", "characters_per_second": 10, "page_pause": 3},
        sources={"book": source},
        entries=entries,
    )


NOTE = load_template("sticky-note")


def problems(*entries):
    return " ".join(find_problems(calendar(*entries), NOTE))


def test_the_real_calendar_follows_every_rule_and_its_outputs_are_current():
    path = load_calendar.__defaults__[0]
    real = load_calendar(path)
    assert find_problems(real, NOTE) == []
    for output, content in outputs(path, real, NOTE).items():
        assert output.read_text("utf-8") == content, f"run `daily-notes calendar build` ({output})"


@pytest.mark.parametrize(
    ("text", "ending"),
    [
        ("Lamentations 3:22–23", "LAM03.htm"),
        ("Psalm 34:18", "PSA034.htm"),
        ("1 John 3:18", "1JN03.htm"),
    ],
)
def test_references_lead_to_their_chapter(text, ending):
    assert Reference.parse(text).url.endswith(ending)


def test_unknown_reference_is_refused():
    with pytest.raises(ConfigError, match="not a Bible reference"):
        Reference.parse("Hezekiah 1:1")


@pytest.mark.parametrize(
    ("entry", "complaint"),
    [
        (original(reflection="word " * 56), "61 words"),
        (original(reflection="abcdefghij " * 40), "long; the limit"),
        (original(title="A" * 90), "title is over"),
        (verse(reflection=None), "needs a reflection"),
        (verse(reflection="Too short."), "shorter than the quotation"),
        (verse(theme="Luck"), "unknown theme"),
        (verse(date=date(2026, 1, 1)), "not in 2027"),
        (verse(attribution="Hezekiah 1:1"), "not a Bible reference"),
        (verse(verified=False, approval="approved"), "approved before"),
        (verse(text="Grow 🌱"), "does not fit the note"),
        (quote(attribution="Someone Else"), "not the author"),
        (quote(source="missing"), "needs a source"),
        (quote(location=None), "needs a location"),
        (original(attribution="John 1:5"), "credited to"),
        (original(verified=True), "no source to verify"),
        (original(keywords=("hope",)), "1 keywords"),
        (original(keywords=("John 1:5", "hope", "light")), "does not make a hashtag"),
        (original(keywords=("hope", "a" * 300, "b" * 200)), "over YouTube's 500"),
        (original(about="Hope > fear"), "does not allow <"),
        (verse(search="A Verse About Light"), "does not name John 1:5"),
    ],
)
def test_rule_breaks_are_reported(entry, complaint):
    assert complaint in problems(entry)


def test_gaps_repeats_and_lookalikes_are_reported():
    found = problems(verse(), verse(date=date(2027, 1, 3)))
    assert "2027-01-02: no entry" in found
    assert "too alike" in found
    assert "both use John 1:5" in found
    assert "same title" in found
    assert "begin the same way" in found
    assert "used 2 times" in problems(verse(), quote())


@pytest.mark.parametrize(
    ("entry", "complaint"),
    [
        (verse(), None),
        (verse(text="The light shines in the darkness.", excerpt=True), "does not match"),
        (verse(text="The light shines in the darkness,", excerpt=True), None),
        (verse(text="The light shines in the darkness,"), "`excerpt`"),
        (verse(text="Be strong and courageous.", attribution="Joshua 1:9", excerpt=True), None),
        (quote(), None),
        (quote(text="Trust God with the whole of it.", adapted="GOD is printed God"), None),
        (quote(text="Trust God with the whole of it."), "`adapted`"),
        (quote(text="We ought to rest today.", adapted="Modern spelling"), None),
        (quote(text="Trust GOD with all of it."), "not found"),
        (quote(text="rust GOD with the whole of it."), "not found"),
    ],
)
def test_wording_is_compared_with_the_source(entry, complaint):
    found = source_problem(entry, calendar(entry), FakeLibrary())
    assert (found is None) if complaint is None else (complaint in found)


def test_a_closing_quotation_mark_alone_is_not_an_excerpt():
    whole = verse(attribution="Joshua 1:9", text=VERSES["JOS", 1, 9].rstrip("”"))
    assert source_problem(whole, calendar(whole), FakeLibrary()) is None


def test_matching_but_unmarked_entries_are_reported():
    assert (
        "set `verified: true`" in check_sources(calendar(verse(verified=False)), FakeLibrary())[0]
    )


@pytest.mark.parametrize("source", [None, "misspelled"])
def test_an_unknown_source_does_not_stop_the_other_checks(source):
    entries = quote(source=source), verse(date="2027-01-02", verified=False)
    first, second = check_sources(calendar(*entries), FakeLibrary())
    assert "was not compared" in first
    assert "set `verified: true`" in second


def test_both_outputs_come_from_the_same_record():
    entry = verse()
    (record,) = to_records(calendar(entry), NOTE)
    page = to_markdown(calendar(entry), NOTE)
    assert record["id"] == "grace-2027-01-01"
    assert record["word_count"] == len(f"{entry.text} {entry.reflection}".split())
    for field in ("opening_text", "original_reflection", "attribution", "source_url"):
        assert record[field] in page
    assert record["youtube_title"] in page


def test_a_credit_the_narrator_requires_ends_the_title():
    planned = calendar(original())
    plain = to_records(planned, NOTE)[0]["youtube_title"]
    credited = planned.model_copy(update={"title_credit": "elevenlabs.io"})
    assert to_records(credited, NOTE)[0]["youtube_title"] == f"{plain} | elevenlabs.io"


def test_a_quotation_gets_its_own_page_and_an_original_flows_on():
    quoted = parse_message(verse().message)
    assert len(quoted.pages()) == 2
    assert [w.text for w in quoted.words if w.attribution] == ["—", "John", "1:5"]
    whole = parse_message(original().message)
    assert len(whole.pages()) == 1 and not any(w.attribution for w in whole.words)


def test_the_credit_is_shown_but_never_in_the_script():
    record = to_records(calendar(quote()), NOTE)[0]
    assert "A. Writer" in record["display_text"]
    assert "A. Writer" not in record["narration_script"]
    assert "A. Writer, Book." in record["youtube_description"]
    assert record["hashtags"] == ["#LightInDarkness", "#ChristianQuotes", "#DailyDevotional"]
    assert "Trust GOD with the whole of it." in record["youtube_description"]
    assert record["youtube_tags"][:3] == ["light in darkness", "John 1:5", "hope"]


def test_a_measured_length_replaces_the_estimate():
    plan = calendar(original())
    reading = len(original().script) / 10
    assert plan.seconds(original(), NOTE) == pytest.approx(
        NOTE.timing.intro + reading + NOTE.timing.hold, abs=0.1
    )
    assert plan.seconds(original(measured_seconds=21.5), NOTE) == 21.5


def test_nothing_is_written_while_a_rule_is_broken(tmp_path, capsys):
    path = tmp_path / "plan.yaml"
    path.write_text(
        json.dumps(
            {
                "year": 2027,
                "publish_time": "10:00",
                "timezone": "America/Los_Angeles",
                "pace": {"voice_id": "v", "characters_per_second": 10, "page_pause": 3},
                "sources": {},
                "entries": [verse(theme="Luck").model_dump(mode="json")],
            }
        )
    )
    assert main(["calendar", "build", "--calendar", str(path)]) == 1
    assert "unknown theme 'Luck'" in capsys.readouterr().out
    assert list(tmp_path.iterdir()) == [path]
