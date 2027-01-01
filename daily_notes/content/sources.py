"""Comparing calendar texts with the published sources they claim to come from."""

from __future__ import annotations

import hashlib
import html
import io
import os
import re
import unicodedata
import zipfile
from concurrent.futures import ThreadPoolExecutor
from functools import cached_property
from pathlib import Path

import httpx

from ..errors import DailyNotesError
from .calendar import Calendar, Entry, Reference

WEB_ARCHIVE = "https://ebible.org/Scriptures/engwebp_vpl.zip"
# Where the archive's verse list names a book differently from eBible's page addresses.
_LISTED_AS = {
    "JHN": "JOH", "PHP": "PHI", "JAS": "JAM", "EZK": "EZE", "MRK": "MAR", "SNG": "SOL",
    "JOL": "JOE", "NAM": "NAH", "1JN": "1JO", "2JN": "2JO", "3JN": "3JO",
}  # fmt: skip
_PLAIN = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "_": None, "\u00a0": " "})
_INLINE_TAG = re.compile(r"</?(?:i|em|b|strong|span|a|sup|small)\b[^>]*>", re.IGNORECASE)


class SourceLibrary:
    """Source texts, each downloaded once and kept."""

    def __init__(self, folder: Path):
        self.folder = folder

    def fetch(self, url: str) -> bytes:
        kept = self.folder / f"{hashlib.sha256(url.encode()).hexdigest()[:16]}.bin"
        if kept.is_file():
            return kept.read_bytes()
        try:
            reply = httpx.get(url, timeout=60, follow_redirects=True).raise_for_status()
        except httpx.HTTPError as error:
            raise DailyNotesError(f"Could not download {url}: {error}") from None
        self.folder.mkdir(parents=True, exist_ok=True)
        draft = kept.with_suffix(f".{os.getpid()}.part")
        draft.write_bytes(reply.content)
        draft.replace(kept)
        return reply.content

    def text(self, url: str) -> str:
        raw = self.fetch(url).decode("utf-8", errors="replace")
        if "<html" in raw[:2000].lower():
            raw = re.sub(r"<(script|style)\b.*?</\1>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
            raw = html.unescape(re.sub(r"<[^>]+>", " ", _INLINE_TAG.sub("", raw)))
        return raw

    @cached_property
    def verses(self) -> dict[tuple[str, int, int], str]:
        with zipfile.ZipFile(io.BytesIO(self.fetch(WEB_ARCHIVE))) as archive:
            listing = archive.read("engwebp_vpl.txt").decode("utf-8-sig")
        found = re.findall(r"^(\w{3}) (\d+):(\d+) (.*)$", listing, re.MULTILINE)
        return {(book, int(c), int(v)): text.strip() for book, c, v, text in found}

    def passage(self, ref: Reference) -> str:
        book = _LISTED_AS.get(ref.book, ref.book)
        wanted = [(book, ref.chapter, v) for v in range(ref.first, ref.last + 1)]
        if not wanted or any(key not in self.verses for key in wanted):
            raise DailyNotesError("That passage does not exist.")
        return " ".join(self.verses[key] for key in wanted)


def plain(text: str) -> str:
    """Only differences that carry no meaning are removed: quote shapes, italics, line breaks."""
    text = unicodedata.normalize("NFC", text).translate(_PLAIN).replace("--", "—")
    return re.sub(r"\s+", " ", text).strip()


def modern(text: str) -> str:
    """Also ignores capitals and old hyphens, which must be declared as `adapted`."""
    return re.sub(r"\bto-(day|morrow|night)", r"to\1", plain(text).lower())


def contains(source: str, wanted: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(wanted)}(?!\w)", source))


def source_problem(entry: Entry, calendar: Calendar, library: SourceLibrary) -> str | None:
    """Why the entry does not match its source, or None when it does."""
    if entry.type == "bible_verse":
        passage = plain(library.passage(Reference.parse(entry.attribution)))
        wanted = plain(entry.text)
        if not contains(passage, wanted):
            return f"does not match the World English Bible, which has: {passage}"
        if entry.excerpt != (wanted.strip('"') != passage.strip('"')):
            return "`excerpt` must be true when, and only when, part of the passage is left out."
        return None
    if entry.source not in calendar.sources:
        return "was not compared, because its source is not in the list."
    source = library.text(calendar.sources[entry.source].text_url)
    exact = contains(plain(source), plain(entry.text))
    if not exact and not contains(modern(source), modern(entry.text)):
        return "the wording was not found in its source."
    if exact == bool(entry.adapted):
        return (
            "`adapted` must describe changes to spelling or capitals, and only when there are any."
        )
    return None


def check_sources(calendar: Calendar, library: SourceLibrary) -> list[str]:
    """Compare every verse and quote with its source. Empty when all of them match."""
    sourced = [e for e in calendar.entries if e.sourced]
    urls = {calendar.sources[e.source].text_url for e in sourced if e.source in calendar.sources}
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(library.fetch, [WEB_ARCHIVE, *sorted(urls)]))
    problems = []
    for entry in sourced:
        try:
            problem = source_problem(entry, calendar, library)
        except DailyNotesError as error:
            problem = str(error)
        if problem is None and not entry.verified:
            problem = "matches its source; set `verified: true`."
        if problem:
            problems.append(f"{entry.date}: {problem}")
    return problems
