"""An agent cannot file a card already waiting on a person; the board refuses device APIs."""

from __future__ import annotations

from conftest import API


def test_an_agent_cannot_file_a_card_waiting_on_a_person(client, alex, todo, make_account):
    me = client.get(f"{API}/me", headers=alex).json()
    me_id = me.get("id") or me["account"]["id"]
    _, agent = make_account("my-agent")
    r = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "T", "waiting_on_account_id": me_id},
        headers=agent,
    )
    assert r.status_code == 422 and "cannot set a card waiting on a person" in r.text
    # A person may.
    r = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "T", "waiting_on_account_id": me_id},
        headers=alex,
    )
    assert r.status_code == 201


def test_mail_never_sends_the_login_without_encryption(monkeypatch):
    import smtplib

    from slate import mailer
    from slate.settings import settings

    logged_in: list = []

    class Plain:
        def __init__(self, *a, **k) -> None: ...
        def __enter__(self):
            return self

        def __exit__(self, *a) -> None: ...
        def ehlo(self) -> None: ...
        def has_extn(self, name: str) -> bool:
            return False

        def login(self, user, password) -> None:
            logged_in.append(user)

        def send_message(self, msg) -> None: ...

    monkeypatch.setattr(smtplib, "SMTP", Plain)
    for key, value in {
        "smtp_host": "mail.example.com",
        "smtp_port": 587,
        "smtp_user": "alex",
        "smtp_password": "pw",
        "smtp_from": "slate@example.com",
    }.items():
        monkeypatch.setattr(settings, key, value)
    error = mailer.send("alex@example.com", "Hi", "text")
    assert error and "no encryption" in error
    assert logged_in == []
