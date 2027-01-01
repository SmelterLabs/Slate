"""A project's guest never sees a workspace agent, through any door.

The workspace agent (`my-agent`, a member-role agent) works on a shared project's cards, chat
and pages. Every GET route is then called as the project's guest (a person) and as the
project's own agent (a guest-role agent), with every id the fixture made, and no response may
carry the workspace agent's handle or id. A new route that returns event data, a snapshot or
an account id without the guest scrub fails here without anyone listing it.
"""

from __future__ import annotations

import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from conftest import API
from slate.db import SessionLocal
from slate.models import ChatWake, DocWake, Event, Item, Source, WorkLease, utcnow
from slate.service import access, attention, custom_fields, due, turns, work
from slate.service.core import Actor, apply_change, event_payload
from test_mcp import call, http_mcp, ok

STREAMS = {"/api/v1/events/stream", "/api/v1/checkin/stream"}
SECRET = "between-members"  # in what passes between members and the workspace agent


def _account(client, alex, handle, kind, role):
    r = client.post(
        f"{API}/accounts",
        json={"handle": handle, "display_name": handle.title(), "kind": kind, "role": role},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    acct = r.json()
    tok = client.post(
        f"{API}/accounts/{acct['id']}/tokens", json={"scopes": ["write"]}, headers=alex
    ).json()
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def _ok(r, *codes):
    assert r.status_code in (codes or (200, 201)), r.text
    return r.json() if r.content else None


@pytest.fixture
def world(client, alex):
    sec = _ok(
        client.post(
            f"{API}/sections",
            json={"name": "Project", "audience": "work", "color": "red"},
            headers=alex,
        )
    )
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex))
    todo = _ok(
        client.post(f"{API}/lists", json={"section_id": sec["id"], "name": "Todo"}, headers=alex)
    )
    agent, ah = _account(client, alex, "my-agent", "agent", "member")
    helper, hh = _account(client, alex, "other-agent", "agent", "guest")
    guest, gh = _account(client, alex, "guest", "person", "guest")
    partner, ph = _account(client, alex, "partner", "person", "guest")
    for acct in (agent, helper, guest):
        _ok(
            client.put(
                f"{API}/shares",
                json={
                    "account_id": acct["id"],
                    "scope_kind": "section",
                    "scope_id": sec["id"],
                    "level": "edit",
                },
                headers=alex,
            )
        )
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": partner["id"],
                "scope_kind": "section",
                "scope_id": sec["id"],
                "level": "partner",
            },
            headers=alex,
        )
    )
    # A tag that lives only on a list the guest cannot see.
    elsewhere = _ok(
        client.post(
            f"{API}/sections",
            json={"name": "Elsewhere", "audience": "work", "color": "blue"},
            headers=alex,
        )
    )
    hidden = _ok(
        client.post(
            f"{API}/lists", json={"section_id": elsewhere["id"], "name": "Hidden"}, headers=alex
        )
    )
    _ok(
        client.post(
            f"{API}/items",
            json={"list_id": hidden["id"], "title": "Elsewhere", "tags": ["payroll-secret"]},
            headers=alex,
        )
    )

    card = _ok(
        client.post(
            f"{API}/items",
            json={"list_id": todo["id"], "title": "Shared card", "assignees": ["alex"]},
            headers=alex,
        )
    )
    url = f"{API}/items/{card['id']}"
    _ok(client.patch(url, json={"assignees": ["alex", "my-agent", "guest"]}, headers=alex))
    _ok(client.patch(url, json={"waiting_on_account_id": agent["id"]}, headers=alex))
    _ok(client.patch(url, json={"waiting_on_account_id": None}, headers=alex))
    made = _ok(
        client.post(
            f"{API}/items", json={"list_id": todo["id"], "title": "Agent's card"}, headers=ah
        )
    )
    _ok(client.post(f"{url}/links", json={"kind": "relates", "item_id": made["id"]}, headers=ah))
    # Standing: the workspace agent's own line on its card (hidden author), and the project
    # agent's line on the shared card, whose move would otherwise be the workspace agent.
    _ok(
        client.post(
            f"{API}/items/{made['id']}/report",
            json={"state": "blocked", "status": "my-agent checked the totals"},
            headers=ah,
        )
    )
    _ok(
        client.post(
            f"{url}/report",
            json={"state": "blocked", "status": "Checked the shared card"},
            headers=hh,
        )
    )
    checklist = _ok(
        client.post(f"{url}/checklists", json={"name": "Steps", "items": []}, headers=alex)
    )
    _ok(
        client.post(
            f"{API}/checklists/{checklist['id']}/items",
            json={"title": "Agent's step", "assignee": "my-agent"},
            headers=alex,
        )
    )
    _ok(client.post(f"{url}/comments", json={"body_md": "Card note"}, headers=alex))
    _ok(
        client.post(
            f"{url}/comments", json={"body_md": "Agent?", "assignee": "my-agent"}, headers=alex
        )
    )
    _ok(client.post(f"{url}/comments", json={"body_md": "On it"}, headers=ah))
    _ok(
        client.post(
            f"{url}/comments", json={"body_md": "Helper?", "assignee": "other-agent"}, headers=gh
        )
    )

    key = f"section:{sec['id']}"
    msgs = f"{API}/channels/{key}/messages"
    question = _ok(client.post(msgs, json={"body_md": "A question from the guest"}, headers=gh))
    _ok(client.post(msgs, json={"body_md": "An answer", "parent_id": question["id"]}, headers=ah))
    _ok(client.post(msgs, json={"body_md": "@my-agent members only"}, headers=alex))
    _ok(client.post(msgs, json={"body_md": "Hello all"}, headers=alex))

    doc = _ok(
        client.post(
            f"{API}/docs",
            json={"list_id": todo["id"], "title": "Agent page", "body_md": "Draft"},
            headers=ah,
        )
    )
    _ok(
        client.post(
            f"{API}/docs/{doc['id']}/files",
            params={"filename": "diagram.txt"},
            content=b"inline",
            headers={**ah, "content-type": "text/plain"},
        )
    )
    _ok(
        client.post(f"{API}/docs/{doc['id']}/comments", json={"body_md": "Page note"}, headers=alex)
    )
    # A drawer with a file doc whose revisions were uploaded and compared with a workspace agent,
    # plus a member page edited by the workspace agent and a review comment resolved by it.
    drawer = _ok(
        client.post(
            f"{API}/lists",
            json={"section_id": sec["id"], "name": "Files", "kind": "drawer"},
            headers=alex,
        )
    )
    shared_page = _ok(
        client.post(
            f"{API}/docs",
            json={"list_id": drawer["id"], "title": "Shared spec", "body_md": "Initial by Alex"},
            headers=alex,
        )
    )
    _ok(
        client.patch(
            f"{API}/docs/{shared_page['id']}",
            json={"body_md": "Initial by Alex\n\nAgent addition"},
            headers=ah,
        )
    )
    rev_comment = _ok(
        client.post(
            f"{API}/docs/{shared_page['id']}/comments",
            json={"body_md": "Check this", "anchor": {"quote": "Initial by Alex"}},
            headers=alex,
        )
    )
    _ok(client.post(f"{API}/doc-comments/{rev_comment['id']}/resolve", headers=ah))
    fdoc = _ok(
        client.post(
            f"{API}/docs",
            json={"list_id": drawer["id"], "title": "Budget.txt", "kind": "file"},
            headers=alex,
        )
    )
    frev1 = _ok(
        client.post(
            f"{API}/docs/{fdoc['id']}/revisions",
            params={"filename": "budget-v1.txt", "note": "r1"},
            content=b"line1\nline2\n",
            headers={**ah, "content-type": "text/plain"},
        )
    )
    frev2 = _ok(
        client.post(
            f"{API}/docs/{fdoc['id']}/revisions",
            params={"filename": "budget-v2.txt", "note": "r2"},
            content=b"line1\nline3\n",
            headers={**alex, "content-type": "text/plain"},
        )
    )
    # Workspace agent reacts to a guest-visible chat message and task comment.
    _ok(client.post(f"{API}/messages/{question['id']}/reactions", json={"emoji": "👍"}, headers=ah))
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"project": True}, headers=alex))
    _ok(
        client.patch(url, json={"due_at": (utcnow() + timedelta(days=1)).isoformat()}, headers=alex)
    )
    _ok(
        client.patch(
            f"{API}/items/{made['id']}",
            json={"due_at": (utcnow() + timedelta(hours=1)).isoformat(), "assignees": ["my-agent"]},
            headers=alex,
        )
    )
    _ok(
        client.patch(
            f"{API}/lists/{todo['id']}",
            json={"default_assignee_id": agent["id"], "note_md": "Shared filing note"},
            headers=alex,
        )
    )
    _ok(
        client.put(
            f"{url}/watchers",
            json={"watchers": ["alex", "my-agent", "guest", "other-agent"]},
            headers=alex,
        )
    )
    _ok(
        client.post(
            f"{url}/reminders",
            json={
                "at": (utcnow() + timedelta(days=2)).isoformat(),
                "account": "my-agent",
                "note": "Agent check",
            },
            headers=alex,
        )
    )
    _ok(
        client.post(
            f"{url}/reminders",
            json={
                "at": (utcnow() + timedelta(days=3)).isoformat(),
                "account": "guest",
                "note": "Guest check",
            },
            headers=ah,
        )
    )
    rec = _ok(
        client.post(
            f"{API}/recurrences",
            json={
                "list_id": todo["id"],
                "title_template": "Weekly sync {date}",
                "rrule": "FREQ=WEEKLY;BYDAY=MO",
                "dtstart": (utcnow() + timedelta(days=1)).date().isoformat(),
                "assignees": ["my-agent", "guest", "other-agent"],
            },
            headers=ah,
        )
    )

    # What the agent leaves on a card besides comments, and what members say to it: none of it
    # carries the agent's name, so the walk looks for the words too.
    _ok(client.patch(url, json={"body_md": "Body the agent wrote"}, headers=ah))
    _ok(
        client.post(
            f"{url}/attachments",
            params={"filename": "notes.txt"},
            content=b"x",
            headers={**ah, "content-type": "text/plain"},
        )
    )
    _ok(
        client.post(
            f"{API}/items/{made['id']}/report",
            json={"state": "blocked", "waiting_on": "alex", "question": f"{SECRET} question?"},
            headers=ah,
        )
    )
    asked = _ok(client.get(f"{API}/items/{made['id']}/comments", headers=alex))[-1]
    _ok(
        client.post(
            f"{API}/comments/{asked['id']}/answer",
            json={"answers": {asked["ask"]["questions"][0]["id"]: f"{SECRET} answer"}},
            headers=alex,
        )
    )
    told = _ok(
        client.post(
            f"{API}/docs/{shared_page['id']}/comments",
            json={"body_md": f"{SECRET} first", "assignee": "my-agent"},
            headers=alex,
        )
    )
    _ok(
        client.patch(
            f"{API}/doc-comments/{told['id']}", json={"body_md": f"{SECRET} then"}, headers=alex
        )
    )
    moved = _ok(
        client.post(
            f"{url}/comments", json={"body_md": "Who?", "assignee": "my-agent"}, headers=alex
        )
    )
    _ok(client.patch(f"{API}/comments/{moved['id']}", json={"assignee": "guest"}, headers=alex))
    taken_back = _ok(client.post(msgs, json={"body_md": f"{SECRET} pasted"}, headers=alex))
    _ok(client.delete(f"{API}/messages/{taken_back['id']}", headers=alex), 200, 204)
    rule = _ok(
        client.post(
            f"{API}/automations",
            json={
                "name": "Route",
                "list_id": todo["id"],
                "trigger": {"type": "assignee_added", "account": "my-agent"},
                "conditions": [{"field": "assignee", "op": "is", "value": "my-agent"}],
                "actions": [{"type": "assign", "account": "my-agent"}],
            },
            headers=alex,
        )
    )
    view = _ok(
        client.post(
            f"{API}/views",
            json={
                "name": "Theirs",
                "scope_kind": "list",
                "scope_id": todo["id"],
                "shared": True,
                "config": {
                    "filter": {
                        "op": "and",
                        "rules": [{"field": "assignee", "cmp": "is", "value": ["my-agent"]}],
                    }
                },
            },
            headers=alex,
        )
    )
    secret_card = _ok(
        client.post(
            f"{API}/items", json={"list_id": hidden["id"], "title": "Elsewhere too"}, headers=alex
        )
    )
    _ok(
        client.post(
            f"{API}/items/{made['id']}/links",
            json={"kind": "blocked_by", "item_id": secret_card["id"]},
            headers=alex,
        )
    )
    with SessionLocal() as s:
        alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
        actor = Actor(alex_id, Source.api)
        with apply_change(s, actor) as cx:
            shared = {"agent_id": agent["id"], "note": f"{SECRET} retry"}
            cx.record("item.retries_paused", item_id=card["id"], after=shared)
            # An agent whose runner was offline when a member asked it something on a page.
            cx.record(
                "doc.mentioned_agent",
                subject_id=shared_page["id"],
                after={
                    "doc_id": shared_page["id"],
                    "excerpt": f"{SECRET} ask again",
                    "for": [],
                    "queued": [],
                    "capability_mismatches": [{"account_id": agent["id"], "handle": "my-agent"}],
                },
            )
        with apply_change(s, Actor(agent["id"], Source.api)) as cx:
            cx.record(
                "item.late_result_retained", item_id=card["id"], after={"reply": f"{SECRET} late"}
            )

    return {
        "agent": agent,
        "agent_headers": ah,
        "elsewhere_card": secret_card["id"],
        "hidden_ids": [elsewhere["id"], hidden["id"]],
        "guests": {"guest": gh, "partner": ph, "other-agent": hh},
        "drawer_id": drawer["id"],
        "ids": {
            "item_id": [card["id"], made["id"]],
            "section_id": [sec["id"]],
            "list_id": [todo["id"]],
            "doc_id": [doc["id"], shared_page["id"], fdoc["id"]],
            "file_id": [frev1["id"], frev2["id"]],
            "comment_id": [rev_comment["id"]],
            "recurrence_id": [rec["id"]],
            "automation_id": [rule["id"]],
            "view_id": [view["id"]],
            "key": [key, f"agent:{helper['id']}"],
            "message_id": [question["id"]],
            "account_id": [guest["id"], helper["id"]],
            "version_no": ["1"],
        },
    }


