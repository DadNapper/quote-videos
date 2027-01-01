"""Message in, validated Short out."""

from __future__ import annotations

import json
import logging
import math
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from .alignment.words import WordTiming, word_timings
from .config import Music, Narrator
from .content.message import Message, parse_message
from .errors import AlignmentError
from .media import SAMPLE_RATE, MediaTools
from .music import load_music, make_bed
from .renderer.animation import plan_reveals
from .renderer.layout import Layout, compute_pages
from .renderer.video import Scene, draw_safe_area, encode, film
from .speech.audio import FinishedNarration, finish, write_soundtrack
from .speech.service import Narration, SpeechService, spoken_text
from .templates import FPS, Template
from .validation.checks import Report, check_content, check_file

log = logging.getLogger(__name__)


# The author is not narrated. It is written once the quote has been heard.
AUTHOR_DELAY = 0.4
AUTHOR_STEP = 0.2
# Before a page turns there is less time: the whole line is written within this many seconds.
AUTHOR_HURRIED = 0.5
CLEAN_PAGE = 0.1  # an empty page is seen this long before its first word


@dataclass(frozen=True)
class RenderResult:
    video: Path
    manifest: Path
    report: Report
    duration: float
    billed_characters: int


def narrate_message(
    message: Message, narrator: Narrator, speech: SpeechService, media: MediaTools
) -> tuple[Narration, FinishedNarration]:
    """The narration exactly as a video uses it, with every spoken word timed."""
    spoken = spoken_text(message, narrator.pronunciations)
    narration = speech.narrate(spoken.text, narrator)
    if narration.timings is None:
        raise AlignmentError(
            f"{narration.provider} returned no timing data, and no separate aligner exists yet."
        )
    raw = media.decode_audio(narration.audio_path)
    timed = word_timings(spoken, narration.timings)
    if timed[-1].start > len(raw) / SAMPLE_RATE:
        raise AlignmentError("The narration audio is shorter than its timing data.")
    return narration, finish(media, raw, message, timed, narrator.pauses, narrator.loudness)


def with_authors(message: Message, spoken: list[WordTiming], speech_end: float) -> list[WordTiming]:
    """Every word's timing. Those nobody says are written one by one when their quote ends."""
    timed = {w.index: w for w in spoken}
    last = len(message.pages()) - 1
    for number, page in enumerate(message.pages()):
        silent = [w.index for w in page.words if w.attribution]
        if not silent:
            continue
        ends = speech_end if number == last else timed[silent[0] - 1].end
        step = AUTHOR_STEP if number == last else min(AUTHOR_STEP, AUTHOR_HURRIED / len(silent))
        for i, index in enumerate(silent):
            start = ends + AUTHOR_DELAY + step * i
            timed[index] = WordTiming(index, start, start + step)
    return [timed[w.index] for w in message.words]


def page_turns(
    message: Message, words: list[WordTiming], template: Template
) -> list[tuple[float, float]]:
    """When each page but the last fades into the next."""
    turns = []
    for page in message.pages()[1:]:
        ready = words[page.words[0].index].start - template.animation.lead - CLEAN_PAGE
        turns.append((ready - template.timing.turn, ready))
    return turns


