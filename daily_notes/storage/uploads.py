"""Ledger of YouTube uploads, so that no day is published twice."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from ..errors import YouTubeError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS youtube_uploads (
    day TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    session TEXT NOT NULL,
    size INTEGER NOT NULL,
    video_id TEXT,
    thumbnail INTEGER NOT NULL DEFAULT 0
)"""


@dataclass(frozen=True)
class Upload:
    fingerprint: str  # of the file and its details
    session: str  # where an interrupted upload can continue
    size: int  # of the file, in bytes
    video_id: str | None  # set once YouTube has the whole file
    thumbnail: bool


class UploadLedger:
    def __init__(self, path: Path):
        self._path = path

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._path)
        connection.execute(_SCHEMA)
        return connection

    @contextmanager
    def exclusive(self) -> Iterator[None]:
        """Keeps the timer and a person from uploading the same day at the same moment."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lock = self._path.with_name("youtube-lock.db")
        with closing(sqlite3.connect(lock, timeout=0, isolation_level=None)) as db:
            try:
                db.execute("BEGIN EXCLUSIVE")
            except sqlite3.OperationalError:
                raise YouTubeError("Another upload is running. Try again later.") from None
            yield

    def get(self, day: date) -> Upload | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT fingerprint, session, size, video_id, thumbnail FROM youtube_uploads "
                "WHERE day = ?",
                (str(day),),
            ).fetchone()
        return Upload(*row[:4], bool(row[4])) if row else None

    def start(self, day: date, fingerprint: str, session: str, size: int) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT OR REPLACE INTO youtube_uploads "
                "(day, started_at, fingerprint, session, size) VALUES (?, ?, ?, ?, ?)",
                (str(day), datetime.now(UTC).isoformat(), fingerprint, session, size),
            )

    def finish(self, day: date, video_id: str) -> None:
        self._set(day, "video_id", video_id)

    def thumbnail_set(self, day: date) -> None:
        self._set(day, "thumbnail", 1)

    def _set(self, day: date, column: str, value: str | int) -> None:
        with closing(self._connect()) as db, db:
            db.execute(f"UPDATE youtube_uploads SET {column} = ? WHERE day = ?", (value, str(day)))