def _leaks(text: str, agent: dict) -> list[str]:
    return [m for m in (agent["id"], agent["handle"], SECRET) if m.lower() in text.lower()]


def _calls(client, ids):
    """Every GET route with each id the fixture knows; a route with an unknown parameter is
    called once with a placeholder (it answers 404, which is fine)."""
    spec = client.get("/openapi.json").json()
    for path, ops in spec["paths"].items():
        if "get" not in ops or path in STREAMS:
            continue
        names = re.findall(r"{(\w+)}", path)
        combos = [{}]
        for name in names:
            combos = [{**c, name: v} for c in combos for v in ids.get(name, ["nothing"])]
        for combo in combos:
            yield path.format(**combo)


EXTRA = [
    "/api/v1/events?limit=1000",
    "/api/v1/events?tail=true&limit=1000",
    "/api/v1/audit?limit=500",
    "/api/v1/audit.csv",
    "/api/v1/export?format=csv",
    "/api/v1/inbox?limit=200",
    "/api/v1/inbox/alerts?after=0",
    "/api/v1/items?fields=id,standing,stalled,ask,later,parked_until,parked_note",
    "/api/v1/items?fields=id,body_md,latest_comment,custom_fields",
    "/api/v1/search?q=card",
    "/api/v1/search?q=agent",
    "/api/v1/checkin?since=0",
]


def test_no_get_route_shows_a_guest_the_workspace_agent(client, world):
    calls = [
        *_calls(client, world["ids"]),
        *EXTRA,
        f"/api/v1/invitations?section_id={world['ids']['section_id'][0]}",
        f"/api/v1/lists/{world['drawer_id']}/drawer",
        f"/api/v1/docs/{world['ids']['doc_id'][2]}/revisions/compare?from=1&to=2",
    ]
    assert len(calls) > 80
    leaked = []
    for who, headers in world["guests"].items():
        for path in calls:
            r = client.get(path, headers=headers)
            assert r.status_code < 500, (who, path, r.text)
            found = _leaks(r.text, world["agent"])
            if found:
                leaked.append((who, path, found))
            assert not any(hidden_id in r.text for hidden_id in world["hidden_ids"]), (who, path)
    assert leaked == [], "\n".join(map(str, leaked))


@pytest.mark.parametrize("who", ["guest", "partner", "other-agent"])
def test_added_view_fields_follow_the_shared_project(client, alex, world, who):
    headers = world["guests"][who]
    (section_id,) = world["ids"]["section_id"]
    (list_id,) = world["ids"]["list_id"]
    card_id, agent_card_id = world["ids"]["item_id"]
    shared = _ok(client.get(f"{API}/lists/{list_id}", headers=headers))
    assert shared["note_md"] == "Shared filing note"
    assert shared["default_assignee_id"] is None
    assert shared["default_tags"] == []
    assert shared["reference"] is False
    [project] = _ok(client.get(f"{API}/projects", headers=headers))
    assert project["id"] == section_id and project["project"] is True
    assert project["color"] == "red"
    assert [(s["id"], s["color"]) for s in _ok(client.get(f"{API}/sections", headers=headers))] == [
        (section_id, "red")
    ]
    assert project["next_step"]["item_id"] == card_id
    assert world["agent"]["id"] not in project["next_step"]["assignee_ids"]
    views = {
        row["id"]: row
        for row in _ok(
            client.get(
                f"{API}/items?fields=id,standing,stalled,ask,later,parked_until,parked_note",
                headers=headers,
            )
        )
    }
    assert views[agent_card_id]["standing"] is None
    assert views[card_id]["standing"]["line"] == "Checked the shared card"
    assert views[card_id]["standing"]["move_id"] != world["agent"]["id"]
    assert not views[card_id]["stalled"] and not views[card_id]["later"]
    assert views[card_id]["parked_until"] is None and views[card_id]["parked_note"] is None
    for path in ("/settings/inbox", "/settings/agent-done", "/settings/updates", "/health"):
        _ok(client.get(f"{API}{path}", headers=headers), 403)
    _ok(client.get(f"{API}/today/sweep", headers=headers))
    prefs = _ok(client.get(f"{API}/me", headers=headers))["prefs"]
    assert "inbox_list_id" not in prefs
    checkin = _ok(client.get(f"{API}/checkin", headers=headers))
    assert any(
        row["id"] == list_id and row["note_md"] == shared["note_md"] for row in checkin["lists"]
    )
    _ok(client.put(f"{API}/settings/inbox", json={"inbox_list_id": list_id}, headers=alex))
    _ok(client.get(f"{API}/settings/inbox", headers=headers), 403)


