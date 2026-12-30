"""REST, MCP (HTTP + stdio RestBackend), agent briefs, SSE propagation & catch-up, and on-demand
Description + Latest comment column loading for list-scoped custom fields."""

from __future__ import annotations

import time

import httpx
import httpx2

from conftest import API
from slate import mcp_server, mcp_tools
from slate.app import create_app
from test_api_events import Stream, _bearer, live  # noqa: F401
from test_mcp import call, err, http_mcp, ok


def _create_field(client, headers, list_id: str, **body) -> dict:
    r = client.post(f"{API}/lists/{list_id}/custom-fields", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_list_custom_fields_rest_crud_reorder_etag_and_permissions(
    client, alex, todo, make_account
):
    # Create all 4 field types
    f_text = _create_field(client, alex, todo["id"], name="Client", field_type="text")
    f_drop = _create_field(
        client, alex, todo["id"], name="Stage", field_type="dropdown", options=["New", "Live"]
    )
    f_num = _create_field(client, alex, todo["id"], name="Hours", field_type="number")
    f_chk = _create_field(client, alex, todo["id"], name="Billable", field_type="checkbox")

    # GET list custom fields + ETag 304
    r = client.get(f"{API}/lists/{todo['id']}/custom-fields", headers=alex)
    assert r.status_code == 200, r.text
    assert [f["id"] for f in r.json()] == [f_text["id"], f_drop["id"], f_num["id"], f_chk["id"]]
    etag = r.headers.get("etag")
    assert etag
    r304 = client.get(
        f"{API}/lists/{todo['id']}/custom-fields",
        headers={**alex, "If-None-Match": etag},
    )
    assert r304.status_code == 304

    # PATCH update name and options
    upd = client.patch(
        f"{API}/lists/{todo['id']}/custom-fields/{f_drop['id']}",
        json={"name": "Phase", "options": ["New", "Active", "Live"]},
        headers=alex,
    )
    assert upd.status_code == 200, upd.text
    assert upd.json()["name"] == "Phase"
    assert upd.json()["options"] == ["New", "Active", "Live"]

    # PUT reorder
    reordered = client.put(
        f"{API}/lists/{todo['id']}/custom-fields/order",
        json={"field_ids": [f_chk["id"], f_num["id"], f_drop["id"], f_text["id"]]},
        headers=alex,
    )
    assert reordered.status_code == 200, reordered.text
    assert [f["id"] for f in reordered.json()] == [
        f_chk["id"],
        f_num["id"],
        f_drop["id"],
        f_text["id"],
    ]

    # Cross-list field id on PATCH/DELETE returns 404
    other_list = client.post(
        f"{API}/lists",
        json={"section_id": todo["section_id"], "name": "Other"},
        headers=alex,
    ).json()
    assert (
        client.patch(
            f"{API}/lists/{other_list['id']}/custom-fields/{f_text['id']}",
            json={"name": "Steal"},
            headers=alex,
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"{API}/lists/{other_list['id']}/custom-fields/{f_text['id']}", headers=alex
        ).status_code
        == 404
    )

    # Read-only token can list, gets 403 on write
    me_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    ro_tok = client.post(
        f"{API}/accounts/{me_id}/tokens", json={"scopes": ["read"]}, headers=alex
    ).json()["token"]
    ro = {"Authorization": f"Bearer {ro_tok}"}
    assert client.get(f"{API}/lists/{todo['id']}/custom-fields", headers=ro).status_code == 200
    assert (
        client.post(
            f"{API}/lists/{todo['id']}/custom-fields",
            json={"name": "Blocked", "field_type": "text"},
            headers=ro,
        ).status_code
        == 403
    )

    # DELETE custom field
    dl = client.delete(f"{API}/lists/{todo['id']}/custom-fields/{f_num['id']}", headers=alex)
    assert dl.status_code == 204
    after = client.get(f"{API}/lists/{todo['id']}/custom-fields", headers=alex).json()
    assert [f["id"] for f in after] == [f_chk["id"], f_drop["id"], f_text["id"]]


def test_post_patch_and_bulk_items_with_custom_fields(client, alex, todo):
    f_text = _create_field(client, alex, todo["id"], name="Client", field_type="text")
    f_drop = _create_field(
        client, alex, todo["id"], name="Size", field_type="dropdown", options=["S", "M", "L"]
    )
    f_num = _create_field(client, alex, todo["id"], name="Cost", field_type="number")
    f_chk = _create_field(client, alex, todo["id"], name="Done?", field_type="checkbox")

    # Invalid custom field value on POST /items fails 422 and rolls back item creation
    bad = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Should not exist",
            "custom_fields": {f_num["id"]: True},
        },
        headers=alex,
    )
    assert bad.status_code == 422
    assert client.get(f"{API}/items", headers=alex).json() == []

    # POST /items with valid custom_fields
    created = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Launch site",
            "custom_fields": {
                f_text["id"]: "Northstar",
                f_drop["id"]: "M",
                f_num["id"]: 42.5,
                f_chk["id"]: False,
            },
        },
        headers=alex,
    )
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["custom_fields"] == {
        f_text["id"]: "Northstar",
        f_drop["id"]: "M",
        f_num["id"]: 42.5,
        f_chk["id"]: False,
    }

    # PATCH /items/{id} updates and clears with null while preserving untouched fields
    patched = client.patch(
        f"{API}/items/{item['id']}",
        json={"custom_fields": {f_text["id"]: "Beacon", f_drop["id"]: None, f_chk["id"]: True}},
        headers=alex,
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["custom_fields"] == {
        f_text["id"]: "Beacon",
        f_num["id"]: 42.5,
        f_chk["id"]: True,
    }

    # Invalid PATCH leaves item untouched
    bad_patch = client.patch(
        f"{API}/items/{item['id']}",
        json={"custom_fields": {f_text["id"]: "Changed", f_drop["id"]: "XL"}},
        headers=alex,
    )
    assert bad_patch.status_code == 422
    got = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert got["custom_fields"][f_text["id"]] == "Beacon"

    # Bulk move to another list cleans up old custom fields and can set destination ones
    dest = client.post(
        f"{API}/lists", json={"section_id": todo["section_id"], "name": "Dest"}, headers=alex
    ).json()
    dest_f = _create_field(client, alex, dest["id"], name="Owner", field_type="text")
    moved = client.post(
        f"{API}/items/bulk",
        json={
            "ids": [item["id"]],
            "changes": {"list_id": dest["id"], "custom_fields": {dest_f["id"]: "Alex"}},
        },
        headers=alex,
    )
    assert moved.status_code == 200, moved.text
    assert moved.json()[0]["custom_fields"] == {dest_f["id"]: "Alex"}


async def test_mcp_http_and_stdio_rest_backend_custom_fields(alex, todo):
    # Streamable HTTP MCP (/mcp, LocalBackend)
    async with http_mcp(alex) as mcp:
        f_text = ok(
            await call(
                mcp,
                "slate_list",
                "create_custom_field",
                id=todo["id"],
                name="Account",
                field_type="text",
            )
        )
        f_num = ok(
            await call(
                mcp,
                "slate_list",
                "create_custom_field",
                id=todo["id"],
                name="Score",
                field_type="number",
            )
        )
        defs = ok(await call(mcp, "slate_list", "custom_fields", id=todo["id"]))
        assert [d["id"] for d in defs] == [f_text["id"], f_num["id"]]

        ok(
            await call(
                mcp,
                "slate_list",
                "reorder_custom_fields",
                id=todo["id"],
                field_ids=[f_num["id"], f_text["id"]],
            )
        )
        upd = ok(
            await call(
                mcp,
                "slate_list",
                "update_custom_field",
                id=todo["id"],
                field_id=f_text["id"],
                name="Customer",
            )
        )
        assert upd["name"] == "Customer"

        # Create + update + clear item custom fields via slate_item
        card = ok(
            await call(
                mcp,
                "slate_item",
                "create",
                list_id=todo["id"],
                title="MCP card",
                body_md="Full description text",
                custom_fields={f_text["id"]: "Harbor", f_num["id"]: 0},
            )
        )
        assert card["custom_fields"] == {f_text["id"]: "Harbor", f_num["id"]: 0}

        updated = ok(
            await call(
                mcp,
                "slate_item",
                "update",
                id=card["id"],
                custom_fields={f_text["id"]: None, f_num["id"]: 5},
            )
        )
        assert updated["custom_fields"] == {f_num["id"]: 5}

        # Invalid value surfaces as tool error
        assert "number" in err(
            await call(
                mcp,
                "slate_item",
                "update",
                id=card["id"],
                custom_fields={f_num["id"]: "not-a-number"},
            )
        )

        # Comment + on-demand latest_comment and body_md through MCP slate_item list
        ok(
            await call(
                mcp,
                "slate_comment",
                "add",
                id=card["id"],
                body_md="First MCP comment",
            )
        )
        listed = ok(
            await call(
                mcp,
                "slate_item",
                "list",
                list_id=todo["id"],
                fields=["id", "body_md", "latest_comment", "custom_fields"],
            )
        )
        assert listed[0]["body_md"] == "Full description text"
        assert listed[0]["latest_comment"]["snippet"] == "First MCP comment"
        assert listed[0]["custom_fields"] == {f_num["id"]: 5}

        # Brief includes non-empty custom field values
        brief = ok(await call(mcp, "slate_item", "brief", id=card["id"]))
        assert "Custom fields:\n- Score: 5" in brief["text"]

        # Delete custom field via MCP
        deleted = ok(
            await call(
                mcp,
                "slate_list",
                "delete_custom_field",
                id=todo["id"],
                field_id=f_text["id"],
            )
        )
        assert deleted == {"deleted": f_text["id"]}

    # Stdio RestBackend path (exercises Action.rest() over real ASGI REST routes)
    app = create_app()
    transport = httpx2.ASGITransport(app=app)
    token = alex["Authorization"].removeprefix("Bearer ")
    async with httpx2.AsyncClient(transport=transport, base_url="http://slate") as hc:
        backend = mcp_server.RestBackend(hc, token)
        spec = mcp_tools.TOOLS["slate_list"]
        f_chk = await backend.run(
            spec,
            "create_custom_field",
            spec.actions["create_custom_field"].params.model_validate(
                {"id": todo["id"], "name": "Ready", "field_type": "checkbox"}
            ),
            None,
        )
        assert f_chk["name"] == "Ready" and f_chk["field_type"] == "checkbox"
        listed_fields = await backend.run(
            spec,
            "custom_fields",
            spec.actions["custom_fields"].params.model_validate({"id": todo["id"]}),
            None,
        )
        assert any(f["id"] == f_chk["id"] for f in listed_fields)


def test_agent_brief_includes_non_empty_custom_fields_and_quotes_guest_edits(
    client, alex, todo, make_account
):
    f_text = _create_field(client, alex, todo["id"], name="Client", field_type="text")
    f_empty = _create_field(client, alex, todo["id"], name="Blank", field_type="text")
    f_drop = _create_field(
        client, alex, todo["id"], name="Tier", field_type="dropdown", options=["Gold", "Silver"]
    )
    f_num = _create_field(client, alex, todo["id"], name="Budget", field_type="number")
    f_chk = _create_field(client, alex, todo["id"], name="Approved", field_type="checkbox")

    bare = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Plain card"}, headers=alex
    ).json()
    bare_brief = client.get(f"{API}/items/{bare['id']}/brief", headers=alex).json()["text"]
    assert "Custom fields:" not in bare_brief

    card = client.post(
        f"{API}/items",
        json={
            "list_id": todo["id"],
            "title": "Filled card",
            "custom_fields": {
                f_text["id"]: "Northstar",
                f_empty["id"]: "   ",
                f_drop["id"]: "Gold",
                f_num["id"]: 0,
                f_chk["id"]: False,
            },
        },
        headers=alex,
    ).json()
    text = client.get(f"{API}/items/{card['id']}/brief", headers=alex).json()["text"]
    assert (
        "Custom fields:\n- Client: Northstar\n- Tier: Gold\n- Budget: 0\n- Approved: false" in text
    )
    assert "Blank:" not in text

    # When a guest edits a custom field on a card, the brief treats the card's text as guest-quoted
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    gtok = client.post(
        f"{API}/accounts/{guest['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()["token"]
    gh = {"Authorization": f"Bearer {gtok}"}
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
    client.patch(
        f"{API}/items/{bare['id']}",
        json={"custom_fields": {f_text["id"]: "Guest note"}},
        headers=gh,
    )
    agent, ah = make_account("my-agent")
    guest_brief = client.get(f"{API}/items/{bare['id']}/brief", headers=ah).json()["text"]
    assert "@guest" in guest_brief
    assert "> Custom fields:\n> - Client: Guest note" in guest_brief


def test_latest_comment_and_description_on_demand_and_guest_isolation(
    client, alex, todo, make_account
):
    c1 = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "With details", "body_md": "Detailed spec"},
        headers=alex,
    ).json()
    c2 = client.post(
        f"{API}/items",
        json={"list_id": todo["id"], "title": "No comments", "body_md": ""},
        headers=alex,
    ).json()

    # Default GET /items does NOT include latest_comment; /today and /checkin reject it (422)
    default_items = client.get(f"{API}/items", headers=alex).json()
    assert all("latest_comment" not in row for row in default_items)
    for path in ("today", "checkin"):
        assert (
            client.get(
                f"{API}/{path}", params={"fields": "latest_comment"}, headers=alex
            ).status_code
            == 422
        )

    # On-demand fetch of body_md and latest_comment before any comments
    empty_res = client.get(
        f"{API}/items",
        params={"ids": f"{c1['id']},{c2['id']}", "fields": "id,body_md,latest_comment"},
        headers=alex,
    ).json()
    by_id = {row["id"]: row for row in empty_res}
    assert by_id[c1["id"]] == {"id": c1["id"], "body_md": "Detailed spec", "latest_comment": None}
    assert by_id[c2["id"]] == {"id": c2["id"], "body_md": "", "latest_comment": None}

    # Add comments, edit latest, delete latest -> latest_comment stays accurate
    first = client.post(
        f"{API}/items/{c1['id']}/comments",
        json={"body_md": "First\n   multiline   comment"},
        headers=alex,
    ).json()
    long_text = "Second " + ("word " * 60)
    second = client.post(
        f"{API}/items/{c1['id']}/comments", json={"body_md": long_text}, headers=alex
    ).json()

    got = client.get(
        f"{API}/items",
        params={"ids": c1["id"], "fields": "id,latest_comment"},
        headers=alex,
    ).json()[0]
    lc = got["latest_comment"]
    assert lc["id"] == second["id"]
    assert lc["author_handle"] == "alex"
    assert lc["author_kind"] == "person"
    assert len(lc["snippet"]) <= 200 and lc["snippet"].endswith("…")

    # Edit latest comment
    client.patch(f"{API}/comments/{second['id']}", json={"body_md": "Edited latest"}, headers=alex)
    got2 = client.get(
        f"{API}/items", params={"ids": c1["id"], "fields": "id,latest_comment"}, headers=alex
    ).json()[0]
    assert got2["latest_comment"]["snippet"] == "Edited latest"
    assert got2["latest_comment"]["edited_at"] is not None

    # Delete latest comment -> falls back to first comment
    client.delete(f"{API}/comments/{second['id']}", headers=alex)
    got3 = client.get(
        f"{API}/items", params={"ids": c1["id"], "fields": "id,latest_comment"}, headers=alex
    ).json()[0]
    assert got3["latest_comment"]["id"] == first["id"]
    assert got3["latest_comment"]["snippet"] == "First multiline comment"

    # Guest boundary: workspace agent's newer comment is invisible to a guest, so latest_comment
    # resolves to the member's earlier visible comment (never leaks the workspace agent's comment)
    _, ah = make_account("my-agent")
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    gtok = client.post(
        f"{API}/accounts/{guest['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()["token"]
    gh = {"Authorization": f"Bearer {gtok}"}
    client.put(
        f"{API}/shares",
        json={
            "account_id": guest["id"],
            "scope_kind": "list",
            "scope_id": todo["id"],
            "level": "view",
        },
        headers=alex,
    )
    client.post(
        f"{API}/items/{c1['id']}/comments",
        json={"body_md": "Workspace agent secret note"},
        headers=ah,
    )
    client.post(
        f"{API}/items/{c2['id']}/comments",
        json={"body_md": "Only workspace agent commented"},
        headers=ah,
    )
    guest_rows = {
        row["id"]: row
        for row in client.get(
            f"{API}/items",
            params={"list_id": todo["id"], "fields": "id,latest_comment"},
            headers=gh,
        ).json()
    }
    assert guest_rows[c1["id"]]["latest_comment"]["id"] == first["id"]
    assert guest_rows[c1["id"]]["latest_comment"]["snippet"] == "First multiline comment"
    assert guest_rows[c2["id"]]["latest_comment"] is None


async def test_sse_live_propagation_and_catchup_for_custom_fields_and_comments(live):  # noqa: F811
    headers = _bearer(live.admin_token)
    async with httpx.AsyncClient(base_url=live.url, timeout=60, trust_env=False) as hc:
        sec = (
            await hc.post(
                f"{API}/sections", json={"name": "Live", "audience": "work"}, headers=headers
            )
        ).json()
        lst = (
            await hc.post(
                f"{API}/lists",
                json={"section_id": sec["id"], "name": "Board"},
                headers=headers,
            )
        ).json()
        card = (
            await hc.post(
                f"{API}/items",
                json={"list_id": lst["id"], "title": "Watch live"},
                headers=headers,
            )
        ).json()

        async with hc.stream("GET", f"{API}/events/stream", headers=headers) as resp:
            assert resp.status_code == 200
            stream = Stream(resp)
            await stream.ready()
            cursor_before = (
                stream.last_ready.data["cursor"]
                if stream.last_ready and stream.last_ready.data
                else None
            )

            t0 = time.monotonic()
            f1 = (
                await hc.post(
                    f"{API}/lists/{lst['id']}/custom-fields",
                    json={"name": "Region", "field_type": "text"},
                    headers=headers,
                )
            ).json()
            m1 = await stream.next(timeout=1.0)
            assert m1.event == "list.custom_field_created"
            assert m1.data["subject_id"] == lst["id"]
            assert m1.data["after"]["id"] == f1["id"]
            assert time.monotonic() - t0 < 1.0

            f2 = (
                await hc.post(
                    f"{API}/lists/{lst['id']}/custom-fields",
                    json={"name": "Score", "field_type": "number"},
                    headers=headers,
                )
            ).json()
            m2 = await stream.next(timeout=1.0)
            assert m2.event == "list.custom_field_created"

            await hc.patch(
                f"{API}/lists/{lst['id']}/custom-fields/{f1['id']}",
                json={"name": "Zone"},
                headers=headers,
            )
            m_upd = await stream.next(timeout=1.0)
            assert m_upd.event == "list.custom_field_updated"
            assert m_upd.data["after"]["name"] == "Zone"

            await hc.put(
                f"{API}/lists/{lst['id']}/custom-fields/order",
                json={"field_ids": [f2["id"], f1["id"]]},
                headers=headers,
            )
            m_ord = await stream.next(timeout=1.0)
            assert m_ord.event == "list.custom_field_reordered"
            assert m_ord.data["after"] == [f2["id"], f1["id"]]

            t_val = time.monotonic()
            await hc.patch(
                f"{API}/items/{card['id']}",
                json={"custom_fields": {f1["id"]: "West"}},
                headers=headers,
            )
            m_val = await stream.next(timeout=1.0)
            assert m_val.event == "item.custom_field_updated"
            assert m_val.data["item_id"] == card["id"]
            assert m_val.data["field"] == f1["id"]
            assert m_val.data["after"] == "West"
            assert time.monotonic() - t_val < 1.0

            # Comments added, edited, deleted propagate live for latest_comment updates
            c_resp = (
                await hc.post(
                    f"{API}/items/{card['id']}/comments",
                    json={"body_md": "Initial note"},
                    headers=headers,
                )
            ).json()
            # Drain until item.commented (auto_watch may accompany first comment)
            got_types = []
            while "item.commented" not in got_types:
                msg = await stream.next(timeout=1.0)
                got_types.append(msg.event)
            await hc.patch(
                f"{API}/comments/{c_resp['id']}",
                json={"body_md": "Updated note"},
                headers=headers,
            )
            m_cedit = await stream.next(timeout=1.0)
            assert m_cedit.event == "comment.edited"
            assert m_cedit.data["item_id"] == card["id"]
            assert m_cedit.data["after"] == "Updated note"

            await hc.delete(f"{API}/comments/{c_resp['id']}", headers=headers)
            m_cdel = await stream.next(timeout=1.0)
            assert m_cdel.event == "comment.deleted"
            assert m_cdel.data["item_id"] == card["id"]

            await hc.delete(f"{API}/lists/{lst['id']}/custom-fields/{f2['id']}", headers=headers)
            m_del = await stream.next(timeout=1.0)
            assert m_del.event == "list.custom_field_deleted"
            assert m_del.data["before"]["id"] == f2["id"]

        # Reconnect with coalesce=true from before the edits: item.custom_field_updated coalesces
        # into items.changed and list.custom_field_* replay beside it
        since = cursor_before or "0"
        async with hc.stream(
            "GET", f"{API}/events/stream?since={since}&coalesce=true", headers=headers
        ) as resp2:
            assert resp2.status_code == 200
            stream2 = Stream(resp2)
            replayed = await stream2.ready()
            events_by_type = [m.event for m in replayed]
            assert "items.changed" in events_by_type
            changed_msg = next(m for m in replayed if m.event == "items.changed")
            assert card["id"] in changed_msg.data["ids"]
            assert "list.custom_field_created" in events_by_type
            assert "list.custom_field_updated" in events_by_type
            assert "list.custom_field_reordered" in events_by_type
            assert "list.custom_field_deleted" in events_by_type
