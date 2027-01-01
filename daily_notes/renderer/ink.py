"""Words as ink: one pre-rendered mask per word, uncovered over time."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

from .artwork import SCALE, place
from .fonts import load_font
from .layout import PlacedWord, Placement


@dataclass
class WordSprite:
    index: int
    x: int
    y: int
    mask: np.ndarray  # ink coverage 0..1
    along: np.ndarray  # horizontal position of each pixel within the word, 0..1

    @classmethod
    def build(
        cls, word: PlacedWord, placement: Placement, font: str, axes: dict[str, float], size: float
    ) -> WordSprite:
        face = load_font(font, axes, size * SCALE)
        a, b, c, d = face.getbbox(word.shown, anchor="ls")
        margin = 6
        image = Image.new("L", (math.ceil(c - a) + 2 * margin, math.ceil(d - b) + 2 * margin))
        ImageDraw.Draw(image).text(
            (margin - a, margin - b), word.shown, font=face, fill=255, anchor="ls"
        )

        # Combine the note's rotation with the word's own tilt about its middle.
        mid = (word.x + word.width / 2, word.baseline)
        turned = placement.apply(*mid)
        combined = Placement(placement.degrees + word.tilt, *turned)
        shift = (turned[0] - mid[0], turned[1] - mid[1])
        origin = (
            word.x + (a - margin) / SCALE + shift[0],
            word.baseline + (b - margin) / SCALE + shift[1],
        )
        tile, tx, ty = place(np.asarray(image, dtype=np.float32)[..., None], origin, combined)
        mask = np.clip(tile[..., 0] / 255, 0, 1)

        h, w = mask.shape
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        angle = math.radians(combined.degrees)
        dx, dy = xx + tx + 0.5 - combined.cx, yy + ty + 0.5 - combined.cy
        ink_left, ink_width = word.x + a / SCALE, max((c - a) / SCALE, 1)
        unrotated = mid[0] + math.cos(angle) * dx + math.sin(angle) * dy
        return cls(word.index, tx, ty, mask, (unrotated - ink_left) / ink_width)

    def coverage(self, progress: float, softness: float, style: str) -> np.ndarray:
        """Ink mask at a point in the reveal, 0 (nothing) to 1 (complete)."""
        if progress >= 1:
            return self.mask
        if progress <= 0:
            return np.zeros_like(self.mask)
        if style == "fade":
            return self.mask * (progress * progress * (3 - 2 * progress))
        edge = progress * (1 + softness)
        return self.mask * np.clip((edge - self.along) / softness, 0, 1)

    def blend(self, canvas: np.ndarray, color: np.ndarray, alpha: np.ndarray) -> None:
        h, w = alpha.shape
        region = canvas[self.y : self.y + h, self.x : self.x + w]
        alpha = alpha[: region.shape[0], : region.shape[1], None]
        mixed = region * (1 - alpha) + color * alpha
        region[:] = mixed + 0.5 if canvas.dtype == np.uint8 else mixed