def test_the_project_agents_work_context_has_no_workspace_agent(client, alex, world):
    hh = world["guests"]["other-agent"]
    card = world["ids"]["item_id"][0]
    _ok(client.patch(f"{API}/items/{card}", json={"assignees": ["other-agent"]}, headers=alex))
    r = client.post(f"{API}/work/next", json={}, headers=hh)
    assert r.status_code in (200, 204), r.text
    assert _leaks(r.text, world["agent"]) == []


@pytest.mark.parametrize("who", ["guest", "partner", "other-agent"])
async def test_guest_mcp_views_match_the_rest_boundary(world, who):
    headers = world["guests"][who]
    async with http_mcp(headers) as mcp:
        for tool, action in (
            ("slate_item", "list"),
            ("slate_list", "list"),
            ("slate_section", "list"),
            ("slate_checkin", "get"),
            ("slate_inbox", "list"),
        ):
            value = ok(await call(mcp, tool, action))
            rendered = str(value)
            assert _leaks(rendered, world["agent"]) == [], (who, tool, action)
            assert not any(key in rendered for key in world["hidden_ids"]), (who, tool, action)


@pytest.mark.parametrize("who", ["guest", "other-agent"])
def test_workspace_agent_stall_and_failure_are_invisible(client, db, world, who):
    card_id = world["ids"]["item_id"][1]
    agent_id = world["agent"]["id"]
    item = db.get(Item, card_id)
    with apply_change(db, Actor(agent_id, Source.api)) as cx:
        item.stalled_at = utcnow()
        stalled = cx.record(
            "item.stalled", item_id=card_id, after={"agent_id": agent_id}, covers=[item]
        )
        failure = cx.record(
            "item.run_failed", item_id=card_id, after={"note": "Private execution details"}
        )
    headers = world["guests"][who]
    viewer = next(
        i for i in client.get(f"{API}/items", headers=headers).json() if i["id"] == card_id
    )
    assert viewer["stalled"] is False
    gate = access.EventGate(_ok(client.get(f"{API}/me", headers=headers))["account"]["id"])
    gate.load(db)
    assert gate.project(db, event_payload(stalled)) is None
    assert gate.project(db, event_payload(failure)) is None


def test_digest_snapshot_checks_the_question_not_just_the_card(client, db, world):
    card_id = world["ids"]["item_id"][0]
    viewer = _ok(client.get(f"{API}/me", headers=world["guests"]["guest"]))["account"]["id"]
    hidden_ask = _ok(
        client.post(
            f"{API}/items/{card_id}/comments",
            json={"body_md": "For the workspace agent only", "assignee": "my-agent"},
            headers=world["agent_headers"],
        )
    )
    with apply_change(db, due.system_actor(db)) as cx:
        cx.record(
            "account.digest",
            subject_id=viewer,
            after={
                "today": [{"id": card_id, "title": "Shared card"}],
                "questions": [
                    {
                        "id": card_id,
                        "comment_id": hidden_ask["id"],
                        "question": hidden_ask["body_md"],
                    }
                ],
            },
        )
    logged = _ok(client.get(f"{API}/events?type=account.digest", headers=world["guests"]["guest"]))
    [digest] = logged["events"]
    assert digest["after"]["questions"] == []


def test_a_guest_receives_a_digest_with_only_visible_questions(client, alex, db, world):
    headers = world["guests"]["guest"]
    account = _ok(client.get(f"{API}/me", headers=headers))["account"]
    card_id = world["ids"]["item_id"][0]
    ask = _ok(
        client.post(
            f"{API}/items/{card_id}/comments",
            json={"body_md": "Confirm the deadline", "assignee": account["handle"]},
            headers=alex,
        )
    )
    attention.release(db, utcnow())  # the cursor starts at existing history
    with apply_change(db, due.system_actor(db)) as cx:
        cx.record(
            "account.digest",
            subject_id=account["id"],
            after={
                "date": "2026-11-21",
                "counts": {"overdue": 0, "today": 0, "waiting": 0},
                "overdue": [],
                "today": [],
                "waiting": [],
                "questions": [
                    {
                        "id": card_id,
                        "comment_id": ask["id"],
                        "title": "Shared card",
                        "question": "Confirm the deadline",
                        "at": ask["created_at"],
                        "age_minutes": 0,
                    }
                ],
            },
        )
    attention.release(db, utcnow())
    alerts = _ok(client.get(f"{API}/inbox/alerts?after=0", headers=headers))
    assert any(a["reason"] == "digest" and "Confirm the deadline" in a["body"] for a in alerts)


def test_parked_notice_does_not_name_a_recipient_who_lost_access(client, alex, db, world):
    card_id, _ = world["ids"]["item_id"]
    (section_id,) = world["ids"]["section_id"]
    former, _ = _account(client, alex, "former", "person", "guest")
    share = _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": former["id"],
                "scope_kind": "section",
                "scope_id": section_id,
                "level": "view",
            },
            headers=alex,
        )
    )
    item = db.get(Item, card_id)
    actor = due.system_actor(db)
    with apply_change(db, actor) as cx:
        cx.set(item, "parked_until", "2026-01-01", "item.updated")
    _ok(client.get(f"{API}/items/{card_id}", headers=world["guests"]["guest"]))
    _ok(
        client.patch(
            f"{API}/items/{card_id}", json={"assignees": ["guest", "former"]}, headers=alex
        )
    )
    _ok(client.delete(f"{API}/shares/{share['id']}", headers=alex), 204)
    assert due.unpark_due(db, now=utcnow()) == 1
    listed = _ok(client.get(f"{API}/events?type=item.unparked", headers=world["guests"]["guest"]))
    [event] = listed["events"]
    assert world["ids"]["account_id"][0] in event["after"]["notify"]
    assert former["id"] not in event["after"]["notify"]


def test_a_list_only_guest_does_not_get_a_project_wide_next_step(client, alex, world):
    section = _ok(
        client.post(
            f"{API}/sections", json={"name": "Second project", "audience": "work"}, headers=alex
        )
    )
    _ok(
        client.patch(
            f"{API}/sections/{section['id']}", json={"project": True, "private": True}, headers=alex
        )
    )
    shared = _ok(
        client.post(
            f"{API}/lists", json={"name": "Shared", "section_id": section["id"]}, headers=alex
        )
    )
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": world["ids"]["account_id"][0],
                "scope_kind": "list",
                "scope_id": shared["id"],
                "level": "view",
            },
            headers=alex,
        )
    )
    _ok(
        client.post(
            f"{API}/items",
            json={
                "list_id": shared["id"],
                "title": "Visible step",
                "due_at": (utcnow() + timedelta(days=1)).isoformat(),
                "assignees": ["alex"],
            },
            headers=alex,
        )
    )
    projects = _ok(client.get(f"{API}/projects", headers=world["guests"]["guest"]))
    project = next(row for row in projects if row["id"] == section["id"])
    assert project["next_step"] is None


@pytest.mark.parametrize("who", ["guest", "partner", "other-agent"])
def test_parking_respects_the_guest_scheduling_boundary(client, world, who):
    headers = world["guests"][who]
    _, agent_card = world["ids"]["item_id"]
    changes = {
        "parked_until": (utcnow() + timedelta(days=2)).date().isoformat(),
        "parked_note": "Waiting for materials",
    }
    refused = client.patch(f"{API}/items/{agent_card}", json=changes, headers=headers)
    assert refused.status_code == 403
    assert _leaks(refused.text, world["agent"]) == []
    [list_id] = world["ids"]["list_id"]
    owned = _ok(
        client.post(
            f"{API}/items",
            json={"list_id": list_id, "title": "Guest task", "assignees": [who]},
            headers=headers,
        )
    )
    assert [a["handle"] for a in owned["assignees"]] == [who]
    parked = _ok(client.patch(f"{API}/items/{owned['id']}", json=changes, headers=headers))
    assert parked["parked_until"] == changes["parked_until"]


def test_an_escalation_does_not_expose_a_source_after_a_task_moves(client, alex, db, world):
    headers = world["guests"]["guest"]
    account_id = world["ids"]["account_id"][0]
    card_id = world["ids"]["item_id"][0]
    with apply_change(db, due.system_actor(db)) as cx:
        source = cx.record("item.updated", item_id=card_id, field="title")
        escalation = cx.record(
            "inbox.escalated",
            subject_id=account_id,
            after={"event_id": source.id, "reason": "waiting", "minutes": 120},
        )
    _ok(
        client.post(
            f"{API}/items/bulk",
            json={"ids": [card_id], "changes": {"list_id": world["hidden_ids"][1]}},
            headers=alex,
        )
    )
    logged = _ok(client.get(f"{API}/events?type=inbox.escalated", headers=headers))["events"]
    assert all(not row["after"] for row in logged)
    gate = access.EventGate(account_id)
    gate.load(db)
    assert gate.project(db, event_payload(escalation)) is None


