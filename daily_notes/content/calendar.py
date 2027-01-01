"""The editorial calendar: one YAML file in, a review document and a JSON file out.

Counts, durations, links and statuses are worked out here, never typed by hand, so the two
outputs cannot disagree.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from ..config import ROOT, Strict, describe_validation, load_yaml
from ..errors import ConfigError, DailyNotesError
from ..renderer.layout import compute_pages
from ..templates import Template
from .message import parse_message

CALENDAR = ROOT / "content" / "calendar-2027.yaml"
CHANNEL = "My Daily Grace Notes"
TAGLINE = "A little grace for every day."
TRANSLATION = "World English Bible (WEB)"

# Narrated words: the quotation and the reflection, never the credit.
MAX_WORDS, PREFERRED_WORDS = 60, (30, 50)
MAX_SECONDS, TARGET_SECONDS = 40, (20, 35)  # the whole video
MAX_TITLE, MAX_DESCRIPTION, MAX_TAGS = 100, 5_000, 500  # YouTube's own limits, in characters
KEYWORDS = (3, 8)  # enough to be specific; YouTube treats piles of tags as spam
TOO_SIMILAR = 0.3  # share of meaningful words two entries may have in common

Kind = Literal["bible_verse", "author_quote", "message", "prayer"]
KINDS = {
    "bible_verse": "Bible verse and reflection",
    "author_quote": "Author and reflection",
    "message": "Original message",
    "prayer": "Original prayer",
}
SOURCED = ("bible_verse", "author_quote")
TAGS = {
    "bible_verse": "#BibleVerse",
    "author_quote": "#ChristianQuotes",
    "message": "#ChristianEncouragement",
    "prayer": "#Prayer",
}
# What the description says the video is, and the tags every video of that kind shares.
PITCH = {
    "bible_verse": "A Bible verse and a short reflection for today.",
    "author_quote": "A Christian quote and a short reflection for today.",
    "message": "A short Christian message for today.",
    "prayer": "A short Christian prayer for today.",
}
INVITATION = "Share this with someone who needs it today, and subscribe for a new note every day."
SHARED_TAGS = {
    "bible_verse": ("bible verse of the day", "daily devotional"),
    "author_quote": ("Christian quotes", "daily devotional"),
    "message": ("Christian message", "daily devotional"),
    "prayer": ("daily prayer", "Christian prayer"),
}
TARGET_MIX = {"bible_verse": 15, "author_quote": 6, "message": 7, "prayer": 3}  # a month of 31

THEMES = {
    "Hope and encouragement": (
        "Hope during difficult times",
        "New beginnings",
        "Overcoming discouragement",
        "Finding light in darkness",
        "Looking toward the future",
    ),
    "Faith and trust": (
        "Trusting God's plan",
        "Trusting God's timing",
        "Faith during uncertainty",
        "God's presence",
        "Surrender",
        "Waiting on God",
        "Strengthening faith",
    ),
    "Peace and emotional well-being": (
        "Overcoming fear",
        "Finding peace",
        "Releasing worry",
        "Rest",
        "Patience",
        "Finding comfort in uncertainty",
    ),
    "Love and relationships": (
        "God's unconditional love",
        "Loving others",
        "Marriage and family",
        "Friendship",
        "Compassion",
        "Kindness",
        "Forgiveness",
        "Reconciliation",
    ),
    "Strength and perseverance": (
        "Courage",
        "Resilience",
        "Facing adversity",
        "Overcoming failure",
        "Not giving up",
        "Strength during hardship",
    ),
    "Healing and comfort": (
        "Grief and loss",
        "Loneliness",
        "Heartbreak",
        "Disappointment",
        "Emotional healing",
        "Comfort during suffering",
    ),
    "Personal and spiritual growth": (
        "Humility",
        "Wisdom",
        "Integrity",
        "Self-control",
        "Purpose",
        "Finding meaning",
        "Serving others",
        "Spiritual maturity",
    ),
    "Gratitude and joy": (
        "Counting blessings",
        "Appreciating ordinary moments",
        "Contentment",
        "Celebrating life",
        "Everyday gratitude",
    ),
    "Grace and redemption": (
        "God's mercy",
        "Forgiving yourself",
        "Second chances",
        "Redemption",
        "Acceptance",
        "Salvation",
        "Renewal",
    ),
    "Prayer and reflection": (
        "The power of prayer",
        "Unanswered prayers",
        "Listening to God",
        "Quiet reflection",
        "Spiritual closeness",
        "Daily devotion",
    ),
}
GROUP_OF = {topic: group for group, topics in THEMES.items() for topic in topics}

# Book names with the codes eBible.org uses in its page addresses.
_BOOKS = """Genesis GEN|Exodus EXO|Leviticus LEV|Numbers NUM|Deuteronomy DEU|Joshua JOS|Judges JDG
|Ruth RUT|1 Samuel 1SA|2 Samuel 2SA|1 Kings 1KI|2 Kings 2KI|1 Chronicles 1CH|2 Chronicles 2CH
|Ezra EZR|Nehemiah NEH|Esther EST|Job JOB|Psalm PSA|Proverbs PRO|Ecclesiastes ECC
|Song of Solomon SNG|Isaiah ISA|Jeremiah JER|Lamentations LAM|Ezekiel EZK|Daniel DAN|Hosea HOS
|Joel JOL|Amos AMO|Obadiah OBA|Jonah JON|Micah MIC|Nahum NAM|Habakkuk HAB|Zephaniah ZEP|Haggai HAG
|Zechariah ZEC|Malachi MAL|Matthew MAT|Mark MRK|Luke LUK|John JHN|Acts ACT|Romans ROM
|1 Corinthians 1CO|2 Corinthians 2CO|Galatians GAL|Ephesians EPH|Philippians PHP|Colossians COL
|1 Thessalonians 1TH|2 Thessalonians 2TH|1 Timothy 1TI|2 Timothy 2TI|Titus TIT|Philemon PHM
|Hebrews HEB|James JAS|1 Peter 1PE|2 Peter 2PE|1 John 1JN|2 John 2JN|3 John 3JN|Jude JUD
|Revelation REV"""
BOOKS = dict(book.strip().rsplit(" ", 1) for book in _BOOKS.split("|"))


class Reference(Strict):
    book: str
    chapter: int
    first: int
    last: int

    @classmethod
    def parse(cls, text: str) -> Reference:
        found = re.fullmatch(r"(.+) (\d+):(\d+)(?:[-–](\d+))?", text)
        if not found or found[1] not in BOOKS:
            raise ConfigError(f"'{text}' is not a Bible reference such as 'Lamentations 3:22–23'.")
        first = int(found[3])
        return cls(
            book=BOOKS[found[1]], chapter=int(found[2]), first=first, last=int(found[4] or first)
        )

    @property
    def url(self) -> str:
        digits = 3 if self.book == "PSA" else 2
        return f"https://ebible.org/engwebp/{self.book}{self.chapter:0{digits}}.htm"


class Source(Strict):
    """A published work, and the copy of its text that quotations are compared with."""

    author: str
    title: str
    url: str
    text_url: str
    rights: str


class Entry(Strict):
    date: date
    type: Kind
    title: str
    text: str  # the quotation, or the opening of an original
    reflection: str | None = None  # the channel's own words that follow; a prayer may do without
    attribution: str = CHANNEL
    theme: str
    also: tuple[str, ...] = ()
    occasion: str | None = None
    source: str | None = None  # key in Calendar.sources, for author quotes
    location: str | None = None  # chapter or section, for author quotes
    excerpt: bool = False  # only part of the cited verses
    adapted: str | None = None  # any change of spelling or capitals from the source
    verified: bool = False  # compared with the source by `calendar check --sources`
    search: str  # ends the YouTube title: what people would type to find this message
    keywords: tuple[str, ...]  # YouTube tags; the first is also a hashtag
    about: str  # opens the YouTube description
    approval: Literal["pending", "approved", "rejected"] = "pending"
    measured_seconds: float | None = None  # a real video's length, with the voice in `pace`
    note: str | None = None

    @property
    def sourced(self) -> bool:
        return self.type in SOURCED

    @property
    def script(self) -> str:
        """Everything the narrator says."""
        return "\n\n".join(part for part in (self.text, self.reflection) if part)

    @property
    def message(self) -> str:
        """What the renderer is given: a quotation is credited, then the page turns.

        Originals carry no credit line, because the logo on the note already names the channel.
        """
        if not self.sourced:
            return self.script
        return f"{self.text}\n\n— {self.attribution}\n\n---\n\n{self.reflection}"

    @property
    def words(self) -> int:
        return len(self.script.split())

    @property
    def verification(self) -> str:
        if not self.sourced:
            return "not_applicable"
        return "verified" if self.verified else "unverified"


class Pace(Strict):
    """How fast one voice reads, measured on finished videos."""

    voice_id: str
    characters_per_second: float = Field(gt=0)
    page_pause: float = Field(ge=0)  # seconds a page turn adds to a reading


class Calendar(Strict):
    year: int
    publish_time: str = Field(pattern=r"^\d\d:\d\d$")
    timezone: str
    title_credit: str = ""  # ends every YouTube title
    pace: Pace
    sources: dict[str, Source]
    entries: tuple[Entry, ...] = Field(min_length=1)

    def seconds(self, entry: Entry, template: Template) -> float:
        """The length of the whole video: measured if it has been made, otherwise estimated."""
        if entry.measured_seconds:
            return entry.measured_seconds
        reading = len(entry.script) / self.pace.characters_per_second
        turn = self.pace.page_pause if entry.sourced else 0
        return round(template.timing.intro + reading + turn + template.timing.hold, 1)


def load_calendar(path: Path = CALENDAR) -> Calendar:
    try:
        return Calendar.model_validate(load_yaml(path))
    except ValidationError as error:
        raise ConfigError(describe_validation(path.name, error)) from None


def with_approval(text: str, days: Iterable[date]) -> str:
    """The calendar file with these days approved. Everything else, comments included, is kept."""
    for day in days:
        start = text.index(f"  - date: {day}\n")
        end = text.find("\n  - date: ", start)
        end = len(text) if end < 0 else end
        entry = re.sub(r"^    approval: .*\n", "", text[start:end], flags=re.MULTILINE)
        entry = entry.replace("\n    about: ", "\n    approval: approved\n    about: ", 1)
        text = text[:start] + entry + text[end:]
    return text


def find_problems(calendar: Calendar, template: Template) -> list[str]:
    """Every rule that can be checked without the sources. Empty when all is well."""
    problems: list[str] = []
    for entry in calendar.entries:
        problems += [f"{entry.date}: {p}" for p in _entry_problems(entry, calendar, template)]

    days = [entry.date for entry in calendar.entries]
    if days != sorted(days):
        problems.append("Entries are not in date order.")
    problems += [f"{day}: used {n} times." for day, n in Counter(days).items() if n > 1]
    span = (max(days) - min(days)).days + 1
    missing = {min(days) + timedelta(n) for n in range(span)} - set(days)
    problems += [f"{day}: no entry." for day in sorted(missing)]

    for a, b in combinations(calendar.entries, 2):
        both = f"{a.date} and {b.date}"
        if similarity(a.script, b.script) >= TOO_SIMILAR:
            problems.append(f"{both}: the messages are too alike.")
        if a.title.casefold() == b.title.casefold():
            problems.append(f"{both}: the same title.")
        if a.type == b.type == "bible_verse" and a.attribution == b.attribution:
            problems.append(f"{both}: both use {a.attribution}.")
        if _opening(a) == _opening(b):
            problems.append(f"{both}: our own words begin the same way.")
    return problems


def _opening(entry: Entry) -> list[str]:
    own = entry.reflection if entry.sourced and entry.reflection else entry.text
    return re.findall(r"[a-z']+", own.lower())[:3]


def _entry_problems(entry: Entry, calendar: Calendar, template: Template) -> list[str]:
    found = []
    if entry.date.year != calendar.year:
        found.append(f"not in {calendar.year}.")
    if entry.words > MAX_WORDS:
        found.append(f"{entry.words} words; the limit is {MAX_WORDS}.")
    if (seconds := calendar.seconds(entry, template)) > MAX_SECONDS:
        found.append(f"about {seconds}s long; the limit is {MAX_SECONDS}s.")
    found += [f"unknown theme '{t}'." for t in (entry.theme, *entry.also) if t not in GROUP_OF]
    try:
        compute_pages(parse_message(entry.message), template)
    except DailyNotesError as error:
        found.append(f"does not fit the note: {error}")
    if len(youtube_title(entry, calendar)) > MAX_TITLE:
        found.append(f"the YouTube title is over {MAX_TITLE} characters.")
    if len(youtube_description(entry, calendar)) > MAX_DESCRIPTION:
        found.append(f"the YouTube description is over {MAX_DESCRIPTION} characters.")
    if re.search("[<>]", youtube_title(entry, calendar) + youtube_description(entry, calendar)):
        found.append("YouTube does not allow < or > in a title or description.")
    found += _keyword_problems(entry)

    if not entry.sourced:
        if entry.attribution != CHANNEL:
            found.append(f"original messages and prayers are credited to {CHANNEL}.")
        if entry.source or entry.verified:
            found.append("an original has no source to verify.")
        return found

    if not entry.reflection:
        found.append("a quotation needs a reflection.")
    elif len(entry.reflection.split()) < len(entry.text.split()):
        found.append("the reflection is shorter than the quotation.")
    if entry.type == "bible_verse":
        try:
            Reference.parse(entry.attribution)
        except ConfigError as error:
            found.append(str(error))
    elif entry.source not in calendar.sources:
        found.append("an author quote needs a source from the list.")
    else:
        if entry.attribution != calendar.sources[entry.source].author:
            found.append("the attribution is not the author of its source.")
        if not entry.location:
            found.append("an author quote needs a location.")
    if entry.approval == "approved" and not entry.verified:
        found.append("approved before its source was verified.")
    return found


def _keyword_problems(entry: Entry) -> list[str]:
    found = []
    low, high = KEYWORDS
    if not low <= len(entry.keywords) <= high:
        found.append(f"{len(entry.keywords)} keywords; use {low} to {high}.")
    elif not re.fullmatch(r"[A-Za-z][A-Za-z' ]*", entry.keywords[0]):
        found.append(f"the first keyword, '{entry.keywords[0]}', does not make a hashtag.")
    # YouTube counts a comma between tags, and quotation marks around those with spaces.
    if sum(len(tag) + 3 for tag in youtube_tags(entry)) > MAX_TAGS:
        found.append(f"the keywords are over YouTube's {MAX_TAGS} characters.")
    if entry.sourced and entry.attribution not in entry.search:
        found.append(f"`search` does not name {entry.attribution}.")
    return found


def similarity(a: str, b: str) -> float:
    first, second = (set(re.findall(r"[a-z]{4,}", t.lower())) for t in (a, b))
    return len(first & second) / max(len(first | second), 1)


def youtube_title(entry: Entry, calendar: Calendar) -> str:
    return " | ".join(filter(None, (entry.title, entry.search, calendar.title_credit)))


def hashtags(entry: Entry) -> list[str]:
    """Three, because YouTube shows at most three beside the title."""
    words = re.sub(r"[^\w\s]", "", entry.keywords[0]).split() if entry.keywords else []
    topic = "".join(word[0].upper() + word[1:] for word in words)
    return [f"#{topic}", TAGS[entry.type], "#DailyDevotional"]


def youtube_tags(entry: Entry) -> list[str]:
    return list(dict.fromkeys((*entry.keywords, *SHARED_TAGS[entry.type], CHANNEL)))


def youtube_description(entry: Entry, calendar: Calendar) -> str:
    """Viewers see the first lines; search reads all of it, so the message itself is included."""
    if entry.type == "bible_verse":
        credit = f"{entry.attribution}, {TRANSLATION}.\nReflection by {CHANNEL}."
    elif entry.type == "author_quote" and entry.source in calendar.sources:
        source = calendar.sources[entry.source]
        credit = f"{source.author}, {source.title}.\nReflection by {CHANNEL}."
    else:
        credit = f"Written for {CHANNEL}."
    message = f"“{entry.text}”\n\n{entry.reflection}" if entry.sourced else entry.script
    return "\n\n".join(
        (
            entry.about,
            f"{entry.search}. {PITCH[entry.type]}",
            message,
            credit,
            f"{INVITATION}\n{TAGLINE}",
            " ".join(hashtags(entry)),
        )
    )


def to_records(calendar: Calendar, template: Template) -> list[dict]:
    """The machine-readable form, one record for each day."""
    records = []
    for entry in calendar.entries:
        source = calendar.sources.get(entry.source or "")
        if entry.type == "bible_verse":
            title, place = TRANSLATION, entry.attribution
            url, rights = Reference.parse(entry.attribution).url, "Public domain"
        elif source:
            title, place, url, rights = source.title, entry.location, source.url, source.rights
        else:
            title, place, url = None, None, None
            rights = "Original to the channel, drafted with AI"
        records.append(
            {
                "id": f"grace-{entry.date}",
                "publish_date": str(entry.date),
                "publish_time": calendar.publish_time,
                "timezone": calendar.timezone,
                "content_type": entry.type,
                "theme": entry.theme,
                "theme_group": GROUP_OF[entry.theme],
                "secondary_themes": list(entry.also),
                "occasion": entry.occasion,
                "title": entry.title,
                "opening_text": entry.text,
                "attribution": entry.attribution,
                "original_reflection": entry.reflection,
                "narration_script": entry.script,
                "display_text": entry.message,
                "word_count": entry.words,
                "duration_seconds": calendar.seconds(entry, template),
                "duration_is_measured": entry.measured_seconds is not None,
                "bible_translation": "WEB" if entry.type == "bible_verse" else None,
                "is_partial_verse": entry.excerpt if entry.type == "bible_verse" else None,
                "source_title": title,
                "source_location": place,
                "source_url": url,
                "adaptation": entry.adapted,
                "copyright_status": rights,
                "verification_status": entry.verification,
                "youtube_title": youtube_title(entry, calendar),
                "youtube_description": youtube_description(entry, calendar),
                "youtube_tags": youtube_tags(entry),
                "hashtags": hashtags(entry),
                "approval_status": entry.approval,
                "editorial_note": entry.note,
            }
        )
    return records


def to_json(calendar: Calendar, template: Template) -> str:
    return json.dumps(to_records(calendar, template), indent=2, ensure_ascii=False) + "\n"


def to_markdown(calendar: Calendar, template: Template) -> str:
    """The same records, laid out for reading."""
    records = to_records(calendar, template)
    lines = [
        f"# {CHANNEL}: {calendar.year} calendar",
        "",
        "Made from `calendar-2027.yaml` by `daily-notes calendar build`. Make changes there, not "
        "here: this file is overwritten.",
        "",
        f"{len(records)} entries, each planned for {calendar.publish_time} {calendar.timezone}. "
        "Word counts cover everything the narrator says. Lengths are for the whole video, and are "
        "estimates unless marked as measured.",
    ]
    month = None
    for entry, record in zip(calendar.entries, records, strict=True):
        if entry.date.month != month:
            month = entry.date.month
            lines += ["", f"## {entry.date:%B}", "", *_overview(calendar, records, month)]
        lines += ["", *_card(entry, record)]
    return "\n".join(lines) + "\n"


def _overview(calendar: Calendar, records: list[dict], month: int) -> list[str]:
    rows = [
        "| Date | Title | Format | Theme | Words | Seconds | Approval |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for e, record in zip(calendar.entries, records, strict=True):
        if e.date.month == month:
            kind = f"{KINDS[e.type].split(' and ')[0]}{f' ({e.attribution})' if e.sourced else ''}"
            rows.append(
                f"| {e.date:%a} {e.date.day} | {e.title} | {kind} | {e.theme} | {e.words} "
                f"| {record['duration_seconds']:.0f} | {e.approval} |"
            )
    return rows


def _card(entry: Entry, record: dict) -> list[str]:
    occasion = f" ({entry.occasion})" if entry.occasion else ""
    also = f"; also {', '.join(entry.also)}" if entry.also else ""
    spoken = [f"> {entry.text}", ">"]
    if entry.sourced:
        spoken += [f"> — *{entry.attribution}* (shown, not read aloud)", ">"]
    if entry.reflection:
        spoken += [f"> {entry.reflection}", ">"]
    length = f"{record['duration_seconds']:.0f} s"
    length += " (measured)" if record["duration_is_measured"] else " (estimate)"
    lines = [
        f"### {entry.date:%A, %B} {entry.date.day}{occasion}: {entry.title}",
        "",
        f"**{KINDS[entry.type]}.** {entry.theme}{also}. {entry.words} words, {length}.",
        "",
        *spoken[:-1],
        "",
    ]
    if record["source_url"]:
        place = "" if entry.type == "bible_verse" else f", {entry.location}"
        part = " (part of the verse)" if entry.excerpt else ""
        lines.append(
            f"- **Source:** [{record['source_title']}]({record['source_url']}){place}{part}. "
            f"{entry.verification.capitalize()}. {record['copyright_status']}."
        )
    if entry.adapted:
        lines.append(f"- **Changed from the source:** {entry.adapted}")
    lines += [
        f"- **YouTube:** {record['youtube_title']}",
        f"- **Description:** {entry.about}",
        f"- **Hashtags:** {' '.join(record['hashtags'])}",
        f"- **Tags:** {', '.join(record['youtube_tags'])}",
    ]
    if entry.note:
        lines.append(f"- **Note:** {entry.note}")
    lines.append(f"- **Approval:** {entry.approval}")
    return lines


def outputs(path: Path, calendar: Calendar, template: Template) -> dict[Path, str]:
    return {
        path.with_suffix(".json"): to_json(calendar, template),
        path.with_suffix(".md"): to_markdown(calendar, template),
    }


def summary(calendar: Calendar, template: Template) -> list[str]:
    entries, total = calendar.entries, len(calendar.entries)
    kinds = Counter(e.type for e in entries)
    seconds = [calendar.seconds(e, template) for e in entries]
    words = [e.words for e in entries]
    sourced = [e for e in entries if e.sourced and e.reflection]
    quoted = sum(len(e.text.split()) for e in sourced)
    groups = Counter(GROUP_OF.get(e.theme, "unknown") for e in entries).most_common()
    return [
        f"{total} entries, {entries[0].date} to {entries[-1].date}",
        "Mix: " + ", ".join(f"{KINDS[k]} {kinds[k]} (plan {n})" for k, n in TARGET_MIX.items()),
        "Themes: " + ", ".join(f"{name} {n}" for name, n in groups),
        f"Different main themes: {len({e.theme for e in entries})}",
        f"Words: {min(words)} to {max(words)}, average {sum(words) / total:.0f}; "
        f"{sum(w > PREFERRED_WORDS[1] for w in words)} above {PREFERRED_WORDS[1]}",
        f"Our own words: {1 - quoted / sum(words):.0%} of everything narrated",
        f"Video length: {min(seconds):.0f} to {max(seconds):.0f} s, average "
        f"{sum(seconds) / total:.0f} s; {sum(s < TARGET_SECONDS[0] for s in seconds)} under "
        f"{TARGET_SECONDS[0]} s; {sum(e.measured_seconds is not None for e in entries)} measured",
        f"Approval: {dict(Counter(e.approval for e in entries))}",
    ]
