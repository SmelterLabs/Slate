"""Workspace AI settings, encrypted credentials, ChatGPT OAuth, live model discovery,
and multi-provider AI task creation dispatch."""

from __future__ import annotations

import base64
import json
import urllib.parse

import httpx
import pytest
from sqlalchemy import select

from conftest import API
from slate import crypto
from slate.models import Account, Event, Source, WorkspaceSetting
from slate.service import ai_settings, aiadd
from slate.service.core import Actor
from slate.service.errors import Invalid
from slate.settings import settings


def _make_id_token(email: str) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps({"email": email}).encode()).rstrip(b"=").decode()
    return f"{hdr}.{body}.sig"


@pytest.fixture
def secret_key(monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "a1" * 32)


def test_ai_settings_admin_only_and_encrypts_api_key(
    client, alex, make_account, db, monkeypatch, secret_key
):
    monkeypatch.setattr(settings, "ai_provider", "")
    monkeypatch.setattr(settings, "ai_api_key", "")
    monkeypatch.setattr(settings, "ai_url", "")

    _, m_hdr = make_account("sam", ("write",), kind="person")
    _, a_hdr = make_account("my-agent", ("admin",), kind="agent")

    assert client.get(f"{API}/settings/ai", headers=m_hdr).status_code == 403
    assert (
        client.put(f"{API}/settings/ai", json={"enabled": True}, headers=m_hdr).status_code == 403
    )
    assert client.get(f"{API}/settings/ai", headers=a_hdr).status_code == 403
    assert (
        client.put(f"{API}/settings/ai", json={"enabled": True}, headers=a_hdr).status_code == 403
    )

    # Initially inactive.
    r = client.get(f"{API}/settings/ai", headers=alex)
    assert r.status_code == 200
    assert r.json()["active"] is False
    assert r.json()["source"] == "none"
    assert client.get(f"{API}/me", headers=alex).json()["ai_add"] is False

    # Save Anthropic key -> encrypted at rest, never exposed in response or event log.
    secret_val = "sk-ant-test-super-secret-value"
    r = client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "anthropic",
            "model": "claude-sonnet-5-5",
            "api_key": secret_val,
        },
        headers=alex,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["active"] is True
    assert body["source"] == "db"
    assert body["provider"] == "anthropic"
    assert body["model"] == "claude-sonnet-5-5"
    assert body["has_api_key"] is True
    assert secret_val not in json.dumps(body)

    # /me now reports ai_add=True.
    assert client.get(f"{API}/me", headers=alex).json()["ai_add"] is True

    # Raw DB row has encrypted blob, never plaintext.
    db.expire_all()
    row = db.get(WorkspaceSetting, ai_settings.KEY)
    assert row is not None
    assert "api_key_enc" in row.value_json
    assert secret_val not in json.dumps(row.value_json)

    # Event log has settings.changed with no secret leak.
    ev = db.scalar(
        select(Event)
        .where(Event.type == "settings.changed", Event.field == ai_settings.KEY)
        .order_by(Event.id.desc())
    )
    assert ev is not None
    assert secret_val not in json.dumps({"before": ev.before_json, "after": ev.after_json})
    assert ev.after_json["has_api_key"] is True
    assert ev.after_json["active"] is True

    # Clearing API key deactivates cloud provider.
    r = client.put(f"{API}/settings/ai", json={"clear_api_key": True}, headers=alex)
    assert r.status_code == 200
    assert r.json()["has_api_key"] is False
    assert r.json()["active"] is False


def test_ai_settings_requires_secret_key_for_api_key(client, alex, monkeypatch):
    monkeypatch.setattr(settings, "secret_key", "")
    r = client.put(
        f"{API}/settings/ai",
        json={"enabled": True, "provider": "openai", "api_key": "sk-test"},
        headers=alex,
    )
    assert r.status_code == 422
    assert "SLATE_SECRET_KEY" in r.json()["detail"]


