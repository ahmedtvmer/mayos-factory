"""Deploy, Confirm and the result. Only one deploy at a time, and only after two taps."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from factory.deploy_queue import DeployQueue
from factory.github import Unavailable
from factory.messages import Message
from factory.state import State
from factory.watch import Watch

CONFIRM_WITHIN = timedelta(minutes=10)
RESULT_WITHIN = timedelta(minutes=45)

_ALREADY = "A deploy is already running. I'll post the result here."


@dataclass(frozen=True)
class Reply:
    text: str
    buttons: Literal["none", "confirm"] = "none"


class Deploys:
    def __init__(
        self, watch: Watch, queue: DeployQueue, state: State, now: Callable[[], datetime]
    ) -> None:
        self._watch = watch
        self._queue = queue
        self._state = state
        self._now = now
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._state.get("running") is not None

    async def ask(self, sha: str) -> Reply:
        async with self._lock:
            if self.running:
                return Reply(_ALREADY)
            self._state.set("asked", f"{sha} {self._now().isoformat()}")
            return Reply(f"Deploy `{sha[:8]}` to production?", "confirm")

    def cancel(self, sha: str) -> Reply:
        self._state.clear("asked")
        return Reply(f"Cancelled. `{sha[:8]}` was not deployed.")

    async def confirm(self, sha: str) -> Reply:
        async with self._lock:
            if self.running:
                return Reply(_ALREADY)
            asked_sha, _, asked_at = (self._state.get("asked") or "").partition(" ")
            self._state.clear("asked")
            if asked_sha != sha:
                return Reply("Press Deploy first.")
            if self._now() - datetime.fromisoformat(asked_at) > CONFIRM_WITHIN:
                return Reply("That took too long, so nothing was deployed. Press Deploy again.")
            try:
                refusal = await self._watch.refusal(sha)
            except Unavailable as error:
                return Reply(f"{error} Nothing was deployed. Please try again.")
            if refusal:
                return Reply(f"Nothing was deployed. {refusal}")
            try:
                request_id = self._queue.request(sha)
            except OSError:
                return Reply("I could not reach the server's deploy queue. Nothing was deployed.")
            self._state.set("running", f"{request_id} {sha} {self._now().isoformat()}")
            return Reply(f"Deploy of `{sha[:8]}` started. I'll post the result here.")

    async def tick(self) -> list[Message]:
        """The result, once there is one. Call ``said`` after posting it."""
        running = self._state.get("running")
        if running is None:
            return []
        request_id, sha, started = running.split(" ")
        text = await self._result_text(request_id, sha)
        if text is None and self._now() - datetime.fromisoformat(started) > RESULT_WITHIN:
            self._queue.withdraw(request_id)
            text = (
                f"No clear result for `{sha[:8]}` after 45 minutes. "
                "Check production before trying again."
            )
        return [Message("deploys", text)] if text else []

    def said(self, message: Message) -> None:
        self._state.clear("running")

    async def _result_text(self, request_id: str, sha: str) -> str | None:
        outcome = self._queue.result(request_id)
        if outcome is None:
            return None
        short = f"`{sha[:8]}`"
        if outcome == "ready":
            try:
                live = await self._watch.production_runs(sha)
            except Unavailable:
                return None
            if live:
                return f"Done. Production runs {short}."
            return f"The server says {short} is ready, but production still shows another version."
        if outcome == "rolled back":
            return f"{short} did not start well, so production went back to the version before."
        if outcome.startswith("refused: "):
            return f"{short} was not deployed: {outcome.removeprefix('refused: ')}."
        return f"I can't read the result for {short}. Check production before trying again."
