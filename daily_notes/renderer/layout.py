"""Deciding where every word goes, once, before anything is animated.

Coordinates are canvas pixels before the note's rotation is applied; `Placement` converts
them to where they really appear.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from functools import lru_cache
from itertools import pairwise

from PIL import Image, ImageDraw

from ..content.message import Message, Word, curl_quotes
from ..errors import LayoutError
from ..templates import BRAND_DIR, HEIGHT, WIDTH, Template
from .fonts import load_font, require_glyphs

MEASURE = 4  # measure at a large size, where hinting and rounding do not matter
Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Placement:
    """A rotation about a point: clockwise degrees, y pointing down."""

    degrees: float
    cx: float
    cy: float

    def apply(self, x: float, y: float) -> tuple[float, float]:
        angle = math.radians(self.degrees)
        cos, sin = math.cos(angle), math.sin(angle)
        dx, dy = x - self.cx, y - self.cy
        return self.cx + cos * dx - sin * dy, self.cy + sin * dx + cos * dy

    def bounds(self, box: Box) -> Box:
        x0, y0, x1, y1 = box
        corners = [self.apply(x, y) for x in (x0, x1) for y in (y0, y1)]
        xs, ys = zip(*corners, strict=True)
        return min(xs), min(ys), max(xs), max(ys)


@dataclass(frozen=True)
class PlacedWord:
    index: int
    text: str  # as written in the message
    shown: str  # as drawn
    x: float  # pen origin
    baseline: float
    width: float
    line: int  # line as wrapped on the note
    ink: Box  # visible extent
    size: float
    tilt: float = 0.0
    attribution: bool = False


@dataclass(frozen=True)
class Layout:
    font_size: int
    pitch: float
    words: tuple[PlacedWord, ...]
    baselines: tuple[float, ...]
    note: Box
    placement: Placement
    signature: PlacedWord | None
    logo: Box | None = None  # before the note's rotation, like `note`
    mark: PlacedWord | None = None  # the opening quotation mark

    def on_canvas(self, word: PlacedWord) -> Box:
        return self.placement.bounds(word.ink)


def compute_pages(message: Message, template: Template) -> tuple[Layout, ...]:
    """A layout for each page, all on a note of the same size."""
    pages = message.pages()
    layouts = [compute_layout(page, template) for page in pages]
    tallest = max(_note_height(layout) for layout in layouts)
    return tuple(
        layout
        if _note_height(layout) == tallest
        else compute_layout(page, template, note_height=tallest)
        for page, layout in zip(pages, layouts, strict=True)
    )


def _note_height(layout: Layout) -> float:
    return layout.note[3] - layout.note[1]


def compute_layout(message: Message, template: Template, note_height: float = 0) -> Layout:
    """Largest readable size at which the whole message fits, or a LayoutError.

    The note grows with the text, and is at least `note_height` tall.
    """
    style, note = template.text, template.note
    require_glyphs(curl_quotes(message.text), style.font, template.name)
    if template.signature:
        require_glyphs(template.signature, template.branding.font, template.name)

    width = note.width - note.padding.left - note.padding.right
    quoted = any(w.attribution for w in message.words)
    top = note.padding.top + (_mark_space(template) if quoted else 0)
    height = note.max_height - top - note.padding.bottom
    lines = message.lines()
    measure = _Measure(template)

    longest = max(message.words, key=lambda w: measure.width(w, style.size_min))
    if measure.width(longest, style.size_min) > width:
        raise LayoutError(
            f"'{longest.text}' is too wide for one line in the '{template.name}' template. "
            "Split or shorten it."
        )
    problems: list[str] = []
    for size in range(style.size_max, style.size_min - 1, -2):
        if any(measure.width(w, size) > width for w in message.words):
            continue
        rows = _wrap_all(lines, size, width, measure)
        if _height(rows, size, template, measure) <= height:
            layout = _place(rows, size, template, measure, note_height, top)
            problems = find_problems(layout, template)
            if not problems:
                return layout
    if problems:
        raise LayoutError("The text does not sit safely: " + " ".join(problems))

    fits = _words_that_fit(lines, style.size_min, width, height, template, measure)
    raise LayoutError(
        f"The message is too long to read comfortably on one '{template.name}' note: about "
        f"{fits} of its {len(message.words)} words fit at the smallest readable size. Shorten "
        "it, use fewer line breaks, or split it into separate notes."
    )


def find_problems(layout: Layout, template: Template) -> list[str]:
    """Anything outside the safe area or note, or words colliding. Empty when all is well."""
    problems = []
    left, top, right, bottom = template.safe_area.box
    x0, y0, x1, y1 = layout.note
    items = [*layout.words, *(w for w in (layout.signature, layout.mark) if w)]
    for word in items:
        a, b, c, d = layout.on_canvas(word)
        if a < left or b < top or c > right or d > bottom:
            problems.append(f"'{word.text}' is outside the safe area.")
        elif a < 0 or b < 0 or c > WIDTH or d > HEIGHT:
            problems.append(f"'{word.text}' is outside the frame.")
        if word.ink[0] < x0 or word.ink[1] < y0 or word.ink[2] > x1 or word.ink[3] > y1:
            problems.append(f"'{word.text}' runs off the note.")
    for a, b in pairwise(layout.words):
        if a.line == b.line and a.ink[2] - b.ink[0] > layout.font_size * 0.12:
            problems.append(f"'{a.text}' and '{b.text}' overlap.")
    if layout.signature and layout.words:
        if max(w.ink[3] for w in layout.words) > layout.signature.ink[1]:
            problems.append("The text overlaps the channel signature.")
    if layout.logo:
        a, b, c, d = layout.placement.bounds(layout.logo)
        if a < left or b < top or c > right or d > bottom:
            problems.append("The logo is outside the safe area.")
        a, b, c, d = layout.logo
        if a < x0 or b < y0 or c > x1 or d > y1:
            problems.append("The logo runs off the note.")
        if max(w.ink[3] for w in layout.words) > b:
            problems.append("The text overlaps the logo.")
    return problems


MARK = "“"
MARK_MARGIN = 34  # px between the top of the note and the quotation mark


@lru_cache(maxsize=16)
def _mark_ink(font: str, axes) -> Box:
    """What is really drawn, per pixel of font size: a font's own box reaches to the baseline."""
    image = Image.new("L", (_EM * 2, _EM * 2))
    face = load_font(font, dict(axes), _EM)
    ImageDraw.Draw(image).text((_EM / 2, _EM * 1.5), MARK, font=face, fill=255, anchor="ls")
    a, b, c, d = image.getbbox()
    return a / _EM - 0.5, b / _EM - 1.5, c / _EM - 0.5, d / _EM - 1.5


