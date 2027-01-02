"""Remote Streamable HTTP MCP OAuth 2.1 PKCE, named tool profiles and work payload contracts."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from conftest import API
from slate import mcp_server, mcp_tools
from slate.api import oauth as oauth_api
from slate.app import create_app
from slate.ratelimit import limiter
from slate.service import oauth as oauth_svc
from slate.settings import settings

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "clients" / "python"))
from slate_client import Slate  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_oauth_and_limits():
    oauth_svc.reset()
    oauth_api._register_attempts.clients.clear()
    oauth_api._token_attempts.clients.clear()
    limiter.reset()
    yield
    oauth_svc.reset()
    oauth_api._register_attempts.clients.clear()
    oauth_api._token_attempts.clients.clear()
    limiter.reset()


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )
    return verifier, challenge


def _extract_hidden(html_text: str, name: str) -> str:
    match = re.search(rf'name="{re.escape(name)}"\s+value="([^"]*)"', html_text)
    assert match, f"missing hidden input {name!r} in consent page"
    return match.group(1)


@asynccontextmanager
async def mcp_session(headers: dict[str, str], *, path: str = "/mcp", tools: str | None = None):
    previous = os.environ.get("SLATE_MCP_TOOLS")
    if tools is None:
        os.environ.pop("SLATE_MCP_TOOLS", None)
    else:
        os.environ["SLATE_MCP_TOOLS"] = tools
    try:
        app = create_app()
    finally:
        if previous is None:
            os.environ.pop("SLATE_MCP_TOOLS", None)
        else:
            os.environ["SLATE_MCP_TOOLS"] = previous
    async with app.state.mcp_manager.run():
        transport = httpx2.ASGITransport(app=app)
        async with (
            httpx2.AsyncClient(
                transport=transport, base_url="http://slate.example.com", headers=headers
            ) as hc,
            Client(
                streamable_http_client(f"http://slate.example.com{path}", http_client=hc)
            ) as mcp,
        ):
            yield mcp


async def _call(mcp: Client, tool: str, action: str | None = None, **params):
    args: dict = {"params": params} if params else {}
    if action is not None:
        args["action"] = action
    return await mcp.call_tool(tool, args)


def _ok(result):
    assert not result.is_error, result.content[0].text
    return json.loads(result.content[0].text)


def _err(result) -> str:
    assert result.is_error, result.content[0].text
    return result.content[0].text


# --- RFC 9728 / RFC 8414 discovery & DCR ---------------------------------------------------


def test_oauth_discovery_and_mcp_www_authenticate(client):
    r401 = client.post("/mcp", json={})
    assert r401.status_code == 401
    www_auth = r401.headers["www-authenticate"]
    assert www_auth.startswith("Bearer ")
    assert "/.well-known/oauth-protected-resource" in www_auth

    for path in (
        "/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/mcp",
    ):
        meta = client.get(path)
        assert meta.status_code == 200
        body = meta.json()
        assert body["resource"].endswith("/mcp")
        assert body["authorization_servers"] == ["http://testserver"]
        assert body["scopes_supported"] == ["read", "write"]
        assert body["bearer_methods_supported"] == ["header"]

    authz = client.get("/.well-known/oauth-authorization-server")
    assert authz.status_code == 200
    abody = authz.json()
    assert abody["issuer"] == "http://testserver"
    assert abody["authorization_endpoint"] == "http://testserver/oauth/authorize"
    assert abody["token_endpoint"] == "http://testserver/oauth/token"
    assert abody["registration_endpoint"] == "http://testserver/oauth/register"
    assert abody["revocation_endpoint"] == "http://testserver/oauth/revoke"
    assert abody["code_challenge_methods_supported"] == ["S256"]
    assert abody["token_endpoint_auth_methods_supported"] == ["none"]


def test_dynamic_client_registration_validation(client):
    ok = client.post(
        "/oauth/register",
        json={
            "client_name": "Personal Assistant",
            "redirect_uris": [
                "https://assistant.example.com/oauth/callback",
                "http://127.0.0.1:8765/callback",
            ],
        },
    )
    assert ok.status_code == 201, ok.text
    assert ok.json()["client_id"].startswith("oauth_")
    assert ok.json()["token_endpoint_auth_method"] == "none"

    bad_http = client.post(
        "/oauth/register",
        json={
            "client_name": "Bad",
            "redirect_uris": ["http://assistant.example.com/callback"],
        },
    )
    assert bad_http.status_code == 422

    bad_admin = client.post(
        "/oauth/register",
        json={
            "client_name": "AdminAttempt",
            "redirect_uris": ["https://assistant.example.com/cb"],
            "scope": "read write admin",
        },
    )
    assert bad_admin.status_code == 422


# --- OAuth 2.1 PKCE consent screen, scoped MCP access, BYO agent, rate limits --------------


async def test_oauth_pkce_flow_enforces_list_scope_guardrails_rate_limits_and_revoke(
    client, alex, todo, make_account
):
    other_sec = client.post(
        f"{API}/sections",
        json={"name": "Private Ops", "audience": "work"},
        headers=alex,
    ).json()
    hidden_list = client.post(
        f"{API}/lists",
        json={"section_id": other_sec["id"], "name": "Secret"},
        headers=alex,
    ).json()
    visible_item = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "Visible card"},
        headers=alex,
    ).json()
    hidden_item = client.post(
        f"{API}/items",
        json={"list_id": hidden_list["id"], "title": "Hidden card"},
        headers=alex,
    ).json()
    agent, _ = make_account("my-agent")

    reg = client.post(
        "/oauth/register",
        json={
            "client_name": "Cloud Assistant",
            "redirect_uris": ["https://assistant.example.com/callback"],
        },
    ).json()
    verifier, challenge = _pkce_pair()

    # Plain PKCE and mismatched redirect URI are refused directly (no redirect).
    plain = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": "https://assistant.example.com/callback",
            "code_challenge": challenge,
            "code_challenge_method": "plain",
        },
        headers=alex,
    )
    assert plain.status_code == 400

    mismatch = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": "https://evil.example.com/callback",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        headers=alex,
    )
    assert mismatch.status_code == 400

    # Human consent screen renders exact projects/lists, BYO agent option, and action guardrails.
    consent = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": "https://assistant.example.com/callback",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-42",
            "scope": "read write",
            "resource": "http://testserver/mcp",
        },
        headers=alex,
    )
    assert consent.status_code == 200
    assert consent.headers["x-frame-options"] == "DENY"
    assert "Cloud Assistant" in consent.text
    assert todo["name"] in consent.text
    assert "@my-agent" in consent.text
    assert "Action guardrails" in consent.text
    assert "delete tasks, docs or files for good" in consent.text

    pending_id = _extract_hidden(consent.text, "pending_id")
    csrf_token = _extract_hidden(consent.text, "csrf_token")

    # Approve scoped strictly to `todo` list as BYO agent `my-agent`.
    approved = client.post(
        "/oauth/authorize",
        data={
            "pending_id": pending_id,
            "csrf_token": csrf_token,
            "decision": "approve",
            "account_id": agent["id"],
            "scope": ["read", "write"],
            "list_ids": [todo["id"]],
            "level": "edit",
        },
        headers=alex,
        follow_redirects=False,
    )
    assert approved.status_code == 302
    loc = urlsplit(approved.headers["location"])
    qs = parse_qs(loc.query)
    assert loc.netloc == "assistant.example.com"
    assert qs["state"] == ["st-42"]
    code = qs["code"][0]

    # Wrong PKCE verifier fails and consumes the single-use code.
    bad_exchange = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "https://assistant.example.com/callback",
            "client_id": reg["client_id"],
            "code_verifier": secrets.token_urlsafe(48),
        },
    )
    assert bad_exchange.status_code == 400
    assert bad_exchange.json()["error"] == "invalid_grant"

    # Re-authorize and exchange with the matching PKCE verifier.
    consent2 = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": "https://assistant.example.com/callback",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "read write",
        },
        headers=alex,
    )
    approved2 = client.post(
        "/oauth/authorize",
        data={
            "pending_id": _extract_hidden(consent2.text, "pending_id"),
            "csrf_token": _extract_hidden(consent2.text, "csrf_token"),
            "decision": "approve",
            "account_id": agent["id"],
            "scope": ["read", "write"],
            "list_ids": [todo["id"]],
            "level": "edit",
        },
        headers=alex,
        follow_redirects=False,
    )
    code2 = parse_qs(urlsplit(approved2.headers["location"]).query)["code"][0]
    tok_resp = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code2,
            "redirect_uri": "https://assistant.example.com/callback",
            "client_id": reg["client_id"],
            "code_verifier": verifier,
        },
    )
    assert tok_resp.status_code == 200, tok_resp.text
    assert tok_resp.headers["cache-control"] == "no-store"
    token_data = tok_resp.json()
    access_token = token_data["access_token"]
    assert access_token.startswith("slate_")
    assert token_data["token_type"] == "Bearer"

    # Replay of the consumed code is rejected.
    replay = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code2,
            "redirect_uri": "https://assistant.example.com/callback",
            "client_id": reg["client_id"],
            "code_verifier": verifier,
        },
    )
    assert replay.status_code == 400

    # Use the OAuth token over Streamable HTTP MCP.
    oauth_headers = {"Authorization": f"Bearer {access_token}"}
    async with mcp_session(oauth_headers, path="/mcp?profile=project-collaborator") as mcp:
        listed = _ok(await _call(mcp, "slate_item", "list"))
        assert [i["id"] for i in listed] == [visible_item["id"]]
        assert "not found" in _err(await _call(mcp, "slate_item", "get", id=hidden_item["id"]))

        # Workspace agent deny-list is enforced on the BYO agent OAuth token.
        trashed = _ok(await _call(mcp, "slate_item", "trash", id=visible_item["id"]))
        assert trashed["trashed_at"]
        purge_err = _err(await _call(mcp, "slate_item", "purge", id=visible_item["id"]))
        assert "agents may not delete things for good" in purge_err

        # Per-token rate limits are enforced on MCP calls.
        prev_enabled = settings.rate_limit_enabled
        prev_read = settings.rate_limit_reads_per_minute
        settings.rate_limit_enabled = True
        settings.rate_limit_reads_per_minute = 1
        limiter.reset()
        try:
            _ok(await _call(mcp, "slate_list", "list"))
            limited = _err(await _call(mcp, "slate_list", "list"))
            assert "rate limit" in limited
        finally:
            settings.rate_limit_enabled = prev_enabled
            settings.rate_limit_reads_per_minute = prev_read
            limiter.reset()

    # Revoking the OAuth token immediately blocks `/mcp`.
    rev = client.post("/oauth/revoke", data={"token": access_token})
    assert rev.status_code == 200
    after_revoke = client.post("/mcp", headers=oauth_headers, json={})
    assert after_revoke.status_code == 401


def test_oauth_consent_denies_agent_caller_and_scopes_guest_view(client, alex, todo, make_account):
    agent, agent_h = make_account("my-agent")
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    guest_tok = client.post(
        f"{API}/accounts/{guest['id']}/tokens",
        json={"scopes": ["read", "write"]},
        headers=alex,
    ).json()["token"]
    guest_h = {"Authorization": f"Bearer {guest_tok}"}
    client.put(
        f"{API}/shares",
        json={
            "account_id": guest["id"],
            "scope_kind": "list",
            "scope_id": todo["id"],
            "level": "edit",
        },
        headers=alex,
    )
    secret_sec = client.post(
        f"{API}/sections", json={"name": "Hidden Sec", "audience": "work"}, headers=alex
    ).json()
    client.post(
        f"{API}/lists", json={"section_id": secret_sec["id"], "name": "Hidden List"}, headers=alex
    )

    reg = client.post(
        "/oauth/register",
        json={"client_name": "Assistant", "redirect_uris": ["https://assistant.example.com/cb"]},
    ).json()
    _, challenge = _pkce_pair()
    params = {
        "response_type": "code",
        "client_id": reg["client_id"],
        "redirect_uri": "https://assistant.example.com/cb",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "g1",
    }

    # Agent accounts cannot open human consent.
    r_agent = client.get("/oauth/authorize", params=params, headers=agent_h)
    assert r_agent.status_code == 403

    # Guest sees only their shared list and never workspace agents or hidden sections.
    r_guest = client.get("/oauth/authorize", params=params, headers=guest_h)
    assert r_guest.status_code == 200
    assert todo["name"] in r_guest.text
    assert "Hidden Sec" not in r_guest.text
    assert "Hidden List" not in r_guest.text
    assert agent["handle"] not in r_guest.text

    # Deny redirects with error=access_denied.
    denied = client.post(
        "/oauth/authorize",
        data={
            "pending_id": _extract_hidden(r_guest.text, "pending_id"),
            "csrf_token": _extract_hidden(r_guest.text, "csrf_token"),
            "decision": "deny",
        },
        headers=guest_h,
        follow_redirects=False,
    )
    assert denied.status_code == 302
    assert "error=access_denied" in denied.headers["location"]
    assert "state=g1" in denied.headers["location"]


def test_oauth_signin_binds_httponly_cookie_without_echoing_token_in_html(client, alex):
    """Interactive OAuth sign-in binds an HttpOnly consent cookie server-side and never echoes
    the user's personal bearer token back in hidden HTML inputs (including 422 re-renders)."""
    oauth_api._authorize_attempts.clients.clear()
    raw_token = alex["Authorization"].removeprefix("Bearer ")
    reg = client.post(
        "/oauth/register",
        json={
            "client_name": "Browser Assistant",
            "redirect_uris": ["https://assistant.example.com/callback"],
        },
    ).json()
    verifier, challenge = _pkce_pair()

    # Step 1: unauthenticated GET renders the sign-in screen.
    signin_page = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": "https://assistant.example.com/callback",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "cookie-1",
            "scope": "read write",
        },
    )
    assert signin_page.status_code == 200
    assert 'name="step" value="signin"' in signin_page.text
    pending_id = _extract_hidden(signin_page.text, "pending_id")
    csrf_token = _extract_hidden(signin_page.text, "csrf_token")

    # Step 2: sign in with personal token; consent page sets HttpOnly cookie and omits token HTML.
    consent = client.post(
        "/oauth/authorize",
        data={
            "pending_id": pending_id,
            "csrf_token": csrf_token,
            "step": "signin",
            "session_token": raw_token,
        },
    )
    assert consent.status_code == 200, consent.text
    assert raw_token not in consent.text
    assert 'name="session_token"' not in consent.text
    set_cookie = consent.headers.get("set-cookie", "")
    assert "slate_oauth_consent=" in set_cookie
    assert "httponly" in set_cookie.lower()
    assert "samesite=lax" in set_cookie.lower()
    assert "path=/oauth/authorize" in set_cookie.lower()
    consent_cookie = consent.cookies.get("slate_oauth_consent")
    assert consent_cookie

    # Step 3: 422 re-render (no scopes ticked) also never echoes any session_token in HTML.
    client.cookies.clear()
    rerender = client.post(
        "/oauth/authorize",
        data={"pending_id": pending_id, "csrf_token": csrf_token, "decision": "approve"},
        headers={"Cookie": f"slate_oauth_consent={consent_cookie}"},
    )
    assert rerender.status_code == 422
    assert raw_token not in rerender.text
    assert 'name="session_token"' not in rerender.text

    # Missing cookie is refused with 401 (even if session_token is supplied in the form body).
    no_cookie = client.post(
        "/oauth/authorize",
        data={
            "pending_id": pending_id,
            "csrf_token": csrf_token,
            "decision": "approve",
            "scope": ["read"],
            "session_token": raw_token,
        },
    )
    assert no_cookie.status_code == 401

    # Mismatched cookie is refused with 401.
    wrong_cookie = client.post(
        "/oauth/authorize",
        data={
            "pending_id": pending_id,
            "csrf_token": csrf_token,
            "decision": "approve",
            "scope": ["read"],
        },
        headers={"Cookie": "slate_oauth_consent=wrong-consent-cookie-value"},
    )
    assert wrong_cookie.status_code == 401

    # Valid cookie approves, clears the consent cookie, and issues an exchangeable code.
    approved = client.post(
        "/oauth/authorize",
        data={
            "pending_id": pending_id,
            "csrf_token": csrf_token,
            "decision": "approve",
            "scope": ["read"],
        },
        headers={"Cookie": f"slate_oauth_consent={consent_cookie}"},
        follow_redirects=False,
    )
    assert approved.status_code == 302, approved.text
    clear_hdr = approved.headers.get("set-cookie", "")
    assert "slate_oauth_consent=" in clear_hdr
    assert "max-age=0" in clear_hdr.lower()
    code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
    exchanged = client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": "https://assistant.example.com/callback",
            "client_id": reg["client_id"],
            "code_verifier": verifier,
        },
    )
    assert exchanged.status_code == 200, exchanged.text
    assert exchanged.json()["access_token"].startswith("slate_")


