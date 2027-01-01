"""When each word appears, for every animation mode."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from ..alignment.words import WordTiming
from ..content.message import Message
from ..templates import Animation
from .layout import PlacedWord


@dataclass(frozen=True)
class Reveal:
    """progress(t) runs 0 to 1. With steps, it follows individual character times."""

    index: int
    start: float
    end: float
    steps: tuple[float, ...] | None = None

    def progress(self, t: float) -> float:
        if t < self.start:
            return 0.0
        if t >= self.end:
            return 1.0
        if self.steps:
            return bisect_right(self.steps, t) / len(self.steps)
        return (t - self.start) / (self.end - self.start)


def plan_reveals(
    message: Message, placed: Sequence[PlacedWord], timings: list[WordTiming], style: Animation
) -> list[Reveal]:
    """timings must already be on the video's clock."""

    def begin(index: int) -> float:
        return max(timings[index].start - style.lead, 0)

    if style.mode in ("phrase", "line"):
        reveals = []
        for group in _groups(message, placed, style.mode):
            start = begin(group[0])
            reveals += [Reveal(i, start, start + style.max_reveal) for i in group]
        return reveals

    reveals = []
    for timing in timings:
        start = begin(timing.index)
        if style.mode == "character" and timing.characters:
            steps = tuple(max(c - style.lead, 0) for c in timing.characters)
            reveals.append(Reveal(timing.index, start, max(steps[-1], start) + 1e-3, steps))
        else:
            spoken = timing.end - timing.start
            duration = min(max(spoken, style.min_reveal), style.max_reveal)
            reveals.append(Reveal(timing.index, start, start + duration))
    return reveals


def _groups(message: Message, placed: Sequence[PlacedWord], mode: str) -> list[list[int]]:
    groups: list[list[int]] = [[]]
    for i, word in enumerate(message.words):
        groups[-1].append(i)
        if i + 1 == len(message.words):
            break
        if message.boundary_after(i) == "page":
            split = True
        elif mode == "line":
            split = placed[i].line != placed[i + 1].line
        else:
            split = word.ends_clause or message.boundary_after(i) is not None
        if split:
            groups.append([])
    return groups
