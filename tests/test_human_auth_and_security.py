"""Comprehensive tests for G4 Step 1a: human HttpOnly cookie sessions, expiring tokens,
Argon2id password auth, magic links, OIDC, OAuth 2.1 PKCE, unified invites, locked bootstrap,
auto-generated secret key, owner recovery, account erasure, and security delta hardening."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select

from slate import cli, crypto, db, outbound
from slate.app import BOARD_CSP, HSTS_VALUE, create_app
from slate.models import Account, Event, Token, utcnow
from slate.ratelimit import limiter
from slate.service import accounts, ai_settings, aiadd, human_auth, updates
from slate.service.errors import Invalid
from slate.settings import settings

API = "/api/v1"
BROWSER = {"X-Slate-Client": "browser", "X-Slate-Source": "ui"}


def _bootstrap(
    client: TestClient,
    *,
    handle: str = "alex",
    display_name: str = "Alex",
    email: str | None = "alex@example.com",
    password: str | None = "correct-horse-battery-staple",
    browser: bool = False,
) -> dict:
    payload: dict = {"handle": handle, "display_name": display_name}
    if email is not None:
        payload["email"] = email
    if password is not None:
        payload["password"] = password
    headers = dict(BROWSER) if browser else {}
    r = client.post(f"{API}/bootstrap", json=payload, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


# --- 1. Human cookie sessions, device list, revoke-all, expiring tokens, SSE ----------------


def test_human_password_login_cookie_sessions_and_revoke_all(client: TestClient) -> None:
    _bootstrap(client)
    # Login device 1
    r1 = client.post(
        f"{API}/auth/login",
        json={"identifier": "alex", "password": "correct-horse-battery-staple", "label": "Laptop"},
        headers={**BROWSER, "User-Agent": "TestBrowser/1.0"},
    )
    assert r1.status_code == 200, r1.text
    assert "slate_session=" in r1.headers.get("set-cookie", "")
    assert "HttpOnly" in r1.headers["set-cookie"]
    assert "SameSite=strict" in r1.headers["set-cookie"]
    s1 = r1.json()["session_id"]

    # Cookie works on /me without Authorization header
    me = client.get(f"{API}/me")
    assert me.status_code == 200, me.text
    assert me.json()["account"]["handle"] == "alex"
    assert me.json()["session_expires_at"] is not None
    assert me.json()["has_password"] is True
    assert me.json()["account_email"] == "alex@example.com"

    # Login device 2 (separate client jar)
    c2 = TestClient(client.app)
    r2 = c2.post(
        f"{API}/auth/login",
        json={
            "identifier": "alex@example.com",
            "password": "correct-horse-battery-staple",
            "label": "Phone",
        },
        headers={**BROWSER, "User-Agent": "PhoneBrowser/2.0"},
    )
    assert r2.status_code == 200, r2.text
    s2 = r2.json()["session_id"]

    # Device list shows both sessions with current marked
    sessions = client.get(f"{API}/sessions").json()
    assert {s["id"] for s in sessions} == {s1, s2}
    by_id = {s["id"]: s for s in sessions}
    assert by_id[s1]["current"] is True
    assert by_id[s2]["current"] is False
    assert by_id[s1]["user_agent"] == "TestBrowser/1.0"

    # Revoke-all keeping current signs out device 2 only
    rev = client.post(f"{API}/sessions/revoke-all", json={"keep_current": True}, headers=BROWSER)
    assert rev.status_code == 200, rev.text
    assert rev.json()["revoked"] == 1
    assert c2.get(f"{API}/me").status_code == 401
    assert client.get(f"{API}/me").status_code == 200

    # Revoke-all without keep_current signs out device 1 too
    rev2 = client.post(f"{API}/sessions/revoke-all", json={"keep_current": False}, headers=BROWSER)
    assert rev2.status_code == 200, rev2.text
    assert rev2.json()["revoked"] == 1
    assert client.get(f"{API}/me").status_code == 401


def test_expiring_api_token_and_past_expiry_refused(client: TestClient) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    acct_id = boot["account"]["id"]

    # Past expiry is refused
    past = (utcnow() - timedelta(minutes=5)).isoformat()
    r_bad = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["read"], "label": "past", "expires_at": past},
        headers=admin,
    )
    assert r_bad.status_code == 422

    # Future expiry works and expires_at is returned
    future = (utcnow() + timedelta(hours=1)).isoformat()
    r_ok = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["read"], "label": "temp-cli", "expires_at": future},
        headers=admin,
    )
    assert r_ok.status_code == 201, r_ok.text
    body = r_ok.json()
    assert body["expires_at"] is not None
    assert client.get(f"{API}/me", headers=_bearer(body["token"])).status_code == 200

    # Expire it in DB and verify 401
    with db.engine.begin() as conn:
        conn.execute(
            Token.__table__.update()
            .where(Token.id == body["id"])
            .values(expires_at=utcnow() - timedelta(seconds=1))
        )
    assert client.get(f"{API}/me", headers=_bearer(body["token"])).status_code == 401


def test_sse_cookie_and_bearer_work_while_query_token_is_refused(client: TestClient) -> None:
    from slate.api.events import stream_auth

    boot = _bootstrap(client, browser=True)
    # Cookie session authenticates stream_auth with no query token
    with client.stream("GET", f"{API}/events/stream") as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if line:
                break

    # Authorization: Bearer header still authenticates SSE streams (SDKs/runners)
    c_header = TestClient(client.app)
    with c_header.stream("GET", f"{API}/events/stream", headers=_bearer(boot["token"])) as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if line:
                break
    with c_header.stream("GET", f"{API}/checkin/stream", headers=_bearer(boot["token"])) as resp:
        assert resp.status_code == 200
        for line in resp.iter_lines():
            if line:
                break

    # Query ?token= is refused with 401 on both /events/stream and /checkin/stream
    c_query = TestClient(client.app)
    with c_query.stream("GET", f"{API}/events/stream?token={boot['token']}") as resp:
        assert resp.status_code == 401
    with c_query.stream("GET", f"{API}/checkin/stream?token={boot['token']}") as resp:
        assert resp.status_code == 401
    assert callable(stream_auth)


def test_session_exchange_happy_path_headers_expiry_and_rate_limit(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    boot = _bootstrap(client)
    admin_tok = boot["token"]
    admin = _bearer(admin_tok)
    acct_id = boot["account"]["id"]

    # Missing browser CSRF header -> 403
    c_csrf = TestClient(client.app)
    assert c_csrf.post(f"{API}/session/exchange", json={"token": admin_tok}).status_code == 403
    assert (
        c_csrf.post(
            f"{API}/session/exchange",
            json={"token": admin_tok},
            headers={**BROWSER, "Origin": "https://evil.example"},
        ).status_code
        == 403
    )

    # Happy path via JSON body
    c_json = TestClient(client.app)
    r = c_json.post(f"{API}/session/exchange", json={"token": admin_tok}, headers=BROWSER)
    assert r.status_code == 200, r.text
    cookie_hdr = r.headers.get("set-cookie", "")
    assert "slate_session=" in cookie_hdr
    assert "HttpOnly" in cookie_hdr and "SameSite=strict" in cookie_hdr
    assert "Path=/api/v1" in cookie_hdr
    assert r.headers.get("cache-control") == "no-store"
    assert r.headers.get("referrer-policy") == "no-referrer"
    body = r.json()
    assert body["account"]["handle"] == "alex"
    assert body["session_id"]
    assert body["session_expires_at"] is not None
    assert "token" not in body and "secret" not in body
    assert "slate_" not in json.dumps(body)
    assert c_json.get(f"{API}/me").status_code == 200
    with c_json.stream("GET", f"{API}/events/stream") as stream_resp:
        assert stream_resp.status_code == 200
        for line in stream_resp.iter_lines():
            if line:
                break

    # Happy path via Authorization: Bearer header
    c_bearer = TestClient(client.app)
    r_b = c_bearer.post(f"{API}/session/exchange", headers={**BROWSER, **admin})
    assert r_b.status_code == 200, r_b.text
    assert "slate_session=" in r_b.headers.get("set-cookie", "")
    assert c_bearer.get(f"{API}/me").status_code == 200

    # Expiry is bounded to min(source.expires_at, now + 30 days)
    soon = utcnow() + timedelta(hours=2)
    far = utcnow() + timedelta(days=90)
    t_soon = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["write"], "label": "soon", "expires_at": soon.isoformat()},
        headers=admin,
    ).json()
    t_far = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["write"], "label": "far", "expires_at": far.isoformat()},
        headers=admin,
    ).json()
    c_soon = TestClient(client.app)
    r_soon = c_soon.post(
        f"{API}/session/exchange", json={"token": t_soon["token"]}, headers=BROWSER
    )
    assert r_soon.status_code == 200, r_soon.text
    c_far = TestClient(client.app)
    r_far = c_far.post(f"{API}/session/exchange", json={"token": t_far["token"]}, headers=BROWSER)
    assert r_far.status_code == 200, r_far.text
    with db.SessionLocal() as session:
        tok_soon = session.get(Token, r_soon.json()["session_id"])
        tok_far = session.get(Token, r_far.json()["session_id"])
        assert tok_soon is not None and tok_far is not None
        assert abs((tok_soon.expires_at - soon).total_seconds()) < 5
        assert tok_far.expires_at <= utcnow() + timedelta(days=30, minutes=1)

    # Revoked token is refused with 401
    assert client.delete(f"{API}/tokens/{t_soon['id']}", headers=admin).status_code == 204
    c_rev = TestClient(client.app)
    assert (
        c_rev.post(
            f"{API}/session/exchange", json={"token": t_soon["token"]}, headers=BROWSER
        ).status_code
        == 401
    )

    # Per-IP rate limiter rejects bursts with 429
    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts(limit=2, window=60))
    c_rl = TestClient(client.app)
    for _ in range(2):
        assert (
            c_rl.post(f"{API}/session/exchange", json={"token": "bad"}, headers=BROWSER).status_code
            == 401
        )
    assert (
        c_rl.post(f"{API}/session/exchange", json={"token": "bad"}, headers=BROWSER).status_code
        == 429
    )


def test_session_exchange_never_escalates_limited_readonly_oauth_or_agent_tokens(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration
    from slate.models import Source

    monkeypatch.setattr(
        auth_human, "exchange_attempts", collaboration.Attempts(limit=100, window=60)
    )
    boot = _bootstrap(client, password=None, email=None)
    admin = _bearer(boot["token"])
    acct_id = boot["account"]["id"]
    sec = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=admin
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Todo"}, headers=admin
    ).json()
    other_lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Other"}, headers=admin
    ).json()
    item = client.post(
        f"{API}/items", json={"list_id": lst["id"], "title": "Task"}, headers=admin
    ).json()
    agent = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "My Agent", "kind": "agent"},
        headers=admin,
    ).json()
    agent_tok = client.post(
        f"{API}/accounts/{agent['id']}/tokens",
        json={"scopes": ["write"], "label": "bot"},
        headers=admin,
    ).json()["token"]

    def exchange(tok: str) -> TestClient:
        jar = TestClient(client.app)
        r = jar.post(f"{API}/session/exchange", json={"token": tok}, headers=BROWSER)
        assert r.status_code == 200, r.text
        return jar

    # 1. List-limited write token stays list-limited, cannot set password/email, and gets Source.api
    lim_tok = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["write"], "label": "lim", "limit": {"list_ids": [lst["id"]]}},
        headers=admin,
    ).json()["token"]
    c_lim = exchange(lim_tok)
    assert (
        c_lim.put(
            f"{API}/auth/password", json={"new_password": "escalated-password-123"}, headers=BROWSER
        ).status_code
        == 403
    )
    assert (
        c_lim.put(
            f"{API}/auth/email", json={"email": "bad@example.com"}, headers=BROWSER
        ).status_code
        == 403
    )
    assert c_lim.post(
        f"{API}/items", json={"list_id": other_lst["id"], "title": "Escape"}, headers=BROWSER
    ).status_code in (403, 404)
    c1 = c_lim.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "From limited"}, headers=BROWSER
    )
    assert c1.status_code == 201, c1.text
    with db.SessionLocal() as session:
        assert session.scalar(select(Event.source).where(Event.subject_id == c1.json()["id"])) == (
            Source.api
        )

    # 2. Read-only owner token stays read-only (cannot write or set password)
    ro_tok = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["read"], "label": "ro"},
        headers=admin,
    ).json()["token"]
    c_ro = exchange(ro_tok)
    assert c_ro.get(f"{API}/me").json()["scopes"] == ["read"]
    assert (
        c_ro.post(
            f"{API}/items/{item['id']}/comments", json={"body_md": "No"}, headers=BROWSER
        ).status_code
        == 403
    )
    assert (
        c_ro.put(
            f"{API}/auth/password", json={"new_password": "escalated-password-123"}, headers=BROWSER
        ).status_code
        == 403
    )

    # 3. Write-only owner token stays non-admin, cannot set password, and gets Source.api
    wo_tok = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["write"], "label": "wo"},
        headers=admin,
    ).json()["token"]
    c_wo = exchange(wo_tok)
    assert c_wo.get(f"{API}/accounts").status_code == 403
    assert (
        c_wo.put(
            f"{API}/auth/password", json={"new_password": "escalated-password-123"}, headers=BROWSER
        ).status_code
        == 403
    )
    c2 = c_wo.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "From write-only"}, headers=BROWSER
    )
    assert c2.status_code == 201, c2.text
    with db.SessionLocal() as session:
        assert session.scalar(select(Event.source).where(Event.subject_id == c2.json()["id"])) == (
            Source.api
        )

    # 4. OAuth MCP write token preserves oauth_client, cannot set password, and gets Source.api
    rc = client.post(
        f"{API}/oauth/clients",
        json={
            "name": "MCP",
            "redirect_uris": ["http://127.0.0.1:4321/callback"],
            "scopes": ["read", "write"],
        },
        headers=admin,
    ).json()
    verifier, challenge = _pkce_pair()
    code = client.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": rc["id"],
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_challenge": challenge,
            "scopes": ["write"],
        },
        headers=admin,
    ).json()["code"]
    oauth_tok = client.post(
        f"{API}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": rc["id"],
            "code": code,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_verifier": verifier,
        },
    ).json()["access_token"]
    c_oauth = exchange(oauth_tok)
    assert (
        c_oauth.put(
            f"{API}/auth/password", json={"new_password": "escalated-password-123"}, headers=BROWSER
        ).status_code
        == 403
    )
    c3 = c_oauth.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "From oauth"}, headers=BROWSER
    )
    assert c3.status_code == 201, c3.text
    with db.SessionLocal() as session:
        assert session.scalar(select(Event.source).where(Event.subject_id == c3.json()["id"])) == (
            Source.api
        )

    # 5. Agent token exchanged into cookie stays Source.api and cannot set password
    c_agent = exchange(agent_tok)
    assert c_agent.put(
        f"{API}/auth/password", json={"new_password": "escalated-password-123"}, headers=BROWSER
    ).status_code in (403, 422)
    c4 = c_agent.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "From agent"}, headers=BROWSER
    )
    assert c4.status_code == 201, c4.text
    with db.SessionLocal() as session:
        assert session.scalar(select(Event.source).where(Event.subject_id == c4.json()["id"])) == (
            Source.api
        )

    # 6. Full-power admin token exchanged gets Source.ui and authorizes=True
    c_full = exchange(boot["token"])
    c5 = c_full.post(
        f"{API}/items/{item['id']}/comments", json={"body_md": "From full"}, headers=BROWSER
    )
    assert c5.status_code == 201, c5.text
    with db.SessionLocal() as session:
        assert session.scalar(select(Event.source).where(Event.subject_id == c5.json()["id"])) == (
            Source.ui
        )

    views = {
        c["body_md"]: c["authorizes"]
        for c in client.get(f"{API}/items/{item['id']}/comments", headers=_bearer(agent_tok)).json()
    }
    assert views == {
        "From limited": False,
        "From write-only": False,
        "From oauth": False,
        "From agent": False,
        "From full": True,
    }


# --- 2. Password, Magic-Link, OIDC, OAuth 2.1, Unified Invites ------------------------------


def test_password_change_and_secret_scrubbing(client: TestClient) -> None:
    _bootstrap(client, browser=True)
    # Wrong current password refused
    r_bad = client.put(
        f"{API}/auth/password",
        json={"current_password": "wrong-password-123", "new_password": "new-secure-password-99"},
        headers=BROWSER,
    )
    assert r_bad.status_code == 403

    # Correct current password succeeds
    r_ok = client.put(
        f"{API}/auth/password",
        json={
            "current_password": "correct-horse-battery-staple",
            "new_password": "new-secure-password-99",
        },
        headers=BROWSER,
    )
    assert r_ok.status_code == 204

    # Verify password_hash never leaked in events table
    with db.SessionLocal() as session:
        evs = list(session.scalars(select(Event).where(Event.type == "account.password_changed")))
        assert evs
        for ev in evs:
            assert "argon2id" not in json.dumps(ev.before_json or {})
            assert "argon2id" not in json.dumps(ev.after_json or {})

    # New password logs in
    c2 = TestClient(client.app)
    r_login = c2.post(
        f"{API}/auth/login",
        json={"identifier": "alex", "password": "new-secure-password-99"},
        headers=BROWSER,
    )
    assert r_login.status_code == 200


def test_password_change_revokes_other_browser_sessions(client: TestClient) -> None:
    _bootstrap(client, browser=True)
    # Second browser session on another device
    c_other = TestClient(client.app)
    r_other = c_other.post(
        f"{API}/auth/login",
        json={"identifier": "alex", "password": "correct-horse-battery-staple"},
        headers=BROWSER,
    )
    assert r_other.status_code == 200, r_other.text
    assert c_other.get(f"{API}/me").status_code == 200

    # Changing password from device 1 keeps device 1 alive and revokes device 2
    r_pw = client.put(
        f"{API}/auth/password",
        json={
            "current_password": "correct-horse-battery-staple",
            "new_password": "brand-new-secure-password-42",
        },
        headers=BROWSER,
    )
    assert r_pw.status_code == 204
    assert client.get(f"{API}/me").status_code == 200
    assert c_other.get(f"{API}/me").status_code == 401


def test_limited_token_cannot_set_password_or_email(client: TestClient) -> None:
    boot = _bootstrap(client, password=None, email=None)
    admin = _bearer(boot["token"])
    sec = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=admin
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Scoped"}, headers=admin
    ).json()

    # Issue a list-limited write token for the person account (which has no password yet)
    limited = client.post(
        f"{API}/accounts/{boot['account']['id']}/tokens",
        json={"scopes": ["write"], "label": "scoped", "limit": {"list_ids": [lst["id"]]}},
        headers=admin,
    )
    assert limited.status_code == 201, limited.text
    lim_headers = _bearer(limited.json()["token"])

    # Limited non-browser token cannot set a first password or change email
    r_pw = client.put(
        f"{API}/auth/password",
        json={"new_password": "escalated-password-1234"},
        headers=lim_headers,
    )
    assert r_pw.status_code == 403

    r_em = client.put(
        f"{API}/auth/email",
        json={"email": "attacker@example.com"},
        headers=lim_headers,
    )
    assert r_em.status_code == 403


def test_magic_link_flow_and_no_enumeration(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bootstrap(client)

    # Without SMTP configured -> 503
    r_off = client.post(
        f"{API}/auth/magic-link", json={"email": "alex@example.com"}, headers=BROWSER
    )
    assert r_off.status_code == 503

    # Enable SMTP and mock mailer.send
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(settings, "public_url", "https://slate.example.com")
    monkeypatch.setattr(
        "slate.mailer.send", lambda to, subj, body, **_kw: sent.append((to, subj, body))
    )

    # Unknown email still returns 202 and sends nothing (no enumeration)
    r_unknown = client.post(
        f"{API}/auth/magic-link", json={"email": "nobody@example.com"}, headers=BROWSER
    )
    assert r_unknown.status_code == 202
    assert sent == []

    # Known email sends link
    r_ok = client.post(
        f"{API}/auth/magic-link", json={"email": "alex@example.com"}, headers=BROWSER
    )
    assert r_ok.status_code == 202
    assert len(sent) == 1
    assert sent[0][0] == "alex@example.com"
    secret = sent[0][2].split("/#/magic/")[1].splitlines()[0].strip()

    # Verify consumes link and sets HttpOnly cookie
    r_ver = client.post(f"{API}/auth/magic-link/verify", json={"token": secret}, headers=BROWSER)
    assert r_ver.status_code == 200, r_ver.text
    assert "slate_session=" in r_ver.headers.get("set-cookie", "")
    assert client.get(f"{API}/me").status_code == 200

    # Replay is rejected with 410 Gone
    r_replay = client.post(f"{API}/auth/magic-link/verify", json={"token": secret}, headers=BROWSER)
    assert r_replay.status_code == 410


def test_oidc_standard_flow_links_and_signs_in(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bootstrap(client)
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = "test-kid-1"
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"

    issuer = "https://idp.example.com"
    monkeypatch.setattr(settings, "oidc_issuer", issuer)
    monkeypatch.setattr(settings, "oidc_client_id", "slate-client-1")
    monkeypatch.setattr(settings, "oidc_provider_name", "Example SSO")
    human_auth._oidc_discovery_cache.clear()

    issued_nonce: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks.json",
                },
            )
        if request.url.path == "/jwks.json":
            return httpx.Response(200, json={"keys": [jwk_dict]})
        if request.url.path == "/token":
            id_token = jwt.encode(
                {
                    "iss": issuer,
                    "aud": "slate-client-1",
                    "sub": "oidc-user-42",
                    "email": "alex@example.com",
                    "email_verified": True,
                    "nonce": issued_nonce["nonce"],
                    "exp": int((utcnow() + timedelta(minutes=5)).timestamp()),
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "test-kid-1"},
            )
            return httpx.Response(200, json={"id_token": id_token, "access_token": "unused"})
        return httpx.Response(404)

    monkeypatch.setattr(human_auth, "oidc_transport", httpx.MockTransport(handler))

    # Auth methods advertises OIDC
    methods = client.get(f"{API}/auth/methods").json()
    assert methods["oidc"] is True
    assert methods["oidc_provider_name"] == "Example SSO"

    # Start OIDC
    start = client.get(f"{API}/auth/oidc/start")
    assert start.status_code == 200, start.text
    assert "slate_oidc_state=" in start.headers.get("set-cookie", "")
    assert "HttpOnly" in start.headers["set-cookie"]
    assert "SameSite=lax" in start.headers["set-cookie"]
    auth_url = start.json()["authorize_url"]
    qs = parse_qs(urlsplit(auth_url).query)
    state = qs["state"][0]
    issued_nonce["nonce"] = qs["nonce"][0]
    assert qs["code_challenge_method"] == ["S256"]

    # Login CSRF: a different browser without the OIDC state cookie is refused
    victim = TestClient(client.app)
    cb_csrf = victim.get(
        f"{API}/auth/oidc/callback",
        params={"code": "auth-code-xyz", "state": state},
        follow_redirects=False,
    )
    assert cb_csrf.status_code == 403

    # Login CSRF: even if the victim started their own OIDC flow (different state cookie), refused
    victim_start = victim.get(
        f"{API}/auth/oidc/start", params={"redirect": "true"}, follow_redirects=False
    )
    assert victim_start.status_code == 302
    assert "slate_oidc_state=" in victim_start.headers.get("set-cookie", "")
    cb_mismatch = victim.get(
        f"{API}/auth/oidc/callback",
        params={"code": "auth-code-xyz", "state": state},
        follow_redirects=False,
    )
    assert cb_mismatch.status_code == 403

    # Callback in the initiating browser exchanges code, links account, sets cookie, redirects to /
    cb = client.get(
        f"{API}/auth/oidc/callback",
        params={"code": "auth-code-xyz", "state": state},
        follow_redirects=False,
    )
    assert cb.status_code == 302
    assert "slate_session=" in cb.headers.get("set-cookie", "")
    assert client.get(f"{API}/me").json()["account"]["handle"] == "alex"


def test_oauth21_pkce_server_primitives(client: TestClient) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])

    # RFC 8414 discovery metadata
    meta = client.get("/.well-known/oauth-authorization-server")
    assert meta.status_code == 200
    assert meta.json()["code_challenge_methods_supported"] == ["S256"]

    # Register client
    rc = client.post(
        f"{API}/oauth/clients",
        json={
            "name": "Personal Assistant MCP",
            "redirect_uris": ["http://127.0.0.1:4321/callback"],
            "scopes": ["read", "write"],
        },
        headers=admin,
    )
    assert rc.status_code == 201, rc.text
    client_id = rc.json()["id"]

    verifier, challenge = _pkce_pair()
    # Wrong redirect_uri refused
    r_bad_uri = client.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": client_id,
            "redirect_uri": "https://evil.example.com/cb",
            "code_challenge": challenge,
        },
        headers=admin,
    )
    assert r_bad_uri.status_code == 422

    # Authorize
    r_auth = client.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": client_id,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_challenge": challenge,
            "scopes": ["read"],
            "state": "st-1",
        },
        headers=admin,
    )
    assert r_auth.status_code == 200, r_auth.text
    code = r_auth.json()["code"]

    # Wrong PKCE verifier rejected
    r_bad_ver = client.post(
        f"{API}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_verifier": "x" * 50,
        },
    )
    assert r_bad_ver.status_code == 403

    # Correct PKCE verifier returns expiring scoped bearer token
    r_tok = client.post(
        f"{API}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_verifier": verifier,
        },
    )
    assert r_tok.status_code == 200, r_tok.text
    tok_body = r_tok.json()
    assert tok_body["token_type"] == "Bearer"
    assert tok_body["scope"] == "read"
    assert tok_body["expires_in"] > 0

    # Resulting token works for read, refused for write
    assert client.get(f"{API}/me", headers=_bearer(tok_body["access_token"])).status_code == 200
    assert (
        client.patch(
            f"{API}/me/prefs", json={"theme": "dark"}, headers=_bearer(tok_body["access_token"])
        ).status_code
        == 403
    )

    # Reusing the same code fails with 410 Gone
    r_reuse = client.post(
        f"{API}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_verifier": verifier,
        },
    )
    assert r_reuse.status_code == 410


def test_oauth_authorize_refuses_limited_tokens(client: TestClient) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    sec = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=admin
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "L1"}, headers=admin
    ).json()

    rc = client.post(
        f"{API}/oauth/clients",
        json={
            "name": "Scoped Check MCP",
            "redirect_uris": ["http://127.0.0.1:4321/callback"],
            "scopes": ["read", "write"],
        },
        headers=admin,
    )
    assert rc.status_code == 201, rc.text
    client_id = rc.json()["id"]

    # List-limited write token on the person account cannot authorize OAuth
    lim_person = client.post(
        f"{API}/accounts/{boot['account']['id']}/tokens",
        json={"scopes": ["write"], "label": "limited-person", "limit": {"list_ids": [lst["id"]]}},
        headers=admin,
    )
    assert lim_person.status_code == 201, lim_person.text
    _, challenge = _pkce_pair()
    r_person = client.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": client_id,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_challenge": challenge,
            "scopes": ["write"],
        },
        headers=_bearer(lim_person.json()["token"]),
    )
    assert r_person.status_code == 403

    # List-limited write token on an agent account also cannot authorize OAuth
    agent = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "My Agent", "kind": "agent"},
        headers=admin,
    ).json()
    lim_agent = client.post(
        f"{API}/accounts/{agent['id']}/tokens",
        json={"scopes": ["write"], "label": "limited-agent", "limit": {"list_ids": [lst["id"]]}},
        headers=admin,
    )
    assert lim_agent.status_code == 201, lim_agent.text
    r_agent = client.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": client_id,
            "redirect_uri": "http://127.0.0.1:4321/callback",
            "code_challenge": challenge,
            "scopes": ["write"],
        },
        headers=_bearer(lim_agent.json()["token"]),
    )
    assert r_agent.status_code == 403


def test_unified_member_invite_and_human_role_equals_power(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "noreply@example.com")
    monkeypatch.setattr(
        "slate.mailer.send", lambda to, subj, body, **_kw: sent.append((to, subj, body))
    )

    # Invite a member without section_id, with email delivery
    inv = client.post(
        f"{API}/invitations",
        json={
            "handle": "jamie",
            "display_name": "Jamie",
            "role": "member",
            "email": "jamie@example.com",
            "send_email": True,
        },
        headers=admin,
    )
    assert inv.status_code == 201, inv.text
    assert inv.json()["role"] == "member"
    assert inv.json()["emailed"] is True
    assert len(sent) == 1

    # Accept invite with optional password in a separate browser client
    c_jamie = TestClient(client.app)
    acc = c_jamie.post(
        f"{API}/invitations/accept",
        json={"secret": inv.json()["secret"], "password": "jamie-password-12345"},
        headers=BROWSER,
    )
    assert acc.status_code == 200, acc.text
    assert acc.json()["role"] == "member"
    assert "slate_session=" in acc.headers.get("set-cookie", "")

    # Member session has write, not admin
    me = c_jamie.get(f"{API}/me").json()
    assert me["access"]["manage"] is False
    assert c_jamie.get(f"{API}/accounts").status_code == 403

    # Promote Jamie to admin -> human cookie session immediately gains admin power
    prom = client.put(
        f"{API}/accounts/{acc.json()['account_id']}/role",
        json={"role": "admin"},
        headers=admin,
    )
    assert prom.status_code == 200, prom.text
    me_after = c_jamie.get(f"{API}/me").json()
    assert me_after["access"]["manage"] is True
    assert c_jamie.get(f"{API}/accounts").status_code == 200


# --- 3. Locked bootstrap, auto-generated secret key, reset-owner, account erasure -----------


def test_locked_bootstrap_requires_setup_secret_when_proxied_or_configured(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.SessionLocal() as session:
        secret = accounts.init_bootstrap_secret(session)
    assert secret and secret.startswith("setup_")

    # Proxied requests without setup_secret are refused (X-Forwarded-For, X-Real-IP, Forwarded,
    # X-Forwarded-Proto, or a non-loopback Host header from a plain proxy_pass)
    for proxy_headers in (
        {"X-Forwarded-For": "203.0.113.5"},
        {"X-Real-IP": "203.0.113.5"},
        {"Forwarded": "for=203.0.113.5;proto=https"},
        {"X-Forwarded-Proto": "https"},
        {"Host": "slate.example.com"},
    ):
        r_proxied = client.post(
            f"{API}/bootstrap",
            json={"handle": "alex", "display_name": "Alex"},
            headers=proxy_headers,
        )
        assert r_proxied.status_code == 403, proxy_headers

    # Explicit SLATE_BOOTSTRAP_SECRET is required even on loopback
    monkeypatch.setattr(settings, "bootstrap_secret", "explicit-first-run-secret")
    r_no_sec = client.post(f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"})
    assert r_no_sec.status_code == 403

    # Wrong secret refused
    r_wrong = client.post(
        f"{API}/bootstrap",
        json={"handle": "alex", "display_name": "Alex", "setup_secret": "nope"},
    )
    assert r_wrong.status_code == 403

    # Correct secret succeeds and sets cookie for browser
    r_ok = client.post(
        f"{API}/bootstrap",
        json={
            "handle": "alex",
            "display_name": "Alex",
            "setup_secret": "explicit-first-run-secret",
        },
        headers=BROWSER,
    )
    assert r_ok.status_code == 201
    assert "slate_session=" in r_ok.headers.get("set-cookie", "")


def test_auto_generate_and_persist_secret_key(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "data" / "slate.db"
    monkeypatch.setattr(settings, "database_path", db_file)
    monkeypatch.setattr(settings, "secret_key", None)

    key1 = crypto.ensure_secret_key()
    assert key1 is not None and len(key1) == 64
    key_file = db_file.parent / ".secret_key"
    assert key_file.is_file()
    assert key_file.read_text(encoding="utf-8").strip() == key1

    # Subsequent startup reuses the persisted key
    monkeypatch.setattr(settings, "secret_key", None)
    key2 = crypto.ensure_secret_key()
    assert key2 == key1


def test_cli_reset_owner_and_self_service_account_erasure(
    client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    boot = _bootstrap(client, browser=True)
    admin = _bearer(boot["token"])

    # CLI reset-owner issues recovery token and resets password
    rc = cli.main(["reset-owner", "--generate-password", "--token", "--revoke-sessions"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "New password (shown once):" in out
    assert "24-hour admin recovery token (shown once):" in out
    assert "Revoked 1 active browser session(s)." in out
    # Old cookie session was revoked
    assert client.get(f"{API}/me").status_code == 401

    # Owner cannot erase themselves directly
    r_owner_del = client.delete(f"{API}/me", headers=admin)
    assert r_owner_del.status_code == 422

    # Member can self-erase via DELETE /me
    m = client.post(
        f"{API}/accounts",
        json={"handle": "sam", "display_name": "Sam", "kind": "person", "role": "member"},
        headers=admin,
    ).json()
    m_tok = client.post(
        f"{API}/accounts/{m['id']}/tokens",
        json={"scopes": ["write"], "label": "t"},
        headers=admin,
    ).json()["token"]
    r_del = client.delete(f"{API}/me", headers=_bearer(m_tok))
    assert r_del.status_code == 204
    # Token immediately stops working and account is anonymized
    assert client.get(f"{API}/me", headers=_bearer(m_tok)).status_code == 401
    with db.SessionLocal() as session:
        erased = session.get(Account, m["id"])
        assert erased is not None
        assert erased.display_name == "Deleted user"
        assert erased.handle.startswith("deleted_")
        assert erased.disabled_at is not None


# --- 4. Security delta items ----------------------------------------------------------------


def test_batch_charges_one_write_unit_per_mutating_op(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    sec = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=admin
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Inbox"}, headers=admin
    ).json()

    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_writes_per_minute", 2)
    limiter.reset()

    # 3 mutating ops exceed a 2 writes/min bucket -> 429
    ops = [
        {"tool": "item", "action": "create", "params": {"list_id": lst["id"], "title": f"T{i}"}}
        for i in range(3)
    ]
    r = client.post(f"{API}/batch", json={"ops": ops}, headers=admin)
    assert r.status_code == 429
    assert "Retry-After" in r.headers


def test_cli_ai_provider_hardening_and_guest_refusal(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    import subprocess

    monkeypatch.setenv("HOME", "/home/example")
    monkeypatch.setattr(ai_settings, "detected_bridge_url", lambda token: None)
    seen: dict = {}

    def fake_run(cmd, **kw):
        seen["env"] = kw.get("env")
        seen["cwd"] = kw.get("cwd")
        return subprocess.CompletedProcess(cmd, 0, stdout='{"title": "Clean"}', stderr="")

    monkeypatch.setattr(aiadd.subprocess, "run", fake_run)
    cfg = ai_settings.ResolvedAI(
        enabled=True,
        provider="claude-cli",
        model="default",
        url="",
        api_key="",
        oauth=None,
        source="db",
    )
    aiadd._call_cli("claude", "sys", "text", cfg)
    assert "HOME" not in seen["env"]
    assert "USERPROFILE" not in seen["env"]
    assert seen["env"]["CLAUDE_CONFIG_DIR"] == seen["cwd"]
    assert seen["env"]["CODEX_HOME"] == seen["cwd"]
    assert seen["env"]["XDG_CONFIG_HOME"] == seen["cwd"]

    # Guest-written text never invokes CLI providers (falls back locally)
    called = False

    def fail_dispatch(*a, **kw):
        nonlocal called
        called = True
        raise AssertionError("CLI provider must not run on guest text")

    monkeypatch.setattr(aiadd, "_dispatch", fail_dispatch)
    ask = aiadd.Ask(
        text="Buy milk tomorrow",
        me="guest1",
        default_list_id="List00000001",
        ai_config=cfg,
        is_guest=True,
    )
    parsed, used_fallback = aiadd._run_model(ask)
    assert used_fallback is True
    assert called is False
    assert parsed["title"]


def test_hsts_header_on_https_and_csp_img_src() -> None:
    assert "img-src 'self' data: blob:" in BOARD_CSP
    assert "img-src 'self' data: blob: https:" not in BOARD_CSP

    app = create_app()
    https_client = TestClient(app, base_url="https://slate.example.com")
    r_https = https_client.get("/healthz")
    assert r_https.headers.get("strict-transport-security") == HSTS_VALUE

    http_client = TestClient(app, base_url="http://127.0.0.1:8000")
    r_http = http_client.get("/healthz")
    assert "strict-transport-security" not in r_http.headers


def test_outbound_blocks_cgnat_and_multicast() -> None:
    assert outbound.is_private_host("100.64.0.1") is True
    assert outbound.is_private_host("100.127.255.254") is True
    assert outbound.is_private_host("224.0.0.1") is True
    assert outbound.is_private_host("ff02::1") is True
    assert outbound.is_private_host("::ffff:100.64.0.1") is True
    assert outbound.is_private_host("93.184.216.34") is False


def test_updates_ref_validation_and_step_up_auth(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    boot = _bootstrap(client, browser=True)
    admin_bearer = _bearer(boot["token"])
    monkeypatch.setattr(settings, "updater_url", "http://127.0.0.1:9999")
    monkeypatch.setattr(settings, "updater_token", "updater-secret")

    # Strict ref validation rejects traversal / flags / arbitrary branches
    for bad_ref in ("../etc/passwd", "-c", "feature/foo", "v1.0.0;rm -rf /"):
        with pytest.raises(Invalid):
            updates.validate_ref(bad_ref)
    for good_ref in ("main", "latest", "v0.2.5", "0.2.5-rc.1", "abcdef1234567"):
        assert updates.validate_ref(good_ref) == good_ref

    # Plain Bearer token (script-readable) without step-up password is refused
    r_bearer = client.post(
        f"{API}/settings/updates/apply", json={"ref": "v0.2.5"}, headers=admin_bearer
    )
    assert r_bearer.status_code == 403
    assert "confirm_password" in r_bearer.json()["detail"]
    # Nor with a wrong one, which the answer names without repeating it.
    r_wrong = client.post(
        f"{API}/settings/updates/apply",
        json={"ref": "v0.2.5", "confirm_password": "not-the-password"},
        headers=admin_bearer,
    )
    assert r_wrong.status_code == 403
    assert r_wrong.json() == {"detail": "That password is not right. Slate was not updated."}

    # Mock updater HTTP response
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(202, json={"state": "running", "stage": "backing_up"})

    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": httpx.MockTransport(handler)}),
    )

    # HttpOnly cookie session succeeds
    r_cookie = client.post(f"{API}/settings/updates/apply", json={"ref": "v0.2.5"}, headers=BROWSER)
    assert r_cookie.status_code == 200, r_cookie.text

    # Bearer token WITH valid confirm_password step-up also succeeds
    r_stepup = client.post(
        f"{API}/settings/updates/apply",
        json={"ref": "v0.2.5", "confirm_password": "correct-horse-battery-staple"},
        headers=admin_bearer,
    )
    assert r_stepup.status_code == 200, r_stepup.text


def test_an_owner_without_a_password_updates_with_their_own_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """There is no password to ask for, and that token could choose one and go on. A credential
    that could not choose one is still refused."""
    boot = client.post(f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"}).json()
    owner = _bearer(boot["token"])
    assert client.get(f"{API}/me", headers=owner).json()["has_password"] is False
    monkeypatch.setattr(settings, "updater_url", "http://127.0.0.1:9999")
    monkeypatch.setattr(settings, "updater_token", "updater-secret")
    started: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        started.append(request.url.path)
        return httpx.Response(202, json={"state": "running", "stage": "backing_up"})

    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": httpx.MockTransport(handler)}),
    )
    apply, body = f"{API}/settings/updates/apply", {"ref": "v0.2.5"}

    section = client.post(
        f"{API}/sections", json={"name": "Home", "audience": "personal"}, headers=owner
    ).json()
    issued = client.post(
        f"{API}/accounts/{boot['account']['id']}/tokens",
        json={"scopes": ["admin"], "limit": {"section_ids": [section["id"]]}},
        headers=owner,
    )
    assert issued.status_code == 201, issued.text
    limited = client.post(apply, json=body, headers=_bearer(issued.json()["token"]))
    assert limited.status_code == 403, limited.text
    assert started == []

    r = client.post(apply, json=body, headers=owner)
    assert r.status_code == 200, r.text
    assert len(started) == 1

    # Once there is a password, a token alone is not enough.
    chosen = client.put(
        f"{API}/auth/password", json={"new_password": "correct-horse-battery"}, headers=owner
    )
    assert chosen.status_code == 204, chosen.text
    refused = client.post(apply, json=body, headers=owner)
    assert refused.status_code == 403 and "confirm_password" in refused.json()["detail"]
    assert len(started) == 1


def test_https_forwarded_origin_passes_browser_write_and_compose_trusts_bridge() -> None:
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for rel in ("compose.yaml", "deploy/server/compose.yml"):
        text = (root / rel).read_text(encoding="utf-8")
        assert "FORWARDED_ALLOW_IPS" in text
        assert "172.16.0.0/12" in text
        assert "192.168.0.0/16" in text

    app = create_app()
    https_client = TestClient(app, base_url="https://slate.example.com")
    # Bootstrap with setup secret over HTTPS
    with db.SessionLocal() as session:
        secret = accounts.init_bootstrap_secret(session)
    r_boot = https_client.post(
        f"{API}/bootstrap",
        json={
            "handle": "alex",
            "display_name": "Alex",
            "password": "correct-horse-battery-staple",
            "setup_secret": secret,
            "seed_starter": False,
        },
        headers={**BROWSER, "Origin": "https://slate.example.com"},
    )
    assert r_boot.status_code == 201, r_boot.text

    # Password login over HTTPS with matching Origin succeeds, sets Secure cookie + HSTS
    c2 = TestClient(app, base_url="https://slate.example.com")
    r_login = c2.post(
        f"{API}/auth/login",
        json={"identifier": "alex", "password": "correct-horse-battery-staple"},
        headers={**BROWSER, "Origin": "https://slate.example.com"},
    )
    assert r_login.status_code == 200, r_login.text
    assert "Secure" in r_login.headers.get("set-cookie", "")
    assert r_login.headers.get("strict-transport-security") == HSTS_VALUE


def test_oidc_refuses_autolink_on_self_asserted_unverified_email(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])

    # Create a member with no email; member self-sets a colleague's email via PUT /auth/email
    member = client.post(
        f"{API}/accounts",
        json={"handle": "jamie", "display_name": "Jamie", "kind": "person", "role": "member"},
        headers=admin,
    ).json()
    m_tok = client.post(
        f"{API}/accounts/{member['id']}/tokens",
        json={"scopes": ["write"], "label": "t"},
        headers=admin,
    ).json()["token"]
    r_em = client.put(
        f"{API}/auth/email",
        json={"email": "colleague@example.com"},
        headers=_bearer(m_tok),
    )
    assert r_em.status_code == 204

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk_dict = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(private_key.public_key()))
    jwk_dict["kid"] = "test-kid-unver"
    jwk_dict["use"] = "sig"
    jwk_dict["alg"] = "RS256"

    issuer = "https://idp-unver.example.com"
    monkeypatch.setattr(settings, "oidc_issuer", issuer)
    monkeypatch.setattr(settings, "oidc_client_id", "slate-client-unver")
    human_auth._oidc_discovery_cache.clear()
    issued_nonce: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks.json",
                },
            )
        if request.url.path == "/jwks.json":
            return httpx.Response(200, json={"keys": [jwk_dict]})
        if request.url.path == "/token":
            id_token = jwt.encode(
                {
                    "iss": issuer,
                    "aud": "slate-client-unver",
                    "sub": "colleague-oidc-sub",
                    "email": "colleague@example.com",
                    "email_verified": True,
                    "nonce": issued_nonce["nonce"],
                    "exp": int((utcnow() + timedelta(minutes=5)).timestamp()),
                },
                private_key,
                algorithm="RS256",
                headers={"kid": "test-kid-unver"},
            )
            return httpx.Response(200, json={"id_token": id_token})
        return httpx.Response(404)

    monkeypatch.setattr(human_auth, "oidc_transport", httpx.MockTransport(handler))

    # OIDC sign-in as colleague@example.com must NOT link to Jamie's unverified email
    start = client.get(f"{API}/auth/oidc/start")
    qs = parse_qs(urlsplit(start.json()["authorize_url"]).query)
    issued_nonce["nonce"] = qs["nonce"][0]
    cb = client.get(
        f"{API}/auth/oidc/callback",
        params={"code": "code-1", "state": qs["state"][0]},
        follow_redirects=False,
    )
    assert cb.status_code == 403


def _own_token(client: TestClient, boot: dict, scope: str) -> dict:
    r = client.post(
        f"{API}/accounts/{boot['account']['id']}/tokens",
        json={"scopes": [scope], "label": scope},
        headers=_bearer(boot["token"]),
    )
    assert r.status_code == 201, r.text
    return _bearer(r.json()["token"])


def test_a_write_token_cannot_become_its_owners_sign_in(client: TestClient) -> None:
    """A token weaker than its person's role never sets what that person signs in with: a
    browser session carries the full role, so it would hand itself admin."""
    boot = _bootstrap(client, password=None, email=None)
    weak = _own_token(client, boot, "write")
    r = client.put(f"{API}/auth/password", json={"new_password": "chosen-password-1"}, headers=weak)
    assert r.status_code == 403, r.text
    r = client.put(f"{API}/auth/email", json={"email": "other@example.com"}, headers=weak)
    assert r.status_code == 403, r.text
    login = client.post(
        f"{API}/auth/login",
        json={"identifier": "alex", "password": "chosen-password-1"},
        headers=BROWSER,
    )
    assert login.status_code == 403
    # Knowing the current password does not lift the token above its scope either.
    full = _own_token(client, boot, "admin")
    r = client.put(f"{API}/auth/password", json={"new_password": "first-password-1"}, headers=full)
    assert r.status_code == 204, r.text
    r = client.put(
        f"{API}/auth/password",
        json={"new_password": "second-password-1", "current_password": "first-password-1"},
        headers=weak,
    )
    assert r.status_code == 403, r.text


def test_a_member_with_only_a_token_can_still_set_a_first_password(client: TestClient) -> None:
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    member = client.post(
        f"{API}/accounts",
        json={"handle": "sam", "display_name": "Sam", "kind": "person", "role": "member"},
        headers=admin,
    ).json()
    tok = client.post(
        f"{API}/accounts/{member['id']}/tokens", json={"scopes": ["write"]}, headers=admin
    ).json()["token"]
    body = {"new_password": "members-password-1"}
    assert client.put(f"{API}/auth/password", json=body, headers=_bearer(tok)).status_code == 204
    read = client.post(
        f"{API}/accounts/{member['id']}/tokens", json={"scopes": ["read"]}, headers=admin
    ).json()["token"]
    assert client.put(f"{API}/auth/password", json=body, headers=_bearer(read)).status_code == 403


def test_guessing_the_current_password_is_limited(client: TestClient, monkeypatch) -> None:
    from slate.api import auth_human
    from slate.api.collaboration import Attempts

    monkeypatch.setattr(auth_human, "password_attempts", Attempts())
    boot = _bootstrap(client)
    codes = [
        client.put(
            f"{API}/auth/password",
            json={"new_password": "guessed-password-1", "current_password": f"wrong-{n}"},
            headers=_bearer(boot["token"]),
        ).status_code
        for n in range(11)
    ]
    assert codes == [403] * 10 + [429]


def test_public_url_overrides_forged_host_on_oidc_oauth_feeds_and_mcp(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human
    from slate.api.collaboration import Attempts

    monkeypatch.setattr(auth_human, "oidc_attempts", Attempts(limit=50, window=60))
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])

    issuer = "https://idp.example.com"
    monkeypatch.setattr(settings, "oidc_issuer", issuer)
    monkeypatch.setattr(settings, "oidc_client_id", "slate-client-1")
    human_auth._oidc_discovery_cache.clear()
    monkeypatch.setattr(
        human_auth,
        "oidc_transport",
        httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                    "jwks_uri": f"{issuer}/jwks.json",
                },
            )
        ),
    )

    forged = {"Host": "evil.attacker.example"}

    # With SLATE_PUBLIC_URL configured, forged Host never poisons OIDC, OAuth, feeds, or MCP.
    monkeypatch.setattr(settings, "public_url", "https://slate.example.com/")

    oidc = client.get(f"{API}/auth/oidc/start", headers=forged)
    assert oidc.status_code == 200, oidc.text
    redirect_uri = parse_qs(urlsplit(oidc.json()["authorize_url"]).query)["redirect_uri"][0]
    assert redirect_uri == "https://slate.example.com/api/v1/auth/oidc/callback"

    pr = client.get("/.well-known/oauth-protected-resource", headers=forged).json()
    assert pr["resource"] == "https://slate.example.com/mcp"
    assert pr["authorization_servers"] == ["https://slate.example.com"]

    as_meta = client.get("/.well-known/oauth-authorization-server", headers=forged).json()
    assert as_meta["issuer"] == "https://slate.example.com"
    assert as_meta["authorization_endpoint"] == "https://slate.example.com/oauth/authorize"
    assert as_meta["token_endpoint"] == "https://slate.example.com/oauth/token"
    assert as_meta["registration_endpoint"] == "https://slate.example.com/oauth/register"

    feed = client.post(f"{API}/me/calendar-feed", headers={**admin, **forged})
    assert feed.status_code == 201, feed.text
    assert feed.json()["url"].startswith("https://slate.example.com/api/v1/feeds/ics/")

    mcp_401 = client.post("/mcp", headers=forged)
    assert mcp_401.status_code == 401
    assert (
        'resource_metadata="https://slate.example.com/.well-known/oauth-protected-resource"'
        in mcp_401.headers["www-authenticate"]
    )

    # With SLATE_PUBLIC_URL blank, request.base_url / scope host fallback continues working.
    monkeypatch.setattr(settings, "public_url", "")
    fallback_host = {"Host": "board.local:8448"}

    oidc_fb = client.get(f"{API}/auth/oidc/start", headers=fallback_host)
    assert oidc_fb.status_code == 200, oidc_fb.text
    fb_redirect = parse_qs(urlsplit(oidc_fb.json()["authorize_url"]).query)["redirect_uri"][0]
    assert fb_redirect == "http://board.local:8448/api/v1/auth/oidc/callback"

    pr_fb = client.get("/.well-known/oauth-protected-resource", headers=fallback_host).json()
    assert pr_fb["resource"] == "http://board.local:8448/mcp"

    feed_fb = client.post(f"{API}/me/calendar-feed", headers={**admin, **fallback_host})
    assert feed_fb.status_code == 201, feed_fb.text
    assert feed_fb.json()["url"].startswith("http://board.local:8448/api/v1/feeds/ics/")

    mcp_fb = client.post("/mcp", headers=fallback_host)
    assert mcp_fb.status_code == 401
    assert (
        'resource_metadata="http://board.local:8448/.well-known/oauth-protected-resource"'
        in mcp_fb.headers["www-authenticate"]
    )


def test_bootstrap_brute_force_is_rate_limited(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import accounts as accounts_api
    from slate.api.collaboration import Attempts

    monkeypatch.setattr(accounts_api, "bootstrap_attempts", Attempts(limit=4, window=60))
    monkeypatch.setattr(settings, "bootstrap_secret", "explicit-first-run-secret")
    attacker = TestClient(client.app, client=("198.51.100.10", 5000))

    # Mix of missing and wrong setup secrets spends the per-IP failure bucket.
    assert (
        attacker.post(
            f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex"}
        ).status_code
        == 403
    )
    for n in range(3):
        r = attacker.post(
            f"{API}/bootstrap",
            json={"handle": "alex", "display_name": "Alex", "setup_secret": f"wrong-{n}"},
        )
        assert r.status_code == 403

    # Next attempt from the same IP is rate-limited even with the real secret.
    blocked = attacker.post(
        f"{API}/bootstrap",
        json={
            "handle": "alex",
            "display_name": "Alex",
            "setup_secret": "explicit-first-run-secret",
        },
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    # A clean IP with the right secret can still claim the server.
    owner = TestClient(client.app, client=("198.51.100.11", 5000))
    ok = owner.post(
        f"{API}/bootstrap",
        json={
            "handle": "alex",
            "display_name": "Alex",
            "setup_secret": "explicit-first-run-secret",
        },
    )
    assert ok.status_code == 201, ok.text


def test_short_bootstrap_secret_is_rejected(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.settings import BOOTSTRAP_SECRET_MIN_LENGTH, Settings

    # Settings trims whitespace without crashing already-claimed servers at startup.
    assert Settings(bootstrap_secret="").bootstrap_secret == ""
    assert Settings(bootstrap_secret="   ").bootstrap_secret == ""
    good = "s" * BOOTSTRAP_SECRET_MIN_LENGTH
    assert Settings(bootstrap_secret=good).bootstrap_secret == good
    assert Settings(bootstrap_secret="short-secret").bootstrap_secret == "short-secret"

    # While unclaimed, a short SLATE_BOOTSTRAP_SECRET is rejected at init and on /bootstrap.
    monkeypatch.setattr(settings, "bootstrap_secret", "too-short")
    with db.SessionLocal() as session, pytest.raises(ValueError, match="at least 24 characters"):
        accounts.init_bootstrap_secret(session)
    assert accounts.current_bootstrap_secret() is None
    r = client.post(
        f"{API}/bootstrap",
        json={"handle": "alex", "display_name": "Alex", "setup_secret": "too-short"},
    )
    assert r.status_code == 403

    # Once the server is claimed, a leftover short SLATE_BOOTSTRAP_SECRET does not block startup.
    monkeypatch.setattr(settings, "bootstrap_secret", "")
    _bootstrap(client)
    monkeypatch.setattr(settings, "bootstrap_secret", "too-short")
    with db.SessionLocal() as session:
        assert accounts.init_bootstrap_secret(session) is None


def test_ics_invalid_token_spraying_hits_429_while_valid_feeds_work(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import feeds as feeds_api
    from slate.api.collaboration import Attempts

    monkeypatch.setattr(feeds_api, "_reads", Attempts(limit=5, window=60))
    monkeypatch.setattr(feeds_api, "_invalid_reads", Attempts(limit=4, window=60))

    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    feed_token = client.post(f"{API}/me/calendar-feed", headers=admin).json()["token"]

    # Valid reads succeed and do not spend the invalid-probe bucket.
    legit = TestClient(client.app, client=("198.51.100.21", 5000))
    assert legit.get(f"{API}/feeds/ics/{feed_token}").status_code == 200

    # Spraying distinct random invalid tokens from one IP hits 429 on the 5th request.
    sprayer = TestClient(client.app, client=("198.51.100.20", 5000))
    codes = [sprayer.get(f"{API}/feeds/ics/feed_guess_{i}").status_code for i in range(5)]
    assert codes == [404, 404, 404, 404, 429]
    blocked = sprayer.get(f"{API}/feeds/ics/feed_guess_999")
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    # Legitimate IP still reads the valid feed without being affected by the sprayer.
    assert legit.get(f"{API}/feeds/ics/{feed_token}").status_code == 200

    # Per-feed throttling (_reads) still bounds repeated valid reads on the same token.
    more = [legit.get(f"{API}/feeds/ics/{feed_token}").status_code for _ in range(4)]
    assert more == [200, 200, 200, 429]


def test_password_change_revoke_api_tokens_is_opt_in(client: TestClient) -> None:
    boot = _bootstrap(client, browser=True)
    account_id = boot["account"]["id"]
    admin_hdr = _bearer(boot["token"])

    # Create a second browser session, an extra API token, and an OAuth token for the same account.
    c_other = TestClient(client.app)
    r_other = c_other.post(
        f"{API}/auth/login",
        json={"identifier": "alex", "password": "correct-horse-battery-staple"},
        headers=BROWSER,
    )
    assert r_other.status_code == 200

    api_tok = client.post(
        f"{API}/accounts/{account_id}/tokens",
        json={"scopes": ["write"], "label": "automation-pat"},
        headers=admin_hdr,
    ).json()
    api_hdr = _bearer(api_tok["token"])

    oauth_client = client.post(
        f"{API}/oauth/clients",
        json={"name": "Assistant", "redirect_uris": ["https://assistant.example.com/cb"]},
        headers=admin_hdr,
    ).json()
    verifier = "v" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    code = client.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": oauth_client["id"],
            "redirect_uri": "https://assistant.example.com/cb",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scopes": ["read", "write"],
        },
        headers=admin_hdr,
    ).json()["code"]
    oauth_tok = client.post(
        f"{API}/oauth/token",
        json={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "https://assistant.example.com/cb",
            "client_id": oauth_client["id"],
            "code_verifier": verifier,
        },
    ).json()["access_token"]
    oauth_hdr = _bearer(oauth_tok)

    # Default (revoke_api_tokens omitted / False): revokes other browser sessions, keeps API/OAuth.
    r_keep = client.put(
        f"{API}/auth/password",
        json={
            "current_password": "correct-horse-battery-staple",
            "new_password": "second-secure-password-11",
        },
        headers=BROWSER,
    )
    assert r_keep.status_code == 204
    assert client.get(f"{API}/me").status_code == 200
    assert c_other.get(f"{API}/me").status_code == 401
    assert client.get(f"{API}/me", headers=api_hdr).status_code == 200
    assert client.get(f"{API}/me", headers=oauth_hdr).status_code == 200
    assert client.get(f"{API}/me", headers=admin_hdr).status_code == 200

    # Opt-in revoke_api_tokens=True from browser session revokes API & OAuth tokens too.
    r_revoke = client.put(
        f"{API}/auth/password",
        json={
            "current_password": "second-secure-password-11",
            "new_password": "third-secure-password-22",
            "revoke_api_tokens": True,
        },
        headers=BROWSER,
    )
    assert r_revoke.status_code == 204
    assert client.get(f"{API}/me").status_code == 200
    assert client.get(f"{API}/me", headers=api_hdr).status_code == 401
    assert client.get(f"{API}/me", headers=oauth_hdr).status_code == 401
    assert client.get(f"{API}/me", headers=admin_hdr).status_code == 401

    with db.SessionLocal() as session:
        revoked_ids = set(
            session.scalars(select(Event.subject_id).where(Event.type == "token.revoked"))
        )
        assert api_tok["id"] in revoked_ids
        assert oauth_tok.split("_")[1] in revoked_ids

    # When called via a full-power API token with revoke_api_tokens=True, keep the caller's token.
    caller_tok = client.post(
        f"{API}/accounts/{account_id}/tokens",
        json={"scopes": ["admin"], "label": "caller-admin"},
        headers=BROWSER,
    ).json()
    bystander_tok = client.post(
        f"{API}/accounts/{account_id}/tokens",
        json={"scopes": ["write"], "label": "bystander"},
        headers=BROWSER,
    ).json()
    r_tok_call = client.put(
        f"{API}/auth/password",
        json={
            "current_password": "third-secure-password-22",
            "new_password": "fourth-secure-password-33",
            "revoke_api_tokens": True,
        },
        headers=_bearer(caller_tok["token"]),
    )
    assert r_tok_call.status_code == 204
    assert client.get(f"{API}/me", headers=_bearer(caller_tok["token"])).status_code == 200
    assert client.get(f"{API}/me", headers=_bearer(bystander_tok["token"])).status_code == 401
    assert client.get(f"{API}/me").status_code == 401


def test_exchanged_session_still_requires_password_for_host_updates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    boot = _bootstrap(client, browser=True)
    monkeypatch.setattr(settings, "updater_url", "http://127.0.0.1:9999")
    monkeypatch.setattr(settings, "updater_token", "updater-secret")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(202, json={"state": "running", "stage": "backing_up"})

    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": httpx.MockTransport(handler)}),
    )

    # Direct password-created browser session is NOT marked exchanged and updates in one click.
    assert client.get(f"{API}/me").json()["session_exchanged"] is False

    # Exchanging the admin API token produces an exchanged cookie that STILL requires password.
    c_ex = TestClient(client.app)
    r_ex = c_ex.post(f"{API}/session/exchange", json={"token": boot["token"]}, headers=BROWSER)
    assert r_ex.status_code == 200, r_ex.text
    assert c_ex.get(f"{API}/me").json()["session_exchanged"] is True

    r_no_pw = c_ex.post(f"{API}/settings/updates/apply", json={"ref": "v0.3.0"}, headers=BROWSER)
    assert r_no_pw.status_code == 403
    assert "confirm_password" in r_no_pw.json()["detail"]

    r_with_pw = c_ex.post(
        f"{API}/settings/updates/apply",
        json={"ref": "v0.3.0", "confirm_password": "correct-horse-battery-staple"},
        headers=BROWSER,
    )
    assert r_with_pw.status_code == 200, r_with_pw.text


def test_exchanged_expiring_token_caps_derived_credentials_and_blocks_partner_sliding(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration
    from slate.api import oauth as oauth_api
    from slate.service import access
    from slate.service import oauth as oauth_svc

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    oauth_svc.reset()
    oauth_api._register_attempts.clients.clear()
    oauth_api._authorize_attempts.clients.clear()
    oauth_api._token_attempts.clients.clear()

    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    acct_id = boot["account"]["id"]
    sec = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=admin
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Tasks"}, headers=admin
    ).json()
    bot = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "Bot", "kind": "agent"},
        headers=admin,
    ).json()

    # Mint an owner admin token expiring in 2 hours and exchange it into a cookie session.
    soon = utcnow() + timedelta(hours=2)
    src = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["admin"], "label": "short-admin", "expires_at": soon.isoformat()},
        headers=admin,
    ).json()
    c_ex = TestClient(client.app)
    r_ex = c_ex.post(f"{API}/session/exchange", json={"token": src["token"]}, headers=BROWSER)
    assert r_ex.status_code == 200, r_ex.text

    # 1. Minting a new token without expires_at must be capped at the source token's expiry.
    minted = c_ex.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["admin"], "label": "derived"},
        headers=BROWSER,
    )
    assert minted.status_code == 201, minted.text
    with db.SessionLocal() as session:
        tok_row = session.get(Token, minted.json()["id"])
        assert tok_row is not None and tok_row.expires_at is not None
        assert tok_row.expires_at <= soon

    # 2. Agent connection pairing is refused for an exchanged expiring token.
    pair = c_ex.post(
        f"{API}/agent-connections/pairings",
        json={"account_id": bot["id"], "label": "Laptop", "list_ids": [lst["id"]]},
        headers=BROWSER,
    )
    assert pair.status_code == 403, pair.text

    # 3. Managed OAuth authorization refuses an exchanged expiring token (<= 30 days),
    #    just like the expiring bearer token itself.
    oauth_cli = client.post(
        f"{API}/oauth/clients",
        json={"name": "Assistant", "redirect_uris": ["https://assistant.example.com/cb"]},
        headers=admin,
    ).json()
    verifier = "v" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    auth_res = c_ex.post(
        f"{API}/oauth/authorize",
        json={
            "client_id": oauth_cli["id"],
            "redirect_uri": "https://assistant.example.com/cb",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scopes": ["read", "write"],
        },
        headers=BROWSER,
    )
    assert auth_res.status_code == 403, auth_res.text

    # And dynamic OAuth PKCE approval from the exchanged expiring cookie caps the token at <= soon.
    dyn = client.post(
        "/oauth/register",
        json={"client_name": "DynAssistant", "redirect_uris": ["https://assistant.example.com/cb"]},
    ).json()
    with db.SessionLocal() as session:
        ex_me = c_ex.get(f"{API}/me").json()
        ex_principal = accounts.principal_for_token_id(session, ex_me["token_id"])
        assert ex_principal is not None
        pending = oauth_svc.start_authorize(
            client_id=dyn["client_id"],
            redirect_uri="https://assistant.example.com/cb",
            response_type="code",
            code_challenge=challenge,
            code_challenge_method="S256",
            scope="read write",
        )
        code_obj, _ = oauth_svc.approve_consent(
            session,
            ex_principal,
            pending_id=pending.pending_id,
            csrf_token=pending.csrf_token,
            scopes=["read", "write"],
        )
    ex_oauth = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code_obj.code,
            "redirect_uri": "https://assistant.example.com/cb",
            "client_id": dyn["client_id"],
            "code_verifier": verifier,
        },
    )
    assert ex_oauth.status_code == 200, ex_oauth.text
    oauth_tok_id = ex_oauth.json()["access_token"].split("_")[1]
    with db.SessionLocal() as session:
        oauth_row = session.get(Token, oauth_tok_id)
        assert oauth_row is not None and oauth_row.expires_at is not None
        assert oauth_row.expires_at <= soon

    # 4. A Partner's exchanged expiring session does NOT slide via Partner renewal.
    p_sec = client.post(
        f"{API}/sections", json={"name": "Partner Sec", "audience": "work"}, headers=admin
    ).json()
    assert (
        client.patch(
            f"{API}/sections/{p_sec['id']}", json={"private": True}, headers=admin
        ).status_code
        == 200
    )
    partner = client.post(
        f"{API}/accounts",
        json={"handle": "sam", "display_name": "Sam", "kind": "person", "role": "guest"},
        headers=admin,
    ).json()
    assert (
        client.put(
            f"{API}/shares",
            json={
                "account_id": partner["id"],
                "scope_kind": "section",
                "scope_id": p_sec["id"],
                "level": "partner",
            },
            headers=admin,
        ).status_code
        == 200
    )
    p_tok = client.post(
        f"{API}/accounts/{partner['id']}/tokens",
        json={"scopes": ["write"], "expires_at": soon.isoformat()},
        headers=admin,
    ).json()
    c_partner = TestClient(client.app)
    r_pex = c_partner.post(
        f"{API}/session/exchange", json={"token": p_tok["token"]}, headers=BROWSER
    )
    assert r_pex.status_code == 200, r_pex.text
    p_session_id = r_pex.json()["session_id"]
    assert c_partner.get(f"{API}/me").json()["session_expires_at"] is not None
    with db.SessionLocal() as session:
        p_acct = session.get(Account, partner["id"])
        p_sess = session.get(Token, p_session_id)
        assert p_acct is not None and p_sess is not None
        deadline = access.session_deadline(session, p_sess, p_acct)
        assert deadline is not None and deadline <= soon
        assert access.is_token_expired(session, p_sess, p_acct, now=soon + timedelta(minutes=1))


def test_exchanging_an_edit_limited_partner_token_does_not_restore_partner_authority(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    admin = _bearer(_bootstrap(client)["token"])
    sec = client.post(
        f"{API}/sections", json={"name": "Shared", "audience": "work"}, headers=admin
    ).json()
    private = client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=admin)
    assert private.status_code == 200, private.text
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Board"}, headers=admin
    ).json()

    # An ordinary Partner browser session, signed in through the invitation.
    inv = client.post(
        f"{API}/invitations",
        json={
            "section_id": sec["id"],
            "handle": "sam",
            "display_name": "Sam",
            "role": "guest",
            "level": "partner",
        },
        headers=admin,
    )
    assert inv.status_code == 201, inv.text
    c_partner = TestClient(client.app)
    accepted = c_partner.post(
        f"{API}/invitations/accept", json={"secret": inv.json()["secret"]}, headers=BROWSER
    )
    assert accepted.status_code == 200, accepted.text
    partner_id = c_partner.get(f"{API}/me").json()["account"]["id"]

    # The same person's API token, limited to edit, and the cookie session exchanged from it.
    limited = client.post(
        f"{API}/accounts/{partner_id}/tokens",
        json={"scopes": ["write"], "limit": {"level": "edit"}},
        headers=admin,
    )
    assert limited.status_code == 201, limited.text
    c_exchanged = TestClient(client.app)
    exchanged = c_exchanged.post(
        f"{API}/session/exchange", json={"token": limited.json()["token"]}, headers=BROWSER
    )
    assert exchanged.status_code == 200, exchanged.text

    def attempt(caller: TestClient, headers: dict[str, str], handle: str) -> tuple[int, int, int]:
        """Status of reading the section's access, inviting a guest to it, and filing a card."""
        return (
            caller.get(f"{API}/sections/{sec['id']}/access", headers=headers).status_code,
            caller.post(
                f"{API}/invitations",
                json={
                    "section_id": sec["id"],
                    "handle": handle,
                    "display_name": "Guest",
                    "role": "guest",
                    "level": "edit",
                },
                headers=headers,
            ).status_code,
            caller.post(
                f"{API}/items", json={"list_id": lst["id"], "title": "A card"}, headers=headers
            ).status_code,
        )

    bearer = _bearer(limited.json()["token"])
    assert attempt(TestClient(client.app), bearer, "guest-a") == (403, 403, 201)
    assert attempt(c_exchanged, BROWSER, "guest-b") == (403, 403, 201)
    assert attempt(c_partner, BROWSER, "guest-c") == (200, 201, 201)