def test_oauth_consent_cookie_rejects_revoked_token_and_clears_on_deny(client, alex):
    oauth_api._authorize_attempts.clients.clear()
    me = client.get(f"{API}/me", headers=alex).json()["account"]
    extra = client.post(
        f"{API}/accounts/{me['id']}/tokens",
        json={"scopes": ["write"], "label": "temp-consent"},
        headers=alex,
    ).json()
    reg = client.post(
        "/oauth/register",
        json={
            "client_name": "RevokeCheck",
            "redirect_uris": ["https://assistant.example.com/callback"],
        },
    ).json()
    _, challenge = _pkce_pair()
    params = {
        "response_type": "code",
        "client_id": reg["client_id"],
        "redirect_uri": "https://assistant.example.com/callback",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "rev-1",
    }

    # Sign in with the extra personal token, then revoke it before approving.
    signin = client.get("/oauth/authorize", params=params)
    pid = _extract_hidden(signin.text, "pending_id")
    csrf = _extract_hidden(signin.text, "csrf_token")
    consent = client.post(
        "/oauth/authorize",
        data={
            "pending_id": pid,
            "csrf_token": csrf,
            "step": "signin",
            "session_token": extra["token"],
        },
    )
    assert consent.status_code == 200
    cookie = consent.cookies.get("slate_oauth_consent")
    assert cookie
    client.cookies.clear()

    assert client.delete(f"{API}/tokens/{extra['id']}", headers=alex).status_code == 204
    revoked_attempt = client.post(
        "/oauth/authorize",
        data={"pending_id": pid, "csrf_token": csrf, "decision": "approve", "scope": ["read"]},
        headers={"Cookie": f"slate_oauth_consent={cookie}"},
        follow_redirects=False,
    )
    assert revoked_attempt.status_code == 401

    # Denying after cookie sign-in clears the consent cookie.
    signin2 = client.get("/oauth/authorize", params=params)
    pid2 = _extract_hidden(signin2.text, "pending_id")
    csrf2 = _extract_hidden(signin2.text, "csrf_token")
    raw_alex = alex["Authorization"].removeprefix("Bearer ")
    consent2 = client.post(
        "/oauth/authorize",
        data={"pending_id": pid2, "csrf_token": csrf2, "step": "signin", "session_token": raw_alex},
    )
    assert consent2.status_code == 200
    deny_cookie = consent2.cookies["slate_oauth_consent"]
    client.cookies.clear()
    denied = client.post(
        "/oauth/authorize",
        data={"pending_id": pid2, "csrf_token": csrf2, "decision": "deny"},
        headers={"Cookie": f"slate_oauth_consent={deny_cookie}"},
        follow_redirects=False,
    )
    assert denied.status_code == 302
    assert "error=access_denied" in denied.headers["location"]
    clear_hdr = denied.headers.get("set-cookie", "")
    assert "slate_oauth_consent=" in clear_hdr
    assert "max-age=0" in clear_hdr.lower()