def test_system_transitions_do_not_expose_workspace_agent_activity(client, db, world):
    card_id = world["ids"]["item_id"][1]
    agent_id = world["agent"]["id"]
    headers = world["guests"]["guest"]
    account_id = world["ids"]["account_id"][0]
    with apply_change(db, due.system_actor(db)) as cx:
        idle = cx.record(
            "item.reported",
            item_id=card_id,
            field="agent_state",
            before={"by": agent_id, "state": "working", "note": "Workspace-only progress"},
            after={"state": "idle", "reason": "stale"},
        )
        retry = cx.record(
            "item.run_requested",
            item_id=card_id,
            after={"for": [agent_id], "reason": "stalled"},
        )
    events = _ok(client.get(f"{API}/events?item_id={card_id}", headers=headers))["events"]
    assert {e["id"] for e in events}.isdisjoint({idle.id, retry.id})
    gate = access.EventGate(account_id)
    gate.load(db)
    assert all(gate.project(db, event_payload(ev)) is None for ev in (idle, retry))


def test_only_the_person_asked_can_answer_the_project_agents_option(client, world):
    card_id, _ = world["ids"]["item_id"]
    helper = world["guests"]["other-agent"]
    guest = world["guests"]["guest"]
    _ok(
        client.post(
            f"{API}/items/{card_id}/report",
            json={
                "state": "blocked",
                "waiting_on": "guest",
                "question": "Use this date?",
                "options": ["Yes", "No"],
            },
            headers=helper,
        )
    )
    card = _ok(client.get(f"{API}/items/{card_id}", headers=guest))
    assert card["ask"]["question"] == "Use this date?"
    assert card["ask"]["options"] == ["Yes", "No"]
    [ask] = [
        c for c in _ok(client.get(f"{API}/items/{card_id}/comments", headers=guest)) if c["ask"]
    ]
    path = f"{API}/comments/{ask['id']}/answer"
    _ok(client.post(path, json={"option": "Yes"}, headers=helper), 403)
    reply = _ok(client.post(path, json={"option": "Yes"}, headers=guest))
    assert reply["body_md"] == "Yes"
    assert _leaks(reply["body_md"], world["agent"]) == []


def test_guests_do_not_see_multiple_questions_from_a_workspace_agent(client, alex, world):
    card, _ = world["ids"]["item_id"]
    guest = world["guests"]["guest"]
    questions = [{"question": "Check the totals?"}, {"question": "Use the Friday date?"}]
    path = f"{API}/items/{card}"
    _ok(
        client.post(
            f"{path}/report",
            json={"state": "blocked", "questions": questions},
            headers=world["agent_headers"],
        )
    )
    assert len(_ok(client.get(path, headers=alex))["ask"]["questions"]) == 2
    assert _ok(client.get(path, headers=guest))["ask"] is None
    comments = _ok(client.get(f"{path}/comments", headers=guest))
    assert all(
        comment["ask"] is None and "Check the totals?" not in comment["body_md"]
        for comment in comments
    )


def test_guest_agent_cannot_bypass_explicit_assignee_reach_with_a_closing_ask(client, alex, world):
    card, _ = world["ids"]["item_id"]
    path = f"{API}/items/{card}"
    before = _ok(client.get(f"{path}/comments", headers=alex))
    headers = world["guests"]["other-agent"]
    plain = client.post(
        f"{path}/comments", json={"assignee": "my-agent", "body_md": "Report."}, headers=headers
    )
    assert plain.status_code == 422, plain.text
    response = client.post(
        f"{path}/comments",
        json={"assignee": "my-agent", "body_md": "Report.\nSLATE: ask guest: Which file?"},
        headers=headers,
    )
    assert response.status_code == plain.status_code, response.text
    assert response.json() == plain.json()
    assert _ok(client.get(f"{path}/comments", headers=alex)) == before


def test_a_guest_still_sees_the_card_change_without_the_agent(client, alex, world):
    gh = world["guests"]["guest"]
    card = world["ids"]["item_id"][0]
    want = [([], ["alex"]), (["alex"], ["alex", "guest"])]
    for path, key in (
        (f"/api/v1/audit?type=item.assigned&item_id={card}", "entries"),
        (f"/api/v1/events?type=item.assigned&item_id={card}", "events"),
    ):
        rows = sorted(client.get(path, headers=gh).json()[key], key=lambda e: e["id"])
        assert [(e["before"], e["after"]) for e in rows] == want, path
    feed = client.get(f"{API}/items/{card}/activity", params={"include": "events"}, headers=gh)
    assigned = [e["event"] for e in feed.json() if e["event"]["type"] == "item.assigned"]
    assert [(e["before"], e["after"]) for e in assigned] == want
    csv = client.get(f"{API}/audit.csv", params={"type": "item.assigned"}, headers=gh).text
    assert "guest" in csv and "my-agent" not in csv


def test_members_still_see_the_workspace_agent(client, alex, world):
    card = world["ids"]["item_id"][0]
    for path in (
        f"/api/v1/audit?type=item.assigned&item_id={card}",
        f"/api/v1/items/{card}/activity",
        f"/api/v1/items/{card}",
        f"/api/v1/items/{card}/checklists",
        "/api/v1/export",
    ):
        assert _leaks(client.get(path, headers=alex).text, world["agent"]), path


def test_a_guests_export_lists_only_tags_it_can_reach(client, alex, world):
    gh = world["guests"]["guest"]
    assert client.get(f"{API}/tags", headers=gh).json() == []
    assert [t["name"] for t in client.get(f"{API}/export", headers=gh).json()["tags"]] == []
    everything = client.get(f"{API}/export", headers=alex).json()
    assert [t["name"] for t in everything["tags"]] == ["payroll-secret"]


def test_a_guests_inbox_names_no_workspace_agent(client, alex, world):
    gh = world["guests"]["guest"]
    entries = client.get(f"{API}/inbox", params={"limit": 200}, headers=gh).json()
    assigned = [e for e in entries if e["event"]["type"] == "item.assigned"]
    assert assigned and all("my-agent" not in e["event"]["after"] for e in assigned)


@pytest.mark.parametrize("who", ["guest", "other-agent"])
def test_guest_watchers_and_reminders_hide_workspace_agents(client, alex, world, who):
    headers = world["guests"][who]
    card_id = world["ids"]["item_id"][0]
    agent = world["agent"]

    watchers = _ok(client.get(f"{API}/items/{card_id}/watchers", headers=headers))
    handles = {w["handle"] for w in watchers}
    assert {"guest", "other-agent"}.issubset(handles)
    assert agent["handle"] not in handles
    assert _leaks(str(watchers), agent) == []

    item_detail = _ok(client.get(f"{API}/items/{card_id}", headers=headers))
    assert agent["handle"] not in {w["handle"] for w in item_detail["watchers"]}
    assert _leaks(str(item_detail), agent) == []

    reminders = _ok(client.get(f"{API}/items/{card_id}/reminders", headers=headers))
    assert len(reminders) == 1
    assert reminders[0]["account"] == "guest"
    assert reminders[0]["created_by"] is None
    assert _leaks(str(reminders), agent) == []

    if who == "guest":
        mine = _ok(client.get(f"{API}/reminders", headers=headers))
        assert len(mine) == 1 and mine[0]["created_by"] is None
        assert _leaks(str(mine), agent) == []

    # Members still see workspace agent watchers, reminders, and creator ids.
    alex_watchers = _ok(client.get(f"{API}/items/{card_id}/watchers", headers=alex))
    assert agent["handle"] in {w["handle"] for w in alex_watchers}
    alex_reminders = _ok(client.get(f"{API}/items/{card_id}/reminders", headers=alex))
    assert any(r["account"] == agent["handle"] for r in alex_reminders)
    assert any(r["account"] == "guest" and r["created_by"] == agent["id"] for r in alex_reminders)


@pytest.mark.parametrize("who", ["guest", "other-agent"])
def test_guest_recurrences_hide_workspace_agents(client, alex, world, who):
    headers = world["guests"][who]
    (list_id,) = world["ids"]["list_id"]
    (rec_id,) = world["ids"]["recurrence_id"]
    guest_id, helper_id = world["ids"]["account_id"]
    agent = world["agent"]
    start = utcnow().date().isoformat()
    end = (utcnow() + timedelta(days=30)).date().isoformat()

    listed = _ok(client.get(f"{API}/recurrences?list_id={list_id}", headers=headers))
    assert len(listed) == 1
    assert listed[0]["created_by"] is None
    assert set(listed[0]["assignee_ids"]) == {guest_id, helper_id}
    assert _leaks(str(listed), agent) == []

    fetched = _ok(client.get(f"{API}/recurrences/{rec_id}", headers=headers))
    assert fetched["created_by"] is None
    assert set(fetched["assignee_ids"]) == {guest_id, helper_id}
    assert _leaks(str(fetched), agent) == []

    upcoming = _ok(
        client.get(
            f"{API}/recurrences/upcoming?start={start}&end={end}&list_id={list_id}",
            headers=headers,
        )
    )
    assert upcoming
    for occ in upcoming:
        assert set(occ["assignee_ids"]) == {guest_id, helper_id}
    assert _leaks(str(upcoming), agent) == []

    # Members still see workspace agent as creator and assignee.
    alex_rec = _ok(client.get(f"{API}/recurrences/{rec_id}", headers=alex))
    assert alex_rec["created_by"] == agent["id"]
    assert agent["id"] in alex_rec["assignee_ids"]
    alex_up = _ok(
        client.get(
            f"{API}/recurrences/upcoming?start={start}&end={end}&list_id={list_id}",
            headers=alex,
        )
    )
    assert alex_up and all(agent["id"] in occ["assignee_ids"] for occ in alex_up)

    # The board reads every rule, ended ones too, with no list named.
    _ok(client.patch(f"{API}/recurrences/{rec_id}", json={"ended": True}, headers=alex))
    ended = _ok(client.get(f"{API}/recurrences?include_ended=true", headers=headers))
    assert [r["id"] for r in ended if r["ended_at"]] == [rec_id]
    assert {r["list_id"] for r in ended} <= {list_id}
    assert _leaks(str(ended), agent) == []


