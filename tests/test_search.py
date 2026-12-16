"""One search (`GET /search`, MCP `slate_search`): typed hits over tasks, docs and chat, tasks
first, access-filtered, with `%` and `_` taken literally."""

from __future__ import annotations

from conftest import API
from test_mcp import call, http_mcp, ok
from test_permissions import share


def _item(client, h, list_id, title, **kw):
    r = client.post(f"{API}/items", json={"list_id": list_id, "title": title, **kw}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _doc(client, h, **body):
    r = client.post(f"{API}/docs", json=body, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _say(client, h, key, body, **extra):
    r = client.post(f"{API}/channels/{key}/messages", json={"body_md": body, **extra}, headers=h)
    assert r.status_code == 201, r.text
    return r.json()


def _search(client, h, q, **params):
    r = client.get(f"{API}/search", params={"q": q, **params}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["hits"]


def test_hits_are_typed_tasks_first_then_docs_then_chat(client, alex, todo):
    task = _item(client, alex, todo["id"], "Renew the passport", body_md="Bring two photos")
    _item(client, alex, todo["id"], "Nothing here")
    page = _doc(client, alex, title="Travel plan", body_md="The passport office opens at 9.")
    msg = _say(client, alex, f"list:{todo['id']}", "Did anyone find the passport?")
    reply = _say(
        client, alex, f"list:{todo['id']}", "passport is in the drawer", parent_id=msg["id"]
    )

    hits = _search(client, alex, "passport")
    assert [h["kind"] for h in hits] == ["task", "doc", "message", "message"]
    t, d, m2, m1 = hits
    assert t["id"] == task["id"] and t["title"] == "Renew the passport"
    assert t["where"] == "Todo" and t["list_id"] == todo["id"]
    assert d["id"] == page["id"] and d["title"] == "Travel plan" and d["where"] == "Workspace"
    assert "passport office" in d["snippet"]
    # Newest message first; a reply carries its thread so the board can open it there.
    assert m2["id"] == reply["id"] and m2["thread_id"] == msg["id"]
    assert m1["id"] == msg["id"] and m1["thread_id"] is None
    assert (
        m1["title"] == "Todo" and m1["where"] == "#Todo" and m1["channel"] == f"list:{todo['id']}"
    )
    assert "find the passport" in m1["snippet"]
    assert all(h["at"] for h in hits)

    # A body-only task match gives the text around the match, not the title.
    (hit,) = _search(client, alex, "two photos")
    assert hit["kind"] == "task" and "two photos" in hit["snippet"]


def test_limit_is_shared_across_the_groups(client, alex, todo):
    for n in range(6):
        _item(client, alex, todo["id"], f"Apple task {n}")
    _doc(client, alex, title="Apple page")
    for n in range(6):
        _say(client, alex, f"list:{todo['id']}", f"apple message {n}")

    hits = _search(client, alex, "apple", limit=6)
    kinds = [h["kind"] for h in hits]
    # Two each, then leftovers in order: tasks fill what the docs group could not use.
    assert len(hits) == 6
    assert kinds == ["task", "task", "task", "doc", "message", "message"]
    assert len(_search(client, alex, "apple")) == 13


def test_percent_and_underscore_are_literal(client, alex, todo):
    _say(client, alex, f"list:{todo['id']}", "Battery at 100% now")
    _say(client, alex, f"list:{todo['id']}", "Battery at 100 percent now")
    _say(client, alex, f"list:{todo['id']}", "Use snake_case here")
    _say(client, alex, f"list:{todo['id']}", "Use snakeXcase here")

    assert [h["snippet"] for h in _search(client, alex, "100%")] == ["Battery at 100% now"]
    assert [h["snippet"] for h in _search(client, alex, "snake_case")] == ["Use snake_case here"]
    # A bare `%` finds the one message that contains one, not everything.
    assert [h["snippet"] for h in _search(client, alex, "%")] == ["Battery at 100% now"]


def test_a_guest_only_sees_hits_in_reach(client, alex, todo, make_account):
    r = client.post(f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=alex)
    other = client.post(
        f"{API}/lists", json={"section_id": r.json()["id"], "name": "Clients"}, headers=alex
    ).json()
    _item(client, alex, todo["id"], "Shared secret handshake")
    _item(client, alex, other["id"], "Private secret handshake")
    _doc(client, alex, title="Shared secret notes", list_id=todo["id"])
    _doc(client, alex, title="Private secret notes", list_id=other["id"])
    _say(client, alex, f"list:{todo['id']}", "the secret is shared")
    _say(client, alex, f"list:{other['id']}", "the secret is private")

    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{guest['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    ).json()
    gh = {"Authorization": f"Bearer {tok['token']}"}
    assert _search(client, gh, "secret") == []

    share(client, alex, guest["id"], "list", todo["id"], "view")
    hits = _search(client, gh, "secret")
    assert sorted((h["kind"], h["title"]) for h in hits) == [
        ("doc", "Shared secret notes"),
        ("message", "Todo"),
        ("task", "Shared secret handshake"),
    ]
    assert all("private" not in (h["snippet"] or "").lower() for h in hits)


def test_an_empty_query_is_refused(client, alex):
    assert client.get(f"{API}/search", params={"q": " "}, headers=alex).status_code == 422
    assert client.get(f"{API}/search", headers=alex).status_code == 422


def test_archived_and_deleted_things_do_not_hit(client, alex, todo):
    item = _item(client, alex, todo["id"], "Old lantern")
    msg = _say(client, alex, f"list:{todo['id']}", "lantern in chat")
    assert len(_search(client, alex, "lantern")) == 2
    assert client.post(f"{API}/items/{item['id']}/archive", headers=alex).status_code == 200
    assert client.delete(f"{API}/messages/{msg['id']}", headers=alex).status_code in (200, 204)
    assert _search(client, alex, "lantern") == []


async def test_search_through_mcp(client, alex, todo):
    _item(client, alex, todo["id"], "Fix the gutter")
    async with http_mcp(alex) as mcp:
        out = ok(await call(mcp, "slate_search", "search", q="gutter"))
    assert out["q"] == "gutter"
    assert [(h["kind"], h["title"]) for h in out["hits"]] == [("task", "Fix the gutter")]


# --- case folding and wildcards are the same in every group -------------------------------


def test_case_folds_beyond_ascii_in_every_search(client, alex, todo):
    task = _item(client, alex, todo["id"], "Österreich trip", body_md="Visit ÉCOLE friends")
    page = _doc(client, alex, title="Ärzte list", body_md="Call the ÜBER office")
    msg = _say(client, alex, f"list:{todo['id']}", "Packed the ÇANTA bag")
    for q in ("Österreich", "österreich", "ÖSTERREICH", "école"):
        assert [h["id"] for h in _search(client, alex, q)] == [task["id"]], q
        got = client.get(f"{API}/items", params={"q": q}, headers=alex).json()
        assert [i["id"] for i in got] == [task["id"]], q
    for q in ("ärzte", "ÄRZTE", "über"):
        assert [h["id"] for h in _search(client, alex, q)] == [page["id"]], q
        got = client.get(f"{API}/docs", params={"q": q}, headers=alex).json()
        rows = got["docs"] if isinstance(got, dict) else got
        assert [d["id"] for d in rows] == [page["id"]], q
    assert [h["id"] for h in _search(client, alex, "çanta")] == [msg["id"]]


def test_percent_and_underscore_are_literal_for_tasks_and_docs_too(client, alex, todo):
    _item(client, alex, todo["id"], "plain task")
    hit = _item(client, alex, todo["id"], "50% off_sale")
    _doc(client, alex, title="plain page")
    doc = _doc(client, alex, title="Q3_plan at 10%")
    for q in ("_", "%"):
        got = {h["id"] for h in _search(client, alex, q)}
        assert got == {hit["id"], doc["id"]}, q
        items = client.get(f"{API}/items", params={"q": q}, headers=alex).json()
        assert [i["id"] for i in items] == [hit["id"]], q


def test_search_finds_card_by_id_including_closed_and_archived(client, alex, todo):
    item = _item(client, alex, todo["id"], "Silent failure")
    done_status = next(s for s in todo["statuses"] if s["kind"] == "done")
    client.patch(f"{API}/items/{item['id']}", json={"status": done_status["id"]}, headers=alex)
    for q in (item["id"], f"#{item['id']}", item["id"].lower()):
        hits = _search(client, alex, q)
        assert len(hits) == 1 and hits[0]["id"] == item["id"], q
        assert hits[0]["matched_in"] == "id"
        assert hits[0]["status_kind"] == "done"
        assert hits[0]["status_name"] == done_status["name"]
        assert hits[0]["archived"] is False

    # Even after archiving, an exact ID search still finds it and marks archived=True.
    client.post(f"{API}/items/{item['id']}/archive", headers=alex)
    hits = _search(client, alex, f"#{item['id']}")
    assert len(hits) == 1 and hits[0]["id"] == item["id"]
    assert hits[0]["archived"] is True


def test_search_finds_task_comments_and_respects_guest_agent_boundary(
    client, alex, todo, make_account
):
    item = _item(client, alex, todo["id"], "Server maintenance")
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Rotated the setup-token on host"},
        headers=alex,
    )
    hits = _search(client, alex, "setup-token")
    assert len(hits) == 1
    assert hits[0]["id"] == item["id"]
    assert hits[0]["matched_in"] == "comment"
    assert "setup-token" in (hits[0]["snippet"] or "")

    # A workspace agent's comment must not leak to a guest through comment search.
    _, agent_h = make_account("my-agent")
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Internal agent diagnostic xyzzy"},
        headers=agent_h,
    )
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{guest['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    ).json()
    gh = {"Authorization": f"Bearer {tok['token']}"}
    share(client, alex, guest["id"], "list", todo["id"], "view")
    assert _search(client, gh, "setup-token")[0]["id"] == item["id"]
    assert _search(client, gh, "xyzzy") == []


def test_search_filters_and_ranks_open_before_closed_before_archived(
    client, alex, todo, make_account
):
    agent, _ = make_account("my-agent")
    done_status = next(s for s in todo["statuses"] if s["kind"] == "done")
    archived_item = _item(client, alex, todo["id"], "Beacon archived")
    client.post(f"{API}/items/{archived_item['id']}/archive", headers=alex)
    closed_item = _item(client, alex, todo["id"], "Beacon closed", assignees=["my-agent"])
    client.patch(
        f"{API}/items/{closed_item['id']}", json={"status": done_status["id"]}, headers=alex
    )
    open_item = _item(client, alex, todo["id"], "Beacon open", assignees=["alex"])
    _doc(client, alex, title="Beacon doc", list_id=todo["id"])
    _say(client, alex, f"list:{todo['id']}", "Beacon chat message")

    # With include_archived=true, open comes before closed, which comes before archived.
    task_hits = _search(client, alex, "Beacon", kind="task", include_archived=True)
    assert [h["id"] for h in task_hits] == [open_item["id"], closed_item["id"], archived_item["id"]]
    assert [h["archived"] for h in task_hits] == [False, False, True]
    assert task_hits[0]["section"] == "Personal"
    assert task_hits[1]["assignees"] == [agent["id"]]

    # Filter by assignee, kind, and include_closed=false.
    by_agent = _search(client, alex, "Beacon", assignee="my-agent", include_archived=True)
    assert [h["id"] for h in by_agent] == [closed_item["id"]]
    open_only = _search(client, alex, "Beacon", kind="task", include_closed=False)
    assert [h["id"] for h in open_only] == [open_item["id"]]
    docs_only = _search(client, alex, "Beacon", kind="doc")
    assert [h["kind"] for h in docs_only] == ["doc"]
    chat_only = _search(client, alex, "Beacon", kind="message")
    assert [h["kind"] for h in chat_only] == ["message"]


def test_search_tier_order_tie_breaking_and_limit_slicing(client, alex, todo):
    from conftest import raw_write

    board = client.post(
        f"{API}/lists",
        json={
            "section_id": todo["section_id"],
            "name": "Quartz Board",
            "statuses": [
                {"name": "Open", "kind": "open"},
                {"name": "Done", "kind": "done"},
                {"name": "Cancelled", "kind": "cancelled"},
            ],
        },
        headers=alex,
    ).json()
    done_status = next(s for s in board["statuses"] if s["kind"] == "done")
    cancelled_status = next(s for s in board["statuses"] if s["kind"] == "cancelled")

    # Create tasks across every tier and edge case:
    # - open_older & open_tie_a/b (tier 1), plus a task with NULL status_id (tier 1)
    # - closed_done & closed_cancelled (tier 2)
    # - archived_closed (both archived and done -> must land in tier 3, not tier 2)
    # - archived_list_item (in an archived list -> tier 3)
    open_null_status = _item(client, alex, board["id"], "Quartz null status")
    raw_write("UPDATE items SET status_id = NULL WHERE id = :id", {"id": open_null_status["id"]})

    open_tie_1 = _item(client, alex, board["id"], "Quartz open tie 1")
    open_tie_2 = _item(client, alex, board["id"], "Quartz open tie 2")

    closed_done = _item(client, alex, board["id"], "Quartz closed done")
    client.patch(
        f"{API}/items/{closed_done['id']}", json={"status": done_status["id"]}, headers=alex
    )
    closed_cancelled = _item(client, alex, board["id"], "Quartz closed cancelled")
    client.patch(
        f"{API}/items/{closed_cancelled['id']}",
        json={"status": cancelled_status["id"]},
        headers=alex,
    )

    archived_closed = _item(client, alex, board["id"], "Quartz archived and closed")
    client.patch(
        f"{API}/items/{archived_closed['id']}", json={"status": done_status["id"]}, headers=alex
    )
    client.post(f"{API}/items/{archived_closed['id']}/archive", headers=alex)

    archived_list = client.post(
        f"{API}/lists",
        json={"section_id": todo["section_id"], "name": "Old List"},
        headers=alex,
    ).json()
    archived_list_item = _item(client, alex, archived_list["id"], "Quartz in archived list")
    r = client.patch(f"{API}/lists/{archived_list['id']}", json={"archived": True}, headers=alex)
    assert r.status_code == 200, r.text

    # Give lower-priority tiers NEWER updated_at timestamps so only tier ordering can put open
    # ahead of closed ahead of archived. Give open_tie_1 and open_tie_2 the exact same updated_at
    # to test Item.id.desc() tie-breaking.
    timestamps = {
        open_null_status["id"]: "2026-06-01T10:00:00.000000Z",
        open_tie_1["id"]: "2026-06-01T10:05:00.000000Z",
        open_tie_2["id"]: "2026-06-01T10:05:00.000000Z",
        closed_done["id"]: "2026-06-01T11:00:00.000000Z",
        closed_cancelled["id"]: "2026-06-01T11:05:00.000000Z",
        archived_closed["id"]: "2026-06-01T12:00:00.000000Z",
        archived_list_item["id"]: "2026-06-01T12:05:00.000000Z",
    }
    for iid, ts in timestamps.items():
        raw_write("UPDATE items SET updated_at = :ts WHERE id = :id", {"ts": ts, "id": iid})

    tie_desc = sorted([open_tie_1["id"], open_tie_2["id"]], reverse=True)
    expected_full = [
        *tie_desc,
        open_null_status["id"],
        closed_cancelled["id"],
        closed_done["id"],
        archived_list_item["id"],
        archived_closed["id"],
    ]

    full_hits = _search(client, alex, "Quartz", kind="task", include_archived=True)
    assert [h["id"] for h in full_hits] == expected_full

    # Slicing with a small limit across mixed tiers must return the top-ranked tiers even though
    # closed/archived rows have newer timestamps.
    for lim in (1, 2, 3, 4, 5):
        sliced = _search(client, alex, "Quartz", kind="task", include_archived=True, limit=lim)
        assert [h["id"] for h in sliced] == expected_full[:lim], lim

    # Exact ID match must land in tier 0 even when archived+closed, ahead of an open task whose
    # title mentions that exact ID.
    mention_open = _item(
        client, alex, board["id"], f"Follow up on {archived_closed['id']} right now"
    )
    raw_write(
        "UPDATE items SET updated_at = :ts WHERE id = :id",
        {"ts": "2026-06-01T13:00:00.000000Z", "id": mention_open["id"]},
    )
    id_hits = _search(client, alex, archived_closed["id"], kind="task", include_archived=True)
    assert [h["id"] for h in id_hits] == [archived_closed["id"], mention_open["id"]]
    assert id_hits[0]["matched_in"] == "id"
    assert id_hits[0]["archived"] is True

    # With limit=1, exact ID still wins over the newer open mention.
    top_id = _search(
        client, alex, archived_closed["id"], kind="task", include_archived=True, limit=1
    )
    assert [h["id"] for h in top_id] == [archived_closed["id"]]


def test_search_tasks_uses_sql_limit_and_bounds_assignee_lookup(client, alex, todo):
    from sqlalchemy import event

    from slate.db import engine

    for i in range(15):
        _item(client, alex, todo["id"], f"Bounded probe item {i}", assignees=["alex"])

    item_sqls: list[str] = []
    assignee_param_counts: list[int] = []

    def before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        low = statement.lower()
        if "from items" in low and "join lists" in low:
            item_sqls.append(low)
        if "from item_assignees" in low and "item_assignees.item_id in" in low:
            assignee_param_counts.append(len(parameters))

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        hits = _search(client, alex, "Bounded probe", kind="task", limit=4)
    finally:
        event.remove(engine, "before_cursor_execute", before_cursor_execute)

    assert len(hits) == 4
    assert len(item_sqls) == 1
    assert " limit " in item_sqls[0]
    assert assignee_param_counts == [4]


def test_guest_search_limit_applies_after_visibility_filter(client, alex, todo):
    r = client.post(f"{API}/sections", json={"name": "Work", "audience": "work"}, headers=alex)
    private_list = client.post(
        f"{API}/lists", json={"section_id": r.json()["id"], "name": "Private"}, headers=alex
    ).json()

    visible = [_item(client, alex, todo["id"], f"Compass visible {i}") for i in range(3)]
    for i in range(6):
        _item(client, alex, private_list["id"], f"Compass private {i}")

    guest = client.post(
        f"{API}/accounts",
        json={"handle": "guest", "display_name": "Guest", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    tok = client.post(
        f"{API}/accounts/{guest['id']}/tokens", json={"scopes": ["read"]}, headers=alex
    ).json()
    gh = {"Authorization": f"Bearer {tok['token']}"}
    share(client, alex, guest["id"], "list", todo["id"], "view")

    hits = _search(client, gh, "Compass", kind="task", limit=3)
    assert {h["id"] for h in hits} == {v["id"] for v in visible}


def test_fts5_multi_word_and_title_ranks_ahead_of_body_and_comment(client, alex, todo):
    from conftest import raw_write

    title_hit = _item(
        client, alex, todo["id"], "Invoice for Northstar", body_md="Quarterly billing"
    )
    body_hit = _item(
        client,
        alex,
        todo["id"],
        "Monthly billing",
        body_md="Prepare the Invoice for Northstar soon",
    )
    split_hit = _item(
        client, alex, todo["id"], "Northstar account review", body_md="Attach latest invoice PDF"
    )
    comment_hit = _item(client, alex, todo["id"], "Vendor follow-up", body_md="General check-in")
    client.post(
        f"{API}/items/{comment_hit['id']}/comments",
        json={"body_md": "Confirmed the invoice from Northstar arrived"},
        headers=alex,
    )
    _item(client, alex, todo["id"], "Northstar only", body_md="No billing word here")

    # Give body/comment hits NEWER updated_at so only title-ahead-of-body ranking orders them.
    raw_write(
        "UPDATE items SET updated_at = :ts WHERE id = :id",
        {"ts": "2026-07-01T10:00:00.000000Z", "id": title_hit["id"]},
    )
    raw_write(
        "UPDATE items SET updated_at = :ts WHERE id = :id",
        {"ts": "2026-07-01T11:00:00.000000Z", "id": body_hit["id"]},
    )
    raw_write(
        "UPDATE items SET updated_at = :ts WHERE id = :id",
        {"ts": "2026-07-01T10:30:00.000000Z", "id": split_hit["id"]},
    )
    raw_write(
        "UPDATE items SET updated_at = :ts WHERE id = :id",
        {"ts": "2026-07-01T12:00:00.000000Z", "id": comment_hit["id"]},
    )

    hits = _search(client, alex, "northstar invoice", kind="task")
    assert [h["id"] for h in hits] == [
        title_hit["id"],
        body_hit["id"],
        split_hit["id"],
        comment_hit["id"],
    ]
    assert hits[0]["matched_in"] == "title"
    assert hits[1]["matched_in"] == "body"
    assert hits[2]["matched_in"] == "body"
    assert hits[3]["matched_in"] == "comment"
    assert all(h["snippet"] for h in hits)

    # Multi-word search also works on /items?q=, docs, and chat.
    items_q = client.get(f"{API}/items", params={"q": "northstar invoice"}, headers=alex).json()
    assert {i["id"] for i in items_q} == {title_hit["id"], body_hit["id"], split_hit["id"]}

    doc_title = _doc(client, alex, title="Invoice for Northstar", body_md="Notes")
    doc_body = _doc(client, alex, title="Finance", body_md="Paid the invoice to Northstar")
    doc_hits = _search(client, alex, "northstar invoice", kind="doc")
    assert [h["id"] for h in doc_hits] == [doc_title["id"], doc_body["id"]]

    msg = _say(client, alex, f"list:{todo['id']}", "Sent the invoice to Northstar today")
    msg_hits = _search(client, alex, "northstar invoice", kind="message")
    assert [h["id"] for h in msg_hits] == [msg["id"]]


def test_fts5_operator_injection_and_sync_on_update_and_delete(client, alex, todo):
    item = _item(client, alex, todo["id"], "Alpha bravo charlie")
    # FTS5 boolean operators / quotes in user input must never raise 500 or act as operators.
    assert _search(client, alex, 'alpha OR NOT "delta"') == []
    assert _search(client, alex, 'foo"bar') == []
    assert [h["id"] for h in _search(client, alex, "charlie alpha")] == [item["id"]]

    # Updating title updates items_fts immediately.
    client.patch(f"{API}/items/{item['id']}", json={"title": "Delta echo"}, headers=alex)
    assert _search(client, alex, "alpha") == []
    assert [h["id"] for h in _search(client, alex, "echo delta")] == [item["id"]]

    # Updating and deleting comments updates comments_fts immediately.
    c = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Original nebula note"},
        headers=alex,
    ).json()
    assert [h["id"] for h in _search(client, alex, "nebula")] == [item["id"]]
    client.patch(f"{API}/comments/{c['id']}", json={"body_md": "Revised quasar note"}, headers=alex)
    assert _search(client, alex, "nebula") == []
    assert [h["id"] for h in _search(client, alex, "quasar")] == [item["id"]]
    client.delete(f"{API}/comments/{c['id']}", headers=alex)
    assert _search(client, alex, "quasar") == []


def test_substring_fallback_and_cjk_search(client, alex, todo):
    # Mid-word substring falls back to contains_all when FTS5 prefix matching returns no hits.
    task = _item(client, alex, todo["id"], "Dashboard redesign")
    comment_task = _item(client, alex, todo["id"], "Quarterly review")
    client.post(
        f"{API}/items/{comment_task['id']}/comments",
        json={"body_md": "Updated the scoreboard metrics"},
        headers=alex,
    )
    page = _doc(client, alex, title="Analytics", body_md="See the main dashboard layout")
    msg = _say(client, alex, f"list:{todo['id']}", "Check the leaderboard today")

    hits = _search(client, alex, "board")
    assert {h["id"] for h in hits} == {task["id"], comment_task["id"], page["id"], msg["id"]}
    assert [
        i["id"] for i in client.get(f"{API}/items", params={"q": "board"}, headers=alex).json()
    ] == [task["id"]]
    docs_resp = client.get(f"{API}/docs", params={"q": "board"}, headers=alex).json()
    docs_rows = docs_resp["docs"] if isinstance(docs_resp, dict) else docs_resp
    assert [d["id"] for d in docs_rows] == [page["id"]]

    # CJK substrings inside unbroken runs bypass unicode61 tokenization and match everywhere.
    cjk_task = _item(client, alex, todo["id"], "新製品計画書の作成")
    cjk_doc = _doc(client, alex, title="資料", body_md="来月の新製品計画書を確認")
    cjk_msg = _say(client, alex, f"list:{todo['id']}", "新製品計画書を共有しました")

    cjk_hits = _search(client, alex, "計画")
    assert {h["id"] for h in cjk_hits} == {cjk_task["id"], cjk_doc["id"], cjk_msg["id"]}
    assert [
        i["id"] for i in client.get(f"{API}/items", params={"q": "計画"}, headers=alex).json()
    ] == [cjk_task["id"]]
    cjk_docs = client.get(f"{API}/docs", params={"q": "計画"}, headers=alex).json()
    cjk_doc_rows = cjk_docs["docs"] if isinstance(cjk_docs, dict) else cjk_docs
    assert [d["id"] for d in cjk_doc_rows] == [cjk_doc["id"]]


def test_paginated_items_q_keeps_consistent_result_set(client, alex, todo):
    # Pure substring hits paginate cleanly across pages.
    sub1 = _item(client, alex, todo["id"], "Dashboard alpha")
    sub2 = _item(client, alex, todo["id"], "Scoreboard beta")
    sub3 = _item(client, alex, todo["id"], "Leaderboard gamma")

    p1 = client.get(
        f"{API}/items", params={"q": "board", "limit": 2, "offset": 0}, headers=alex
    ).json()
    p2 = client.get(
        f"{API}/items", params={"q": "board", "limit": 2, "offset": 2}, headers=alex
    ).json()
    assert [i["id"] for i in p1] == [sub1["id"], sub2["id"]]
    assert [i["id"] for i in p2] == [sub3["id"]]

    # Once an FTS hit exists, paging past it must NOT fall back to substring matches.
    fts_hit = _item(client, alex, todo["id"], "Board meeting")
    page1 = client.get(
        f"{API}/items", params={"q": "board", "limit": 2, "offset": 0}, headers=alex
    ).json()
    page2 = client.get(
        f"{API}/items", params={"q": "board", "limit": 2, "offset": 2}, headers=alex
    ).json()
    assert [i["id"] for i in page1] == [fts_hit["id"]]
    assert page2 == []