def render_short(
    text: str,
    *,
    template: Template,
    narrator: Narrator,
    speech: SpeechService,
    media: MediaTools,
    output_dir: Path,
    output: Path | None = None,
    show_safe_area: bool = False,
    music: Music | None = None,
) -> RenderResult:
    # Everything that can fail for free happens before narration is paid for.
    message = parse_message(text)
    pages = compute_pages(message, template)
    track = load_music(media, music) if music else None

    log.info("Generating narration")
    narration, voice = narrate_message(message, narrator, speech, media)

    intro, hold = template.timing.intro, template.timing.hold
    speech_end = intro + voice.speech_end
    words = with_authors(message, [w.shifted(intro) for w in voice.words], speech_end)
    turns = page_turns(message, words, template)
    frame_count = math.ceil((max(speech_end, words[-1].end) + hold) * FPS)
    duration = frame_count / FPS
    placed = [word for page in pages for word in page.words]
    reveals = plan_reveals(message, placed, words, template.animation)

    bed = None if track is None else make_bed(media, track, music, voice.lufs, duration)

    now = datetime.now(UTC)
    paid = speech.provider.paid
    output = output or output_dir / f"{now:%Y%m%d-%H%M%S}-{_slug(message.text)}.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)

    log.info("Rendering %d frames (%.1fs)", frame_count, duration)
    frames = film(_scenes(template, pages), reveals, turns, frame_count)
    if show_safe_area:
        frames = (
            draw_safe_area(f, template, _page_at(n, pages, turns)) for n, f in enumerate(frames)
        )
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".render-") as work:
        soundtrack, draft = Path(work) / "sound.wav", Path(work) / "draft.mp4"
        write_soundtrack(
            media, voice.samples, soundtrack, intro, duration, bed.samples if bed else None
        )
        encode(media, frames, soundtrack, draft, comment="My Daily Grace Notes")

        manifest = {
            "version": 2,
            "created_at": now.isoformat(timespec="seconds"),
            "message": message.text,
            "template": template.name,
            "animation": template.animation.mode,
            # Placeholder narration and debug overlays must never reach the channel.
            "publishable": paid and not show_safe_area,
            "narration": {
                "provider": narration.provider,
                "voice_id": narration.voice_id,
                "model": narration.model,
                "billed_characters": narration.billed_characters,
                "from_cache": narration.cached,
                "audio": narration.audio_path.name,
                "loudness_lufs": round(voice.lufs, 1),
                "peak_dbfs": round(voice.peak_db, 1),
                "ends_quietly": voice.ends_quietly,
            },
            "music": {
                "file": music.path.name,
                "start": music.start,
                "loudness_lufs": round(bed.lufs, 1),
                "last_word_peak_dbfs": round(
                    bed.peak_db(intro + voice.words[-1].start, speech_end + 0.05), 1
                ),
            }
            if bed
            else None,
            "timeline": {
                "fps": FPS,
                "intro": intro,
                "speech_end": round(speech_end, 3),
                "hold": hold,
                "duration": round(duration, 3),
            },
            # When each page is still empty, and when it has been completely written.
            "pages": [
                {
                    "font_size": page.font_size,
                    "empty_at": round(empty, 3),
                    "full_at": round(full, 3),
                }
                for page, empty, full in zip(
                    pages,
                    [0.0, *(end for _, end in turns)],
                    [*(begin - 1 / FPS for begin, _ in turns), duration - 0.2],
                    strict=True,
                )
            ],
            "safe_area": list(template.safe_area.box),
            "words": [
                {
                    "text": word.text,
                    "start": round(timing.start, 3),
                    "end": round(timing.end, 3),
                    "spoken": not word.attribution,
                    "page": number,
                    "box": [round(v, 1) for v in page.on_canvas(word)],
                }
                for (number, page, word), timing in zip(
                    ((n, page, word) for n, page in enumerate(pages) for word in page.words),
                    words,
                    strict=True,
                )
            ],
        }
        report = validate_video(media, draft, manifest)
        manifest["validation"] = report.to_dict()
        # A failed render keeps its file for inspection but can never be published.
        manifest["publishable"] = manifest["publishable"] and report.passed
        record = manifest_path(output)
        record.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(draft, output)
    return RenderResult(output, record, report, duration, narration.billed_characters)


def _scenes(template: Template, pages: tuple[Layout, ...]) -> list[Scene]:
    return [Scene(template, page, reflection=i > 0) for i, page in enumerate(pages)]


def _page_at(frame: int, pages: tuple[Layout, ...], turns: list[tuple[float, float]]) -> Layout:
    return pages[sum(frame / FPS >= end for _, end in turns)]


def render_stills(
    text: str, template: Template, *, show_safe_area: bool = False
) -> list[Image.Image]:
    """Each finished page as a picture. Free and quick: no narration, no video."""
    pages = compute_pages(parse_message(text), template)
    frames = [scene.complete() for scene in _scenes(template, pages)]
    if show_safe_area:
        frames = [draw_safe_area(f, template, p) for f, p in zip(frames, pages, strict=True)]
    return [Image.fromarray(frame) for frame in frames]


def validate_video(media: MediaTools, path: Path, manifest: dict | None) -> Report:
    report = Report()
    duration = check_file(media, path, report)
    if duration is not None and manifest is not None:
        check_content(media, path, manifest, duration, report)
    return report


def manifest_path(video: Path) -> Path:
    return video.with_suffix(".json")


def _slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")[:40].strip("-") or "note"
