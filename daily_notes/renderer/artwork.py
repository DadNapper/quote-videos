"""The still scene behind the words: background, light, paper and shadows.

Everything but the channel's own logo is generated procedurally, so there are no third-party
images to license.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter

from ..templates import BRAND_DIR, HEIGHT, WIDTH, Template
from .layout import Layout, Placement

SCALE = 2  # supersampling for anything with edges
_SEED = 20_260


def rgb(color: str) -> np.ndarray:
    return np.array(ImageColor.getrgb(color)[:3], dtype=np.float32)


def draw_scene(template: Template, layout: Layout) -> np.ndarray:
    """The finished first frame (without any message text) as uint8 RGB."""
    rng = np.random.default_rng(_SEED)
    canvas = _background(template)
    if template.note.kind != "none":
        if template.shadow:
            _cast_shadows(canvas, template, layout)
        paper, mask = _paper(template, layout, rng)
        _composite(canvas, paper, mask, layout.note[:2], layout.placement)
    if layout.logo:  # before the light, so shadows fall across it as on the paper
        ink, mask = _logo(template, layout)
        _composite(canvas, ink, mask, layout.logo[:2], layout.placement)
    if template.light.strength:
        canvas *= _window_light(template)[..., None]
    if layout.signature:
        brand = template.branding
        from .ink import WordSprite  # local import: ink also uses this module's helpers

        sprite = WordSprite.build(
            layout.signature, layout.placement, brand.font, brand.axes, brand.size
        )
        sprite.blend(canvas, rgb(brand.color), sprite.mask * brand.opacity)
    canvas += rng.normal(0, template.background.grain, (HEIGHT, WIDTH, 1)).astype(np.float32)
    return np.clip(canvas + 0.5, 0, 255).astype(np.uint8)


def _background(template: Template) -> np.ndarray:
    style = template.background
    y, x = np.mgrid[0:HEIGHT, 0:WIDTH].astype(np.float32)
    gx, gy = style.glow_center
    distance = np.hypot(x - gx * WIDTH, (y - gy * HEIGHT) * 0.72) / (style.glow_radius * WIDTH)
    glow = np.exp(-(distance**2) * 1.6)[..., None]
    canvas = rgb(style.color) * (1 - glow) + rgb(style.glow_color) * glow
    edge = np.hypot((x - WIDTH / 2) / (WIDTH / 2), (y - HEIGHT / 2) / (HEIGHT / 2)) / math.sqrt(2)
    canvas *= (1 - style.vignette * np.clip(edge, 0, 1) ** 2.2)[..., None]
    return canvas.astype(np.float32)


def _window_light(template: Template) -> np.ndarray:
    """Slanted light from a paned window; everything outside the panes is dimmer."""
    light = template.light
    w, h = WIDTH // 4, HEIGHT // 4
    big = Image.new("L", (w * 2, h * 2))
    draw = ImageDraw.Draw(big)
    # One tall window, two panes across and three down, thrown across the note.
    pane_w, pane_h, bar = w * 0.4, h * 0.2, w * 0.05
    left, top = w - pane_w - bar / 2 - w * 0.06, h * 0.62
    for i in range(2):
        for j in range(3):
            x, y = left + i * (pane_w + bar), top + j * (pane_h + bar)
            draw.rectangle((x, y, x + pane_w, y + pane_h), fill=255)
    big = big.rotate(light.angle, Image.Resampling.BICUBIC)
    big = big.filter(ImageFilter.GaussianBlur(light.softness / 4))
    crop = big.crop((w // 2, h // 2, w // 2 + w, h // 2 + h)).convert("F")
    panes = np.asarray(crop.resize((WIDTH, HEIGHT), Image.Resampling.BICUBIC)) / 255
    fall = np.linspace(1.0, 0.45, HEIGHT, dtype=np.float32)[:, None]
    return (1 + light.strength * (panes * fall - 1)).astype(np.float32)


def _outline(width: float, height: float, radius: float, curl: float) -> list[tuple[float, float]]:
    """Paper outline whose lower corners lift and pull in slightly when it curls."""
    points: list[tuple[float, float]] = []

    def corner(cx: float, cy: float, start: int):
        for a in range(start, start + 91, 15):
            r = math.radians(a)
            points.append((cx + radius * math.cos(r), cy + radius * math.sin(r)))

    def bend(points_in):
        for x, y in points_in:
            t = max(y / height, 0) ** 3
            u = (2 * x / width - 1) ** 2
            side = 1 if x < width / 2 else -1
            yield x + side * curl * 0.22 * t * u, y - curl * t * u

    corner(radius, radius, 180)
    corner(width - radius, radius, 270)
    points += [(width, height * k / 24) for k in range(2, 23)]
    corner(width - radius, height - radius, 0)
    points += [(width * (1 - k / 32), height) for k in range(1, 32)]
    corner(radius, height - radius, 90)
    points += [(0, height * (1 - k / 24)) for k in range(2, 23)]
    return list(bend(points))


def _mask(width: float, height: float, template: Template, curl: float) -> Image.Image:
    size = (round(width * SCALE), round(height * SCALE))
    mask = Image.new("L", size)
    outline = _outline(width, height, max(template.note.corner_radius, 0.5), curl)
    ImageDraw.Draw(mask).polygon([(x * SCALE, y * SCALE) for x, y in outline], fill=255)
    return mask


def _cast_shadows(canvas: np.ndarray, template: Template, layout: Layout) -> None:
    x0, y0, x1, y1 = layout.note
    # The shadow keeps its full outline: where the paper curls up, more shadow shows.
    shape = _mask(x1 - x0, y1 - y0, template, 0)
    flat = Image.new("L", (WIDTH, HEIGHT))
    tile, tx, ty = place(np.asarray(shape, dtype=np.float32)[..., None], (x0, y0), layout.placement)
    flat.paste(Image.fromarray(np.clip(tile[..., 0], 0, 255).astype(np.uint8)), (tx, ty))
    color = rgb(template.shadow.color)
    for layer in (template.shadow.ambient, template.shadow.contact):
        moved = ImageChops.offset(flat, round(layer.offset[0]), round(layer.offset[1]))
        blurred = np.asarray(moved.filter(ImageFilter.GaussianBlur(layer.blur)), dtype=np.float32)
        alpha = (blurred / 255 * layer.opacity)[..., None]
        canvas[:] = canvas * (1 - alpha) + color * alpha


def _paper(
    template: Template, layout: Layout, rng: np.random.Generator
) -> tuple[np.ndarray, np.ndarray]:
    note = template.note
    x0, y0, x1, y1 = layout.note
    width, height = x1 - x0, y1 - y0
    mask = _mask(width, height, template, note.curl)
    w, h = mask.size
    v = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    u = np.linspace(0, 1, w, dtype=np.float32)[None, :]

    shade = np.clip(0.75 * v**1.6 + 0.25 * u, 0, 1)[..., None]
    paper = rgb(note.color) * (1 - shade) + rgb(note.shade_color) * shade

    tone = np.ones((h, w), dtype=np.float32)
    texture = note.texture
    tone += texture.mottle * (_noise(rng, w, h, 5) + 0.35 * _noise(rng, w, h, 160))
    tone += texture.grain * _soften(rng.normal(0, 1, (h, w)).astype(np.float32))
    if texture.fibers:
        tone += texture.fiber_strength * _fibers(rng, w, h, texture.fibers)
    if note.kind == "sticky":
        # The glued strip lies flat, then the sheet lifts away from it.
        tone *= 1 - 0.035 * np.exp(-(((v - 0.115) / 0.03) ** 2))
        tone *= 1 + 0.045 * np.exp(-(((v - 0.86) / 0.07) ** 2)) * (0.4 + (2 * u - 1) ** 2)
        tone *= 1 - 0.10 * np.clip((v - 0.93) / 0.07, 0, 1) ** 2 * (2 * u - 1) ** 2
    paper = paper * tone[..., None]

    if note.rules:
        _draw_rules(paper, template, layout)
    if note.margin_line:
        line = note.margin_line
        x, t = round(line.x * SCALE), line.thickness * SCALE
        strip = paper[:, x : x + t]
        strip[:] = strip * (1 - line.opacity) + rgb(line.color) * line.opacity
    if note.holes:
        draw = ImageDraw.Draw(mask)
        for i in range(note.holes.count):
            y = height * (0.14 + 0.72 * i / max(note.holes.count - 1, 1))
            box = [(note.holes.x + s * note.holes.radius) * SCALE for s in (-1, 1)]
            ys = [(y + s * note.holes.radius) * SCALE for s in (-1, 1)]
            draw.ellipse((box[0], ys[0], box[1], ys[1]), fill=0)
            hole = [(box[0] - 3, ys[0] - 3, box[1] + 3, ys[1] + 3)]
            ring = Image.new("L", mask.size)
            ImageDraw.Draw(ring).ellipse(hole[0], outline=70, width=5)
            paper *= 1 - np.asarray(ring, dtype=np.float32)[..., None] / 255 * 0.5
    return paper, np.asarray(mask, dtype=np.float32) / 255


def _logo(template: Template, layout: Layout) -> tuple[np.ndarray, np.ndarray]:
    style = template.logo
    x0, y0, x1, y1 = layout.logo
    size = (round((x1 - x0) * SCALE), round((y1 - y0) * SCALE))
    with Image.open(BRAND_DIR / style.file) as image:
        pixels = image.convert("RGBA").resize(size, Image.Resampling.LANCZOS)
    pixels = np.asarray(pixels, dtype=np.float32)
    ink = (
        np.broadcast_to(rgb(style.color), pixels[..., :3].shape) if style.color else pixels[..., :3]
    )
    return ink, pixels[..., 3] / 255 * style.opacity


def _draw_rules(paper: np.ndarray, template: Template, layout: Layout) -> None:
    """Rules follow the writing's own line spacing, so the text always sits on them."""
    rules = template.note.rules
    top = layout.note[1]
    first = layout.baselines[0] - top + rules.offset * layout.font_size
    height = layout.note[3] - top
    y = first - layout.pitch * math.floor((first - 70) / layout.pitch)
    color = rgb(rules.color)
    while y < height - 24:
        row, t = round(y * SCALE), rules.thickness * SCALE
        paper[row : row + t] = paper[row : row + t] * (1 - rules.opacity) + color * rules.opacity
        y += layout.pitch


