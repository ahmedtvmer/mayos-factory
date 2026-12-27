"""The bot makes its drafts webhook once and never shows its address."""

import httpx
import pytest

from factory import make_webhook


@pytest.mark.parametrize(
    ("existing", "made"),
    [
        ([], 1),
        ([{"id": "8", "application_id": "someone", "token": "x"}], 1),
        ([{"id": "9", "application_id": "me", "token": "secret"}], 0),
    ],
)
def test_it_reuses_only_its_own(existing, made):
    posts = []

    def answer(request):
        if request.method == "POST":
            posts.append(request)
            return httpx.Response(200, json={"id": "9", "token": "secret"})
        return httpx.Response(200, json={"id": "me"} if "@me" in request.url.path else existing)

    transport = httpx.MockTransport(answer)
    with httpx.Client(base_url=make_webhook.API, transport=transport) as client:
        assert make_webhook.address(client, "2").endswith("/webhooks/9/secret")
    assert len(posts) == made


def test_it_refuses_to_print_to_a_screen(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    assert make_webhook.main() == 1
    assert capsys.readouterr().out == ""