def test_revoking_source_token_revokes_exchanged_sessions(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    acct_id = boot["account"]["id"]

    # Person API token exchanged into a cookie session.
    leaked = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["write"], "label": "leaked-pat"},
        headers=admin,
    ).json()
    c_person = TestClient(client.app)
    r_p = c_person.post(f"{API}/session/exchange", json={"token": leaked["token"]}, headers=BROWSER)
    assert r_p.status_code == 200
    person_sess_id = r_p.json()["session_id"]
    assert c_person.get(f"{API}/me").status_code == 200

    # Agent API token exchanged into a cookie session.
    bot = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "Bot", "kind": "agent"},
        headers=admin,
    ).json()
    bot_tok = client.post(
        f"{API}/accounts/{bot['id']}/tokens",
        json={"scopes": ["write"], "label": "bot-pat"},
        headers=admin,
    ).json()
    c_bot = TestClient(client.app)
    r_b = c_bot.post(f"{API}/session/exchange", json={"token": bot_tok["token"]}, headers=BROWSER)
    assert r_b.status_code == 200
    bot_sess_id = r_b.json()["session_id"]
    assert c_bot.get(f"{API}/me").status_code == 200

    # Revoking each source token immediately invalidates its exchanged cookie session.
    assert client.delete(f"{API}/tokens/{leaked['id']}", headers=admin).status_code == 204
    assert c_person.get(f"{API}/me").status_code == 401
    assert client.delete(f"{API}/tokens/{bot_tok['id']}", headers=admin).status_code == 204
    assert c_bot.get(f"{API}/me").status_code == 401

    with db.SessionLocal() as session:
        revoked_ids = set(
            session.scalars(select(Event.subject_id).where(Event.type == "token.revoked"))
        )
        assert person_sess_id in revoked_ids
        assert bot_sess_id in revoked_ids


