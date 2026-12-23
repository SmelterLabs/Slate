"""What a credential may do beyond reading and writing work: a limited, temporary or OAuth-issued
token never reaches the account behind it, and nobody reads another person's sign-in address."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from conftest import API, raw_write, workspace_events
from slate import webpush
from slate.api import oauth as oauth_api
from slate.db import SessionLocal
from slate.models import Account, PushDelivery, PushSubscription, Token, utcnow
from slate.service import oauth as oauth_svc
from slate.service import push
from slate.settings import settings

CALLBACK = "https://assistant.example.com/callback"
KEYS = {  # a made-up browser's
    "p256dh": webpush.b64url(
        webpush._raw_public(ec.generate_private_key(ec.SECP256R1()).public_key())
    ),
    "auth": webpush.b64url(secrets.token_bytes(16)),
}


@pytest.fixture(autouse=True)
def _fresh_oauth():
    def clear():
        oauth_svc.reset()
        for limiter in (
            oauth_api._register_attempts,
            oauth_api._token_attempts,
            oauth_api._authorize_attempts,
            oauth_api.token_attempts,
        ):
            limiter.clients.clear()

    clear()
    yield
    clear()


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _person(client, alex, handle: str, role: str = "member"):
    acct = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": "person", "role": role},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()
    return acct, _bearer(tok["token"])


def _token(client, alex, account_id: str, **body) -> dict[str, str]:
    r = client.post(
        f"{API}/accounts/{account_id}/tokens", json={"scopes": ["write"], **body}, headers=alex
    )
    assert r.status_code == 201, r.text
    return _bearer(r.json()["token"])


def _me(client, headers) -> dict:
    return client.get(f"{API}/me", headers=headers).json()


def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def _consent(client, headers, challenge: str) -> tuple[str, dict]:
    reg = client.post(
        "/oauth/register", json={"client_name": "Assistant", "redirect_uris": [CALLBACK]}
    ).json()
    page = client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": reg["client_id"],
            "redirect_uri": CALLBACK,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        },
        headers=headers,
    )
    assert page.status_code == 200, page.text
    hidden = {
        name: re.search(rf'name="{name}"\s+value="([^"]*)"', page.text).group(1)
        for name in ("pending_id", "csrf_token")
    }
    return reg["client_id"], hidden


def _approve(client, headers, hidden: dict, **form):
    return client.post(
        "/oauth/authorize",
        data={**hidden, "decision": "approve", "scope": ["read", "write"], **form},
        headers=headers,
        follow_redirects=False,
    )


def _exchange(client, client_id: str, approved, verifier: str):
    code = parse_qs(urlsplit(approved.headers["location"]).query)["code"][0]
    return client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": CALLBACK,
            "client_id": client_id,
            "code_verifier": verifier,
        },
    )


def _oauth_token(client, headers, **form) -> dict[str, str]:
    verifier, challenge = _pkce()
    client_id, hidden = _consent(client, headers, challenge)
    approved = _approve(client, headers, hidden, **form)
    assert approved.status_code == 302, approved.text
    out = _exchange(client, client_id, approved, verifier)
    assert out.status_code == 200, out.text
    return _bearer(out.json()["access_token"])


# --- An agent narrowed by its owner ---------------------------------------------------------


def _admin_agent(client, alex, scope: dict) -> tuple[dict, dict[str, str]]:
    agent = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "Bot", "kind": "agent", "role": "admin"},
        headers=alex,
    ).json()
    r = client.patch(f"{API}/accounts/{agent['id']}", json={"scope": scope}, headers=alex)
    assert r.status_code == 200, r.text
    return agent, _token(client, alex, agent["id"], scopes=["admin"])


def test_an_admin_agent_confined_to_a_list_is_no_admin_and_cannot_free_itself(client, alex, todo):
    agent, bot = _admin_agent(client, alex, {"list_ids": [todo["id"]]})
    free = client.patch(f"{API}/accounts/{agent['id']}", json={"scope": None}, headers=bot)
    assert free.status_code == 403
    assert client.get(f"{API}/accounts", headers=bot).status_code == 403
    alex_id = _me(client, alex)["account"]["id"]
    other = client.get(f"{API}/agent-connections?account_id={alex_id}", headers=bot)
    assert other.status_code == 403


def test_an_agent_cannot_lift_the_actions_denied_to_it(client, alex):
    agent, bot = _admin_agent(client, alex, {"denied_actions": ["automations"]})
    r = client.patch(f"{API}/accounts/{agent['id']}", json={"scope": None}, headers=bot)
    assert r.status_code == 403
    with SessionLocal() as s:
        assert s.get(Account, agent["id"]).scope_json == {"denied_actions": ["automations"]}


# --- A token limited to some lists ----------------------------------------------------------


def test_a_limited_token_cannot_change_what_belongs_to_the_whole_account(client, alex, todo):
    me = _me(client, alex)["account"]
    limited = _token(client, alex, me["id"], limit={"list_ids": [todo["id"]]})
    for prefs in ({"email_to": "elsewhere@example.com"}, {"email_reasons": ["mention"]}):
        assert client.patch(f"{API}/me/prefs", json=prefs, headers=limited).status_code == 403
    assert client.patch(f"{API}/me/prefs", json={"theme": "dark"}, headers=limited).status_code == (
        200
    )
    device = {"endpoint": "https://push.example.com/one", "keys": KEYS}
    assert client.post(f"{API}/push/subscriptions", json=device, headers=limited).status_code == 403
    assert client.delete(f"{API}/me", headers=limited).status_code == 403
    assert client.get(f"{API}/sessions", headers=limited).json() == []


def test_a_limited_token_cannot_make_or_change_an_automation(client, alex, todo):
    me = _me(client, alex)["account"]
    limited = _token(client, alex, me["id"], limit={"list_ids": [todo["id"]]})
    rule = {
        "name": "Tell me",
        "list_id": todo["id"],
        "trigger": {"type": "task_created"},
        "actions": [{"type": "comment", "body": "hello"}],
    }
    refused = client.post(f"{API}/automations", json=rule, headers=limited)
    assert refused.status_code == 403, refused.text
    made = client.post(f"{API}/automations", json=rule, headers=alex)
    assert made.status_code == 201, made.text
    path = f"{API}/automations/{made.json()['id']}"
    assert client.patch(path, json={"name": "Mine"}, headers=limited).status_code == 403


# --- A temporary token ----------------------------------------------------------------------


def test_a_token_made_with_an_expiring_token_ends_no_later(client, alex, todo):
    acct, _ = _person(client, alex, "alex-member")
    soon = utcnow() + timedelta(hours=2)
    temp = _token(client, alex, acct["id"], expires_at=soon.isoformat())
    bot = client.post(
        f"{API}/me/agents", json={"handle": "my-agent", "display_name": "Bot"}, headers=temp
    ).json()
    made = client.post(
        f"{API}/accounts/{bot['id']}/tokens", json={"scopes": ["write"]}, headers=temp
    )
    assert made.status_code == 201, made.text
    with SessionLocal() as s:
        assert s.get(Token, made.json()["id"]).expires_at <= soon
    pair = client.post(
        f"{API}/agent-connections/pairings",
        json={"account_id": bot["id"], "label": "Laptop", "list_ids": [todo["id"]]},
        headers=temp,
    )
    assert pair.status_code == 403, pair.text


# --- A remote assistant's token -------------------------------------------------------------


def test_an_assistants_token_cannot_act_on_the_account_that_approved_it(client, alex):
    assistant = _oauth_token(client, alex)
    me = _me(client, assistant)["account"]
    refused = [
        client.put(
            f"{API}/auth/password", json={"new_password": "correct horse 1"}, headers=assistant
        ),
        client.put(f"{API}/auth/email", json={"email": "new@example.com"}, headers=assistant),
        client.patch(
            f"{API}/me/prefs", json={"email_to": "elsewhere@example.com"}, headers=assistant
        ),
        client.post(f"{API}/me/calendar-feed", headers=assistant),
        client.post(
            f"{API}/push/subscriptions",
            json={"endpoint": "https://push.example.com/two", "keys": KEYS},
            headers=assistant,
        ),
        client.post(
            f"{API}/me/agents",
            json={"handle": "my-agent", "display_name": "Bot"},
            headers=assistant,
        ),
        client.post(
            f"{API}/accounts/{me['id']}/tokens", json={"scopes": ["write"]}, headers=assistant
        ),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)


def test_an_assistant_acting_as_a_person_follows_the_agent_rules(client, alex, todo):
    assistant = _oauth_token(client, alex)
    made = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "From chat"}, headers=assistant
    )
    assert made.status_code == 201, made.text
    path, archive = f"{API}/lists/{todo['id']}", {"archived": True}
    refused = client.patch(path, json=archive, headers=assistant)
    assert refused.status_code == 403, refused.text
    assert client.patch(path, json=archive, headers=alex).status_code == 200


def test_an_assistants_token_cannot_approve_another_assistant(client, alex):
    assistant = _oauth_token(client, alex)
    _, challenge = _pkce()
    _, hidden = _consent(client, alex, challenge)
    assert _approve(client, assistant, hidden).status_code == 403
    known = client.post(
        f"{API}/oauth/clients",
        json={"name": "Assistant", "redirect_uris": [CALLBACK]},
        headers=alex,
    ).json()
    again = client.post(
        f"{API}/oauth/authorize",
        json={"client_id": known["id"], "redirect_uri": CALLBACK, "code_challenge": challenge},
        headers=assistant,
    )
    assert again.status_code == 403


def test_an_approval_outlives_neither_the_token_nor_the_role_behind_it(client, alex, make_account):
    acct, _ = _person(client, alex, "alex-member")
    soon = utcnow() + timedelta(hours=2)
    temp = _token(client, alex, acct["id"], expires_at=soon.isoformat())
    assistant = _oauth_token(client, temp)
    token_id = assistant["Authorization"].split("_")[1]
    with SessionLocal() as s:
        assert s.get(Token, token_id).expires_at <= soon

    bot, _ = make_account("my-agent")
    admin, _ = _person(client, alex, "alex-admin", role="admin")
    admin_headers = _token(client, alex, admin["id"], scopes=["admin"])
    verifier, challenge = _pkce()
    client_id, hidden = _consent(client, admin_headers, challenge)
    approved = _approve(client, admin_headers, hidden, account_id=bot["id"])
    assert approved.status_code == 302, approved.text
    demoted = client.put(
        f"{API}/accounts/{admin['id']}/role", json={"role": "member"}, headers=alex
    )
    assert demoted.status_code == 200, demoted.text
    assert _exchange(client, client_id, approved, verifier).status_code == 400


def test_revoking_a_client_ends_the_tokens_it_was_given(client, alex):
    known = client.post(
        f"{API}/oauth/clients",
        json={"name": "Assistant", "redirect_uris": [CALLBACK]},
        headers=alex,
    ).json()
    verifier, challenge = _pkce()
    code = client.post(
        f"{API}/oauth/authorize",
        json={"client_id": known["id"], "redirect_uri": CALLBACK, "code_challenge": challenge},
        headers=alex,
    ).json()["code"]
    token = client.post(
        f"{API}/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": known["id"],
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        },
    ).json()["access_token"]
    assert client.get(f"{API}/me", headers=_bearer(token)).status_code == 200
    assert client.delete(f"{API}/oauth/clients/{known['id']}", headers=alex).status_code == 204
    assert client.get(f"{API}/me", headers=_bearer(token)).status_code == 401


def test_choosing_one_list_grants_only_that_list(client, alex, todo):
    section = client.post(
        f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=alex
    ).json()
    chosen = client.post(
        f"{API}/lists", json={"section_id": section["id"], "name": "Chosen"}, headers=alex
    ).json()
    client.post(f"{API}/lists", json={"section_id": section["id"], "name": "Other"}, headers=alex)
    me = _me(client, alex)["account"]
    narrowed = _token(client, alex, me["id"], limit={"section_ids": [section["id"]]})
    assistant = _oauth_token(client, narrowed, list_ids=[chosen["id"]])
    seen = client.get(f"{API}/lists", headers=assistant).json()
    assert [row["name"] for row in seen] == ["Chosen"]


def test_consent_with_every_scope_unticked_grants_nothing(client, alex, todo):
    _, challenge = _pkce()
    _, hidden = _consent(client, alex, challenge)
    refused = _approve(client, alex, hidden, scope=[], list_ids=[todo["id"]], level="view")
    assert refused.status_code == 422 and "tick at least one scope" in refused.text
    # What was picked stays picked, so the next press does not grant every list.
    assert re.findall(r'value="([^"]*)" checked', refused.text) == [todo["id"]]
    assert re.findall(r'value="([^"]*)" selected', refused.text) == ["view"]
    assert _approve(client, alex, hidden).status_code == 302  # the request still stands


def test_the_consent_form_may_send_the_browser_back_to_the_assistant(client, alex):
    """A browser checks the redirect that answers a form against the page's `form-action`."""
    reg = client.post(
        "/oauth/register", json={"client_name": "Assistant", "redirect_uris": [CALLBACK]}
    ).json()
    query = {
        "response_type": "code",
        "client_id": reg["client_id"],
        "redirect_uri": CALLBACK,
        "code_challenge": _pkce()[1],
        "code_challenge_method": "S256",
    }
    page = client.get("/oauth/authorize", params=query, headers=alex)
    policy = page.headers["content-security-policy"]
    assert "form-action 'self' https://assistant.example.com;" in policy


