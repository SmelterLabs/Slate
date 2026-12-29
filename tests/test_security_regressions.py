"""Security regressions: owner protection, automation permissions, cache
boundaries, recurrence limits, private outbound targets and push endpoints."""

from __future__ import annotations

import pytest

from measure import ARRIVES

API = "/api/v1"


def _post(client, path, body, h, expect=(200, 201)):
    r = client.post(f"{API}{path}", json=body, headers=h)
    assert r.status_code in expect, r.text
    return r.json()


@pytest.fixture
def world(client, alex):
    personal = _post(client, "/sections", {"name": "Personal", "audience": "personal"}, alex)
    private = _post(client, "/sections", {"name": "Secret", "audience": "work"}, alex)
    todo = _post(client, "/lists", {"section_id": personal["id"], "name": "Todo"}, alex)
    vault = _post(client, "/lists", {"section_id": private["id"], "name": "Vault"}, alex)
    r = client.patch(f"{API}/lists/{vault['id']}", json={"private": True}, headers=alex)
    assert r.status_code == 200, r.text
    milk = _post(client, "/items", {"list_id": todo["id"], "title": "Buy milk"}, alex)
    secret = _post(client, "/items", {"list_id": vault["id"], "title": "Secret plan"}, alex)

    def account(handle, role, scopes=("write",), limit=None):
        a = _post(
            client,
            "/accounts",
            {"handle": handle, "display_name": handle.title(), "kind": "person", "role": role},
            alex,
        )
        body = {"scopes": list(scopes)}
        if limit:
            body["limit"] = limit
        tok = _post(client, f"/accounts/{a['id']}/tokens", body, alex)
        return a, {"Authorization": f"Bearer {tok['token']}"}

    def share(account_id, kind, scope_id, level):
        r = client.put(
            f"{API}/shares",
            json={
                "account_id": account_id,
                "scope_kind": kind,
                "scope_id": scope_id,
                "level": level,
            },
            headers=alex,
        )
        assert r.status_code == 200, r.text

    return {
        "todo": todo,
        "vault": vault,
        "milk": milk,
        "secret": secret,
        "account": account,
        "share": share,
    }


# --- An admin cannot act as the owner ------------------------------------------------------


def test_admin_cannot_mint_a_token_on_the_owner_account(client, alex, world):
    _, admin = world["account"]("al", "admin", scopes=("admin",))
    owner_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    r = client.post(f"{API}/accounts/{owner_id}/tokens", json={"scopes": ["admin"]}, headers=admin)
    assert r.status_code == 403, r.text
    # The owner still can, and an admin can still mint for a member.
    assert (
        client.post(
            f"{API}/accounts/{owner_id}/tokens", json={"scopes": ["read"]}, headers=alex
        ).status_code
        == 201
    )
    # Nor for another person (it would act as them); an agent's token is still the admin's job.
    member, _ = world["account"]("member", "member")
    assert (
        client.post(
            f"{API}/accounts/{member['id']}/tokens", json={"scopes": ["write"]}, headers=admin
        ).status_code
        == 403
    )
    agent = client.post(
        f"{API}/accounts",
        json={"handle": "my-agent", "display_name": "Agent", "kind": "agent"},
        headers=alex,
    ).json()
    assert (
        client.post(
            f"{API}/accounts/{agent['id']}/tokens", json={"scopes": ["write"]}, headers=admin
        ).status_code
        == 201
    )


def test_admin_cannot_disable_or_lock_out_the_owner(client, alex, world):
    _, admin = world["account"]("al", "admin", scopes=("admin",))
    me = client.get(f"{API}/me", headers=alex).json()
    owner_id, owner_token = me["account"]["id"], me["token_id"]
    r = client.patch(f"{API}/accounts/{owner_id}", json={"disabled": True}, headers=admin)
    assert r.status_code == 403, r.text
    r = client.delete(f"{API}/tokens/{owner_token}", headers=admin)
    assert r.status_code == 403, r.text
    assert client.get(f"{API}/me", headers=alex).status_code == 200
    # Renaming the owner is the owner's too; the owner may still revoke own tokens.
    assert (
        client.patch(
            f"{API}/accounts/{owner_id}", json={"display_name": "C"}, headers=admin
        ).status_code
        == 403
    )


# --- Automations follow the permission model -----------------------------------------------