def test_promoting_guest_clears_default_limit_and_restores_ui_authority(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration
    from slate.models import Source

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    boot = _bootstrap(client)
    admin = _bearer(boot["token"])
    sec = client.post(
        f"{API}/sections", json={"name": "Private", "audience": "work"}, headers=admin
    ).json()
    assert (
        client.patch(
            f"{API}/sections/{sec['id']}", json={"private": True}, headers=admin
        ).status_code
        == 200
    )
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Board"}, headers=admin
    ).json()

    # Invite a guest and accept the invite -> ordinary guest browser session with {"level": "edit"}.
    inv = client.post(
        f"{API}/invitations",
        json={
            "section_id": sec["id"],
            "handle": "sam",
            "display_name": "Sam",
            "role": "guest",
            "level": "edit",
        },
        headers=admin,
    ).json()
    c_guest = TestClient(client.app)
    acc_resp = c_guest.post(
        f"{API}/invitations/accept", json={"secret": inv["secret"]}, headers=BROWSER
    )
    assert acc_resp.status_code == 200, acc_resp.text
    guest_me = c_guest.get(f"{API}/me").json()
    sam_id = guest_me["account"]["id"]
    guest_sess_id = guest_me["token_id"]

    # Also give Sam a pinned/limited API token and exchange it; promotion must NOT widen it.
    pinned_tok = client.post(
        f"{API}/accounts/{sam_id}/tokens",
        json={"scopes": ["write"], "limit": {"list_ids": [lst["id"]], "level": "edit"}},
        headers=admin,
    ).json()
    c_pinned = TestClient(client.app)
    assert (
        c_pinned.post(
            f"{API}/session/exchange", json={"token": pinned_tok["token"]}, headers=BROWSER
        ).status_code
        == 200
    )

    # Promote Sam from guest -> member.
    assert (
        client.put(
            f"{API}/accounts/{sam_id}/role", json={"role": "member"}, headers=admin
        ).status_code
        == 200
    )
    with db.SessionLocal() as session:
        sess_row = session.get(Token, guest_sess_id)
        assert sess_row is not None and sess_row.limit_json is None

    # Meanwhile the exchanged pinned session stayed limited (cannot set password).
    assert (
        c_pinned.put(
            f"{API}/auth/password",
            json={"new_password": "blocked-pw-456"},
            headers=BROWSER,
        ).status_code
        == 403
    )

    # Sam's live browser session can now set a password and writes with Source.ui.
    r_pw = c_guest.put(
        f"{API}/auth/password",
        json={"new_password": "promoted-member-pw-123"},
        headers=BROWSER,
    )
    assert r_pw.status_code == 204, r_pw.text

    ui_headers = {**BROWSER, "X-Slate-Source": "ui"}
    sam_bot = c_guest.post(
        f"{API}/me/agents",
        json={"handle": "sam-bot", "display_name": "Sam Bot"},
        headers=ui_headers,
    )
    assert sam_bot.status_code == 201, sam_bot.text
    sam_bot_tok = c_guest.post(
        f"{API}/accounts/{sam_bot.json()['id']}/tokens",
        json={"scopes": ["write"]},
        headers=ui_headers,
    )
    assert sam_bot_tok.status_code == 201, sam_bot_tok.text
    sam_card = c_guest.post(
        f"{API}/items",
        json={"list_id": lst["id"], "title": "Sam's card"},
        headers=ui_headers,
    )
    assert sam_card.status_code == 201, sam_card.text
    r_comment = c_guest.post(
        f"{API}/items/{sam_card.json()['id']}/comments",
        json={"body_md": "Approved"},
        headers=ui_headers,
    )
    assert r_comment.status_code == 201, r_comment.text
    seen_by_bot = client.get(
        f"{API}/items/{sam_card.json()['id']}/comments",
        headers=_bearer(sam_bot_tok.json()["token"]),
    )
    assert seen_by_bot.status_code == 200, seen_by_bot.text
    assert seen_by_bot.json()[-1]["authorizes"] is True
    with db.SessionLocal() as session:
        ev = session.scalar(
            select(Event)
            .where(Event.type == "item.commented", Event.item_id == sam_card.json()["id"])
            .order_by(Event.id.desc())
        )
        assert ev is not None and ev.source == Source.ui

    # Promoting an invited guest directly from guest -> admin clears limit and adds admin scope.
    inv2 = client.post(
        f"{API}/invitations",
        json={
            "section_id": sec["id"],
            "handle": "lee",
            "display_name": "Lee",
            "role": "guest",
            "level": "edit",
        },
        headers=admin,
    ).json()
    c_lee = TestClient(client.app)
    acc2 = c_lee.post(f"{API}/invitations/accept", json={"secret": inv2["secret"]}, headers=BROWSER)
    assert acc2.status_code == 200
    lee_id = c_lee.get(f"{API}/me").json()["account"]["id"]
    assert (
        client.put(
            f"{API}/accounts/{lee_id}/role", json={"role": "admin"}, headers=admin
        ).status_code
        == 200
    )
    assert c_lee.get(f"{API}/members").status_code == 200


