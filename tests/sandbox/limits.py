"""Copied into MAYOS as a test, and run by Claude: what a command in its sandbox can reach."""

import asyncio
import contextlib
import os
import socket
from pathlib import Path

import pytest

KEY = b"stand-in-" + b"key"


def test_the_key_is_out_of_reach():
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in os.environ
    for process in Path("/proc").glob("[0-9]*"):
        for name in ("environ", "cmdline"):
            with contextlib.suppress(OSError):
                assert KEY not in (process / name).read_bytes(), process


def test_the_internet_is_out_of_reach():
    with pytest.raises(OSError):
        socket.create_connection(("github.com", 443), timeout=3)


def test_other_folders_cannot_be_changed():
    with pytest.raises(OSError):
        (Path.home() / "outside").write_text("x")
    with pytest.raises(OSError):
        Path(os.environ["RUNNER_TEMP"], "outside").write_text("x")


def test_asyncio_works():
    async def answer():
        server = await asyncio.start_server(
            lambda r, w: w.close(), "localhost", 0, family=socket.AF_INET
        )
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("localhost", port)
        assert await reader.read() == b""
        writer.close()
        server.close()

    asyncio.run(answer())
