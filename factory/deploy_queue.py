"""The file queue MAYOS's server already has. The bot only drops a request and reads the outcome."""

from __future__ import annotations

import os
import re
import secrets
from pathlib import Path

_COMMIT = re.compile(r"[0-9a-f]{40}")


class DeployQueue:
    def __init__(self, root: Path) -> None:
        self._requests = root / "requests"
        self._results = root / "results"

    def request(self, sha: str) -> str:
        if not _COMMIT.fullmatch(sha):
            raise ValueError("A deploy needs a full commit id.")
        request_id = f"factory-{secrets.token_hex(8)}"
        # Renamed into place, so the server never reads half a file.
        draft = self._requests / f"{request_id}.tmp"
        draft.write_bytes(f"{request_id}\n{sha}\n".encode())
        draft.chmod(0o644)
        os.replace(draft, self._requests / f"{request_id}.request")
        return request_id

    def withdraw(self, request_id: str) -> None:
        """Take back a request nobody picked up, so it can't start hours later."""
        (self._requests / f"{request_id}.request").unlink(missing_ok=True)

    def result(self, request_id: str) -> str | None:
        """The outcome line only: the output below it is never posted."""
        try:
            text = (self._results / f"{request_id}.result").read_text(errors="replace")
        except FileNotFoundError:
            return None
        found = re.search(r"^outcome: (.+)$", text, re.MULTILINE)
        return found.group(1).strip() if found else "unknown"