def test_chatgpt_oauth_flow_and_refresh(client, alex, db, monkeypatch, secret_key):
    def handler(req: httpx.Request) -> httpx.Response:
        assert str(req.url) == ai_settings.OPENAI_TOKEN_URL
        form = urllib.parse.parse_qs(req.content.decode())
        grant = form["grant_type"][0]
        if grant == "authorization_code":
            assert form["code"][0] == "auth-code-123"
            assert form["code_verifier"][0]
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-access-1",
                    "refresh_token": "tok-refresh-1",
                    "expires_in": 3600,
                    "client_id": "issued-client-99",
                    "id_token": _make_id_token("alex@example.com"),
                },
            )
        if grant == "refresh_token":
            assert form["refresh_token"][0] == "tok-refresh-1"
            return httpx.Response(
                200,
                json={
                    "access_token": "tok-access-2",
                    "refresh_token": "tok-refresh-2",
                    "expires_in": 3600,
                },
            )
        return httpx.Response(400)

    monkeypatch.setattr(ai_settings, "transport", httpx.MockTransport(handler))

    start = client.post(f"{API}/settings/ai/oauth/start", headers=alex)
    assert start.status_code == 200
    sdata = start.json()
    assert sdata["authorize_url"].startswith(ai_settings.OPENAI_AUTH_URL)
    assert "code_challenge_method=S256" in sdata["authorize_url"]
    state = sdata["state"]

    cb_url = f"http://localhost:1455/auth/callback?code=auth-code-123&state={state}"
    done = client.post(
        f"{API}/settings/ai/oauth/complete",
        json={"callback": cb_url, "state": state},
        headers=alex,
    )
    assert done.status_code == 200
    body = done.json()
    assert body["provider"] == "chatgpt-oauth"
    assert body["active"] is True
    assert body["oauth_connected"] is True
    assert body["oauth_account"] == "alex@example.com"
    assert "tok-access-1" not in json.dumps(body)
    assert "tok-refresh-1" not in json.dumps(body)

    # Refresh works when expired.
    db.expire_all()
    resolved = ai_settings.resolve(db)
    assert resolved.oauth is not None
    expired = {**resolved.oauth, "expires_at": 1}
    refreshed = ai_settings.refresh_chatgpt_token(expired)
    assert refreshed["access_token"] == "tok-access-2"
    assert refreshed["refresh_token"] == "tok-refresh-2"
    # The refreshed sign-in is stored: the next call starts from the new refresh token.
    db.expire_all()
    assert ai_settings.resolve(db).oauth["refresh_token"] == "tok-refresh-2"
    # No event shows the account's email or a full address to the whole workspace.
    events = db.scalars(select(Event).where(Event.type == "settings.changed")).all()
    assert events and "alex@example.com" not in json.dumps([e.after_json for e in events])

    # Disconnect removes OAuth state.
    disc = client.post(f"{API}/settings/ai/oauth/disconnect", headers=alex)
    assert disc.status_code == 200
    assert disc.json()["oauth_connected"] is False
    assert disc.json()["active"] is False


def test_discover_models_across_providers(client, alex, monkeypatch, secret_key):
    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if "api.anthropic.com/v1/models" in url:
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5"}]},
            )
        if "api.openai.com/v1/models" in url:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "gpt-5.4-mini"},
                        {"id": "text-embedding-3-small"},
                        {"id": "o3-mini"},
                    ]
                },
            )
        if "generativelanguage.googleapis.com" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/embedding-001",
                            "displayName": "Embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if "11434/api/tags" in url:
            return httpx.Response(200, json={"models": [{"name": "llama3.2:latest"}]})
        if "11435/models" in url:
            return httpx.Response(200, json={"models": [{"id": "sonnet", "label": "Sonnet (5.5)"}]})
        return httpx.Response(404)

    monkeypatch.setattr(ai_settings, "transport", httpx.MockTransport(handler))

    r1 = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "anthropic", "api_key": "sk-ant"},
        headers=alex,
    )
    assert r1.json()["models"] == [{"id": "claude-sonnet-5-5", "label": "Claude Sonnet 5.5"}]

    r2 = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "openai", "api_key": "sk-oai"},
        headers=alex,
    )
    ids2 = [m["id"] for m in r2.json()["models"]]
    assert "gpt-5.4-mini" in ids2
    assert "o3-mini" in ids2
    assert "text-embedding-3-small" not in ids2

    r3 = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "gemini", "api_key": "gem-key"},
        headers=alex,
    )
    assert r3.json()["models"] == [{"id": "gemini-2.5-flash", "label": "Gemini 2.5 Flash"}]

    monkeypatch.setattr(settings, "outbound_private_targets", True)

    r4 = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "ollama", "url": "http://localhost:11434"},
        headers=alex,
    )
    assert r4.json()["models"] == [{"id": "llama3.2:latest", "label": "llama3.2:latest"}]

    r5 = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "claude-cli", "url": "http://localhost:11435"},
        headers=alex,
    )
    assert r5.json()["models"] == [{"id": "sonnet", "label": "Sonnet (5.5)"}]