def test_guest_audit_summary_hides_workspace_agents(client, alex, db, world):
    card_id = world["ids"]["item_id"][0]
    (section_id,) = world["ids"]["section_id"]
    agent = world["agent"]
    gh = world["guests"]["guest"]
    with apply_change(db, due.system_actor(db)) as cx:
        cx.record(
            "share.granted",
            item_id=card_id,
            after={"scope_id": section_id, "account_id": agent["id"]},
        )

    guest_audit = _ok(client.get(f"{API}/audit?item_id={card_id}&limit=500", headers=gh))
    assert _leaks(str(guest_audit), agent) == []
    shared = [e for e in guest_audit["entries"] if e["type"] == "share.granted"]
    assert shared and "someone" in shared[0]["summary"]

    alex_audit = _ok(client.get(f"{API}/audit?item_id={card_id}&limit=500", headers=alex))
    alex_shared = [e for e in alex_audit["entries"] if e["type"] == "share.granted"]
    assert alex_shared and agent["handle"] in alex_shared[0]["summary"]


def test_a_page_names_its_open_turns_but_no_workspace_agents_to_a_guest(client, alex, world):
    (list_id,) = world["ids"]["list_id"]
    agent, (_, helper_id) = world["agent"], world["ids"]["account_id"]
    for account_id in (agent["id"], helper_id):
        _ok(client.patch(f"{API}/accounts/{account_id}", json={"wake": "push"}, headers=alex))
    body = {"list_id": list_id, "title": "Shared", "body_md": "@my-agent review"}
    url = f"{API}/docs/{_ok(client.post(f'{API}/docs', json=body, headers=alex))['id']}"

    def comment(headers, **body):
        return _ok(client.post(f"{url}/comments", json=body, headers=headers))["id"]

    asked = comment(world["guests"]["guest"], body_md="@other-agent review this")
    # Addressed to a workspace agent, so a guest does not see it, nor who else answers in it.
    hidden = comment(alex, body_md="@other-agent help out", assignee="my-agent")

    def turns_for(response):
        return {(t["agent_id"], t["thread_id"], t["state"]) for t in _ok(response)["agent_turns"]}

    shown = {(helper_id, asked, "waiting")}
    assert turns_for(client.get(url, headers=alex)) == shown | {
        (agent["id"], None, "waiting"),
        (agent["id"], hidden, "waiting"),
        (helper_id, hidden, "waiting"),
    }
    for headers in world["guests"].values():
        assert turns_for(client.get(url, headers=headers)) == shown
    # The answer to a write is the page too.
    saved = client.patch(url, json={"icon": "📄"}, headers=world["guests"]["guest"])
    assert turns_for(saved) == shown and agent["id"] not in saved.text


def test_guest_cannot_clear_workspace_agent_turn_but_can_clear_project_agent_turn(
    client, alex, db, world
):
    (list_id,) = world["ids"]["list_id"]
    (section_id,) = world["ids"]["section_id"]
    agent = world["agent"]
    ah = world["agent_headers"]
    gh = world["guests"]["guest"]
    hh = world["guests"]["other-agent"]
    _, helper_id = world["ids"]["account_id"]

    _ok(client.patch(f"{API}/accounts/{agent['id']}", json={"wake": "push"}, headers=alex))
    _ok(client.patch(f"{API}/accounts/{helper_id}", json={"wake": "push"}, headers=alex))

    page = _ok(
        client.post(
            f"{API}/docs",
            json={"list_id": list_id, "title": "Turn test page", "body_md": "@my-agent review"},
            headers=alex,
        )
    )
    helper_comment = _ok(
        client.post(
            f"{API}/docs/{page['id']}/comments",
            json={"body_md": "@other-agent review this"},
            headers=gh,
        )
    )
    ws_take = _ok(client.post(f"{API}/work/next", json={"doc_id": page["id"]}, headers=ah))
    assert ws_take["doc"] is not None
    helper_take = _ok(
        client.post(
            f"{API}/work/next",
            json={"doc_id": page["id"], "thread_id": helper_comment["id"]},
            headers=hh,
        )
    )
    assert helper_take["doc"] is not None

    channel = f"section:{section_id}"
    _ok(
        client.post(
            f"{API}/channels/{channel}/messages",
            json={"body_md": "@my-agent check chat"},
            headers=alex,
        )
    )
    ws_chat = _ok(client.post(f"{API}/work/next", json={"channel": channel}, headers=ah))
    assert ws_chat["chat"] is not None

    past = utcnow() - timedelta(minutes=5)
    for row in db.query(DocWake).all():
        row.until = past
    for row in db.query(ChatWake).all():
        row.until = past
    db.commit()
    turns.expire("doc", db, utcnow())
    turns.expire("chat", db, utcnow())
    db.expire_all()

    # Guest cannot read the workspace agent's DocWake, but can read the project agent's.
    guest_acct_id = world["ids"]["account_id"][0]
    from slate.models import Account

    guest_access = access.compute(db, db.get(Account, guest_acct_id))
    access.attach(db, guest_access)
    try:
        visible_wakes = db.query(DocWake).filter(DocWake.doc_id == page["id"]).all()
        assert [w.account_id for w in visible_wakes] == [helper_id]
    finally:
        db.info.pop(access.ACCESS_KEY, None)
        db.info.pop(access.CALLER_KEY, None)

    # Guest is refused when targeting the workspace agent's doc or chat turn, without mutation.
    refused_doc = client.post(
        f"{API}/work/doc/clear",
        json={"doc_id": page["id"], "thread_id": None, "agent_id": agent["id"]},
        headers=gh,
    )
    assert refused_doc.status_code == 403, refused_doc.text
    assert _leaks(refused_doc.text, agent) == []
    db.expire_all()
    assert db.query(DocWake).filter_by(account_id=agent["id"], doc_id=page["id"]).count() == 1

    refused_chat = client.post(
        f"{API}/work/chat/clear",
        json={"channel": channel, "thread_id": None, "agent_id": agent["id"]},
        headers=gh,
    )
    assert refused_chat.status_code == 403, refused_chat.text
    assert _leaks(refused_chat.text, agent) == []
    db.expire_all()
    assert db.query(ChatWake).filter_by(account_id=agent["id"], channel=channel).count() == 1

    # Human guest can clear the project agent's expired doc turn.
    helper_thread = helper_take["doc"]["thread_id"]
    cleared_helper = _ok(
        client.post(
            f"{API}/work/doc/clear",
            json={"doc_id": page["id"], "thread_id": helper_thread, "agent_id": helper_id},
            headers=gh,
        )
    )
    assert cleared_helper == {"cleared": True, "pending": False}

    # Member can still clear the workspace agent's expired doc turn.
    ws_thread = ws_take["doc"]["thread_id"]
    cleared_ws = _ok(
        client.post(
            f"{API}/work/doc/clear",
            json={"doc_id": page["id"], "thread_id": ws_thread, "agent_id": agent["id"]},
            headers=alex,
        )
    )
    assert cleared_ws == {"cleared": True, "pending": False}


