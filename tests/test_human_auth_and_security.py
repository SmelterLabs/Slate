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


def test_sse_cookie_session_no_query_token_and_deprecation_header(client: TestClient) -> None:
    from slate.api.events import stream_auth

    boot = _bootstrap(client, browser=True)
    # Cookie session authenticates stream_auth with no query token
    with client.stream("GET", f"{API}/events/stream") as resp:
        assert resp.status_code == 200
        assert "deprecation" not in {k.lower() for k in resp.headers}
        # Read first line (comment: ready) and close
        for line in resp.iter_lines():
            if line:
                break

    # Query ?token= still works for backward compatibility, with Deprecation header
    c2 = TestClient(client.app)
    with c2.stream("GET", f"{API}/events/stream?token={boot['token']}") as resp:
        assert resp.status_code == 200
        assert resp.headers.get("deprecation") == "true"
        for line in resp.iter_lines():
            if line:
                break
    assert callable(stream_auth)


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