@pytest.mark.parametrize(
    "uri",
    [
        "https://assistant.example.com@evil.example.net/cb",
        "https://assistant.example.com\\@evil.example.net/cb",
        "https://assistant.example.com/\ncb",
    ],
)
def test_a_redirect_address_that_disguises_its_host_is_refused(client, alex, uri):
    dynamic = client.post("/oauth/register", json={"client_name": "A", "redirect_uris": [uri]})
    assert dynamic.status_code == 422
    managed = client.post(
        f"{API}/oauth/clients", json={"name": "A", "redirect_uris": [uri]}, headers=alex
    )
    assert managed.status_code == 422


def test_one_address_cannot_push_out_other_peoples_clients_or_requests(client):
    mine = oauth_svc.register_client(client_name="Mine", redirect_uris=[CALLBACK], address="a")
    for _ in range(oauth_svc.MAX_CLIENTS + 5):
        oauth_svc.register_client(client_name="Flood", redirect_uris=[CALLBACK], address="b")
    assert oauth_svc.get_client(mine.client_id) is not None
    codes = [client.get("/oauth/authorize").status_code for _ in range(12)]
    assert codes[0] == 400 and codes[-1] == 429


# --- What agents may do to accounts ---------------------------------------------------------


def test_an_admin_agent_cannot_erase_a_person(client, alex):
    _, bot = _admin_agent(client, alex, {"denied_actions": ["export"]})
    person, _ = _person(client, alex, "alex-member")
    assert client.delete(f"{API}/accounts/{person['id']}", headers=bot).status_code == 403
    with SessionLocal() as s:
        assert s.get(Account, person["id"]).handle == "alex-member"


