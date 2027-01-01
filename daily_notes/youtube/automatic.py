"""The daily job: hand approved videos to YouTube early, each with its publish time."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from ..content.calendar import Calendar, Entry
from ..errors import DailyNotesError
from ..storage.uploads import UploadLedger
from .client import Refused, UploadLimit, YouTube
from .publish import Plan, add_thumbnail, due, publish

PER_RUN = 10  # YouTube does not say how many a channel may upload in a day
LOOK_AHEAD = 3  # days that must already be on YouTube after a run


def to_upload(calendar: Calendar, ledger: UploadLedger, now: datetime) -> list[Entry]:
    """Approved days still to come. A day that has passed is skipped, never published late."""
    return [
        entry
        for entry in sorted(calendar.entries, key=lambda e: e.date)
        if entry.approval == "approved"
        and due(entry, calendar) > now
        and not ((known := ledger.get(entry.date)) and known.video_id)
    ]


def run(
    calendar: Calendar,
    ledger: UploadLedger,
    plan: Callable[[Entry], Plan],
    connect: Callable[[], YouTube],
    say: Callable[[str], None],
    *,
    now: datetime | None = None,
) -> list[str]:
    """Returns what needs the owner's attention; empty when all is well."""
    now = now or datetime.now(UTC)
    problems: list[str] = []
    waiting = to_upload(calendar, ledger, now)
    try:
        youtube = connect() if waiting else None
    except DailyNotesError as error:
        return [str(error), *not_ready(calendar, ledger, now)]

    for entry in waiting[:PER_RUN]:
        try:
            planned = plan(entry)
        except DailyNotesError as error:
            problems.append(f"{entry.date}: {error}")
            continue
        if "publishAt" not in planned.body["status"]:
            continue  # its time passed during this run
        try:
            video = publish(planned, youtube, ledger)
        except UploadLimit as error:
            say(f"{error} The rest follows then.")
            break
        except DailyNotesError as error:
            problems.append(f"{entry.date}: {error}")
            break
        say(f"{entry.date}: https://youtube.com/shorts/{video['id']}  {planned.when}")

    _thumbnails(calendar.entries, ledger, plan, youtube, connect, say)
    return problems + not_ready(calendar, ledger, now)


def _thumbnails(
    entries: Iterable[Entry],
    ledger: UploadLedger,
    plan: Callable[[Entry], Plan],
    youtube: YouTube | None,
    connect: Callable[[], YouTube],
    say: Callable[[str], None],
) -> None:
    """Nice to have, so nothing here counts as a failure. Tomorrow tries again."""
    for entry in entries:
        known = ledger.get(entry.date)
        if not known or not known.video_id or known.thumbnail:
            continue
        try:
            youtube = youtube or connect()
            add_thumbnail(plan(entry), known.video_id, youtube, ledger)
            say(f"{entry.date}: thumbnail added")
        except Refused as error:
            say(f"Thumbnails: {error} See https://www.youtube.com/verify")
            return
        except DailyNotesError as error:
            say(f"{entry.date}: no thumbnail yet. {error}")
            if youtube is None:
                return


def not_ready(calendar: Calendar, ledger: UploadLedger, now: datetime) -> list[str]:
    """The next days that YouTube does not have, and why. Rejected days are meant to be empty."""
    entries = {entry.date: entry for entry in calendar.entries}
    today = now.astimezone(ZoneInfo(calendar.timezone)).date()
    found = []
    for day in (today + timedelta(n) for n in range(LOOK_AHEAD + 1)):
        entry = entries.get(day)
        if entry is None:
            found.append(f"{day}: the calendar has no entry.")
        elif entry.approval != "rejected" and due(entry, calendar) > now:
            known = ledger.get(day)
            if not known or not known.video_id:
                why = "waits for your approval" if entry.approval == "pending" else "not uploaded"
                found.append(f"{day}: {why}.")
    return found
