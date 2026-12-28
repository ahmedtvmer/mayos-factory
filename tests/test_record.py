"""When a kind of problem may skip Approve, and what the summary says."""

from datetime import UTC, date, datetime

import pytest

from factory.record import NEEDED, Record
from factory.state import State

NOW = datetime(2026, 12, 28, 9, tzinfo=UTC)


@pytest.fixture
def state(tmp_path):
    return State(tmp_path / "factory.db")


@pytest.fixture
def record(state):
    return Record(state, lambda: NOW)


def good(record, count, start=0):
    for run in range(start, start + count):
        record.result("error-1", run, good=True)


def test_auto_needs_ten_good_fixes_in_a_row(record):
    good(record, NEEDED - 1)
    assert "9 of 10" in record.switch("error", True).text and not record.auto("error-2")
    good(record, 1, start=50)
    assert not record.auto("error-2")  # never by itself
    assert record.switch("error", True).text.startswith("On")
    assert record.auto("error-2") and not record.auto("test-2")
    record.switch("error", False)
    assert not record.auto("error-2")


def test_a_rollback_replaces_the_good_result_and_ends_auto(record):
    good(record, NEEDED)
    record.switch("error", True)
    assert record.result("error-1", NEEDED - 1, good=False) is True
    assert not record.auto("error-1") and record.in_a_row("error") == 0
    good(record, NEEDED - 1, start=50)
    assert record.switch("error", True).text.startswith("Not yet")


def test_an_old_rollback_leaves_only_the_newer_fixes(record):
    good(record, NEEDED)
    record.result("error-1", 3, good=False)
    assert record.in_a_row("error") == NEEDED - 4


def test_no_summary_before_the_morning(state):
    assert Record(state, lambda: NOW.replace(hour=6)).due(5, 3) is None


@pytest.mark.parametrize(
    ("ends", "words"),
    [
        (date(2027, 12, 28), None),
        (date(2027, 1, 11), "in 14 days"),
        (date(2026, 12, 29), "in 1 day."),
        (date(2026, 12, 1), "now"),
    ],
)
def test_the_summary_warns_before_claudes_key_ends(state, ends, words):
    text = Record(state, lambda: NOW, ends).text(5, 3)
    assert (words in text) if words else ("key" not in text)


def test_a_summary_leaves_a_second_copy_of_the_state(state, record, tmp_path):
    state.set("kept", "yes")
    record.said(record.due(5, 3))
    assert State(tmp_path / "factory.backup.db").get("kept") == "yes"