def test_ai_add_dispatches_openai_gemini_and_cli_bridge(
    client, alex, todo, monkeypatch, secret_key
):
    list_id = todo["id"]

    # 1. OpenAI chat completions JSON mode
    def oai_handler(req: httpx.Request) -> httpx.Response:
        assert "/v1/chat/completions" in str(req.url)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": json.dumps({"title": "Buy milk", "list_id": list_id})}}
                ]
            },
        )

    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(oai_handler))
    client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "openai",
            "model": "gpt-5.4-mini",
            "api_key": "sk-oai-test",
        },
        headers=alex,
    )
    r = client.post(f"{API}/items/ai", json={"text": "buy milk"}, headers=alex)
    assert r.status_code == 201
    assert r.headers.get("X-Slate-AI-Fallback") is None
    assert r.json()["title"] == "Buy milk"

    # Test connection endpoint also succeeds against the mocked provider.
    t = client.post(f"{API}/settings/ai/test", json={}, headers=alex)
    assert t.status_code == 200
    assert t.json()["ok"] is True

    # 2. Gemini generateContent
    def gem_handler(req: httpx.Request) -> httpx.Response:
        assert "generativelanguage.googleapis.com" in str(req.url)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": json.dumps({"title": "Call dentist", "list_id": list_id})}
                            ]
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(gem_handler))
    client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "gemini",
            "model": "gemini-2.5-flash",
            "api_key": "gem-key",
        },
        headers=alex,
    )
    r = client.post(f"{API}/items/ai", json={"text": "call dentist"}, headers=alex)
    assert r.status_code == 201
    assert r.headers.get("X-Slate-AI-Fallback") is None
    assert r.json()["title"] == "Call dentist"

    # 3. Claude CLI via host bridge
    monkeypatch.setattr(settings, "outbound_private_targets", True)

    def bridge_handler(req: httpx.Request) -> httpx.Response:
        assert str(req.url) == "http://host.docker.internal:11435/complete"
        payload = json.loads(req.content.decode())
        assert payload["cli"] == "claude"
        assert payload["model"] == "sonnet"
        return httpx.Response(
            200,
            json={"text": json.dumps({"title": "Renew passport", "list_id": list_id})},
        )

    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(bridge_handler))
    client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "claude-cli",
            "model": "sonnet",
            "url": "http://host.docker.internal:11435",
        },
        headers=alex,
    )
    r = client.post(f"{API}/items/ai", json={"text": "renew passport"}, headers=alex)
    assert r.status_code == 201
    assert r.headers.get("X-Slate-AI-Fallback") is None
    assert r.json()["title"] == "Renew passport"


def test_backup_provider_failover_and_claude_picker_models(
    client, alex, todo, db, tmp_path, monkeypatch, secret_key
):
    list_id = todo["id"]

    # 1. Claude CLI picker reads real versioned model IDs + additionalModelOptionsCache
    fake_claude = tmp_path / ".claude.json"
    fake_claude.write_text(
        json.dumps(
            {
                "models": ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"],
                "additionalModelOptionsCache": [
                    {
                        "value": "claude-fable-5-2[1m]",
                        "label": "Fable",
                        "description": "Fable 5.2 · Extended",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(ai_settings.Path, "home", classmethod(lambda cls: tmp_path))
    models = ai_settings._read_claude_cli_models()
    ids = [m["id"] for m in models]
    assert ids[:3] == ["claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5"]
    assert "claude-fable-5-2[1m]" in ids

    # 2. Primary fails -> automatic failover to backup provider without X-Slate-AI-Fallback
    calls: list[str] = []

    def failover_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        calls.append(url)
        if "api.anthropic.com" in url:
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        if "11434/api/chat" in url:
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps({"title": "Backup parsed task", "list_id": list_id})
                    }
                },
            )
        return httpx.Response(404)

    monkeypatch.setattr(settings, "outbound_private_targets", True)
    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(failover_handler))
    res = client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "anthropic",
            "model": "claude-sonnet-5-5",
            "api_key": "sk-ant-primary",
            "backup": {
                "enabled": True,
                "provider": "ollama",
                "model": "gemma4:latest",
                "url": "http://localhost:11434",
            },
        },
        headers=alex,
    )
    assert res.status_code == 200
    assert res.json()["backup"]["active"] is True
    assert res.json()["backup"]["provider"] == "ollama"

    r = client.post(f"{API}/items/ai", json={"text": "test backup failover"}, headers=alex)
    assert r.status_code == 201
    assert r.headers.get("X-Slate-AI-Fallback") is None
    assert r.json()["title"] == "Backup parsed task"
    assert any("api.anthropic.com" in u for u in calls)
    assert any("11434/api/chat" in u for u in calls)

    # Test backup connection explicitly with slot="backup"
    t = client.post(f"{API}/settings/ai/test", json={"slot": "backup"}, headers=alex)
    assert t.status_code == 200
    assert t.json()["ok"] is True
    assert t.json()["provider"] == "ollama"

    # status_reason describes active primary + backup
    v = client.get(f"{API}/settings/ai", headers=alex).json()
    assert "anthropic" in v["status_reason"]
    assert "ollama" in v["status_reason"]
    # _read_codex_cli_models never returns a fake "Default (codex)" entry when missing
    assert ai_settings._read_codex_cli_models() == []