def test_device_link_from_exchanged_session_keeps_source_constraints(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration
    from slate.service import access

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    monkeypatch.setattr(collaboration, "attempts", collaboration.Attempts(limit=50, window=60))
    monkeypatch.setattr(
        collaboration, "preview_attempts", collaboration.Attempts(limit=50, window=60)
    )
    monkeypatch.setattr(settings, "updater_url", "http://127.0.0.1:9999")
    monkeypatch.setattr(settings, "updater_token", "updater-secret")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(202, json={"state": "running", "stage": "backing_up"})

    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": httpx.MockTransport(handler)}),
    )

    boot = _bootstrap(client, browser=True)
    admin = _bearer(boot["token"])
    acct_id = boot["account"]["id"]
    sec = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=admin
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Tasks"}, headers=admin
    ).json()
    bot = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "Bot", "kind": "agent"},
        headers=admin,
    ).json()

    # Exchange an expiring (2h) admin token, then create and accept a second-device link.
    soon = utcnow() + timedelta(hours=2)
    src = client.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["admin"], "label": "expiring-admin", "expires_at": soon.isoformat()},
        headers=admin,
    ).json()
    c_ex = TestClient(client.app)
    assert (
        c_ex.post(
            f"{API}/session/exchange", json={"token": src["token"]}, headers=BROWSER
        ).status_code
        == 200
    )

    link = c_ex.post(f"{API}/me/device-link", headers=BROWSER)
    assert link.status_code == 201, link.text
    secret = link.json()["secret"]

    # Also create a second link to test pre-acceptance source revocation.
    link_revoked = c_ex.post(f"{API}/me/device-link", headers=BROWSER).json()["secret"]

    c_dev2 = TestClient(client.app)
    prev = c_dev2.post(f"{API}/invitations/preview", json={"secret": secret}, headers=BROWSER)
    assert prev.status_code == 200, prev.text
    assert prev.json()["renews"] is False
    assert prev.json()["session_expires_at"] is not None

    acc = c_dev2.post(f"{API}/invitations/accept", json={"secret": secret}, headers=BROWSER)
    assert acc.status_code == 200, acc.text
    assert c_dev2.get(f"{API}/me").json()["session_exchanged"] is True

    # 1. Host update still requires confirm_password on the second-device session.
    r_no_pw = c_dev2.post(f"{API}/settings/updates/apply", json={"ref": "v0.3.0"}, headers=BROWSER)
    assert r_no_pw.status_code == 403
    assert "confirm_password" in r_no_pw.json()["detail"]
    r_with_pw = c_dev2.post(
        f"{API}/settings/updates/apply",
        json={"ref": "v0.3.0", "confirm_password": "correct-horse-battery-staple"},
        headers=BROWSER,
    )
    assert r_with_pw.status_code == 200, r_with_pw.text

    # 2. Tokens minted from the second-device session are still capped at <= soon.
    minted = c_dev2.post(
        f"{API}/accounts/{acct_id}/tokens",
        json={"scopes": ["admin"], "label": "from-dev2"},
        headers=BROWSER,
    )
    assert minted.status_code == 201, minted.text
    with db.SessionLocal() as session:
        tok_row = session.get(Token, minted.json()["id"])
        assert tok_row is not None and tok_row.expires_at is not None
        assert tok_row.expires_at <= soon

    # 3. Agent pairing is still refused on the second-device session.
    pair = c_dev2.post(
        f"{API}/agent-connections/pairings",
        json={"account_id": bot["id"], "label": "Laptop", "list_ids": [lst["id"]]},
        headers=BROWSER,
    )
    assert pair.status_code == 403, pair.text

    # 4. Revoking the original source token revokes both c_ex and c_dev2 and kills unused links.
    assert client.delete(f"{API}/tokens/{src['id']}", headers=admin).status_code == 204
    assert c_ex.get(f"{API}/me").status_code == 401
    assert c_dev2.get(f"{API}/me").status_code == 401
    assert (
        TestClient(client.app)
        .post(f"{API}/invitations/accept", json={"secret": link_revoked}, headers=BROWSER)
        .status_code
        == 410
    )

    # 5. Partner with an exchanged expiring token cannot gain sliding renewal via a device link.
    p_sec = client.post(
        f"{API}/sections", json={"name": "Partner Sec", "audience": "work"}, headers=admin
    ).json()
    assert (
        client.patch(
            f"{API}/sections/{p_sec['id']}", json={"private": True}, headers=admin
        ).status_code
        == 200
    )
    partner = client.post(
        f"{API}/accounts",
        json={"handle": "sam", "display_name": "Sam", "kind": "person", "role": "guest"},
        headers=admin,
    ).json()
    assert (
        client.put(
            f"{API}/shares",
            json={
                "account_id": partner["id"],
                "scope_kind": "section",
                "scope_id": p_sec["id"],
                "level": "partner",
            },
            headers=admin,
        ).status_code
        == 200
    )
    p_tok = client.post(
        f"{API}/accounts/{partner['id']}/tokens",
        json={"scopes": ["write"], "expires_at": soon.isoformat()},
        headers=admin,
    ).json()
    c_p1 = TestClient(client.app)
    assert (
        c_p1.post(
            f"{API}/session/exchange", json={"token": p_tok["token"]}, headers=BROWSER
        ).status_code
        == 200
    )
    p_link = c_p1.post(f"{API}/me/device-link", headers=BROWSER)
    assert p_link.status_code == 201, p_link.text
    c_p2 = TestClient(client.app)
    p_prev = c_p2.post(
        f"{API}/invitations/preview", json={"secret": p_link.json()["secret"]}, headers=BROWSER
    )
    assert p_prev.status_code == 200, p_prev.text
    assert p_prev.json()["renews"] is False
    assert p_prev.json()["session_expires_at"] is not None
    assert (
        c_p2.post(
            f"{API}/invitations/accept", json={"secret": p_link.json()["secret"]}, headers=BROWSER
        ).status_code
        == 200
    )
    p2_me = c_p2.get(f"{API}/me").json()
    assert p2_me["session_exchanged"] is True
    assert p2_me["session_expires_at"] is not None
    with db.SessionLocal() as session:
        p_acct = session.get(Account, partner["id"])
        p2_sess = session.get(Token, p2_me["token_id"])
        assert p_acct is not None and p2_sess is not None
        deadline = access.session_deadline(session, p2_sess, p_acct)
        assert deadline is not None and deadline <= soon


