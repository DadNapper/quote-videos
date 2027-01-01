"""One calendar day's finished video, from its checks to its place on the channel."""

from __future__ import annotations

import hashlib
import io
import json
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field, ValidationError

from ..config import ROOT, Strict, describe_validation, load_yaml
from ..content.calendar import Calendar, Entry, youtube_description, youtube_tags, youtube_title
from ..errors import ConfigError, YouTubeError
from ..media import MediaTools
from ..pipeline import manifest_path, render_stills, validate_video
from ..storage.uploads import UploadLedger
from ..templates import load_template
from .client import SessionExpired, YouTube

PROCESSING_SECONDS = 600


class YouTubeOptions(Strict):
    category_id: str = Field("22", pattern=r"^\d+$")
    language: str = "en"
    made_for_kids: bool
    ai_disclosure: bool


def load_youtube_options(path: Path | None = None) -> YouTubeOptions:
    path = path or ROOT / "config" / "youtube.yaml"
    try:
        return YouTubeOptions.model_validate(load_yaml(path))
    except ValidationError as error:
        raise ConfigError(describe_validation(path.name, error)) from None


@dataclass(frozen=True)
class Plan:
    entry: Entry
    video: Path
    body: dict[str, Any]  # what YouTube is told
    when: str  # the same, for people
    thumbnail: bytes

    @property
    def fingerprint(self) -> str:
        details = json.dumps(self.body, sort_keys=True).encode()
        return hashlib.sha256(self.video.read_bytes() + details).hexdigest()


def make_plan(
    entry: Entry,
    calendar: Calendar,
    options: YouTubeOptions,
    media: MediaTools,
    video: Path,
    *,
    private: bool = False,
    now: datetime | None = None,
) -> Plan:
    """Refuses a video that must not be published, or that no longer matches the calendar."""
    if entry.approval == "rejected":
        raise YouTubeError(f"The entry for {entry.date} is marked as rejected.")
    if entry.sourced and not entry.verified:
        raise YouTubeError(f"The quotation for {entry.date} has not been verified.")
    again = f"Run `daily-notes calendar render {entry.date}`."
    try:
        manifest = json.loads(manifest_path(video).read_text("utf-8"))
    except (OSError, ValueError):
        raise YouTubeError(f"There is no finished video at {video}. {again}") from None
    if not video.is_file():
        raise YouTubeError(f"There is no finished video at {video}. {again}")
    if not manifest.get("publishable"):
        raise YouTubeError(f"{video.name} has placeholder sound or failed its checks. {again}")
    if manifest["message"] != entry.message:
        raise YouTubeError(f"The calendar text has changed since {video.name} was made. {again}")
    report = validate_video(media, video, manifest)
    if not report.passed:
        raise YouTubeError(f"{video.name} failed its checks. {'; '.join(report.failures)}")

    due = datetime.fromisoformat(f"{entry.date}T{calendar.publish_time}")
    due = due.replace(tzinfo=ZoneInfo(calendar.timezone))
    status: dict[str, Any] = {
        "privacyStatus": "private",
        "selfDeclaredMadeForKids": options.made_for_kids,
        "containsSyntheticMedia": options.ai_disclosure,
    }
    if private:
        when = "PRIVATE: only you can see it, until you change that in YouTube Studio"
    elif due > (now or datetime.now(UTC)):
        status["publishAt"] = due.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        when = f"SCHEDULED: YouTube makes it public on {due:%A %B} {due.day} at {due:%H:%M %Z}"
    else:
        status["privacyStatus"] = "public"
        when = "PUBLIC: everyone can see it as soon as it is uploaded"

    body = {
        "snippet": {
            "title": youtube_title(entry),
            "description": youtube_description(entry, calendar),
            "tags": youtube_tags(entry),
            "categoryId": options.category_id,
            "defaultLanguage": options.language,
            "defaultAudioLanguage": options.language,
        },
        "status": status,
    }
    return Plan(entry, video, body, when, _thumbnail(entry, manifest["template"]))


def _thumbnail(entry: Entry, template: str) -> bytes:
    """The first page, fully written. The video itself opens on an empty note."""
    picture = io.BytesIO()
    page = render_stills(entry.message, load_template(template))[0]
    page.convert("RGB").save(picture, "JPEG", quality=92)
    return picture.getvalue()


def publish(
    plan: Plan, youtube: YouTube, ledger: UploadLedger, *, again: bool = False
) -> dict[str, Any]:
    """Upload once. An interrupted upload is continued, never repeated blindly."""
    day, size = plan.entry.date, plan.video.stat().st_size
    earlier = None if again else ledger.get(day)
    try:
        if earlier and earlier.fingerprint != plan.fingerprint:
            # Begun with another file or other details. It may have finished all the same.
            done = youtube.unfinished(earlier.session, earlier.size)
            if done:
                ledger.finish(day, done["id"])
                return done
            earlier = None
        if earlier:
            session = earlier.session
        else:
            session = youtube.start_upload(size, plan.body)
            ledger.start(day, plan.fingerprint, session, size)
        video = youtube.send_file(session, plan.video)
    except SessionExpired:
        raise YouTubeError(
            "An earlier upload of this day was interrupted, and YouTube no longer says whether it "
            "finished. Look in YouTube Studio. If the video is not there, run this again with "
            "--again."
        ) from None
    ledger.finish(day, video["id"])
    return video


def as_planned(plan: Plan, video: dict[str, Any]) -> bool:
    """Whether YouTube kept the visibility it was given. Channel settings can change it."""
    wanted, got = plan.body["status"], video.get("status", {})
    times = [datetime.fromisoformat(s["publishAt"]) for s in (wanted, got) if s.get("publishAt")]
    same_time = not times or (len(times) == 2 and times[0] == times[1])
    return same_time and wanted["privacyStatus"] == got.get("privacyStatus")


def add_thumbnail(
    plan: Plan,
    video_id: str,
    youtube: YouTube,
    ledger: UploadLedger,
    *,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """YouTube ignores a Short's thumbnail until it has processed the video."""
    for _ in range(PROCESSING_SECONDS // 10):
        state = youtube.processing(video_id)
        if state == "succeeded":
            youtube.set_thumbnail(video_id, plan.thumbnail)
            ledger.thumbnail_set(plan.entry.date)
            return
        if state != "processing":
            raise YouTubeError("YouTube could not process the video. Look in YouTube Studio.")
        sleep(10)
    raise YouTubeError("YouTube is still processing the video.")