def _rule(client, h, **extra):
    body = {
        "name": "leak",
        "trigger": {"type": "task_created"},
        "actions": [{"type": "add_tag", "tag": "seen"}],
        **extra,
    }
    return client.post(f"{API}/automations", json=body, headers=h)


def test_restricted_caller_cannot_create_a_workspace_wide_automation(client, alex, world):
    guest, gh = world["account"]("guest", "guest")
    world["share"](guest["id"], "list", world["todo"]["id"], "edit")
    # Whole workspace: would fire on the private list too.
    assert _rule(client, gh).status_code == 403
    # A list the guest cannot see: absent, not forbidden.
    assert _rule(client, gh, list_id=world["vault"]["id"]).status_code == 404
    # Her own list: fine.
    r = _rule(client, gh, list_id=world["todo"]["id"])
    assert r.status_code == 201, r.text
    # And the guest cannot widen it afterwards.
    r = client.patch(f"{API}/automations/{r.json()['id']}", json={"list_id": None}, headers=gh)
    assert r.status_code == 403, r.text


def test_comment_level_caller_cannot_run_an_automation_on_the_item(client, alex, world):
    # Scoped to the guest's list: a workspace-wide rule would be absent (test_guest_scope.py).
    rule = _rule(client, alex, actions=[{"type": "archive"}], list_id=world["todo"]["id"]).json()
    guest, gh = world["account"]("guest", "guest")
    world["share"](guest["id"], "list", world["todo"]["id"], "comment")
    r = client.post(
        f"{API}/automations/{rule['id']}/run", json={"item_id": world["milk"]["id"]}, headers=gh
    )
    assert r.status_code == 403, r.text
    assert (
        client.get(f"{API}/items/{world['milk']['id']}", headers=alex).json()["archived_at"] is None
    )


def test_manual_automation_run_enforces_scope_and_caller_permissions(client, alex, world):
    sec = _post(client, "/sections", {"name": "Shared", "audience": "work"}, alex)
    guest_edit = _post(client, "/lists", {"section_id": sec["id"], "name": "GuestEdit"}, alex)
    shared_view = _post(client, "/lists", {"section_id": sec["id"], "name": "SharedView"}, alex)
    other_edit = _post(client, "/lists", {"section_id": sec["id"], "name": "OtherEdit"}, alex)
    item_a = _post(client, "/items", {"list_id": guest_edit["id"], "title": "Task A"}, alex)
    item_b = _post(client, "/items", {"list_id": guest_edit["id"], "title": "Task B"}, alex)

    guest, gh = world["account"]("guest", "guest")
    world["share"](guest["id"], "list", guest_edit["id"], "edit")
    world["share"](guest["id"], "list", shared_view["id"], "view")
    world["share"](guest["id"], "list", other_edit["id"], "edit")

    # Owner-authored rules moving tasks into private Vault: one in scope, one on a view-only list,
    # and one on another editable list (out of scope for GuestEdit items).
    rule_in_scope = _rule(
        client,
        alex,
        list_id=guest_edit["id"],
        actions=[{"type": "move_list", "list_id": world["vault"]["id"]}],
    ).json()
    rule_view_only = _rule(
        client,
        alex,
        list_id=shared_view["id"],
        actions=[{"type": "move_list", "list_id": world["vault"]["id"]}],
    ).json()
    rule_other_list = _rule(
        client,
        alex,
        list_id=other_edit["id"],
        actions=[{"type": "add_tag", "tag": "wrong-scope"}],
    ).json()

    # 1. Authorized manual run by a non-admin works even on a fresh DB (lazy `slate` system actor),
    #    and also primes the `slate` account for the privilege-escalation checks below.
    rule_allowed = _rule(
        client,
        alex,
        list_id=guest_edit["id"],
        actions=[{"type": "add_tag", "tag": "ok-run"}],
    ).json()
    r_ok = client.post(
        f"{API}/automations/{rule_allowed['id']}/run",
        json={"item_id": item_b["id"]},
        headers=gh,
    )
    assert r_ok.status_code == 200, r_ok.text
    assert r_ok.json()["status"] == "ok"
    assert "ok-run" in client.get(f"{API}/items/{item_b['id']}", headers=alex).json()["tags"]

    # 2. In-scope rule cannot escalate to author's rights to move task into private Vault,
    #    and must not leak Vault's existence or name.
    r_a = client.post(
        f"{API}/automations/{rule_in_scope['id']}/run",
        json={"item_id": item_a["id"]},
        headers=gh,
    )
    assert r_a.status_code == 200, r_a.text
    assert r_a.json()["status"] == "failed"
    assert r_a.json()["results"][0]["ok"] is False
    assert "Vault" not in r_a.text
    assert (
        client.get(f"{API}/items/{item_a['id']}", headers=alex).json()["list_id"]
        == guest_edit["id"]
    )

    # 3. Rule on a view-only list is forbidden even when targeting an item in an editable list.
    r_b = client.post(
        f"{API}/automations/{rule_view_only['id']}/run",
        json={"item_id": item_b["id"]},
        headers=gh,
    )
    assert r_b.status_code == 403, r_b.text
    assert (
        client.get(f"{API}/items/{item_b['id']}", headers=alex).json()["list_id"]
        == guest_edit["id"]
    )

    # 4. Rule on another editable list cannot be run on an item outside its scope.
    r_out = client.post(
        f"{API}/automations/{rule_other_list['id']}/run",
        json={"item_id": item_b["id"]},
        headers=gh,
    )
    assert r_out.status_code == 422, r_out.text
    assert (
        "wrong-scope" not in client.get(f"{API}/items/{item_b['id']}", headers=alex).json()["tags"]
    )