def test_an_agent_that_may_share_but_not_issue_tokens_cannot_invite(client, alex):
    _, bot = _admin_agent(client, alex, {"denied_actions": ["export"]})
    r = client.put(f"{API}/settings/agents", json={"denied": ["tokens"]}, headers=alex)
    assert r.status_code == 200, r.text
    waiting = {"handle": "alex-member", "display_name": "Alex Member", "kind": "person"}
    assert client.post(f"{API}/accounts", json=waiting, headers=alex).status_code == 201
    invite = {"handle": "alex-member", "display_name": "Alex Member", "role": "member"}
    invited = client.post(f"{API}/invitations", json=invite, headers=bot)
    assert invited.status_code == 403, invited.text
    assert client.post(f"{API}/invitations", json=invite, headers=alex).status_code == 201


def test_a_member_cannot_turn_back_on_an_agent_an_admin_disabled(client, alex):
    _, pat = _person(client, alex, "alex-member")
    bot = client.post(
        f"{API}/me/agents", json={"handle": "my-agent", "display_name": "Bot"}, headers=pat
    ).json()
    path = f"{API}/accounts/{bot['id']}"
    assert client.patch(path, json={"disabled": True}, headers=pat).status_code == 200
    assert client.patch(path, json={"disabled": False}, headers=pat).status_code == 200
    assert client.patch(path, json={"disabled": True}, headers=alex).status_code == 200
    assert client.patch(path, json={"disabled": False}, headers=pat).status_code == 403
    assert client.patch(path, json={"disabled": False}, headers=alex).status_code == 200


