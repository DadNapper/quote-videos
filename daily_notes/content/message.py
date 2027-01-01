"""The submitted message, split into words that carry their exact position in the text."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from itertools import pairwise

from ..errors import MessageError

MAX_CHARACTERS = 2_500
_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u2060\ufeff\u00ad"))
_SENTENCE_END = re.compile(r"[.!?…]+[\"'’”»)\]]*$")
_QUOTE = re.compile("[\"']")
_BEFORE_OPENING = " \n([{—–-/\"'“‘"
# Words that start with an apostrophe rather than an opening quote.
_ELISION = re.compile(r"'(?:tis|twas|til|cause|em|n|\d0s)\b", re.IGNORECASE)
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
    attribution: bool = False  # part of a closing "— Author" line: shown, never narrated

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

    def boundary_after(self, index: int) -> str | None:
        """Kind of pause that follows a word: paragraph, line_break, sentence or None."""
        if index + 1 >= len(self.words):
            return None
        word, following = self.words[index], self.words[index + 1]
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

    spans = [m.span() for m in re.finditer(r"\S+", text)]
    shown = curl_quotes(text)
    words: list[Word] = []
    line = paragraph = 0
    for i, (start, end) in enumerate(spans):
        if i:
            newlines = text.count("\n", spans[i - 1][1], start)
            line += newlines > 0
            paragraph += newlines > 1
        words.append(Word(i, text[start:end], start, end, line, paragraph, shown[start:end]))
    assert all(a.end <= b.start for a, b in pairwise(words))
    closing = [w for w in words if w.line == line]
    said, credit = text[: closing[0].start], text[closing[0].start :]
    if credit[0] in "—–-" and all(any(c.isalnum() for c in part) for part in (said, credit)):
        words[-len(closing) :] = [replace(w, attribution=True) for w in closing]
    return Message(text, tuple(words))
