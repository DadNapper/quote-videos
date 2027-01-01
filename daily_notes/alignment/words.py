"""Character timings in, one start/end per message word out."""

from __future__ import annotations

from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from ..errors import AlignmentError
from ..speech.base import CharacterTimings
from ..speech.service import SpokenText

_MIN_WORD = 0.02


@dataclass(frozen=True)
class WordTiming:
    index: int
    start: float
    end: float
    # Start time of each displayed character, when it was spoken as written.
    characters: tuple[float, ...] | None = None

    def shifted(self, seconds: float) -> WordTiming:
        chars = self.characters and tuple(c + seconds for c in self.characters)
        return replace(self, start=self.start + seconds, end=self.end + seconds, characters=chars)


def word_timings(spoken: SpokenText, timings: CharacterTimings) -> list[WordTiming]:
    starts, ends = _per_character(spoken.text, timings)
    result: list[WordTiming] = []
    floor = 0.0
    for index, (a, b) in zip(spoken.words, spoken.spans, strict=True):
        # Time words by their letters: punctuation often carries the pause around them.
        known = [i for i in range(a, b) if starts[i] is not None]
        letters = [i for i in known if spoken.text[i].isalnum()] or known
        if not letters:
            raise AlignmentError(
                f"The narration timing has no entry for '{spoken.text[a:b]}'. "
                "Regenerate the narration."
            )
        start = max(starts[letters[0]], floor)
        end = max(ends[letters[-1]], start + _MIN_WORD)
        characters = None
        if len(known) == b - a:
            characters = tuple(min(max(starts[i], start), end) for i in range(a, b))
        result.append(WordTiming(index, start, end, characters))
        floor = start
    return result


def _per_character(
    text: str, timings: CharacterTimings
) -> tuple[list[float | None], list[float | None]]:
    """Map timings onto text, tolerating a provider that reports slightly different characters."""
    if any(e < s for s, e in zip(timings.starts, timings.ends, strict=True)):
        raise AlignmentError("The narration timing contains characters that end before they start.")
    if timings.characters == list(text):
        return list(timings.starts), list(timings.ends)

    starts: list[float | None] = [None] * len(text)
    ends: list[float | None] = [None] * len(text)
    matcher = SequenceMatcher(None, timings.characters, list(text), autojunk=False)
    for theirs, ours, size in matcher.get_matching_blocks():
        for k in range(size):
            starts[ours + k] = timings.starts[theirs + k]
            ends[ours + k] = timings.ends[theirs + k]
    return starts, ends