def test_an_erased_account_stays_erased(client, alex):
    person, _ = _person(client, alex, "alex-member")
    assert client.delete(f"{API}/accounts/{person['id']}", headers=alex).status_code == 204
    back = client.patch(f"{API}/accounts/{person['id']}", json={"disabled": False}, headers=alex)
    assert back.status_code == 422


# --- Who reads a sign-in address ------------------------------------------------------------


def test_nobody_reads_a_sign_in_address_from_the_event_log(client, alex):
    _, pat = _person(client, alex, "alex-member")
    secret = "private.person@example.com"
    client.put(f"{API}/auth/email", json={"email": secret}, headers=alex)
    invited = client.post(
        f"{API}/invitations",
        json={
            "handle": "alex-guest",
            "display_name": "Alex Guest",
            "role": "member",
            "email": secret[1:],
        },
        headers=alex,
    )
    assert invited.status_code == 201, invited.text
    assert invited.json()["email"] == secret[1:]  # the admin who invites still sees it
    # An event an older version recorded with the address in it.
    account_id = _me(client, alex)["account"]["id"]
    raw_write(
        "INSERT INTO events (id, at, actor_id, source, type, subject_id, field, before_json, "
        "after_json) VALUES ('0ZZZZZZZZZZZZZZZZZZZZZZZZZ', :at, :a, 'api', 'account.updated', "
        ":a, 'email', 'null', :after)",
        {
            "at": "2026-01-01T00:00:00.000000Z",
            "a": account_id,
            "after": json.dumps(secret),
        },
    )
    audit = client.get(f"{API}/audit?limit=100", headers=alex).text
    assert "changed email of" in audit and "renamed" not in audit
    for headers in (pat, alex):
        for path in ("events?limit=500", "audit?limit=100", "audit.csv"):
            r = client.get(f"{API}/{path}", headers=headers)
            assert r.status_code == 200, r.text
            assert "example.com" not in r.text, path
    assert workspace_events(client, alex, "invitation.created")
    assert workspace_events(client, pat, "invitation.created") == []


# --- A device belongs to the sign-in that added it ------------------------------------------


def test_a_device_stops_getting_notifications_when_its_token_is_revoked(client, alex, monkeypatch):
    monkeypatch.setattr(settings, "push_enabled", True)
    me = _me(client, alex)["account"]
    phone = _token(client, alex, me["id"], scopes=["admin"])
    r = client.post(
        f"{API}/push/subscriptions",
        json={"endpoint": "https://push.example.com/phone", "keys": KEYS},
        headers=phone,
    )
    assert r.status_code == 201, r.text
    token_id = phone["Authorization"].split("_")[1]
    assert client.delete(f"{API}/tokens/{token_id}", headers=alex).status_code == 204
    sent: list[str] = []

    def send(endpoint, *_args, **_kwargs):
        sent.append(endpoint)
        return 201

    with SessionLocal() as s:
        push.process(s, send)
        assert s.scalars(select(PushDelivery)).all() == []
        assert s.scalars(select(PushSubscription)).all() == []
    assert client.post(f"{API}/push/test", headers=alex).json() == []
    assert sent == []
