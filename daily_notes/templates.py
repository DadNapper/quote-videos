"""Visual templates: everything about how a video looks, loaded from config/templates."""

from __future__ import annotations

import re
from functools import cached_property
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationError, model_validator

from .config import ROOT, Strict, describe_validation, load_yaml
from .errors import ConfigError

WIDTH, HEIGHT, FPS = 1080, 1920, 30
TEMPLATE_DIR = ROOT / "config" / "templates"
FONT_DIR = ROOT / "assets" / "fonts"
BRAND_DIR = ROOT / "assets" / "brand"


def _color(value: str) -> str:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError("colors look like #1b1d23")
    return value


def _font(value: str) -> str:
    path = (FONT_DIR / value).resolve()
    if not path.is_relative_to(FONT_DIR.resolve()) or not path.is_file():
        raise ValueError(f"font file not found in assets/fonts: {value}")
    return value


def _logo(value: str) -> str:
    path = (BRAND_DIR / value).resolve()
    if not path.is_relative_to(BRAND_DIR.resolve()) or not path.is_file():
        raise ValueError(f"logo file not found in assets/brand: {value}")
    return value


Color = Annotated[str, AfterValidator(_color)]
Font = Annotated[str, AfterValidator(_font)]
LogoFile = Annotated[str, AfterValidator(_logo)]
Unit = Annotated[float, Field(ge=0, le=1)]
Pair = tuple[float, float]


class Background(Strict):
    color: Color
    glow_color: Color
    glow_center: Pair = (0.5, 0.4)
    glow_radius: float = Field(0.65, gt=0, le=2)
    vignette: Unit = 0.4
    grain: float = Field(1.5, ge=0, le=12)


class Light(Strict):
    strength: Unit = 0.0
    angle: float = -24
    softness: float = Field(26, ge=1, le=120)


class Padding(Strict):
    top: float
    right: float
    bottom: float
    left: float


class Texture(Strict):
    mottle: Unit = 0.0
    grain: Unit = 0.0
    fibers: int = Field(0, ge=0, le=5000)
    fiber_strength: Unit = 0.0


class Rules(Strict):
    color: Color
    opacity: Unit
    offset: float = 0.2  # below the baseline, as a fraction of the font size
    thickness: int = Field(2, ge=1, le=10)


class MarginLine(Strict):
    x: float
    color: Color
    opacity: Unit
    thickness: int = Field(2, ge=1, le=10)


class Holes(Strict):
    count: int = Field(3, ge=1, le=20)
    x: float
    radius: float = Field(gt=0)


class Note(Strict):
    kind: Literal["sticky", "page", "none"]
    color: Color = "#ffffff"
    shade_color: Color = "#ffffff"
    center: Pair
    width: float = Field(gt=0, le=WIDTH)
    min_height: float = Field(gt=0, le=HEIGHT)
    max_height: float = Field(gt=0, le=HEIGHT)
    rotation: float = Field(0, ge=-15, le=15)
    corner_radius: float = Field(0, ge=0)
    curl: float = Field(0, ge=0, le=80)
    padding: Padding
    texture: Texture = Texture()
    rules: Rules | None = None
    margin_line: MarginLine | None = None
    holes: Holes | None = None

    @model_validator(mode="after")
    def _heights(self):
        if self.min_height > self.max_height:
            raise ValueError("min_height is larger than max_height")
        return self


class ShadowLayer(Strict):
    offset: Pair
    blur: float = Field(ge=0, le=200)
    opacity: Unit


class Shadow(Strict):
    color: Color = "#000000"
    contact: ShadowLayer
    ambient: ShadowLayer


class Jitter(Strict):
    """Small per-word irregularity that keeps a handwriting font from looking typeset."""

    offset: float = Field(0, ge=0, le=10)
    rotation: float = Field(0, ge=0, le=5)


class Attribution(Strict):
    """A closing line that starts with a dash, such as "— Isaiah 41:10"."""

    scale: float = Field(0.64, gt=0, le=1)  # of the message's font size
    opacity: Unit = 0.75  # of the message's opacity