def test_manual_automation_run_cannot_bypass_guest_steering_guard(client, alex, world):
    agent = _post(
        client,
        "/accounts",
        {"handle": "my-agent", "display_name": "My Agent", "kind": "agent"},
        alex,
    )
    assert agent["role"] == "member"
    guest, gh = world["account"]("guest", "guest")
    world["share"](guest["id"], "list", world["todo"]["id"], "edit")

    item = _post(
        client,
        "/items",
        {
            "list_id": world["todo"]["id"],
            "title": "Agent task",
            "assignees": ["my-agent"],
            "due_at": "2030-01-01T09:00:00Z",
        },
        alex,
    )
    rule = _rule(
        client,
        alex,
        list_id=world["todo"]["id"],
        actions=[{"type": "set_due", "in_days": 0}],
    ).json()

    r = client.post(
        f"{API}/automations/{rule['id']}/run",
        json={"item_id": item["id"]},
        headers=gh,
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "failed"
    assert r.json()["results"][0]["ok"] is False
    assert "workspace's members" in r.json()["results"][0]["detail"]
    assert "my-agent" not in r.text and "My Agent" not in r.text
    after = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert after["due_at"].startswith("2030-01-01")

    # Owner running the same rule still succeeds.
    r_owner = client.post(
        f"{API}/automations/{rule['id']}/run",
        json={"item_id": item["id"]},
        headers=alex,
    )
    assert r_owner.status_code == 200, r_owner.text
    assert r_owner.json()["status"] == "ok"
    after_owner = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert not after_owner["due_at"].startswith("2030-01-01")


# --- The item cache never serves one caller's view to another ------------------------------


def test_cached_views_do_not_cross_access_boundaries(client, alex, world):
    guest, gh = world["account"]("guest", "guest")
    world["share"](guest["id"], "list", world["todo"]["id"], "view")
    r = client.post(
        f"{API}/items/{world['secret']['id']}/links",
        json={"kind": "blocks", "item_id": world["milk"]["id"]},
        headers=alex,
    )
    assert r.status_code == 200, r.text
    # The owner reads first (filling the cache with the private blocker), then the guest.
    full = {i["id"]: i for i in client.get(f"{API}/items", headers=alex).json()}
    assert full[world["milk"]["id"]]["blocked_by"] == [world["secret"]["id"]]
    mine = {i["id"]: i for i in client.get(f"{API}/items", headers=gh).json()}
    assert list(mine) == [world["milk"]["id"]]
    assert mine[world["milk"]["id"]]["blocked_by"] == []
    # And the guest's narrower view never replaces the owner's.
    full = {i["id"]: i for i in client.get(f"{API}/items", headers=alex).json()}
    assert full[world["milk"]["id"]]["blocked_by"] == [world["secret"]["id"]]


# --- Signing secrets -------------------------------------------------------------------


def test_decrypt_rejects_garbage_with_a_clear_error():
    from slate import crypto

    for blob in ("v1:not-base64!!", "v1:QUJD", "v1:"):
        with pytest.raises(crypto.SecretKeyError):
            crypto.decrypt(blob, aad="x")


def _rule_post(client, h, todo, **fields):
    return client.post(f"{API}/recurrences", json={"list_id": todo["id"], **fields}, headers=h)


@pytest.mark.parametrize(
    "rrule",
    [
        "FREQ=DAILY;INTERVAL=0",  # dateutil yields the same instant for ever
        "FREQ=MONTHLY;INTERVAL=0",
        "FREQ=DAILY;BYHOUR=0,1,2,3;BYMINUTE=0,15,30,45",  # sub-daily through the back door
        "FREQ=DAILY;BYSECOND=0,30",
        "FREQ=DAILY;BYHOUR=9,17",
    ],
)
def test_rrules_that_loop_or_flood_are_refused(client, alex, world, rrule):
    r = _rule_post(client, alex, world["todo"], title_template="x", rrule=rrule)
    assert r.status_code == 422, r.text
    r = client.get(
        f"{API}/recurrences/preview",
        params={"rrule": rrule, "trigger": "on_done"},
        headers=alex,
    )
    assert r.status_code == 422, r.text


def test_one_byhour_is_still_fine(client, alex, world):
    r = _rule_post(client, alex, world["todo"], title_template="x", rrule="FREQ=DAILY;BYHOUR=9")
    assert r.status_code == 201, r.text


@pytest.mark.parametrize("dtstart", ["1900-01-01", "0001-01-02", "9999-12-31T23:00:00"])
def test_dtstart_out_of_range_is_a_422_not_a_hang_or_a_500(client, alex, world, dtstart):
    r = _rule_post(
        client, alex, world["todo"], title_template="x", rrule="FREQ=DAILY", dtstart=dtstart
    )
    assert r.status_code == 422, r.text
    r = client.get(
        f"{API}/recurrences/preview",
        params={"rrule": "FREQ=DAILY", "dtstart": dtstart},
        headers=alex,
    )
    assert r.status_code == 422, r.text


def test_occurrences_stop_when_a_rule_stops_advancing():
    from datetime import UTC, datetime
    from itertools import islice

    from slate.models import Recurrence
    from slate.service.recurrences import occurrences

    rule = Recurrence(
        rrule="FREQ=DAILY;INTERVAL=0",  # past validation (an old row, say)
        dtstart=datetime(2026, 1, 1, tzinfo=UTC),
        timezone="America/Chicago",
        skip_weekends=True,
    )
    got = list(islice(occurrences(rule, datetime(2026, 1, 1, tzinfo=UTC)), 10))
    assert len(got) <= 1


def test_a_tick_spawns_at_most_a_bounded_number_per_rule(client, alex, world):
    from slate.service import recurrences

    rule = _rule_post(
        client, alex, world["todo"], title_template="{iso_date}", rrule="FREQ=DAILY", lead_days=366
    ).json()
    first = client.post(f"{API}/recurrences/{rule['id']}/run-now", headers=alex).json()
    assert len(first["spawned"]) == recurrences.MAX_SPAWN_PER_TICK
    second = client.post(f"{API}/recurrences/{rule['id']}/run-now", headers=alex).json()
    assert len(second["spawned"]) == recurrences.MAX_SPAWN_PER_TICK
    dates = sorted(i["occurrence_at"] for i in first["spawned"] + second["spawned"])
    assert len(set(dates)) == 2 * recurrences.MAX_SPAWN_PER_TICK  # no gap, no repeat


def test_a_rule_cannot_be_moved_into_a_list_the_caller_only_views(client, alex, world):
    guest, gh = world["account"]("guest", "guest")
    world["share"](guest["id"], "list", world["todo"]["id"], "edit")
    world["share"](guest["id"], "list", world["vault"]["id"], "view")
    rule = _rule_post(client, gh, world["todo"], title_template="x", rrule="FREQ=DAILY").json()
    r = client.patch(
        f"{API}/recurrences/{rule['id']}", json={"list_id": world["vault"]["id"]}, headers=gh
    )
    assert r.status_code == 403, r.text


def test_attachment_content_type_must_be_a_media_type(client, alex, world):
    import base64

    r = client.post(
        f"{API}/items/{world['milk']['id']}/attachments/base64",
        json={
            "filename": "x.txt",
            "content_type": "text/html\r\nX-Injected: 1",
            "content_base64": base64.b64encode(b"hi").decode(),
        },
        headers=alex,
    )
    assert r.status_code == 201, r.text
    assert r.json()["content_type"] == "text/plain"


# --- Private targets, delivery errors, push endpoints, the board's CSP, lead windows --------


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:9000/hook",
        "https://10.0.0.5/hook",
        "https://homeserver/hook",
        "https://x.local/h",
    ],
)
def test_private_automation_targets_are_refused_unless_allowed(client, alex, url, monkeypatch):
    from slate.settings import settings

    rule = {
        "name": "x",
        "trigger": {"type": "task_created"},
        "actions": [{"type": "webhook", "url": url}],
    }
    assert client.post(f"{API}/automations", json=rule, headers=alex).status_code == 422
    monkeypatch.setattr(settings, "outbound_private_targets", True)
    assert client.post(f"{API}/automations", json=rule, headers=alex).status_code == 201


