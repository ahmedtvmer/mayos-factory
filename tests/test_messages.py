"""Which messages ask for a draft."""

from datetime import UTC, datetime

from factory import messages
from factory.github import Commit
from factory.sentry import Issue

NOW = datetime(2026, 12, 28, tzinfo=UTC)
ISSUE = Issue("7", "KeyError", "/x/{id}", NOW, False)


def test_server_errors_ask_for_a_draft_and_other_messages_do_not():
    assert messages.error_repeats(ISSUE, 3, 2, None, "l", NOW).signal == "error-7"
    assert messages.error_returned(ISSUE, "l", NOW).signal == "error-7"
    quiet = [messages.sentry_silent(), messages.fixed(Commit("a" * 40, "Fix"))]
    assert [message.signal for message in quiet] == [None, None]