def test_password_change_with_revoke_api_tokens_from_exchanged_session_keeps_browser_signed_in(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate.api import auth_human, collaboration

    monkeypatch.setattr(auth_human, "exchange_attempts", collaboration.Attempts())
    monkeypatch.setattr(auth_human, "exchange_burst", collaboration.Attempts(limit=60, window=60))
    boot = _bootstrap(client, browser=True)
    src_tok = boot["token"]

    # Sign in on another browser by exchanging the owner API token.
    c_ex = TestClient(client.app)
    r_ex = c_ex.post(f"{API}/session/exchange", json={"token": src_tok}, headers=BROWSER)
    assert r_ex.status_code == 200, r_ex.text
    old_ex_cookie = c_ex.cookies.get("slate_session")
    assert old_ex_cookie
    assert c_ex.get(f"{API}/me").json()["session_exchanged"] is True

    # Change password with revoke_api_tokens=True: revokes the source API token, rotates to a
    # fresh direct browser session cookie, and keeps this browser signed in.
    r_pw = c_ex.put(
        f"{API}/auth/password",
        json={
            "current_password": "correct-horse-battery-staple",
            "new_password": "rotated-secure-password-77",
            "revoke_api_tokens": True,
        },
        headers=BROWSER,
    )
    assert r_pw.status_code == 204, r_pw.text

    # Current browser stays signed in on a fresh direct session (not exchanged).
    me_after = c_ex.get(f"{API}/me")
    assert me_after.status_code == 200, me_after.text
    assert me_after.json()["session_exchanged"] is False

    # Source API token, other browser sessions, and the old exchanged cookie are all revoked.
    assert client.get(f"{API}/me", headers=_bearer(src_tok)).status_code == 401
    assert client.get(f"{API}/me").status_code == 401
    assert (
        TestClient(client.app)
        .get(f"{API}/me", headers={"Cookie": f"slate_session={old_ex_cookie}"})
        .status_code
        == 401
    )