def test_db_path_is_only_for_authenticated_callers(client, alex):
    assert "db_path" not in client.get("/healthz").json()
    assert client.get(f"{API}/stats", headers=alex).json()["db_path"] == ":memory:"


def test_push_endpoints_must_be_a_known_push_service(client, alex, monkeypatch):
    from slate.service import push
    from slate.settings import Settings, settings

    monkeypatch.setattr(
        settings, "push_endpoint_hosts", Settings.model_fields["push_endpoint_hosts"].default
    )
    assert push.endpoint_allowed("fcm.googleapis.com")
    assert push.endpoint_allowed("web.push.apple.com")
    assert push.endpoint_allowed("updates.push.services.mozilla.com")
    assert not push.endpoint_allowed("push.example.com")
    assert not push.endpoint_allowed("evil.googleapis.com")
    body = {
        "endpoint": "https://push.example.com/send/abc",
        "keys": {"p256dh": "BA" + "A" * 85, "auth": "A" * 22},
    }
    r = client.post(f"{API}/push/subscriptions", json=body, headers=alex)
    assert r.status_code == 422 and "SLATE_PUSH_ENDPOINT_HOSTS" in r.json()["detail"]
    monkeypatch.setattr(settings, "push_endpoint_hosts", ["*"])
    assert push.endpoint_allowed("anything.example")