class QuoteMark(Strict):
    """A large opening mark above words that have an author, so they read as a quotation."""

    size: int = Field(190, gt=0, le=600)
    color: Color
    opacity: Unit = 0.4
    gap: float = 18  # between the mark and the first line


class Text(Strict):
    font: Font
    axes: dict[str, float] = {}
    color: Color
    reflection_color: Color | None = None  # for pages after the first; None keeps `color`
    opacity: Unit = 1.0
    size_max: int = Field(gt=0, le=300)
    size_min: int = Field(ge=40, le=300)  # anything smaller is hard to read on a phone
    line_height: float = Field(1.1, ge=0.8, le=2.5)
    paragraph_gap: float = Field(0.5, ge=0, le=3)  # in lines
    align: Literal["left", "center", "right"] = "center"
    valign: Literal["top", "middle"] = "middle"
    jitter: Jitter = Jitter()
    attribution: Attribution = Attribution()
    quote_mark: QuoteMark | None = None

    @model_validator(mode="after")
    def _sizes(self):
        if self.size_min > self.size_max:
            raise ValueError("size_min is larger than size_max")
        return self


AnimationMode = Literal["word", "phrase", "line", "character"]


class Animation(Strict):
    mode: AnimationMode = "word"
    style: Literal["ink", "fade"] = "ink"
    lead: float = Field(0.04, ge=0, le=0.3)  # appear slightly before the sound
    min_reveal: float = Field(0.16, gt=0, le=2)
    max_reveal: float = Field(0.5, gt=0, le=3)
    softness: float = Field(0.22, ge=0.01, le=1)

    @model_validator(mode="after")
    def _reveals(self):
        if self.min_reveal > self.max_reveal:
            raise ValueError("min_reveal is larger than max_reveal")
        return self


class Timing(Strict):
    intro: float = Field(0.5, ge=0, le=5)
    turn: float = Field(0.6, gt=0, le=1)  # fading from one page to the next
    hold: float = Field(2.0, ge=0, le=10)


class Logo(Strict):
    """A transparent PNG printed on the note as a watermark."""

    file: LogoFile
    width: int = Field(200, gt=0, le=600)
    color: Color | None = None  # one flat color; None keeps the logo's own
    opacity: Unit = 0.7
    inset: float = 50  # from the bottom edge of the note to the bottom of the logo


class Branding(Strict):
    """The channel's mark: the logo when there is one, otherwise the text."""

    text: str = Field("", max_length=40)
    font: Font
    axes: dict[str, float] = {}
    size: int = Field(40, gt=0, le=120)
    color: Color
    opacity: Unit = 0.6
    inset: float = 60  # baseline distance from the bottom edge of the note
    logo: Logo | None = None


class SafeArea(Strict):
    """Margins covered by the Shorts interface, in pixels of a 1080x1920 frame."""

    top: int = Field(288, ge=0, le=900)
    right: int = Field(192, ge=0, le=500)
    bottom: int = Field(480, ge=0, le=900)
    left: int = Field(48, ge=0, le=500)

    @property
    def box(self) -> tuple[float, float, float, float]:
        return self.left, self.top, WIDTH - self.right, HEIGHT - self.bottom


class Template(Strict):
    name: str
    description: str = ""
    background: Background
    light: Light = Light()
    note: Note
    shadow: Shadow | None = None
    text: Text
    animation: Animation = Animation()
    timing: Timing = Timing()
    branding: Branding | None = None
    safe_area: SafeArea = SafeArea()

    @cached_property
    def signature(self) -> str:
        return self.branding.text.strip() if self.branding and not self.logo else ""

    @property
    def logo(self) -> Logo | None:
        return self.branding.logo if self.branding else None


def template_names(folder: Path = TEMPLATE_DIR) -> list[str]:
    return sorted(p.stem for p in folder.glob("*.yaml"))


def load_template(name: str, folder: Path = TEMPLATE_DIR) -> Template:
    if name not in template_names(folder):
        raise ConfigError(
            f"Unknown template '{name}'. Available: {', '.join(template_names(folder))}."
        )
    try:
        return Template.model_validate(load_yaml(folder / f"{name}.yaml"))
    except ValidationError as error:
        raise ConfigError(describe_validation(f"Template '{name}'", error)) from None