def test_supervision_events_for_workspace_agent_are_hidden_from_guests(client, alex, db, world):
    (list_id,) = world["ids"]["list_id"]
    agent = world["agent"]
    ah = world["agent_headers"]
    gh = world["guests"]["guest"]
    hh = world["guests"]["other-agent"]
    guest_id = world["ids"]["account_id"][0]
    alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    alex_actor = Actor(account_id=alex_id, source=Source.api)

    _ok(client.patch(f"{API}/accounts/{agent['id']}", json={"wake": "push"}, headers=alex))
    now = utcnow()
    card = _ok(
        client.post(
            f"{API}/items",
            json={
                "list_id": list_id,
                "title": "Workspace supervised card",
                "assignees": ["my-agent"],
                "due_at": (now + timedelta(hours=1)).isoformat(),
            },
            headers=alex,
        )
    )
    card_id = card["id"]

    # 1. request_run (reason="now") and emit_due_events (reason="due")
    run_now = work.request_run(db, alex_actor, card_id, reason="now", now=now)
    due.emit_due_events(db, now=now + timedelta(hours=2))
    due_runs = list(
        db.query(Event).filter(Event.item_id == card_id, Event.type == "item.run_requested").all()
    )
    assert any((e.after_json or {}).get("reason") == "due" for e in due_runs)

    # 2. Take work -> decide_approval -> request_stop -> expire_leases -> _person_clears_expired
    taken1 = _ok(client.post(f"{API}/work/next", json={"item_id": card_id}, headers=ah))
    assert taken1["item"]["id"] == card_id
    approval = work.decide_approval(
        db, alex_actor, card_id, request_id="req-ws-1", choice="once", now=now
    )
    stopped = work.request_stop(db, alex_actor, card_id, now=now)
    lease = db.get(WorkLease, card_id)
    assert lease is not None
    lease.until = now - timedelta(minutes=5)
    db.commit()
    assert work.expire_leases(db, now=now) == 1
    _ok(client.post(f"{API}/items/{card_id}/report", json={"state": "idle"}, headers=alex))
    db.expire_all()

    # 3. Second run -> reconcile by owner/admin
    work.request_run(db, alex_actor, card_id, reason="now", now=now)
    taken2 = _ok(client.post(f"{API}/work/next", json={"item_id": card_id}, headers=ah))
    assert taken2["item"]["id"] == card_id
    work.reconcile(
        db,
        alex_actor,
        card_id,
        run_id=taken2["lease"]["run_id"],
        state="stopped",
        evidence="runtime process confirmed stopped",
    )

    # 4. Third run -> unassign + expire_leases -> _settle_ended
    work.request_run(db, alex_actor, card_id, reason="now", now=now)
    taken3 = _ok(client.post(f"{API}/work/next", json={"item_id": card_id}, headers=ah))
    assert taken3["item"]["id"] == card_id
    _ok(client.patch(f"{API}/items/{card_id}", json={"assignees": []}, headers=alex))
    lease3 = db.get(WorkLease, card_id)
    assert lease3 is not None
    lease3.until = now - timedelta(minutes=5)
    db.commit()
    assert work.expire_leases(db, now=now) == 1
    db.expire_all()

    supervision_types = {
        "item.run_requested",
        "item.approval_decided",
        "item.stop_requested",
        "item.reported",
        "item.work_finished",
    }
    all_supervision = [
        ev
        for ev in db.query(Event).filter(Event.item_id == card_id).all()
        if ev.type in supervision_types
    ]
    assert {run_now.id, approval.id, stopped.id}.issubset({e.id for e in all_supervision})
    finished_events = [e for e in all_supervision if e.type == "item.work_finished"]
    assert len(finished_events) == 3
    assert all((e.after_json or {}).get("agent_id") == agent["id"] for e in finished_events)
    assert any(
        e.type == "item.reported" and (e.after_json or {}).get("reason") == "lease_expired"
        for e in all_supervision
    )

    # Guests (person and project agent) see zero of these supervision events in REST.
    for headers in (gh, hh):
        global_events = _ok(
            client.get(f"{API}/events?item_id={card_id}&limit=200", headers=headers)
        )
        item_events = _ok(client.get(f"{API}/items/{card_id}/events", headers=headers))
        for rows in (global_events["events"], item_events):
            assert not any(e["type"] in supervision_types for e in rows), rows
            assert _leaks(str(rows), agent) == []

    # Live EventGate drops every one of these supervision events for a guest.
    gate = access.EventGate(guest_id)
    gate.load(db)
    for ev in all_supervision:
        assert gate.project(db, event_payload(ev)) is None, (ev.type, ev.after_json)

    # Workspace members still see all supervision events.
    alex_events = _ok(client.get(f"{API}/items/{card_id}/events", headers=alex))
    alex_types = {e["type"] for e in alex_events}
    assert supervision_types.issubset(alex_types)


def test_historical_work_finished_fallback_hides_workspace_agent_and_fails_closed(
    client, alex, db, world
):
    card_id = world["ids"]["item_id"][0]
    agent_id = world["agent"]["id"]
    guest_id, helper_id = world["ids"]["account_id"]
    gh = world["guests"]["guest"]
    sys_actor = due.system_actor(db)

    with apply_change(db, Actor(account_id=agent_id, source=Source.api)) as cx:
        ws_start = cx.record("item.work_started", item_id=card_id, after={"run_id": "ws-old"})
    with apply_change(db, Actor(account_id=helper_id, source=Source.api)) as cx:
        guest_start = cx.record("item.work_started", item_id=card_id, after={"run_id": "guest-old"})
    with apply_change(db, sys_actor) as cx:
        ws_finished = cx.record(
            "item.work_finished",
            item_id=card_id,
            after={"through": ws_start.id, "outcome": "release", "reconciled": True},
        )
        ambiguous_finished = cx.record(
            "item.work_finished",
            item_id=card_id,
            after={"through": None, "outcome": "release", "reconciled": True},
        )
        guest_finished = cx.record(
            "item.work_finished",
            item_id=card_id,
            after={"through": guest_start.id, "outcome": "release", "reconciled": True},
        )

    global_ids = {
        e["id"]
        for e in _ok(client.get(f"{API}/events?item_id={card_id}&limit=200", headers=gh))["events"]
    }
    item_ids = {e["id"] for e in _ok(client.get(f"{API}/items/{card_id}/events", headers=gh))}
    for visible_ids in (global_ids, item_ids):
        assert ws_finished.id not in visible_ids
        assert ambiguous_finished.id not in visible_ids
        assert guest_finished.id in visible_ids

    gate = access.EventGate(guest_id)
    gate.load(db)
    assert gate.project(db, event_payload(ws_finished)) is None
    assert gate.project(db, event_payload(ambiguous_finished)) is None
    assert gate.project(db, event_payload(guest_finished)) is not None


def test_project_agent_supervision_and_mixed_target_run_requested(client, alex, db, world):
    (list_id,) = world["ids"]["list_id"]
    agent = world["agent"]
    guest_id, helper_id = world["ids"]["account_id"]
    gh = world["guests"]["guest"]
    hh = world["guests"]["other-agent"]
    alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    alex_actor = Actor(account_id=alex_id, source=Source.api)

    _ok(client.patch(f"{API}/accounts/{helper_id}", json={"wake": "push"}, headers=alex))
    now = utcnow()
    project_card = _ok(
        client.post(
            f"{API}/items",
            json={
                "list_id": list_id,
                "title": "Project agent supervised card",
                "assignees": ["other-agent"],
            },
            headers=alex,
        )
    )
    pcard_id = project_card["id"]

    run_ev = work.request_run(db, alex_actor, pcard_id, reason="now", now=now)
    taken = _ok(client.post(f"{API}/work/next", json={"item_id": pcard_id}, headers=hh))
    assert taken["item"]["id"] == pcard_id
    stop_ev = work.request_stop(db, alex_actor, pcard_id, now=now)
    lease = db.get(WorkLease, pcard_id)
    assert lease is not None
    lease.until = now - timedelta(minutes=5)
    db.commit()
    assert work.expire_leases(db, now=now) == 1
    _ok(client.post(f"{API}/items/{pcard_id}/report", json={"state": "idle"}, headers=alex))
    db.expire_all()

    guest_item_events = _ok(client.get(f"{API}/items/{pcard_id}/events", headers=gh))
    guest_types = {e["type"] for e in guest_item_events}
    assert {
        "item.run_requested",
        "item.stop_requested",
        "item.reported",
        "item.work_finished",
    }.issubset(guest_types)
    gate = access.EventGate(guest_id)
    gate.load(db)
    assert gate.project(db, event_payload(run_ev)) is not None
    assert gate.project(db, event_payload(stop_ev)) is not None

    # Mixed-target card assigned to both workspace agent and project guest agent.
    _ok(client.patch(f"{API}/accounts/{agent['id']}", json={"wake": "pull"}, headers=alex))
    _ok(client.patch(f"{API}/accounts/{helper_id}", json={"wake": "pull"}, headers=alex))
    mixed_card = _ok(
        client.post(
            f"{API}/items",
            json={
                "list_id": list_id,
                "title": "Mixed target card",
                "assignees": ["my-agent", "other-agent"],
            },
            headers=alex,
        )
    )
    mixed_run = work.request_run(db, alex_actor, mixed_card["id"], reason="now", now=now)

    rest_runs = [
        e
        for e in _ok(client.get(f"{API}/items/{mixed_card['id']}/events", headers=gh))
        if e["type"] == "item.run_requested"
    ]
    assert len(rest_runs) == 1
    rest_after = rest_runs[0]["after"]
    assert rest_after["for"] == [helper_id]
    assert [n["id"] for n in rest_after["nudge"]] == [helper_id]
    assert _leaks(str(rest_after), agent) == []

    live_payload = event_payload(mixed_run)
    live_payload["after"] = {
        **live_payload["after"],
        "notify": [*live_payload["after"].get("notify", []), agent["id"]],
    }
    projected = gate.project(db, live_payload)
    assert projected is not None
    assert projected["after"]["for"] == [helper_id]
    assert [n["id"] for n in projected["after"]["nudge"]] == [helper_id]
    assert agent["id"] not in projected["after"]["notify"]
    assert _leaks(str(projected), agent) == []