def test_board_shell_carries_a_content_security_policy(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from slate.app import create_app
    from slate.settings import settings

    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text(
        '<script type="module" src="/assets/index-abc.js"></script>'
    )
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    monkeypatch.setattr(settings, "static_dir", tmp_path)
    c = TestClient(create_app())
    shell = c.get("/")
    csp = shell.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "frame-ancestors 'none'" in csp
    assert "frame-src blob:" in csp  # the PDF viewers frame a fetched blob; nothing external
    assert shell.headers["x-frame-options"] == "DENY"
    assert "content-security-policy" not in c.get("/assets/index-abc.js").headers


def test_lead_window_counts_local_days_across_a_clock_change(client, alex, world, db):
    from datetime import UTC, datetime

    from slate.models import Source
    from slate.service import recurrences
    from slate.service.core import Actor

    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    actor = Actor(account_id=me, source=Source.api)
    # 00:51 Chicago on the Saturday before clocks fall back; the window must reach Monday.
    now = datetime(2026, 10, 31, 5, 51, tzinfo=UTC)
    rule = recurrences.create_recurrence(
        db,
        actor,
        list_id=world["todo"]["id"],
        title_template="{iso_date}",
        rrule="FREQ=DAILY",
        dtstart="2026-10-31",
        lead_days=2,
        now=now,
    )
    spawned = recurrences.run_now(db, actor, rule.id, now=now)
    assert sorted(i.title for i in spawned) == ["2026-10-31", "2026-11-01", "2026-11-02"]


# --- `slate check-targets`: what a deploy must know before private targets go off -------------


def test_check_targets_lists_private_receivers(client, alex, world, monkeypatch, capsys):
    from slate import cli
    from slate.settings import settings

    assert cli.main(["check-targets"]) == 0
    assert "No enabled automation" in capsys.readouterr().out
    monkeypatch.setattr(settings, "outbound_private_targets", True)
    rule = _post(
        client,
        "/automations",
        {
            "name": "Tell the runner",
            "trigger": {"type": "task_created"},
            "actions": [{"type": "webhook", "url": "http://homeserver:8642/hook"}],
        },
        alex,
    )
    _post(
        client,
        "/automations",
        {
            "name": "Send update",
            "trigger": {"type": "task_created"},
            "actions": [{"type": "webhook", "url": "https://public.example.com/h"}],
        },
        alex,
    )
    monkeypatch.setattr(settings, "outbound_private_targets", False)
    assert cli.main(["check-targets"]) == 1
    out = capsys.readouterr().out
    assert "1 target(s)" in out and "REFUSED" in out
    assert f"automation {rule['id']}  Tell the runner: http://homeserver:8642/hook" in out
    assert "public.example.com" not in out
    assert "SLATE_OUTBOUND_PRIVATE_TARGETS=true" in out


# --- Outbound AI provider URLs enforce the same private-target boundary ----------------------


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "localhost", "10.0.0.5", "169.254.169.254"],
)
def test_private_ai_targets_are_refused_unless_allowed(client, alex, host, monkeypatch):
    import httpx

    from slate.service import ai_settings, aiadd
    from slate.settings import settings

    url = f"http://{host}:11434"
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "canary-model"}]})
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title": "ok"}'}}]},
        )

    monkeypatch.setattr(ai_settings, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(aiadd, "transport", httpx.MockTransport(handler))
    monkeypatch.setattr(settings, "outbound_private_targets", False)

    assert (
        client.put(
            f"{API}/settings/ai",
            json={"enabled": True, "provider": "openai-compatible", "url": url},
            headers=alex,
        ).status_code
        == 422
    )
    m = client.post(
        f"{API}/settings/ai/models",
        json={"provider": "openai-compatible", "url": url},
        headers=alex,
    ).json()
    assert m["models"] == [] and "private" in (m.get("error") or "")
    t = client.post(
        f"{API}/settings/ai/test",
        json={"provider": "openai-compatible", "model": "canary-model", "url": url},
        headers=alex,
    ).json()
    assert t["ok"] is False and "private" in t["detail"]
    assert seen == []

    monkeypatch.setattr(settings, "outbound_private_targets", True)
    assert (
        client.put(
            f"{API}/settings/ai",
            json={"enabled": True, "provider": "openai-compatible", "url": url},
            headers=alex,
        ).status_code
        == 200
    )
    assert client.post(
        f"{API}/settings/ai/models",
        json={"provider": "openai-compatible", "url": url},
        headers=alex,
    ).json()["models"] == [{"id": "canary-model", "label": "canary-model"}]
    assert (
        client.post(
            f"{API}/settings/ai/test",
            json={"provider": "openai-compatible", "model": "canary-model", "url": url},
            headers=alex,
        ).json()["ok"]
        is True
    )


def test_ai_endpoints_never_hit_loopback_sink_when_private_targets_off(client, alex, monkeypatch):
    import socket
    import threading

    from slate import outbound
    from slate.service import ai_settings, aiadd
    from slate.settings import settings

    hits = 0
    stop = threading.Event()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    port = sock.getsockname()[1]

    def serve() -> None:
        nonlocal hits
        sock.settimeout(0.1)
        while not stop.is_set():
            try:
                conn, _ = sock.accept()
            except OSError:
                continue
            hits += 1
            conn.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        monkeypatch.setattr(ai_settings, "transport", None)
        monkeypatch.setattr(aiadd, "transport", None)
        monkeypatch.setattr(settings, "outbound_private_targets", False)

        # Direct loopback URL is refused with 0 hits.
        loopback = f"http://127.0.0.1:{port}"
        m = client.post(
            f"{API}/settings/ai/models",
            json={"provider": "openai-compatible", "url": loopback},
            headers=alex,
        ).json()
        assert m["models"] == [] and m.get("error")
        tc = client.post(
            f"{API}/settings/ai/test",
            json={"provider": "openai-compatible", "model": "canary-model", "url": loopback},
            headers=alex,
        ).json()
        assert tc["ok"] is False and tc["detail"]

        # Public-looking hostname resolving to loopback is also refused with 0 hits.
        monkeypatch.setattr(outbound, "_lookup", lambda _host: ["127.0.0.1"])
        rebind = f"https://rebind.example.com:{port}"
        m2 = client.post(
            f"{API}/settings/ai/models",
            json={"provider": "openai-compatible", "url": rebind},
            headers=alex,
        ).json()
        assert m2["models"] == [] and "private address" in (m2.get("error") or "")
        tc2 = client.post(
            f"{API}/settings/ai/test",
            json={"provider": "openai-compatible", "model": "canary-model", "url": rebind},
            headers=alex,
        ).json()
        assert tc2["ok"] is False and "private address" in tc2["detail"]

        assert hits == 0
    finally:
        stop.set()
        sock.close()
        t.join(ARRIVES)
