"""The files MAYOS's own deploy queue reads and writes."""

import re

import pytest

from factory.deploy_queue import DeployQueue

SHA = "a" * 40


@pytest.fixture
def queue(tmp_path):
    (tmp_path / "requests").mkdir()
    (tmp_path / "results").mkdir()
    return DeployQueue(tmp_path)


def test_request_file_is_what_the_runner_reads(queue, tmp_path):
    rid = queue.request(SHA)
    # Bytes, not text: a Windows line ending would make the runner refuse it.
    assert (tmp_path / "requests" / f"{rid}.request").read_bytes() == f"{rid}\n{SHA}\n".encode()
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,64}", rid)
    assert [p.suffix for p in (tmp_path / "requests").iterdir()] == [".request"]


def test_every_request_has_its_own_id(queue):
    assert queue.request(SHA) != queue.request(SHA)


@pytest.mark.parametrize("sha", ["", "a" * 39, "a" * 41, "A" * 40, "g" * 40, "a" * 40 + "\n"])
def test_short_or_strange_commit_is_refused(queue, tmp_path, sha):
    with pytest.raises(ValueError):
        queue.request(sha)
    assert list((tmp_path / "requests").iterdir()) == []


def write(tmp_path, rid, outcome):
    text = f"request_id: {rid}\ncommit: {SHA}\noutcome: {outcome}\noutput_tail:\nprivate line\n"
    (tmp_path / "results" / f"{rid}.result").write_text(text)


@pytest.mark.parametrize("outcome", ["ready", "rolled back", "refused: another is running"])
def test_outcome_is_read_without_the_output(queue, tmp_path, outcome):
    write(tmp_path, "r1", outcome)
    assert queue.result("r1") == outcome


def test_no_result_yet(queue):
    assert queue.result("r1") is None


def test_unreadable_result_is_unknown(queue, tmp_path):
    (tmp_path / "results" / "r1.result").write_text("half")
    assert queue.result("r1") == "unknown"
