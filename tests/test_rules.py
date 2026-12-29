"""When a version is tested, and when it needs the PC."""

import pytest

from factory.github import Check
from factory.rules import needs_pc, verdict
from tests.fakes import green


@pytest.mark.parametrize(
    ("path", "word"),
    [
        ("mobile/lib/main.dart", "app"),
        ("web_landing/index.html", "website"),
        ("data/food_prices.csv", "library"),
        ("deploy/deploy_server.sh", "deploy"),
        ("database/schema/definitions.py", "database"),
    ],
)
def test_release_needs_the_pc(path, word):
    assert word in needs_pc(["service/chat.py", path])


def test_every_reason_is_given():
    reason = needs_pc(["mobile/a.dart", "data/b.csv"])
    assert "app" in reason and "library" in reason


def test_server_only_release_does_not_need_the_pc():
    files = ["service/chat.py", "tests/test_chat.py", "docs/DEPLOYMENT.md", "database/push.py"]
    assert needs_pc(files) is None


def test_unknown_files_need_the_pc():
    assert needs_pc(None)


def test_a_new_database_version_needs_the_pc():
    files = ["database/migration_manager.py"]
    assert needs_pc(files) is None
    assert needs_pc(files, new_ledger=True) == "the database changed"


def test_all_checks_passed_is_green():
    extra = [Check(50, "Docs", "completed", "skipped"), Check(51, "Info", "completed", "neutral")]
    assert verdict([*green(), *extra]).state == "green"


def test_rerun_replaces_an_older_failure():
    checks = [Check(200, "Lint", "completed", "success"), *green()]
    checks.append(Check(0, "Lint", "completed", "failure"))
    assert verdict(checks).state == "green"


def test_newer_failure_replaces_an_older_pass():
    assert verdict([*green(), Check(200, "Lint", "completed", "failure")]).state == "red"


@pytest.mark.parametrize("missing", ["Lint", "Production Image Smoke Test"])
def test_missing_required_check_is_pending(missing):
    assert verdict([c for c in green() if c.name != missing]).state == "pending"


def test_no_checks_yet_is_pending():
    assert verdict([]).state == "pending"


def test_skipped_required_check_is_not_green():
    checks = [c for c in green() if c.name != "Lint"]
    assert verdict([*checks, Check(9, "Lint", "completed", "skipped")]).state == "pending"


@pytest.mark.parametrize("conclusion", ["cancelled", "action_required", "stale", None])
def test_unclear_result_is_pending_not_red(conclusion):
    assert verdict([*green(), Check(9, "Mobile Tests", "completed", conclusion)]).state == "pending"


def test_failed_names_are_listed():
    checks = [
        *green(),
        Check(200, "Lint", "completed", "failure"),
        Check(201, "Mobile Tests", "completed", "timed_out"),
        Check(202, "Other", "queued", None),
    ]
    assert verdict(checks).state == "red"
    assert [c.name for c in verdict(checks).failed] == ["Lint", "Mobile Tests"]


@pytest.mark.parametrize("name", ["draft / draft", "fix / round1 / write"])
@pytest.mark.parametrize(("status", "result"), [("completed", "failure"), ("queued", None)])
def test_the_factorys_own_runs_say_nothing_about_a_version(name, status, result):
    assert verdict([*green(), Check(300, name, status, result)]).state == "green"