# --- Named MCP tool profiles ---------------------------------------------------------------


def test_named_mcp_tool_profiles():
    assert mcp_server.advertised_tools("") == list(mcp_tools.CORE)
    assert mcp_server.advertised_tools("core") == list(mcp_tools.CORE)
    assert mcp_server.advertised_tools("task-worker") == list(mcp_tools.PROFILES["task-worker"])
    assert mcp_server.advertised_tools("project-collaborator") == list(
        mcp_tools.PROFILES["project-collaborator"]
    )
    assert mcp_server.advertised_tools("full") == list(mcp_tools.TOOLS)
    assert mcp_server.advertised_tools("project-collaborator,slate_batch") == [
        *mcp_tools.PROFILES["project-collaborator"],
        "slate_batch",
    ]


async def test_http_mcp_profile_selection(client, alex):
    bad = client.post("/mcp?profile=unknown-profile", headers=alex, json={})
    assert bad.status_code == 400
    assert "unknown MCP profile" in bad.json()["detail"]

    async with mcp_session(alex, path="/mcp?profile=project-collaborator") as mcp:
        names = [t.name for t in (await mcp.list_tools()).tools]
        assert names == list(mcp_tools.PROFILES["project-collaborator"])
        assert "slate_doc" in names and "slate_chat" in names
        assert "slate_health" not in names
        assert "slate_health is not listed" in _err(await _call(mcp, "slate_health"))

    async with mcp_session(alex, path="/mcp?profile=task-worker") as mcp:
        names = [t.name for t in (await mcp.list_tools()).tools]
        assert names == list(mcp_tools.PROFILES["task-worker"])

    async with mcp_session(alex, path="/mcp?profile=full") as mcp:
        names = [t.name for t in (await mcp.list_tools()).tools]
        assert names == list(mcp_tools.TOOLS)