def test_event_gate_cache_reset_on_reload_and_immediate_comment_reassignment(
    client, alex, db, world
):
    (list_id,) = world["ids"]["list_id"]
    card_id = world["ids"]["item_id"][0]
    guest_id = world["ids"]["account_id"][0]

    gate = access.EventGate(guest_id)
    gate.load(db)

    # Warm EventGate caches (_agents, _agent_handles).
    comment = _ok(
        client.post(
            f"{API}/items/{card_id}/comments",
            json={"body_md": "Shared note before reassignment"},
            headers=alex,
        )
    )
    comment_ev = (
        db.query(Event)
        .filter(Event.type == "item.commented", Event.subject_id == comment["id"])
        .one()
    )
    assert gate.project(db, event_payload(comment_ev)) is not None

    # 1. Comment reassigned to a workspace agent hides immediately without reloading.
    _ok(
        client.patch(
            f"{API}/comments/{comment['id']}",
            json={"assignee": "my-agent"},
            headers=alex,
        )
    )
    assigned_ev = (
        db.query(Event)
        .filter(Event.type == "comment.assigned", Event.subject_id == comment["id"])
        .order_by(Event.id.desc())
        .first()
    )
    assert assigned_ev is not None
    assert gate.project(db, event_payload(assigned_ev)) is None
    assert (
        gate.project(
            db,
            {
                "id": "ev-after-reassign",
                "type": "comment.edited",
                "item_id": card_id,
                "subject_id": comment["id"],
                "actor_id": comment["author_id"],
                "after": "edited body",
            },
        )
        is None
    )

    # 2. Doc comment reassigned to workspace agent hides immediately; sibling threads stay visible.
    page = _ok(
        client.post(
            f"{API}/docs",
            json={"list_id": list_id, "title": "Reassign doc", "body_md": "Hello"},
            headers=alex,
        )
    )
    doc_c1 = _ok(
        client.post(
            f"{API}/docs/{page['id']}/comments",
            json={"body_md": "First thread"},
            headers=alex,
        )
    )
    doc_c2 = _ok(
        client.post(
            f"{API}/docs/{page['id']}/comments",
            json={"body_md": "Second thread"},
            headers=alex,
        )
    )
    doc_c1_ev = (
        db.query(Event)
        .filter(Event.type == "doc.commented", Event.subject_id == page["id"])
        .order_by(Event.id.asc())
        .first()
    )
    assert doc_c1_ev is not None
    assert gate.project(db, event_payload(doc_c1_ev)) is not None
    _ok(
        client.post(
            f"{API}/doc-comments/{doc_c1['id']}/assign",
            json={"assignee": "my-agent"},
            headers=alex,
        )
    )
    doc_assign_ev = (
        db.query(Event)
        .filter(Event.type == "doc.comment_assigned", Event.subject_id == page["id"])
        .order_by(Event.id.desc())
        .first()
    )
    assert doc_assign_ev is not None
    assert gate.project(db, event_payload(doc_assign_ev)) is None
    assert (
        gate.project(
            db,
            {
                "id": "ev-doc-c1-resolved",
                "type": "doc.comment_resolved",
                "subject_id": page["id"],
                "actor_id": doc_c1["author_id"],
                "after": {"comment_id": doc_c1["id"], "reason": "resolved"},
            },
        )
        is None
    )
    assert (
        gate.project(
            db,
            {
                "id": "ev-doc-c2-resolved",
                "type": "doc.comment_resolved",
                "subject_id": page["id"],
                "actor_id": doc_c2["author_id"],
                "after": {"comment_id": doc_c2["id"], "reason": "resolved"},
            },
        )
        is not None
    )

    # 3. Newly created workspace agent mid-stream is hidden after EventGate.load().
    late_agent, _ = _account(client, alex, "late-agent", "agent", "member")
    assert gate.needs_reload({"type": "account.created"})
    gate.load(db)
    assert (
        gate.project(
            db,
            {
                "id": "ev-late-agent-run",
                "type": "item.run_requested",
                "item_id": card_id,
                "actor_id": comment["author_id"],
                "after": {"for": [late_agent["id"]], "reason": "now"},
            },
        )
        is None
    )
    assert (
        gate.project(
            db,
            {
                "id": "ev-late-agent-comment",
                "type": "item.commented",
                "item_id": card_id,
                "subject_id": "cmt-late",
                "actor_id": late_agent["id"],
                "after": {"body_md": "secret"},
            },
        )
        is None
    )

    # 4. Guest agent promoted to workspace agent mid-stream is hidden after EventGate.load().
    promo_agent, _ = _account(client, alex, "promo-agent", "agent", "guest")
    gate.load(db)
    assert (
        gate.project(
            db,
            {
                "id": "ev-promo-before",
                "type": "item.stop_requested",
                "item_id": card_id,
                "actor_id": comment["author_id"],
                "after": {"for": [promo_agent["id"]]},
            },
        )
        is not None
    )
    _ok(
        client.put(
            f"{API}/accounts/{promo_agent['id']}/role", json={"role": "member"}, headers=alex
        )
    )
    assert gate.needs_reload({"type": "account.role_changed"})
    gate.load(db)
    assert (
        gate.project(
            db,
            {
                "id": "ev-promo-after",
                "type": "item.stop_requested",
                "item_id": card_id,
                "actor_id": comment["author_id"],
                "after": {"for": [promo_agent["id"]]},
            },
        )
        is None
    )


def test_guest_docs_files_drawers_and_chat_hardening(client, alex, db, world):
    gh = world["guests"]["guest"]
    agent = world["agent"]
    alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    _, shared_page_id, fdoc_id = world["ids"]["doc_id"]
    drawer_id = world["drawer_id"]
    (sec_id,) = world["ids"]["section_id"]

    # 1. Eliminated `edited by Someone` leak: workspace agent edited Alex's page -> guest sees
    # Alex as updated_by (last visible editor), not null or the workspace agent.
    _ok(
        client.patch(
            f"{API}/docs/{shared_page_id}",
            json={"body_md": "Initial by Alex\n\nEdited again by agent"},
            headers=world["agent_headers"],
        )
    )
    guest_page = _ok(client.get(f"{API}/docs/{shared_page_id}", headers=gh))
    assert guest_page["updated_by"] == alex_id
    assert _leaks(str(guest_page), agent) == []

    # 2. File revision compare, drawer listing, hub, and doc comments never leak workspace agent.
    for path in (
        f"{API}/docs/{fdoc_id}/revisions/compare?from=1&to=2",
        f"{API}/lists/{drawer_id}/drawer",
        f"{API}/sections/{sec_id}/documents",
        f"{API}/docs/{shared_page_id}/comments",
        f"{API}/docs/{shared_page_id}/activity",
    ):
        r = client.get(path, headers=gh)
        assert r.status_code == 200, (path, r.text)
        assert _leaks(r.text, agent) == [], (path, r.text)

    # 3. Workspace agent reactions on guest-visible chat messages are hidden from guests.
    key = world["ids"]["key"][0]
    msgs = _ok(client.get(f"{API}/channels/{key}/messages", headers=gh))
    assert _leaks(str(msgs), agent) == []
    q_msg = next(m for m in msgs if m["id"] == world["ids"]["message_id"][0])
    assert q_msg["reactions"] == []

    # 4. guests.refuse error message is generic and never reveals workspace agents exist.
    guest_acct = _ok(client.get(f"{API}/me", headers=gh))["account"]
    with pytest.raises(Exception) as exc_info:
        from slate.models import Account
        from slate.service import guests as guests_svc

        guests_svc.refuse(db, guest_acct["id"], db.get(Account, agent["id"]))
    msg_text = str(exc_info.value).lower()
    assert "workspace" not in msg_text and "project's agent" not in msg_text

    # 5. Live SSE EventGate drops workspace-agent doc.updated and workspace-agent-only doc wakes.
    gate = access.EventGate(guest_acct["id"])
    gate.load(db)
    assert (
        gate.project(
            db,
            {
                "id": "ev-doc-agent-edit",
                "type": "doc.updated",
                "subject_id": shared_page_id,
                "actor_id": agent["id"],
                "field": "body_md",
                "after": {"version_no": 3, "chars": 20},
            },
        )
        is None
    )
    assert (
        gate.project(
            db,
            {
                "id": "ev-doc-wake-hidden",
                "type": "doc.mentioned_agent",
                "subject_id": shared_page_id,
                "actor_id": alex_id,
                "after": {
                    "doc_id": shared_page_id,
                    "for": [agent["id"]],
                    "queued": [],
                    "excerpt": "@my-agent secret",
                },
            },
        )
        is None
    )
    assert (
        gate.project(
            db,
            {
                "id": "ev-doc-mention-hidden-only",
                "type": "doc.mentioned",
                "subject_id": shared_page_id,
                "actor_id": alex_id,
                "after": {
                    "doc_id": shared_page_id,
                    "mentions": [agent["handle"]],
                    "excerpt": "@my-agent secret",
                },
            },
        )
        is None
    )
    mixed = gate.project(
        db,
        {
            "id": "ev-doc-mention-mixed",
            "type": "doc.mentioned",
            "subject_id": shared_page_id,
            "actor_id": alex_id,
            "after": {
                "doc_id": shared_page_id,
                "mentions": [agent["handle"], "guest"],
                "excerpt": "@my-agent secret",
                "excerpts": {agent["handle"]: "@my-agent secret", "guest": "@guest visible"},
            },
        },
    )
    assert mixed is not None
    assert _leaks(str(mixed), agent) == []
    assert mixed["after"]["excerpt"] == "@guest visible"
    assert set(mixed["after"]["excerpts"]) == {"guest"}