def test_auto_detected_bridge_uses_the_servers_bridge_token(client, alex, todo, monkeypatch):
    """A host bridge started with SLATE_BRIDGE_TOKEN answers only callers that send it; Slate
    sends its own SLATE_BRIDGE_TOKEN on the health probe, the model list and every task."""
    list_id = todo["id"]
    monkeypatch.setattr(ai_settings.shutil, "which", lambda _name: None)
    monkeypatch.setattr(ai_settings, "_BRIDGE_CACHE", {})
    seen: list[str] = []

    def bridge(req: httpx.Request) -> httpx.Response:
        if req.headers.get("Authorization") != "Bearer s3cret":
            return httpx.Response(401, json={"error": "unauthorized"})
        seen.append(req.url.path)
        if req.url.path == "/health":
            return httpx.Response(200, json={"ok": True, "claude": True, "codex": False})
        if req.url.path == "/models":
            return httpx.Response(200, json={"models": [{"id": "sonnet", "label": "Sonnet"}]})
        return httpx.Response(
            200, json={"text": json.dumps({"title": "Ping Jorn", "list_id": list_id})}
        )

    monkeypatch.setattr(ai_settings, "transport", httpx.MockTransport(bridge))
    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(bridge))
    client.put(
        f"{API}/settings/ai",
        json={"enabled": True, "provider": "claude-cli", "model": "sonnet"},
        headers=alex,
    )

    # Without the token the bridge refuses, and Settings says why.
    assert client.get(f"{API}/me", headers=alex).json()["ai_add"] is False
    reason = client.get(f"{API}/settings/ai", headers=alex).json()["status_reason"]
    assert "SLATE_BRIDGE_TOKEN" in reason

    monkeypatch.setattr(settings, "bridge_token", "s3cret")
    monkeypatch.setattr(ai_settings, "_BRIDGE_CACHE", {})
    assert client.get(f"{API}/me", headers=alex).json()["ai_add"] is True
    models = client.post(f"{API}/settings/ai/models", json={}, headers=alex).json()
    assert models["models"] == [{"id": "sonnet", "label": "Sonnet"}]
    r = client.post(f"{API}/items/ai", json={"text": "ping jorn"}, headers=alex)
    assert r.status_code == 201
    assert r.headers.get("X-Slate-AI-Fallback") is None
    assert r.json()["title"] == "Ping Jorn"
    assert {"/health", "/models", "/complete"} <= set(seen)


