"""Frame composition and H.264 encoding."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from ..errors import MediaError
from ..media import MediaTools, tail
from ..templates import FPS, HEIGHT, WIDTH, Template
from .animation import Reveal
from .artwork import draw_scene, rgb
from .ink import WordSprite
from .layout import Layout


class Scene:
    """A page ready to be written on: the still artwork plus one sprite per word."""

    def __init__(self, template: Template, layout: Layout, *, reflection: bool = False):
        self.template = template
        self.layout = layout
        self.blank = draw_scene(template, layout)
        style = template.text
        self.sprites = {
            w.index: WordSprite.build(w, layout.placement, style.font, style.axes)
            for w in layout.words
        }
        self._color = rgb((reflection and style.reflection_color) or style.color)
        faded = style.opacity * style.attribution.opacity
        self._opacity = {w.index: faded if w.attribution else style.opacity for w in layout.words}
        if layout.mark:
            sprite = WordSprite.build(layout.mark, layout.placement, style.font, style.axes)
            sprite.blend(
                self.blank, rgb(style.quote_mark.color), sprite.mask * style.quote_mark.opacity
            )

    def _write(self, canvas: np.ndarray, sprite: WordSprite, progress: float) -> None:
        animation = self.template.animation
        softness = 0.04 if animation.mode == "character" else animation.softness
        alpha = sprite.coverage(progress, softness, animation.style)
        sprite.blend(canvas, self._color, alpha * self._opacity[sprite.index])

    def complete(self) -> np.ndarray:
        canvas = self.blank.copy()
        for sprite in self.sprites.values():
            self._write(canvas, sprite, 1)
        return canvas

    def frames(self, reveals: list[Reveal], first: int, stop: int) -> Iterator[np.ndarray]:
        """Yields frames first to stop. Finished words stay in one buffer and are never redrawn."""
        settled = self.blank.copy()
        mine = [r for r in reveals if r.index in self.sprites]
        pending = sorted(mine, key=lambda r: (r.start, r.index))
        for n in range(first, stop):
            t = n / FPS
            waiting, active = [], []
            for reveal in pending:
                progress = reveal.progress(t)
                if progress >= 1:
                    self._write(settled, self.sprites[reveal.index], 1)
                    continue
                waiting.append(reveal)
                if progress > 0:
                    active.append((reveal, progress))
            pending = waiting
            if not active:
                yield settled
                continue
            frame = settled.copy()
            for reveal, progress in active:
                self._write(frame, self.sprites[reveal.index], progress)
            yield frame


def film(
    scenes: list[Scene], reveals: list[Reveal], turns: list[tuple[float, float]], count: int
) -> Iterator[np.ndarray]:
    """Every frame of the video: each page as it is written, fading into the next clean one."""
    shown = 0
    for scene, (begin, end), following in zip(
        scenes, [*turns, (count / FPS, 0)], [*scenes[1:], None], strict=True
    ):
        stop = round(begin * FPS)
        yield from scene.frames(reveals, shown, stop)
        if following is None:
            return
        shown = round(end * FPS)
        before, after = (f.astype(np.float32) for f in (scene.complete(), following.blank))
        for n in range(stop, shown):
            x = (n - stop + 1) / (shown - stop + 1)
            x = x * x * (3 - 2 * x)
            yield (before * (1 - x) + after * x + 0.5).astype(np.uint8)


def draw_safe_area(frame: np.ndarray, template: Template, layout: Layout) -> np.ndarray:
    """Developer overlay: covered regions in red, word bounds in green."""
    image = Image.fromarray(frame).convert("RGBA")
    shade = Image.new("RGBA", image.size)
    draw = ImageDraw.Draw(shade)
    left, top, right, bottom = template.safe_area.box
    covered = [
        (0, 0, WIDTH, top),
        (0, bottom, WIDTH, HEIGHT),
        (0, top, left, bottom),
        (right, top, WIDTH, bottom),
    ]
    for box in covered:
        draw.rectangle(box, fill=(230, 40, 60, 70))
    draw.rectangle((left, top, right, bottom), outline=(255, 90, 90, 255), width=3)
    for word in [*layout.words, *([layout.signature] if layout.signature else [])]:
        draw.rectangle(layout.on_canvas(word), outline=(40, 200, 120, 255), width=2)
    if layout.logo:
        draw.rectangle(layout.placement.bounds(layout.logo), outline=(40, 200, 120, 255), width=2)
    return np.asarray(Image.alpha_composite(image, shade).convert("RGB"))


def encode(
    media: MediaTools, frames: Iterator[np.ndarray], soundtrack: Path, output: Path, comment: str
) -> None:
    command = [
        media.ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{WIDTH}x{HEIGHT}",
        "-r",
        str(FPS),
        "-i",
        "-",
        "-i",
        str(soundtrack),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-vf",
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "medium",
        "-crf",
        "16",
        "-profile:v",
        "high",
        "-g",
        str(FPS * 2),
        "-bf",
        "2",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_range",
        "tv",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-metadata",
        f"comment={comment}",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(output),
    ]
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=errors)
        try:
            for frame in frames:
                process.stdin.write(memoryview(frame))
            process.stdin.close()
        except BrokenPipeError:
            pass
        except BaseException:
            process.kill()
            process.wait()
            raise
        code = process.wait()
        if code:
            errors.seek(0)
            raise MediaError(f"Video encoding failed: {tail(errors.read())}")