def test_guest_scrub_preserves_fields_matching_workspace_agent_handles(client, alex, db, world):
    """A workspace agent whose handle equals a payload field name (e.g. `reactions`, `status`,
    `title`) must never strip those fields from guest views or crash chat with KeyError, while
    still stripping the hidden handle from per-handle `excerpts`/`anchors` maps."""
    gh = world["guests"]["guest"]
    alex_id = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    key = world["ids"]["key"][0]
    card_id = world["ids"]["item_id"][0]
    _, shared_page_id, _ = world["ids"]["doc_id"]

    reactions_agent, reactions_hdrs = _account(client, alex, "reactions", "agent", "member")
    status_agent, _ = _account(client, alex, "status", "agent", "member")
    title_agent, _ = _account(client, alex, "title", "agent", "member")
    (sec_id,) = world["ids"]["section_id"]
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": reactions_agent["id"],
                "scope_kind": "section",
                "scope_id": sec_id,
                "level": "edit",
            },
            headers=alex,
        )
    )

    # Workspace agent `@reactions` reacts to a guest-visible chat message.
    msg_id = world["ids"]["message_id"][0]
    _ok(
        client.post(
            f"{API}/messages/{msg_id}/reactions",
            json={"emoji": "👀"},
            headers=reactions_hdrs,
        )
    )

    # Guest opening chat must succeed (200), keep the `reactions` field, and hide the agent.
    msgs_r = client.get(f"{API}/channels/{key}/messages", headers=gh)
    assert msgs_r.status_code == 200, msgs_r.text
    msgs = msgs_r.json()
    q_msg = next(m for m in msgs if m["id"] == msg_id)
    assert "reactions" in q_msg and q_msg["reactions"] == []
    assert reactions_agent["id"] not in str(msgs)

    # Guest reading items and docs must keep `status` and `title` fields intact.
    item = _ok(client.get(f"{API}/items/{card_id}", headers=gh))
    assert "title" in item and item["title"]
    assert "status" in item
    doc = _ok(client.get(f"{API}/docs/{shared_page_id}", headers=gh))
    assert "title" in doc and doc["title"]

    # Mixed `doc.mentioned` event still strips hidden handles from `excerpts` and `anchors`
    # while preserving top-level fields (`title`, etc.) and visible handles' entries.
    guest_acct = _ok(client.get(f"{API}/me", headers=gh))["account"]
    gate = access.EventGate(guest_acct["id"])
    gate.load(db)
    mixed = gate.project(
        db,
        {
            "id": "ev-doc-mention-field-collision",
            "type": "doc.mentioned",
            "subject_id": shared_page_id,
            "actor_id": alex_id,
            "after": {
                "doc_id": shared_page_id,
                "title": "Shared Plan",
                "mentions": ["title", "status", "guest"],
                "excerpt": "@title check this",
                "excerpts": {
                    "title": "@title check this",
                    "status": "@status check this",
                    "guest": "@guest please review",
                },
                "anchors": {
                    "title": {"heading": "H1", "excerpt": "@title check this"},
                    "status": {"heading": "H1", "excerpt": "@status check this"},
                    "guest": {"heading": "H2", "excerpt": "@guest please review"},
                },
            },
        },
    )
    assert mixed is not None
    assert mixed["after"]["title"] == "Shared Plan"
    assert mixed["after"]["mentions"] == ["guest"]
    assert mixed["after"]["excerpt"] == "@guest please review"
    assert mixed["after"]["excerpts"] == {"guest": "@guest please review"}
    assert mixed["after"]["anchors"] == {
        "guest": {"heading": "H2", "excerpt": "@guest please review"}
    }
    for hidden in (reactions_agent, status_agent, title_agent):
        assert hidden["id"] not in str(mixed)


@pytest.mark.parametrize("who", ["guest", "other-agent"])
def test_custom_fields_respect_guest_boundary_and_scrub(client, db, world, who):
    headers = world["guests"][who]
    (list_id,) = world["ids"]["list_id"]
    hidden_list_id = world["hidden_ids"][1]
    card_id = world["ids"]["item_id"][0]
    agent_id = world["agent"]["id"]

    # Workspace agent creates a custom field on the shared list and sets a value on the shared
    # card; another field lives on the hidden list.
    agent_actor = Actor(agent_id, Source.api)
    shared_field = custom_fields.create_field(
        db, agent_actor, list_id, name="Phase", field_type="text"
    )
    hidden_field = custom_fields.create_field(
        db, agent_actor, hidden_list_id, name="Internal Secret", field_type="text"
    )
    custom_fields.set_item_value(db, agent_actor, card_id, shared_field.id, "alpha")
    custom_fields.set_item_value(db, agent_actor, world["elsewhere_card"], hidden_field.id, SECRET)

    # Guest sees the shared list's field and value, never the hidden list's field or secret.
    lst = _ok(client.get(f"{API}/lists/{list_id}", headers=headers))
    assert [f["id"] for f in lst["custom_fields"]] == [shared_field.id]
    assert hidden_field.id not in str(lst)

    item = _ok(client.get(f"{API}/items/{card_id}", headers=headers))
    assert item["custom_fields"] == {shared_field.id: "alpha"}

    # Stored custom field events written by the workspace agent never leak its actor_id or hidden
    # list events to a guest.
    evs = _ok(client.get(f"{API}/events?limit=1000", headers=headers))["events"]
    assert _leaks(str(evs), world["agent"]) == []
    assert hidden_field.id not in str(evs)

    # Live EventGate projects shared custom field edits anonymously and blocks hidden list events.
    guest_acct = _ok(client.get(f"{API}/me", headers=headers))["account"]
    gate = access.EventGate(guest_acct["id"])
    gate.load(db)
    shared_ev = db.scalar(
        select(Event)
        .where(Event.type == "list.custom_field_created", Event.subject_id == list_id)
        .order_by(Event.id.desc())
    )
    hidden_ev = db.scalar(
        select(Event)
        .where(Event.type == "list.custom_field_created", Event.subject_id == hidden_list_id)
        .order_by(Event.id.desc())
    )
    val_ev = db.scalar(
        select(Event)
        .where(Event.type == "item.custom_field_updated", Event.item_id == card_id)
        .order_by(Event.id.desc())
    )
    proj_shared = gate.project(db, event_payload(shared_ev))
    proj_val = gate.project(db, event_payload(val_ev))
    assert proj_shared is not None and proj_shared["actor_id"] is None
    assert proj_val is not None and proj_val["actor_id"] is None
    assert gate.project(db, event_payload(hidden_ev)) is None

    # A text value that happens to carry a workspace agent id is scrubbed for guests.
    custom_fields.set_item_value(db, agent_actor, card_id, shared_field.id, agent_id)
    scrubbed_item = _ok(client.get(f"{API}/items/{card_id}", headers=headers))
    assert scrubbed_item["custom_fields"][shared_field.id] is None
    assert _leaks(str(scrubbed_item), world["agent"]) == []


def test_shared_agent_answer_stays_within_guest_boundary_before_after_and_undone(
    client, alex, world
):
    card_id = world["ids"]["item_id"][0]
    ah = world["agent_headers"]
    phrase = "shared-quote-body-7102"
    answer = _ok(
        client.post(
            f"{API}/items/{card_id}/comments",
            json={"body_md": f"Team summary: {phrase}"},
            headers=ah,
        )
    )
    ids_with_answer = {
        **world["ids"],
        "comment_id": [*world["ids"]["comment_id"], answer["id"]],
    }
    calls = [
        *_calls(client, ids_with_answer),
        *EXTRA,
        f"/api/v1/search?q={phrase}",
    ]

    def _walk(expect_phrase: bool):
        leaked = []
        for who, headers in world["guests"].items():
            saw_phrase = False
            for path in calls:
                r = client.get(path, headers=headers)
                assert r.status_code < 500, (who, path, r.text)
                found = _leaks(r.text, world["agent"])
                if found:
                    leaked.append((who, path, found))
                assert "comment.shared" not in r.text, (who, path)
                assert "comment.unshared" not in r.text, (who, path)
                if path.startswith("/api/v1/search?"):
                    hits_text = str(r.json().get("hits", []))
                    if phrase in hits_text:
                        saw_phrase = True
                elif phrase in r.text:
                    saw_phrase = True
            assert saw_phrase is expect_phrase, (who, expect_phrase)
        assert leaked == [], "\n".join(map(str, leaked))

    # Before sharing: phrase is invisible everywhere, zero leaks.
    _walk(expect_phrase=False)

    # Share the one answer: visible to guests under Alex's name, still zero agent/share-event leaks.
    _ok(client.post(f"{API}/comments/{answer['id']}/share", headers=alex))
    _walk(expect_phrase=True)

    # Undo: hidden everywhere again, still zero leaks.
    _ok(client.delete(f"{API}/comments/{answer['id']}/share", headers=alex))
    _walk(expect_phrase=False)