def _mark_space(template: Template) -> float:
    """Extra room a quotation mark needs above the text, beyond the note's own padding."""
    style = template.text
    if not style.quote_mark:
        return 0
    _, top, _, bottom = _mark_ink(style.font, _axes(style.axes))
    tall = (bottom - top) * style.quote_mark.size + style.quote_mark.gap
    return max(tall + MARK_MARGIN - template.note.padding.top, 0)


Row = list[Word]
MIN_ATTRIBUTION = 38  # px; smaller is hard to read on a phone


class _Measure:
    def __init__(self, template: Template):
        self._style = template.text

    def size(self, word: Word, size: float) -> float:
        """The word's own font size when the message is set at `size`."""
        if not word.attribution:
            return size
        return min(size, max(size * self._style.attribution.scale, MIN_ATTRIBUTION))

    def width(self, word: Word, size: float) -> float:
        unit = _unit_width(self._style.font, _axes(self._style.axes), word.shown)
        return unit * self.size(word, size)

    def space(self, row: Row, size: float) -> float:
        unit = _unit_width(self._style.font, _axes(self._style.axes), " ")
        return unit * self.size(row[0], size)

    def ink(self, word: Word, size: float) -> Box:
        unit = _unit_ink(self._style.font, _axes(self._style.axes), word.shown)
        return tuple(v * self.size(word, size) for v in unit)


def _axes(axes: dict[str, float]) -> tuple[tuple[str, float], ...]:
    return tuple(sorted(axes.items()))


_EM = 100 * MEASURE


@lru_cache(maxsize=4096)
def _unit_width(font: str, axes, text: str) -> float:
    return load_font(font, dict(axes), _EM).getlength(text) / _EM


@lru_cache(maxsize=4096)
def _unit_ink(font: str, axes, text: str) -> Box:
    box = load_font(font, dict(axes), _EM).getbbox(text, anchor="ls")
    return tuple(v / _EM for v in box)


def _wrap_all(
    lines: list[Row], size: float, width: float, measure: _Measure
) -> list[tuple[Row, bool]]:
    """Wrapped rows, each flagged when it starts a new paragraph."""
    rows: list[tuple[Row, bool]] = []
    paragraph = lines[0][0].paragraph
    for line in lines:
        starts_paragraph = line[0].paragraph != paragraph
        paragraph = line[0].paragraph
        for i, row in enumerate(wrap(line, size, width, measure)):
            rows.append((row, starts_paragraph and i == 0))
    return rows


def wrap(words: Row, size: float, width: float, measure: _Measure) -> list[Row]:
    """Break one line into evenly filled rows (dynamic programming, not greedy filling)."""
    space = measure.space(words, size)
    widths = [measure.width(w, size) for w in words]
    count = len(words)
    best: list[tuple[float, int]] = [(0.0, count)] * (count + 1)
    for i in range(count - 1, -1, -1):
        best[i] = (math.inf, i + 1)
        row_width = -space
        for j in range(i + 1, count + 1):
            row_width += space + widths[j - 1]
            if row_width > width and j > i + 1:
                break
            slack = max(width - row_width, 0) / width
            cost = slack**2 + 0.08  # the constant discourages needless extra rows
            if j == count:
                cost *= 0.6
                if j - i == 1 and count > 2:
                    cost += 0.35  # avoid leaving one word alone on the last row
            elif words[j - 1].ends_clause:
                cost -= 0.04  # prefer to break where the reader would pause
            if cost + best[j][0] < best[i][0]:
                best[i] = (cost + best[j][0], j)
    rows, i = [], 0
    while i < count:
        j = best[i][1]
        rows.append(words[i:j])
        i = j
    return rows