def _noise(rng: np.random.Generator, w: int, h: int, cells: int) -> np.ndarray:
    grid = rng.normal(0, 1, (max(cells * h // w, 2), cells)).astype(np.float32)
    return np.asarray(Image.fromarray(grid).resize((w, h), Image.Resampling.BICUBIC))


def _soften(field: np.ndarray) -> np.ndarray:
    total = field.copy()
    for axis in (0, 1):
        total += np.roll(field, 1, axis) + np.roll(field, -1, axis)
    return total / 2.2


def _fibers(rng: np.random.Generator, w: int, h: int, count: int) -> np.ndarray:
    image = Image.new("L", (w, h), 128)
    draw = ImageDraw.Draw(image)
    for x, y, angle, length, tone in zip(
        rng.uniform(0, w, count),
        rng.uniform(0, h, count),
        rng.uniform(0, math.pi, count),
        rng.uniform(8, 44, count),
        rng.choice([60, 90, 190], count),
        strict=True,
    ):
        bend = angle + rng.uniform(-0.5, 0.5)
        mid = (x + math.cos(angle) * length / 2, y + math.sin(angle) * length / 2)
        end = (mid[0] + math.cos(bend) * length / 2, mid[1] + math.sin(bend) * length / 2)
        draw.line([(x, y), mid, end], fill=int(tone), width=2)
    soft = np.asarray(image.filter(ImageFilter.GaussianBlur(0.9)), dtype=np.float32)
    return (soft - 128) / 64


def place(
    layer: np.ndarray, origin: tuple[float, float], placement: Placement
) -> tuple[np.ndarray, int, int]:
    """Rotate a supersampled float layer into canvas pixels. Returns the tile and its corner."""
    h, w = layer.shape[:2]
    ox, oy = origin
    x0, y0, x1, y1 = placement.bounds((ox, oy, ox + w / SCALE, oy + h / SCALE))
    tx, ty = math.floor(x0) - 1, math.floor(y0) - 1
    tw, th = math.ceil(x1) + 1 - tx, math.ceil(y1) + 1 - ty

    angle = math.radians(placement.degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    # Output tile pixel -> canvas -> undo the rotation -> layer pixel.
    dx, dy = tx - placement.cx, ty - placement.cy
    matrix = (
        cos,
        sin,
        (placement.cx + cos * dx + sin * dy - ox) * SCALE,
        -sin,
        cos,
        (placement.cy - sin * dx + cos * dy - oy) * SCALE,
    )
    channels = [
        np.asarray(
            Image.fromarray(np.ascontiguousarray(layer[..., c], dtype=np.float32)).transform(
                (tw * SCALE, th * SCALE), Image.Transform.AFFINE, matrix, Image.Resampling.BICUBIC
            )
        )
        .reshape(th, SCALE, tw, SCALE)
        .mean(axis=(1, 3))
        for c in range(layer.shape[2])
    ]
    return np.stack(channels, axis=-1), tx, ty


def _composite(
    canvas: np.ndarray,
    paper: np.ndarray,
    mask: np.ndarray,
    origin: tuple[float, float],
    placement: Placement,
) -> None:
    premultiplied = np.dstack([paper * mask[..., None], mask])
    tile, tx, ty = place(premultiplied, origin, placement)
    h, w = tile.shape[:2]
    cx, cy = max(tx, 0), max(ty, 0)
    ex, ey = min(tx + w, WIDTH), min(ty + h, HEIGHT)
    tile = tile[cy - ty : ey - ty, cx - tx : ex - tx]
    alpha = np.clip(tile[..., 3:], 0, 1)
    region = canvas[cy:ey, cx:ex]
    region[:] = region * (1 - alpha) + tile[..., :3]
