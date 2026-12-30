from __future__ import annotations

from functools import lru_cache

from fontTools.ttLib import TTFont
from PIL import ImageFont

from ..errors import LayoutError
from ..templates import FONT_DIR


@lru_cache(maxsize=64)
def _load(font: str, axes: tuple[tuple[str, float], ...], size: float) -> ImageFont.FreeTypeFont:
    face = ImageFont.truetype(str(FONT_DIR / font), size)
    order = _axes(font)
    if order:
        chosen = dict(axes)
        face.set_variation_by_axes(
            [min(max(chosen.get(tag, default), low), high) for tag, low, default, high in order]
        )
    return face


def load_font(font: str, axes: dict[str, float], size: float) -> ImageFont.FreeTypeFont:
    return _load(font, tuple(sorted(axes.items())), size)


@lru_cache(maxsize=16)
def _axes(font: str) -> tuple[tuple[str, float, float, float], ...]:
    with TTFont(FONT_DIR / font) as face:
        if "fvar" not in face:
            return ()
        return tuple((a.axisTag, a.minValue, a.defaultValue, a.maxValue) for a in face["fvar"].axes)


@lru_cache(maxsize=16)
def _coverage(font: str) -> frozenset[int]:
    with TTFont(FONT_DIR / font) as face:
        return frozenset(face.getBestCmap())


def require_glyphs(text: str, font: str, template: str) -> None:
    missing = sorted({c for c in text if not c.isspace() and ord(c) not in _coverage(font)})
    if missing:
        raise LayoutError(
            f"The '{template}' template's font cannot draw: {' '.join(missing)}. "
            "Remove those characters or choose another template."
        )