def _baselines(rows, size: float, template: Template) -> list[float]:
    pitch = size * template.text.line_height
    baselines = [0.0]
    for _, starts_paragraph in rows[1:]:
        gap = template.text.paragraph_gap if starts_paragraph else 0
        baselines.append(baselines[-1] + pitch * (1 + gap))
    return baselines


def _extent(rows, size, template, measure) -> tuple[list[float], float, float]:
    baselines = _baselines(rows, size, template)
    top = min(measure.ink(w, size)[1] for w in rows[0][0])
    bottom = baselines[-1] + max(measure.ink(w, size)[3] for w in rows[-1][0])
    return baselines, top, bottom


def _height(rows, size, template, measure) -> float:
    _, top, bottom = _extent(rows, size, template, measure)
    return bottom - top


def _words_that_fit(lines, size, width, height, template, measure) -> int:
    rows = _wrap_all(lines, size, width, measure)
    while len(rows) > 1 and _height(rows, size, template, measure) > height:
        rows.pop()
    return sum(len(row) for row, _ in rows)


def _place(
    rows, size: int, template: Template, measure: _Measure, at_least: float, above: float
) -> Layout:
    """`above` is the space between the top of the note and the text."""
    style, note, pad = template.text, template.note, template.note.padding
    baselines, top, bottom = _extent(rows, size, template, measure)
    text_height = bottom - top
    note_height = text_height + above + pad.bottom
    note_height = min(max(note_height, note.min_height, at_least), note.max_height)
    cx, cy = note.center
    x0, y0 = cx - note.width / 2, cy - note_height / 2
    box = (x0, y0, x0 + note.width, y0 + note_height)
    placement = Placement(note.rotation, cx, cy)

    offset = y0 + above - top
    if style.valign == "middle":
        offset += (note_height - above - pad.bottom - text_height) / 2
    left, available = x0 + pad.left, note.width - pad.left - pad.right
    # Seeded by the text, so the same message is always written the same way.
    wobble = random.Random(" ".join(w.text for row, _ in rows for w in row))

    placed: list[PlacedWord] = []
    for line, ((row, _), baseline) in enumerate(zip(rows, baselines, strict=True)):
        widths = [measure.width(w, size) for w in row]
        space = measure.space(row, size)
        slack = available - sum(widths) - space * (len(row) - 1)
        x = left + {"left": 0, "center": slack / 2, "right": slack}[style.align]
        for word, width in zip(row, widths, strict=True):
            y = baseline + offset + wobble.uniform(-1, 1) * style.jitter.offset
            tilt = wobble.uniform(-1, 1) * style.jitter.rotation
            a, b, c, d = measure.ink(word, size)
            ink = Placement(tilt, x + width / 2, y).bounds((x + a, y + b, x + c, y + d))
            placed.append(
                PlacedWord(
                    word.index,
                    word.text,
                    word.shown,
                    x,
                    y,
                    width,
                    line,
                    ink,
                    measure.size(word, size),
                    tilt,
                    word.attribution,
                )
            )
            x += width + space

    signature = None
    if template.signature:
        brand = template.branding
        axes = _axes(brand.axes)
        width = _unit_width(brand.font, axes, template.signature) * brand.size
        a, b, c, d = (v * brand.size for v in _unit_ink(brand.font, axes, template.signature))
        x = left if style.align == "left" else cx - width / 2
        y = box[3] - brand.inset
        ink = (x + a, y + b, x + c, y + d)
        name = template.signature
        signature = PlacedWord(-1, name, name, x, y, width, -1, ink, brand.size)

    mark = None
    if style.quote_mark and any(w.attribution for row, _ in rows for w in row):
        big = style.quote_mark.size
        a, b, c, d = (v * big for v in _mark_ink(style.font, _axes(style.axes)))
        x = left - a if style.align == "left" else cx - (a + c) / 2
        y = min(w.ink[1] for w in placed) - style.quote_mark.gap - d
        ink = (x + a, y + b, x + c, y + d)
        mark = PlacedWord(-1, MARK, MARK, x, y, c - a, -1, ink, big)

    logo = None
    if template.logo:
        with Image.open(BRAND_DIR / template.logo.file) as image:
            width = template.logo.width
            height = width * image.height / image.width
        x = left if style.align == "left" else cx - width / 2
        y = box[3] - template.logo.inset
        logo = (x, y - height, x + width, y)

    return Layout(
        font_size=size,
        pitch=size * style.line_height,
        words=tuple(placed),
        baselines=tuple(b + offset for b in baselines),
        note=box,
        placement=placement,
        signature=signature,
        logo=logo,
        mark=mark,
    )
