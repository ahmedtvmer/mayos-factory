"""Reading MAYOS's public repository."""

import httpx
import pytest

from factory.github import Check, GitHub, Unavailable

M, A, B, ROOT = "1" * 40, "2" * 40, "3" * 40, "4" * 40


def github(reply) -> GitHub:
    def answer(request: httpx.Request) -> httpx.Response:
        if reply == "timeout":
            raise httpx.ConnectTimeout("secret detail", request=request)
        if isinstance(reply, int):
            return httpx.Response(reply, text="private page")
        if reply == "not json":
            return httpx.Response(200, text="<html>")
        return httpx.Response(200, json=reply)

    return GitHub(httpx.AsyncClient(transport=httpx.MockTransport(answer)), "owner/repo")


def commit(sha, *parents, title="Title"):
    return {
        "sha": sha,
        "parents": [{"sha": p} for p in parents],
        "commit": {"message": f"{title}\n\nBody"},
    }


async def test_master_commits_follow_first_parents_only():
    # M merges branch commit B into A: B was never master.
    gh = github([commit(M, A, B, title="Merge"), commit(B, ROOT), commit(A, ROOT)])
    commits = await gh.master_commits()
    assert [(c.sha, c.title) for c in commits] == [(M, "Merge"), (A, "Title")]


async def test_checks_are_read():
    run = {"id": 7, "name": "Lint", "status": "completed", "conclusion": "success"}
    checks = await github({"total_count": 1, "check_runs": [run]}).checks(M)
    assert checks == [Check(7, "Lint", "completed", "success")]


async def test_a_cut_off_list_of_checks_is_not_trusted():
    with pytest.raises(Unavailable):
        await github({"total_count": 150, "check_runs": []}).checks(M)


async def test_changed_files_include_the_old_name_of_a_moved_file():
    files = [{"filename": "a.py"}, {"filename": "b.py", "previous_filename": "mobile/b.py"}]
    changed = await github({"status": "ahead", "files": files}).changed_files(A, M)
    assert changed == ["a.py", "b.py", "mobile/b.py"]


@pytest.mark.parametrize(
    ("line", "version"),
    [
        ("CURRENT_LEDGER_SCHEMA_VERSION: int = 87", 87),
        ("CURRENT_LEDGER_SCHEMA_VERSION = 88", 88),
        ("    target: int = CURRENT_LEDGER_SCHEMA_VERSION", None),
    ],
)
async def test_the_database_version_is_read_from_its_line(line, version):
    asked = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, text=f"import json\n\n{line}\n\nOTHER = 5\n")

    gh = GitHub(httpx.AsyncClient(transport=httpx.MockTransport(answer)), "o/r")
    assert await gh.ledger_version("abc1234") == version
    base = "https://raw.githubusercontent.com/o/r/abc1234"
    assert asked == [f"{base}/database/migration_manager.py"]


async def test_three_hundred_files_is_unknown():
    files = [{"filename": f"{i}.py"} for i in range(300)]
    assert await github({"status": "ahead", "files": files}).changed_files(A, M) is None


@pytest.mark.parametrize("status", ["behind", "diverged", "identical"])
async def test_files_are_unknown_when_master_is_not_ahead(status):
    assert await github({"status": status, "files": []}).changed_files(M, A) is None


@pytest.mark.parametrize(
    "reply", [500, 403, 404, "timeout", "not json", {"message": "no"}, [], [1]]
)
async def test_trouble_is_unavailable_and_repeats_nothing(reply):
    with pytest.raises(Unavailable) as error:
        await github(reply).master_commits()
    assert "private" not in str(error.value) and "secret" not in str(error.value)


async def test_first_failure_is_read_from_the_checks_notes():
    notes = [
        {"title": "", "message": "Process completed with exit code 1."},
        {"title": "First failing test", "message": "tests/test_a.py::test_one"},
    ]
    assert await github(notes).first_failure(7) == "tests/test_a.py::test_one"
    assert await github(notes[:1]).first_failure(7) is None


async def test_unclear_notes_are_unavailable():
    with pytest.raises(Unavailable):
        await github({"message": "no"}).first_failure(7)