def test_a_chatgpt_sign_in_is_finished_by_the_admin_who_started_it(
    client, alex, monkeypatch, secret_key
):
    other = client.post(
        f"{API}/accounts",
        json={"handle": "pat", "display_name": "Pat", "kind": "person", "role": "admin"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{other['id']}/tokens", json={"scopes": ["admin"]}, headers=alex
    ).json()
    pat = {"Authorization": f"Bearer {tok['token']}"}
    state = client.post(f"{API}/settings/ai/oauth/start", headers=alex).json()["state"]
    r = client.post(
        f"{API}/settings/ai/oauth/complete",
        json={
            "callback": f"http://localhost:1455/auth/callback?code=x&state={state}",
            "state": state,
        },
        headers=pat,
    )
    assert r.status_code == 422 and "expired or unknown" in r.text


def test_an_ai_address_carries_no_login_and_events_keep_only_its_host(
    client, alex, db, monkeypatch, secret_key
):
    monkeypatch.setattr(settings, "ai_provider", "")
    monkeypatch.setattr(settings, "ai_api_key", "")
    monkeypatch.setattr(settings, "ai_url", "")
    r = client.put(
        f"{API}/settings/ai",
        json={"enabled": True, "provider": "ollama", "url": "http://user:pw@ai.example.com:11434"},
        headers=alex,
    )
    assert r.status_code == 422 and "user name or password" in r.text
    r = client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "ollama",
            "url": "https://ai.example.com:11434/v1/secret-path",
        },
        headers=alex,
    )
    assert r.status_code == 200 and r.json()["url"].endswith("/v1/secret-path")
    db.expire_all()
    after = db.scalars(select(Event).where(Event.type == "settings.changed")).all()[-1].after_json
    assert after["url"] == "ai.example.com" and "secret-path" not in json.dumps(after)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "https://10.0.0.5",
        "http://169.254.169.254/latest/meta-data",
    ],
)
def test_ai_settings_refuse_private_urls_unless_allowed(client, alex, url, monkeypatch, secret_key):
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "canary-model"}]})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"title": "Test ok"})}}]},
        )

    monkeypatch.setattr(ai_settings, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "outbound_private_targets", False)

    # Save (primary and backup) refused with 422.
    r = client.put(
        f"{API}/settings/ai",
        json={"enabled": True, "provider": "openai-compatible", "url": url},
        headers=alex,
    )
    assert r.status_code == 422 and "private address" in r.json()["detail"]

    r_bak = client.put(
        f"{API}/settings/ai",
        json={"backup": {"enabled": True, "provider": "openai-compatible", "url": url}},
        headers=alex,
    )
    assert r_bak.status_code == 422 and "private address" in r_bak.json()["detail"]

    # Model discovery and connection test refuse without touching the transport.
    m = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "openai-compatible", "url": url},
        headers=alex,
    )
    assert m.status_code == 200
    assert m.json()["models"] == []
    assert "private address" in (m.json().get("error") or "")

    t = client.post(
        f"{API}/settings/ai/test",
        json={"provider": "openai-compatible", "model": "canary-model", "url": url},
        headers=alex,
    )
    assert t.status_code == 200
    assert t.json()["ok"] is False
    assert "private address" in t.json()["detail"]
    assert seen == []

    # Allowed when SLATE_OUTBOUND_PRIVATE_TARGETS=true.
    monkeypatch.setattr(settings, "outbound_private_targets", True)
    r_ok = client.put(
        f"{API}/settings/ai",
        json={
            "enabled": True,
            "provider": "openai-compatible",
            "model": "canary-model",
            "url": url,
        },
        headers=alex,
    )
    assert r_ok.status_code == 200

    m_ok = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "openai-compatible", "url": url},
        headers=alex,
    )
    assert m_ok.status_code == 200
    assert m_ok.json()["models"] == [{"id": "canary-model", "label": "canary-model"}]

    t_ok = client.post(
        f"{API}/settings/ai/test",
        json={"provider": "openai-compatible", "model": "canary-model", "url": url},
        headers=alex,
    )
    assert t_ok.status_code == 200
    assert t_ok.json()["ok"] is True


def test_discover_models_returns_generic_error_on_network_failure(client, alex, monkeypatch):
    def boom(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("secret-internal-socket-detail: [Errno 111] Connection refused")

    monkeypatch.setattr(ai_settings, "transport", httpx.MockTransport(boom))
    r = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "openai-compatible", "url": "https://ai.example.com"},
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["models"] == []
    assert r.json()["error"] == "Could not reach the AI provider."
    assert "secret-internal-socket-detail" not in r.json()["error"]


