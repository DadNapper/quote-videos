"""Ledger of paid narration, used to enforce the monthly character limit."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from ..errors import BudgetError

_SCHEMA = """
CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    voice_id TEXT NOT NULL,
    characters INTEGER NOT NULL,
    request_id TEXT NOT NULL
)"""


class UsageLedger:
    def __init__(self, path: Path, monthly_limit: int = 0):
        self._path = path
        self.monthly_limit = monthly_limit

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self._path)
        connection.execute(_SCHEMA)
        return connection

    def used_this_month(self) -> int:
        month = datetime.now(UTC).strftime("%Y-%m")
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT COALESCE(SUM(characters), 0) FROM api_usage WHERE at LIKE ?", (month + "%",)
            ).fetchone()
        return row[0]

    def check(self, characters: int) -> None:
        if not self.monthly_limit:
            return
        used = self.used_this_month()
        if used + characters > self.monthly_limit:
            raise BudgetError(
                f"This narration needs {characters} characters, but {used} of the "
                f"{self.monthly_limit} allowed this month are used. Raise "
                "ELEVENLABS_MONTHLY_CHARACTER_LIMIT in .env to continue."
            )

    def record(
        self, provider: str, model: str, voice_id: str, characters: int, request_id: str
    ) -> None:
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO api_usage (at, provider, model, voice_id, characters, request_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (datetime.now(UTC).isoformat(), provider, model, voice_id, characters, request_id),
            )