# --- Discriminated work payload (`kind: task | chat | doc`) & client parity ----------------


async def test_discriminated_work_payload_across_rest_mcp_and_python_client(
    client, alex, todo, make_account
):
    agent, agent_h = make_account("my-agent")
    token = agent_h["Authorization"].removeprefix("Bearer ")
    sdk = Slate("http://testserver", token, client=client)

    # Empty work returns kind=None.
    empty = sdk.next()
    assert empty["kind"] is None
    assert empty["item"] is None and empty["chat"] is None and empty["doc"] is None

    # Task work returns kind="task".
    card = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "Ship it", "assignees": [agent["id"]]},
        headers=alex,
    ).json()
    task_work = sdk.next(kinds=["task"])
    assert task_work["kind"] == "task"
    assert task_work["item"]["id"] == card["id"]
    assert task_work["chat"] is None and task_work["doc"] is None
    sdk.finish(card["id"], "done", "Done", run_id=task_work["lease"]["run_id"])

    # Chat mention returns kind="chat" and finishes via SDK chat helpers.
    channel = f"list:{todo['id']}"
    posted = client.post(
        f"{API}/channels/{channel}/messages",
        json={"body_md": "Hey @my-agent please check this"},
        headers=alex,
    )
    assert posted.status_code == 201, posted.text
    chat_work = sdk.next(kinds=["chat"])
    assert chat_work["kind"] == "chat"
    assert chat_work["chat"]["channel"] == channel
    assert chat_work["item"] is None and chat_work["doc"] is None
    chat_run_id = chat_work["chat"]["lease"]["run_id"]
    hb = sdk.chat_heartbeat(channel, run_id=chat_run_id)
    assert hb["run_id"] == chat_run_id
    finished_chat = sdk.chat_finish(channel, "done", "Checked!", run_id=chat_run_id)
    assert finished_chat["message"]["body_md"] == "Checked!"

    # Doc mention returns kind="doc" and works through both MCP and SDK doc helpers.
    doc = client.post(
        f"{API}/docs",
        json={
            "title": "Design Notes",
            "section_id": todo["section_id"],
            "body_md": "Please review @my-agent",
        },
        headers=alex,
    ).json()
    async with mcp_session(agent_h, path="/mcp?profile=project-collaborator") as mcp:
        mcp_doc_work = _ok(await _call(mcp, "slate_work", "next", kinds=["doc"]))
        assert mcp_doc_work["kind"] == "doc"
        assert mcp_doc_work["doc"]["doc_id"] == doc["id"]
        doc_run_id = mcp_doc_work["doc"]["lease"]["run_id"]
    doc_hb = sdk.doc_heartbeat(doc["id"], run_id=doc_run_id)
    assert doc_hb["run_id"] == doc_run_id
    finished_doc = sdk.doc_finish(doc["id"], "done", "Looks good!", run_id=doc_run_id)
    assert finished_doc["comment"]["body_md"] == "Looks good!"