def test_backup_provider_validation_and_secret_key_errors(client, alex, db, monkeypatch):
    # Ensure alex exists in the DB and get an admin person Actor for direct service calls.
    assert client.get(f"{API}/me", headers=alex).status_code == 200
    admin = db.scalar(select(Account).where(Account.handle == "alex"))
    assert admin is not None
    actor = Actor(account_id=admin.id, source=Source.api)

    with pytest.raises(Invalid) as exc_info:
        ai_settings.save(db, actor, {"backup": {"provider": "unknown-provider"}})
    assert (
        str(exc_info.value) == f"backup provider must be one of {', '.join(ai_settings.PROVIDERS)}"
    )

    with pytest.raises(Invalid) as url_exc:
        ai_settings.save(
            db, actor, {"backup": {"provider": "ollama", "url": "ftp://ai.example.com"}}
        )
    assert str(url_exc.value) == "backup url must start with http:// or https://"

    monkeypatch.setattr(settings, "secret_key", "")
    r_primary = client.put(
        f"{API}/settings/ai",
        json={"enabled": True, "provider": "openai", "api_key": "sk-primary"},
        headers=alex,
    )
    assert r_primary.status_code == 422
    assert (
        r_primary.json()["detail"]
        == "SLATE_SECRET_KEY must be set on the server to save encrypted API keys in Settings"
    )

    r_backup = client.put(
        f"{API}/settings/ai",
        json={"backup": {"enabled": True, "provider": "openai", "api_key": "sk-backup"}},
        headers=alex,
    )
    assert r_backup.status_code == 422
    assert (
        r_backup.json()["detail"]
        == "SLATE_SECRET_KEY must be set on the server to save encrypted API keys"
    )


def test_backup_key_clears_on_provider_or_url_change_and_none_disables(
    client, alex, db, secret_key
):
    # Save backup with encrypted key under aad=f"{KEY}:backup".
    r = client.put(
        f"{API}/settings/ai",
        json={
            "backup": {
                "enabled": True,
                "provider": "openai-compatible",
                "model": "model-a",
                "url": "https://ai.example.com/one",
                "api_key": "sk-backup-1",
            }
        },
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["backup"]["has_api_key"] is True
    db.expire_all()
    resolved = ai_settings.resolve(db)
    assert resolved.backup is not None
    assert resolved.backup.api_key == "sk-backup-1"

    # Updating only model preserves the saved backup key.
    r = client.put(
        f"{API}/settings/ai",
        json={"backup": {"model": "model-b"}},
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["backup"]["has_api_key"] is True

    # Changing backup URL clears the saved backup key.
    r = client.put(
        f"{API}/settings/ai",
        json={"backup": {"url": "https://ai.example.com/two"}},
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["backup"]["has_api_key"] is False
    db.expire_all()
    assert ai_settings.resolve(db).backup.api_key == ""

    # Re-saving backup key and then changing backup provider clears the saved backup key.
    r = client.put(
        f"{API}/settings/ai",
        json={"backup": {"api_key": "sk-backup-2"}},
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["backup"]["has_api_key"] is True

    r = client.put(
        f"{API}/settings/ai",
        json={"backup": {"provider": "openai"}},
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["backup"]["provider"] == "openai"
    assert r.json()["backup"]["has_api_key"] is False
    db.expire_all()
    assert ai_settings.resolve(db).backup.api_key == ""

    # Setting backup provider=None disables the backup slot even if enabled=True is passed.
    r = client.put(
        f"{API}/settings/ai",
        json={"backup": {"enabled": True, "provider": "openai", "api_key": "sk-backup-3"}},
        headers=alex,
    )
    assert r.status_code == 200
    assert r.json()["backup"]["enabled"] is True
    assert r.json()["backup"]["has_api_key"] is True

    r = client.put(
        f"{API}/settings/ai",
        json={"backup": {"enabled": True, "provider": None}},
        headers=alex,
    )
    assert r.status_code == 200
    bak = r.json()["backup"]
    assert bak["provider"] is None
    assert bak["enabled"] is False
    assert bak["active"] is False
    assert bak["has_api_key"] is False


def test_from_raw_passes_oauth_to_primary_always_and_backup_only_for_chatgpt_oauth(secret_key):
    oauth_enc = crypto.encrypt(
        json.dumps({"access_token": "tok-1", "email": "alex@example.com"}),
        aad=ai_settings.KEY,
    )
    raw = {
        "enabled": True,
        "provider": "anthropic",
        "oauth_enc": oauth_enc,
        "backup": {"provider": "openai", "url": "https://ai.example.com"},
    }
    parsed = ai_settings._from_raw(raw)
    assert parsed.oauth == {"access_token": "tok-1", "email": "alex@example.com"}
    assert parsed.backup is not None
    assert parsed.backup.enabled is True
    assert parsed.backup.oauth is None

    raw_oauth_backup = {
        **raw,
        "backup": {"provider": "chatgpt-oauth", "url": "https://ignored.example.com"},
    }
    parsed_oauth = ai_settings._from_raw(raw_oauth_backup)
    assert parsed_oauth.backup is not None
    assert parsed_oauth.backup.oauth == {"access_token": "tok-1", "email": "alex@example.com"}
    assert parsed_oauth.backup.url == ""
