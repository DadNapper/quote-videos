"""The submitted message, split into words that carry their exact position in the text."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, replace
from itertools import accumulate, pairwise

from ..errors import MessageError

MAX_CHARACTERS = 2_500
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u2060\ufeff\u00ad"))
_SENTENCE_END = re.compile(r"[.!?…]+[\"'’”»)\]]*$")
_QUOTE = re.compile("[\"']")
_BEFORE_OPENING = " \n([{—–-/\"'“‘"
# Words that start with an apostrophe rather than an opening quote.
_ELISION = re.compile(r"'(?:tis|twas|til|cause|em|n|\d0s)\b", re.IGNORECASE)
# A line of only dashes turns to a fresh page: a quotation first, then what is said about it.
_PAGE_BREAK = re.compile(r"\s*^-{3,}$\s*", re.MULTILINE)
_CLAUSE_END = re.compile(r"[,;:.!?…—–]+[\"'’”»)\]]*$")


@dataclass(frozen=True)
class Word:
    index: int
    text: str
    start: int  # character offsets into Message.text
    end: int
    line: int  # the author's own lines and paragraphs, not wrapped lines
    paragraph: int
    shown: str  # as drawn on the note, with curly quotes
    attribution: bool = False  # part of a page's closing "— Author" line: shown, never narrated
    page: int = 0

    @property
    def ends_sentence(self) -> bool:
        return bool(_SENTENCE_END.search(self.text))

    @property
    def ends_clause(self) -> bool:
        return bool(_CLAUSE_END.search(self.text))


@dataclass(frozen=True)
class Message:
    text: str
    words: tuple[Word, ...]

    def lines(self) -> list[list[Word]]:
        lines: list[list[Word]] = []
        for word in self.words:
            if not lines or lines[-1][0].line != word.line:
                lines.append([])
            lines[-1].append(word)
        return lines

    def pages(self) -> tuple[Message, ...]:
        """Each page as a message of its own. Words keep their place in the whole message."""
        last = self.words[-1].page
        return tuple(
            Message(self.text, tuple(w for w in self.words if w.page == page))
            for page in range(last + 1)
        )

    def boundary_after(self, index: int, following: int | None = None) -> str | None:
        """Kind of pause between a word and the next one: page, paragraph, line_break, sentence
        or None. `following` skips words that are not spoken."""
        following = index + 1 if following is None else following
        if following >= len(self.words):
            return None
        word, following = self.words[index], self.words[following]
        if word.page != following.page:
            return "page"
        if word.paragraph != following.paragraph:
            return "paragraph"
        if word.line != following.line:
            return "line_break"
        return "sentence" if word.ends_sentence else None


def normalize(raw: str) -> str:
    """Tidy whitespace only. Words and punctuation are never altered."""
    text = unicodedata.normalize("NFC", raw).replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\u2028\u2029]", "\n", text).translate(_INVISIBLE)
    text = "\n".join(re.sub(r"[^\S\n]+", " ", line).strip() for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def curl_quotes(text: str) -> str:
    """Straight quotes made typographic, one character for one. Only for drawing."""

    def curl(match: re.Match) -> str:
        i, mark = match.start(), match.group()
        opens = (i == 0 or text[i - 1] in _BEFORE_OPENING) and text[i + 1 : i + 2].strip()
        if mark == '"':
            return "“" if opens else "”"
        return "‘" if opens and not _ELISION.match(text, i) else "’"

    return _QUOTE.sub(curl, text)


def parse_message(raw: str) -> Message:
    text = normalize(raw)
    if not text:
        raise MessageError("The message is empty.")
    if any(unicodedata.category(c) == "Cc" and c != "\n" for c in text):
        raise MessageError("The message contains control characters. Paste it as plain text.")
    if not any(c.isalnum() for c in text):
        raise MessageError("The message has no words to narrate.")
    if len(text) > MAX_CHARACTERS:
        raise MessageError(
            f"The message is {len(text)} characters long; the limit is {MAX_CHARACTERS}."
        )

    pages = _PAGE_BREAK.split(text)
    if not all(any(c.isalnum() for c in page) for page in pages):
        raise MessageError("There are no words on one side of a --- line.")
    text = "\n\n".join(pages)
    page_ends = list(accumulate(len(page) + 2 for page in pages))

    spans = [m.span() for m in re.finditer(r"\S+", text)]
    shown = curl_quotes(text)
    words: list[Word] = []
    line = paragraph = 0
    for i, (start, end) in enumerate(spans):
        if i:
            newlines = text.count("\n", spans[i - 1][1], start)
            line += newlines > 0
            paragraph += newlines > 1
        page = bisect_right(page_ends, start)
        words.append(
            Word(i, text[start:end], start, end, line, paragraph, shown[start:end], page=page)
        )
    assert all(a.end <= b.start for a, b in pairwise(words))
    for page in range(len(pages)):
        written = [w for w in words if w.page == page]
        closing = [w for w in written if w.line == written[-1].line]
        said = text[written[0].start : closing[0].start]
        credit = text[closing[0].start : closing[-1].end]
        if credit[0] in "—–-" and all(any(c.isalnum() for c in part) for part in (said, credit)):
            words[closing[0].index : closing[-1].index + 1] = [
                replace(w, attribution=True) for w in closing
            ]
    return Message(text, tuple(words))
