"""Tests for self-update checks, channel toggle, and host updater helper integration."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from slate import build
from slate.service import updates
from slate.settings import settings


def _bootstrap(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/bootstrap", json={"handle": "alex", "display_name": "Alex"})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _create_member(
    client: TestClient, admin: dict[str, str], handle: str = "sam"
) -> dict[str, str]:
    acc = client.post(
        "/api/v1/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": "person", "role": "member"},
        headers=admin,
    )
    assert acc.status_code == 201, acc.text
    tok = client.post(
        f"/api/v1/accounts/{acc.json()['id']}/tokens",
        json={"label": "t", "scopes": ["read", "write"]},
        headers=admin,
    )
    assert tok.status_code == 201, tok.text
    return {"Authorization": f"Bearer {tok.json()['token']}"}


def _create_agent_admin(client: TestClient, admin: dict[str, str]) -> dict[str, str]:
    acc = client.post(
        "/api/v1/accounts",
        json={"handle": "my-agent", "display_name": "My Agent", "kind": "agent", "role": "admin"},
        headers=admin,
    )
    assert acc.status_code == 201, acc.text
    tok = client.post(
        f"/api/v1/accounts/{acc.json()['id']}/tokens",
        json={"label": "t", "scopes": ["read", "write", "admin"]},
        headers=admin,
    )
    assert tok.status_code == 201, tok.text
    return {"Authorization": f"Bearer {tok.json()['token']}"}


def test_updates_disabled_by_default_in_tests(client: TestClient) -> None:
    admin = _bootstrap(client)
    r = client.get("/api/v1/settings/updates", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["enabled"] is False
    assert body["channel"] == "stable"
    assert body["available"] is False
    assert body["updater_configured"] is False
    assert "docker compose pull" in body["manual_command"]


def test_updates_permissions_and_channel_toggle(client: TestClient) -> None:
    admin = _bootstrap(client)
    member = _create_member(client, admin)
    agent = _create_agent_admin(client, admin)

    # Regular member cannot read or modify update settings.
    assert client.get("/api/v1/settings/updates", headers=member).status_code == 403
    assert (
        client.put("/api/v1/settings/updates", json={"channel": "main"}, headers=member).status_code
        == 403
    )
    assert client.post("/api/v1/settings/updates/apply", headers=member).status_code == 403

    # An agent with an admin token cannot switch channel or trigger an update.
    assert (
        client.put("/api/v1/settings/updates", json={"channel": "main"}, headers=agent).status_code
        == 403
    )
    assert client.post("/api/v1/settings/updates/apply", headers=agent).status_code == 403

    # Admin person can switch channel to main and back to stable.
    r = client.put("/api/v1/settings/updates", json={"channel": "main"}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["channel"] == "main"
    assert (
        r.json()["manual_command"]
        == "SLATE_IMAGE_TAG=main docker compose pull && SLATE_IMAGE_TAG=main docker compose up -d"
    )

    r2 = client.put("/api/v1/settings/updates", json={"channel": "stable"}, headers=admin)
    assert r2.status_code == 200, r2.text
    assert r2.json()["channel"] == "stable"


def test_updates_stable_release_check_and_cache(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _bootstrap(client)
    monkeypatch.setattr(settings, "update_check_enabled", True)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path.endswith("/releases/latest")
        return httpx.Response(
            200,
            json={
                "tag_name": "v9.9.9",
                "name": "Slate 9.9.9",
                "body": "- Faster board\n- Better updates",
                "html_url": "https://github.com/SmelterLabs/Slate/releases/tag/v9.9.9",
                "published_at": "2026-12-09T12:00:00Z",
            },
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client

    def patched_client(*args, **kwargs):  # noqa: ANN002, ANN003
        kwargs["transport"] = transport
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(updates.httpx, "Client", patched_client)

    r = client.get("/api/v1/settings/updates", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] is True
    assert body["latest_version"] == "v9.9.9"
    assert body["latest_title"] == "Slate 9.9.9"
    assert body["target_ref"] == "v9.9.9"
    assert calls == 1

    # Second GET uses cache.
    r2 = client.get("/api/v1/settings/updates", headers=admin)
    assert r2.status_code == 200
    assert calls == 1

    # POST /check bypasses cache.
    r3 = client.post("/api/v1/settings/updates/check", headers=admin)
    assert r3.status_code == 200
    assert calls == 2


def test_updates_stable_404_is_not_an_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _bootstrap(client)
    monkeypatch.setattr(settings, "update_check_enabled", True)

    transport = httpx.MockTransport(lambda req: httpx.Response(404, json={"message": "Not Found"}))
    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    r = client.get("/api/v1/settings/updates", headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] is False
    assert body["latest_version"] is None
    assert body["error"] is None


def test_updates_main_branch_commit_comparison(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin = _bootstrap(client)
    monkeypatch.setattr(settings, "update_check_enabled", True)
    monkeypatch.setattr(
        build,
        "build_info",
        lambda: {"rev": "140", "commit": "11112222", "commits_ahead": 2},
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if "/compare/" in request.url.path:
            return httpx.Response(
                200,
                json={
                    "ahead_by": 3,
                    "html_url": "https://github.com/SmelterLabs/Slate/compare/11112222...main",
                    "commits": [
                        {
                            "sha": "aaaa33334444555566667777888899990000aaaa",
                            "html_url": "https://github.com/SmelterLabs/Slate/commit/aaaa3333",
                            "commit": {
                                "message": "Board: polish updates\n\nExtra details",
                                "committer": {"date": "2026-12-09T18:00:00Z"},
                            },
                        }
                    ],
                },
            )
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    r = client.put("/api/v1/settings/updates", json={"channel": "main"}, headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["channel"] == "main"
    assert body["available"] is True
    assert body["commits_ahead"] == 2
    assert body["commits_behind"] == 3
    assert body["display_version"].endswith("+2 · 11112222")
    assert body["active_runs"] == 0
    assert body["latest_version"] == "aaaa3333"
    assert body["latest_title"] == "Board: polish updates"
    assert body["target_ref"] == "main"


def test_updates_apply_calls_updater_helper(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    browser = {"X-Slate-Client": "browser", "X-Slate-Source": "ui"}
    r_boot = client.post(
        "/api/v1/bootstrap", json={"handle": "alex", "display_name": "Alex"}, headers=browser
    )
    assert r_boot.status_code == 201, r_boot.text

    # Without updater configured -> 503 Unavailable (via HttpOnly browser session).
    r_none = client.post("/api/v1/settings/updates/apply", headers=browser)
    assert r_none.status_code == 503

    monkeypatch.setattr(settings, "updater_url", "http://updater.example.com:11436")
    monkeypatch.setattr(settings, "updater_token", "secret-token-123")

    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("authorization")
        seen["path"] = request.url.path
        if request.url.path == "/update":
            seen["body"] = request.read().decode("utf-8")
            return httpx.Response(202, json={"state": "running", "stage": "backing_up"})
        return httpx.Response(200, json={"state": "idle", "stage": "idle"})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    r_ok = client.post("/api/v1/settings/updates/apply", json={"ref": "v0.2.0"}, headers=browser)
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["state"] == "running"
    assert seen["auth"] == "Bearer secret-token-123"
    assert seen["path"] == "/update"
    assert '"v0.2.0"' in str(seen["body"])


def test_updates_poll_respects_disabled_flag(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate import db
    from slate.models import utcnow

    _bootstrap(client)
    monkeypatch.setattr(settings, "update_check_enabled", False)
    called = False

    def fail_client(*args, **kwargs):  # noqa: ANN002, ANN003
        nonlocal called
        called = True
        raise AssertionError("should not contact GitHub when update checks are disabled")

    monkeypatch.setattr(updates.httpx, "Client", fail_client)
    with db.SessionLocal() as session:
        assert updates.poll(session, utcnow()) is None
    assert called is False


def test_updates_poll_caches_and_broadcasts_live_event(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate import db
    from slate.models import utcnow
    from slate.service.bus import bus

    _bootstrap(client)
    assert 900 <= updates.CACHE_TTL_SECONDS <= 1800
    monkeypatch.setattr(settings, "update_check_enabled", True)

    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={
                "tag_name": "v9.9.9",
                "name": "Slate 9.9.9",
                "body": "Live update test",
                "html_url": "https://github.com/SmelterLabs/Slate/releases/tag/v9.9.9",
                "published_at": "2026-12-15T12:00:00Z",
            },
        )

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    published: list[dict[str, object]] = []
    monkeypatch.setattr(bus, "publish_live", published.append)

    with db.SessionLocal() as session:
        first = updates.poll(session, utcnow())
    assert first == {"available": True, "latest_version": "v9.9.9"}
    assert calls == 1
    assert len(published) == 1
    assert published[0]["type"] == "updates.available"
    assert published[0]["after"]["available"] is True  # type: ignore[index]
    assert published[0]["after"]["latest_version"] == "v9.9.9"  # type: ignore[index]

    # A second tick within the cache TTL skips GitHub and does not re-broadcast.
    with db.SessionLocal() as session:
        second = updates.poll(session, utcnow())
    assert second is None
    assert calls == 1
    assert len(published) == 1


def test_updates_poll_backs_off_on_github_error(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from slate import db
    from slate.models import utcnow

    _bootstrap(client)
    monkeypatch.setattr(settings, "update_check_enabled", True)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(403, json={"message": "API rate limit exceeded"})

    transport = httpx.MockTransport(handler)
    orig_client = httpx.Client
    monkeypatch.setattr(
        updates.httpx,
        "Client",
        lambda *a, **kw: orig_client(*a, **{**kw, "transport": transport}),
    )

    with db.SessionLocal() as session:
        first = updates.poll(session, utcnow())
    assert first is not None and "error" in first
    assert calls == 1

    # Next tick within TTL does not hammer GitHub.
    with db.SessionLocal() as session:
        second = updates.poll(session, utcnow())
    assert second is None
    assert calls == 1


def test_updates_live_event_only_reaches_admins(client: TestClient) -> None:
    from sqlalchemy import select

    from slate import db
    from slate.models import Account, Token
    from slate.service import access

    admin = _bootstrap(client)
    _create_member(client, admin, handle="sam")
    guest_acc = client.post(
        "/api/v1/accounts",
        json={"handle": "guest1", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=admin,
    )
    assert guest_acc.status_code == 201, guest_acc.text
    client.post(
        f"/api/v1/accounts/{guest_acc.json()['id']}/tokens",
        json={"label": "g", "scopes": ["read"]},
        headers=admin,
    )

    payload = {
        "type": "updates.available",
        "at": "2026-12-15T12:00:00Z",
        "after": {"available": True, "latest_version": "v9.9.9"},
    }

    with db.SessionLocal() as session:
        for handle, expected in [("alex", True), ("sam", False), ("guest1", False)]:
            acc = session.scalar(select(Account).where(Account.handle == handle))
            assert acc is not None
            tok = session.scalar(select(Token).where(Token.account_id == acc.id))
            assert tok is not None
            gate = access.EventGate(acc.id, tok.id)
            gate.load(session)
            projected = gate.project(session, payload)
            assert (projected is not None) is expected, f"wrong gate result for {handle}"
