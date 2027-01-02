"""Signing in: whose link opens which account, when a way in closes, and how often one may try."""

from __future__ import annotations

import json
import time
from datetime import timedelta
from types import SimpleNamespace

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import API, PUBLIC_TEST_ADDRESS, raw_write
from slate import mailer
from slate.app import create_app
from slate.db import SessionLocal
from slate.models import Account, MagicLink, Token, utcnow
from slate.service import human_auth
from slate.settings import settings

BROWSER = {"X-Slate-Client": "browser"}
PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def _fresh_limits(monkeypatch):
    from slate.api import auth_human, collaboration, reminders

    for limiter in (
        auth_human.login_attempts,
        auth_human.login_failures,
        auth_human.known_login_failures,
        auth_human.magic_attempts,
        auth_human.oidc_attempts,
        auth_human.password_attempts,
        collaboration.attempts,
        reminders.mail_attempts,
    ):
        limiter.clients.clear()
    auth_human.signed_in_from.clear()


@pytest.fixture
def outbox(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    def send(to, _subject, body, _html=None, **_kw):
        sent.append((to, body))

    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(settings, "public_url", "https://slate.example.com")
    monkeypatch.setattr(mailer, "send", send)
    return sent


def _browser() -> TestClient:
    return TestClient(create_app(), headers=BROWSER)


def _invite(client, headers, handle="alex-member", role="member", **body) -> dict:
    r = client.post(
        f"{API}/invitations",
        json={"handle": handle, "display_name": handle.title(), "role": role, **body},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


def _accept(invitation: dict, **body) -> TestClient:
    browser = _browser()
    r = browser.post(f"{API}/invitations/accept", json={"secret": invitation["secret"], **body})
    assert r.status_code == 200, r.text
    return browser


def _ask_link(client, email: str) -> None:
    r = client.post(f"{API}/auth/magic-link", json={"email": email}, headers=BROWSER)
    assert r.status_code == 202, r.text


def _secret(mail: tuple[str, str]) -> str:
    return mail[1].split("/#/magic/")[1].splitlines()[0].strip()


def _open(secret: str) -> int:
    return _browser().post(f"{API}/auth/magic-link/verify", json={"token": secret}).status_code


# --- Emailed sign-in links ------------------------------------------------------------------


def test_a_link_opens_only_the_address_it_was_sent_to(client, alex, outbox):
    client.put(f"{API}/auth/email", json={"email": "old@example.com"}, headers=alex)
    _ask_link(client, "old@example.com")
    client.put(f"{API}/auth/email", json={"email": "new@example.com"}, headers=alex)
    assert _open(_secret(outbox[0])) == 410
    with SessionLocal() as s:
        account = s.scalar(select(Account).where(Account.handle == "alex"))
        assert (account.email, account.email_verified) == ("new@example.com", False)


def test_one_mailbox_gets_a_link_a_minute_and_five_an_hour(client, alex, outbox, monkeypatch):
    client.put(f"{API}/auth/email", json={"email": "alex@example.com"}, headers=alex)
    _ask_link(client, "alex@example.com")
    _ask_link(client, "alex@example.com")
    assert len(outbox) == 1
    start = utcnow()
    for minute in range(2, 14, 2):
        later = start + timedelta(minutes=minute)
        monkeypatch.setattr(human_auth, "utcnow", lambda later=later: later)
        monkeypatch.setattr("slate.models.utcnow", lambda later=later: later)
        with SessionLocal() as s:
            human_auth.request_magic_link(s, email="alex@example.com")
    with SessionLocal() as s:
        assert len(s.scalars(select(MagicLink)).all()) == 5


def test_a_cancelled_invitation_leaves_no_way_in_by_email(client, alex, outbox):
    invitation = _invite(client, alex, email="member@example.com")
    _ask_link(client, "member@example.com")
    assert len(outbox) == 1  # while it stands, the address it was sent to may sign in
    client.delete(f"{API}/invitations/{invitation['id']}", headers=alex)
    assert _open(_secret(outbox[0])) == 410
    with SessionLocal() as s:
        for row in s.scalars(select(MagicLink)):
            assert row.used_at is None
        assert human_auth.request_magic_link(s, email="member@example.com") is None


def test_inviting_someone_who_joined_does_not_give_them_an_address(client, alex, outbox):
    _accept(_invite(client, alex))
    again = _invite(client, alex, email="someone.else@example.com")
    assert again["email"] == "someone.else@example.com"
    _ask_link(client, "someone.else@example.com")
    assert outbox == []


# --- A provider's identity ------------------------------------------------------------------


@pytest.fixture
def provider(monkeypatch):
    """A made-up identity provider; `who` is the identity it presents next."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    jwk.update(kid="k1", use="sig", alg="RS256")
    issuer = "https://accounts.example.com"
    who = SimpleNamespace(sub="first", email="alex@example.com", nonce="")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks",
                },
            )
        if path == "/jwks":
            return httpx.Response(200, json={"keys": [jwk]})
        now = int(time.time())
        claims = {
            "iss": issuer,
            "aud": "slate",
            "sub": who.sub,
            "email": who.email,
            "email_verified": True,
            "nonce": who.nonce,
            "iat": now,
            "exp": now + 300,
        }
        token = jwt.encode(claims, key, algorithm="RS256", headers={"kid": "k1"})
        return httpx.Response(200, json={"id_token": token, "access_token": "x"})

    monkeypatch.setattr(settings, "oidc_issuer", issuer)
    monkeypatch.setattr(settings, "oidc_client_id", "slate")
    monkeypatch.setattr(human_auth, "oidc_transport", httpx.MockTransport(handler))
    human_auth._oidc_discovery_cache.clear()
    human_auth._oidc_states.clear()
    return who


def _sso(who) -> int:
    browser = _browser()
    state = browser.get(f"{API}/auth/oidc/start").json()["state"]
    who.nonce = human_auth._oidc_states[state]["nonce"]
    return browser.get(
        f"{API}/auth/oidc/callback", params={"code": "c", "state": state}, follow_redirects=False
    ).status_code


def test_the_next_holder_of_an_address_does_not_inherit_the_account(client, provider):
    client.post(
        f"{API}/bootstrap",
        json={"handle": "alex", "display_name": "Alex", "email": "alex@example.com"},
    )
    assert _sso(provider) == 302
    provider.sub = "second"
    assert _sso(provider) == 403
    provider.sub = "first"
    assert _sso(provider) == 302


def test_starting_sign_on_is_limited_per_address(client, provider):
    codes = [client.get(f"{API}/auth/oidc/start").status_code for _ in range(12)]
    assert codes[0] == 200 and codes[-1] == 429


# --- Closing the other ways in --------------------------------------------------------------


def _sessions(handle: str) -> list[Token]:
    with SessionLocal() as s:
        return list(
            s.scalars(
                select(Token)
                .join(Account, Account.id == Token.account_id)
                .where(Account.handle == handle, Token.browser_session.is_(True))
                .order_by(Token.created_at)
            )
        )


def _expire(token_id: str) -> None:
    raw_write(
        "UPDATE tokens SET expires_at = '2026-01-01T00:00:00.000000Z' WHERE id = :id",
        {"id": token_id},
    )


def test_a_new_password_closes_every_other_way_in(client, alex, outbox):
    first = _invite(client, alex, email="member@example.com")
    spare = client.post(f"{API}/invitations/{first['id']}/reissue", headers=alex).json()
    old = _accept(first)
    _expire(_sessions("alex-member")[0].id)
    _ask_link(client, "member@example.com")
    phone = _browser()
    r = phone.post(f"{API}/auth/magic-link/verify", json={"token": _secret(outbox[0])})
    assert r.status_code == 200
    r = phone.put(f"{API}/auth/password", json={"new_password": PASSWORD})
    assert r.status_code == 204, r.text
    assert phone.get(f"{API}/me").status_code == 200
    assert old.get(f"{API}/me").status_code == 401
    rows = _sessions("alex-member")
    assert rows[0].revoked_at is not None  # expired, and never to be extended again
    assert client.post(
        f"{API}/invitations/accept", json={"secret": spare["secret"]}, headers=BROWSER
    ).status_code == (410)
    revived = client.post(f"{API}/invitations/{first['id']}/extend", headers=alex)
    assert revived.status_code == 410


def test_a_password_set_through_an_invitation_ends_the_sessions_before_it(client, alex):
    first = _invite(client, alex)
    lost = _accept(first)
    again = client.post(f"{API}/invitations/{first['id']}/reissue", headers=alex).json()
    found = _accept(again, password=PASSWORD)
    assert found.get(f"{API}/me").status_code == 200
    assert lost.get(f"{API}/me").status_code == 401


def test_an_admin_cannot_extend_the_session_of_someone_who_outranks_them(client, alex):
    pat = _invite(client, alex)
    _accept(pat)
    sam = _accept(_invite(client, alex, handle="alex-admin", role="admin"))
    promoted = client.put(
        f"{API}/accounts/{pat['account_id']}/role", json={"role": "admin"}, headers=alex
    )
    assert promoted.status_code == 200, promoted.text
    assert sam.post(f"{API}/invitations/{pat['id']}/extend").status_code == 403
    assert client.post(f"{API}/invitations/{pat['id']}/extend", headers=alex).status_code == 200


def test_a_guests_calendar_ends_with_their_session(client, alex, todo):
    client.patch(f"{API}/sections/{todo['section_id']}", json={"private": True}, headers=alex)
    guest = _invite(client, alex, handle="alex-guest", role="guest", section_id=todo["section_id"])
    browser = _accept(guest)
    url = browser.post(f"{API}/me/calendar-feed").json()["url"]
    path = url[url.index(API) :]
    assert client.get(path).status_code == 200
    _expire(_sessions("alex-guest")[0].id)
    assert client.get(path).status_code == 404


# --- How often one may try ------------------------------------------------------------------


def _login(client, address: str, password: str) -> int:
    from slate.api import auth_human

    auth_human.login_attempts.clients.clear()  # only the limit on the name is under test
    caller = TestClient(client.app, headers=BROWSER, client=(address, 5000))
    return caller.post(
        f"{API}/auth/login", json={"identifier": "alex", "password": password}
    ).status_code


def test_guesses_at_one_name_are_limited_across_addresses(client, monkeypatch):
    from slate.api import auth_human

    monkeypatch.setattr(auth_human.login_failures, "limit", 5)
    client.post(
        f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex", "password": PASSWORD}
    )
    assert _login(client, "192.0.2.1", PASSWORD) == 200
    codes = [_login(client, f"198.51.100.{n}", "wrong password") for n in range(7)]
    assert codes == [403] * 5 + [429] * 2
    # Someone else's guessing never locks the person out where they have signed in before.
    assert _login(client, "192.0.2.1", PASSWORD) == 200


def test_known_address_locks_out_after_its_own_failures_and_unknown_is_never_remembered(
    client, monkeypatch
):
    from slate.api import auth_human

    monkeypatch.setattr(auth_human.login_failures, "limit", 4)
    monkeypatch.setattr(auth_human.known_login_failures, "limit", 3)
    client.post(
        f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex", "password": PASSWORD}
    )

    # Establish known address, exhaust global login_failures from other IPs: known still works.
    assert _login(client, "192.0.2.1", PASSWORD) == 200
    assert ("alex", "192.0.2.1") in auth_human.signed_in_from
    for n in range(5):
        _login(client, f"198.51.100.{n}", "wrong password")
    assert _login(client, "192.0.2.1", PASSWORD) == 200

    # Repeated failures from the known address itself hit known_login_failures (429).
    codes = [_login(client, "192.0.2.1", "wrong password") for _ in range(4)]
    assert codes == [403, 403, 403, 429]
    assert _login(client, "192.0.2.1", PASSWORD) == 429

    # An unresolvable peer ("unknown") is never stored in signed_in_from.
    auth_human.login_failures.clients.clear()
    monkeypatch.setattr(auth_human, "client_key", lambda _req: "unknown")
    assert _login(client, "192.0.2.9", PASSWORD) == 200
    assert ("alex", "unknown") not in auth_human.signed_in_from
    unk_codes = [_login(client, "192.0.2.9", "wrong password") for _ in range(5)]
    assert unk_codes == [403, 403, 403, 403, 429]


def test_an_ipv6_network_counts_as_one_address():
    from slate.api.collaboration import client_key

    def key(host):
        return client_key(SimpleNamespace(client=SimpleNamespace(host=host)))

    assert key("2001:db8:1:2::5") == key("2001:db8:1:2:ffff::9") != key("2001:db8:1:3::5")
    assert key("::ffff:192.0.2.7") == key("192.0.2.7") == "192.0.2.7"


def test_junk_guesses_never_keep_the_real_invitation_out(client, alex):
    from slate.api import collaboration

    invitation = _invite(client, alex)
    ident = invitation["secret"].split("_")[1]
    for n in range(12):
        caller = TestClient(client.app, headers=BROWSER, client=(f"198.51.100.{n}", 5000))
        junk = f"invite_{ident}_{'x' * 43}"
        assert caller.post(f"{API}/invitations/accept", json={"secret": junk}).status_code == 410
    collaboration.attempts.clients.clear()
    _accept(invitation)


def test_the_password_check_before_an_update_is_limited(client, alex):
    r = client.put(f"{API}/auth/password", json={"new_password": PASSWORD}, headers=alex)
    assert r.status_code == 204, r.text
    codes = [
        client.post(
            f"{API}/settings/updates/apply", json={"confirm_password": "nope"}, headers=alex
        ).status_code
        for _ in range(12)
    ]
    assert codes[0] == 403 and codes[-1] == 429
    # The right password waits as well.
    r = client.post(
        f"{API}/settings/updates/apply", json={"confirm_password": PASSWORD}, headers=alex
    )
    assert r.status_code == 429 and "Too many attempts" in r.json()["detail"]


# --- Where mail goes ------------------------------------------------------------------------


def test_notifications_go_only_to_an_address_its_owner_confirmed(client, alex, outbox):
    from slate.service import email

    def address() -> str | None:
        with SessionLocal() as s:
            return email.address(s.scalar(select(Account).where(Account.handle == "alex")))

    saved = client.patch(
        f"{API}/me/prefs",
        json={"email_to": "stranger@example.com", "email_to_confirmed": "stranger@example.com"},
        headers=alex,
    )
    assert "email_to_confirmed" not in saved.json()
    assert address() is None
    assert client.post(f"{API}/email/test", headers=alex).json()["ok"] is False
    assert outbox == []

    assert client.post(f"{API}/email/confirmation", headers=alex).json()["ok"] is True
    to, body = outbox[0]
    code = next(word for word in body.split() if word.isdigit() and len(word) == 6)
    assert to == "stranger@example.com"
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    assert (
        client.post(f"{API}/email/confirm", json={"code": wrong}, headers=alex).status_code == 403
    )
    assert client.post(f"{API}/email/confirm", json={"code": code}, headers=alex).status_code == 200
    assert address() == "stranger@example.com"
    client.patch(f"{API}/me/prefs", json={"email_to": "other@example.com"}, headers=alex)
    assert address() is None


def test_a_code_gives_five_tries(client, alex, outbox):
    client.patch(f"{API}/me/prefs", json={"email_to": "alex@example.com"}, headers=alex)
    client.post(f"{API}/email/confirmation", headers=alex)
    code = next(w for w in outbox[0][1].split() if w.isdigit() and len(w) == 6)
    wrong = f"{(int(code) + 1) % 10**6:06d}"
    for _ in range(5):
        client.post(f"{API}/email/confirm", json={"code": wrong}, headers=alex)
    r = client.post(f"{API}/email/confirm", json={"code": code}, headers=alex)
    assert r.status_code == 410


def test_mail_to_one_address_is_limited(client, alex, outbox):
    client.patch(f"{API}/me/prefs", json={"email_to": "alex@example.com"}, headers=alex)
    codes = [client.post(f"{API}/email/confirmation", headers=alex).status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2


@pytest.mark.parametrize(("peer", "delivered"), [(PUBLIC_TEST_ADDRESS, False), ("10.0.0.5", True)])
def test_a_sign_in_link_never_crosses_the_internet_in_the_clear(monkeypatch, peer, delivered):
    sent = []

    class Relay:
        sock = SimpleNamespace(getpeername=lambda: (peer, 25))

        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return None

        def ehlo(self):
            return None

        def has_extn(self, _name):
            return False

        def send_message(self, msg):
            sent.append(msg)

    monkeypatch.setattr(settings, "smtp_host", "relay.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(settings, "smtp_port", 25)
    monkeypatch.setattr(settings, "smtp_user", "")
    monkeypatch.setattr(mailer.smtplib, "SMTP", lambda *_a, **_k: Relay())
    error = mailer.send("alex@example.com", "Sign in", "link", sign_in=True)
    assert (error is None, len(sent) == 1) == (delivered, delivered)
    assert mailer.send("alex@example.com", "News", "text") is None
