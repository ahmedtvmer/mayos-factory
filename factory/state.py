"""What the bot must remember over a restart: small text values in SQLite."""

from __future__ import annotations

import sqlite3
from pathlib import Path


class State:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._db = sqlite3.connect(path, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT)")

    def get(self, key: str) -> str | None:
        row = self._db.execute("SELECT value FROM state WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    def set(self, key: str, value: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO state VALUES (?, ?)", (key, value))

    def starting_with(self, prefix: str) -> list[tuple[str, str]]:
        rows = self._db.execute("SELECT key, value FROM state ORDER BY key")
        return [(key, value) for key, value in rows if key.startswith(prefix)]

    def backup(self) -> None:
        """Keep one second copy beside the file, in case the file breaks."""
        copy = sqlite3.connect(self._path.with_suffix(".backup.db"))
        try:
            self._db.backup(copy)
        finally:
            copy.close()

    def clear(self, key: str) -> None:
        self._db.execute("DELETE FROM state WHERE key = ?", (key,))
