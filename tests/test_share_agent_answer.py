"""Sharing a single workspace-agent answer with project guests (and undoing it)."""

from __future__ import annotations

import base64
import json

from sqlalchemy import select

from conftest import API
from slate.db import SessionLocal
from slate.models import CommentRun, Event, Source, utcnow
from slate.service import access
from slate.service.core import Actor, apply_change, event_payload

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII="
)


def _ok(r, *codes):
    assert r.status_code in (codes or (200, 201)), r.text
    return r.json() if r.content else None


def _account(client, alex, handle, display_name, kind, role, scopes=None):
    acct = _ok(
        client.post(
            f"{API}/accounts",
            json={"handle": handle, "display_name": display_name, "kind": kind, "role": role},
            headers=alex,
        )
    )
    tok = _ok(
        client.post(
            f"{API}/accounts/{acct['id']}/tokens",
            json={"scopes": scopes or ["write"]},
            headers=alex,
        )
    )
    return acct, {"Authorization": f"Bearer {tok['token']}"}


def _setup_project(client, alex):
    alex_me = _ok(client.get(f"{API}/me", headers=alex))["account"]
    sec = _ok(
        client.post(
            f"{API}/sections",
            json={"name": "Kitchen", "audience": "work", "color": "blue"},
            headers=alex,
        )
    )
    _ok(client.patch(f"{API}/sections/{sec['id']}", json={"private": True}, headers=alex))
    todo = _ok(
        client.post(f"{API}/lists", json={"section_id": sec["id"], "name": "Todo"}, headers=alex)
    )
    ws_agent, ah = _account(client, alex, "my-agent", "My Agent", "agent", "member")
    member, mh = _account(client, alex, "member1", "Member One", "person", "member")
    guest, gh = _account(client, alex, "sam", "Sam", "person", "guest")
    for acct in (ws_agent, member, guest):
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
    card = _ok(
        client.post(
            f"{API}/items",
            json={"list_id": todo["id"], "title": "Cabinet quote", "assignees": ["my-agent"]},
            headers=alex,
        )
    )
    return {
        "alex": alex_me,
        "sec": sec,
        "todo": todo,
        "agent": ws_agent,
        "ah": ah,
        "member": member,
        "mh": mh,
        "guest": guest,
        "gh": gh,
        "card": card,
    }


def _data_uri(name: str, data: bytes = PNG_1X1) -> str:
    b64 = base64.b64encode(data).decode("ascii")
    return f"![{name}](data:image/png;base64,{b64})"


def test_share_and_undo_agent_answer_with_files_search_export_history_and_stream(client, alex):
    env = _setup_project(client, alex)
    card = env["card"]
    agent = env["agent"]
    ah, gh = env["ah"], env["gh"]
    alex_acct = env["alex"]

    # Agent posts two answers (each with a pasted file) plus an agent status and a run log.
    draft_phrase = "maple-shaker-estimate-9821"
    private_phrase = "internal-margin-note-4417"

    shared_c = _ok(
        client.post(
            f"{API}/items/{card['id']}/comments",
            json={"body_md": f"Draft ready: {draft_phrase}\n{_data_uri('quote-draft')}"},
            headers=ah,
        )
    )
    _ok(
        client.post(
            f"{API}/items/{card['id']}/comments",
            json={"body_md": f"Private note: {private_phrase}\n{_data_uri('internal-calc')}"},
            headers=ah,
        )
    )
    # Give the shared comment a run log and put a status report on the card.
    with SessionLocal() as s, apply_change(s, Actor(agent["id"], Source.api)) as cx:
        run_row = CommentRun(
            comment_id=shared_c["id"],
            item_id=card["id"],
            account_id=agent["id"],
            started_at=utcnow(),
            finished_at=utcnow(),
            steps=2,
            lines_json=[{"at": utcnow().isoformat(), "text": "Calculated cabinet totals"}],
        )
        s.add(run_row)
        cx.record(
            "item.work_finished",
            item_id=card["id"],
            subject_id=shared_c["id"],
            after={"agent_id": agent["id"], "steps": 2, "outcome": "answered"},
            covers=[run_row],
        )
    _ok(
        client.post(
            f"{API}/items/{card['id']}/report",
            json={"state": "review", "status": "Draft ready for internal check"},
            headers=ah,
        )
    )

    owner_atts = _ok(client.get(f"{API}/items/{card['id']}/attachments", headers=alex))
    shared_att = next(a for a in owner_atts if "quote-draft" in a["filename"])
    private_att = next(a for a in owner_atts if "internal-calc" in a["filename"])

    # --- BEFORE SHARING ---
    assert _ok(client.get(f"{API}/items/{card['id']}/comments", headers=gh)) == []
    assert _ok(client.get(f"{API}/items/{card['id']}/attachments", headers=gh)) == []
    assert client.get(f"{API}/attachments/{shared_att['id']}", headers=gh).status_code == 404
    assert client.get(f"{API}/attachments/{private_att['id']}", headers=gh).status_code == 404
    assert client.get(f"{API}/comments/{shared_c['id']}/run", headers=gh).status_code == 404
    assert _ok(client.get(f"{API}/search", params={"q": draft_phrase}, headers=gh))["hits"] == []
    exp_before = _ok(client.get(f"{API}/export", params={"format": "json"}, headers=gh))
    assert exp_before["comments"] == []

    # Prepare a live EventGate for the guest before sharing.
    with SessionLocal() as s:
        gate = access.EventGate(env["guest"]["id"])
        gate.load(s)

    # --- SHARE THE ONE ANSWER ---
    res = _ok(client.post(f"{API}/comments/{shared_c['id']}/share", headers=alex))
    assert res["shared_by_id"] == alex_acct["id"]
    assert res["shared_at"] is not None

    # Guest sees ONLY the shared answer, under Alex's name, with ZERO trace of my-agent or sharing.
    g_comments = _ok(client.get(f"{API}/items/{card['id']}/comments", headers=gh))
    assert len(g_comments) == 1
    gc = g_comments[0]
    assert gc["id"] == shared_c["id"]
    assert draft_phrase in gc["body_md"]
    assert gc["author_id"] == alex_acct["id"]
    assert gc["author_handle"] == alex_acct["handle"]
    assert gc["author_kind"] == "person"
    assert gc["shared_by_id"] is None
    assert gc["shared_at"] is None
    assert gc["run_steps"] is None
    assert gc["ask"] is None

    # Latest comment & detail & activity agree and leak nothing.
    g_detail = _ok(client.get(f"{API}/items/{card['id']}", headers=gh))
    assert g_detail["comment_count"] == 1
    assert g_detail["attachment_count"] == 1
    assert g_detail["agent"] is None
    assert g_detail["standing"] is None
    assert len(g_detail["comments"]) == 1
    assert g_detail["comments"][0]["author_id"] == alex_acct["id"]
    assert g_detail["comments"][0]["shared_by_id"] is None

    g_items = _ok(
        client.get(
            f"{API}/items",
            params={"list_id": env["todo"]["id"], "fields": "id,latest_comment"},
            headers=gh,
        )
    )
    lc = g_items[0]["latest_comment"]
    assert lc["id"] == shared_c["id"]
    assert lc["author_id"] == alex_acct["id"]
    assert lc["author_handle"] == alex_acct["handle"]
    assert lc["author_kind"] == "person"

    # Run log stays 404; other agent comment and its file stay hidden.
    assert client.get(f"{API}/comments/{shared_c['id']}/run", headers=gh).status_code == 404
    g_atts = _ok(client.get(f"{API}/items/{card['id']}/attachments", headers=gh))
    assert [a["id"] for a in g_atts] == [shared_att["id"]]
    assert g_atts[0]["uploaded_by"] == alex_acct["id"]
    dl = client.get(f"{API}/attachments/{shared_att['id']}", headers=gh)
    assert dl.status_code == 200 and dl.content == PNG_1X1
    assert client.get(f"{API}/attachments/{private_att['id']}", headers=gh).status_code == 404

    # Search as guest finds the shared answer, NOT the unshared one.
    s_shared = _ok(client.get(f"{API}/search", params={"q": draft_phrase}, headers=gh))
    assert [i["id"] for i in s_shared["hits"]] == [card["id"]]
    s_priv = _ok(client.get(f"{API}/search", params={"q": private_phrase}, headers=gh))
    assert s_priv["hits"] == []

    # Export as guest includes ONLY the shared comment under Alex's name with zero agent trace.
    exp_after = _ok(client.get(f"{API}/export", params={"format": "json"}, headers=gh))
    assert len(exp_after["comments"]) == 1
    assert exp_after["comments"][0]["author_id"] == alex_acct["id"]
    assert exp_after["comments"][0]["shared_by_id"] is None
    raw_exp = json.dumps(exp_after)
    assert agent["id"] not in raw_exp
    assert "my-agent" not in raw_exp
    assert private_phrase not in raw_exp

    # History / events / audit: owner sees comment.shared; guest sees no hint of sharing.
    owner_events = _ok(client.get(f"{API}/items/{card['id']}/events", headers=alex))
    share_ev_row = next(e for e in owner_events if e["type"] == "comment.shared")
    assert share_ev_row["subject_id"] == shared_c["id"]

    for path in (
        f"{API}/items/{card['id']}/events",
        f"{API}/items/{card['id']}/activity?include=events",
        f"{API}/events?limit=500",
        f"{API}/audit?limit=200",
    ):
        text = client.get(path, headers=gh).text
        assert "comment.shared" not in text, path
        assert "comment.unshared" not in text, path
        assert agent["id"] not in text, path
        assert "my-agent" not in text, path

    # Live EventGate projects comment.shared as an ordinary item.commented under Alex's id.
    with SessionLocal() as s:
        ev_obj = s.scalar(select(Event).where(Event.id == share_ev_row["id"]))
        assert ev_obj is not None
        projected = gate.project(s, event_payload(ev_obj))
        assert projected is not None
        assert projected["type"] == "item.commented"
        assert projected["actor_id"] == alex_acct["id"]
        assert projected["after"]["author_id"] == alex_acct["id"]
        assert projected["after"]["shared_by_id"] is None
        assert draft_phrase in projected["after"]["body_md"]
        proj_json = json.dumps(projected)
        assert agent["id"] not in proj_json
        assert "my-agent" not in proj_json
        assert "comment.shared" not in proj_json

    # --- UNDO SHARE ---
    undone = _ok(client.delete(f"{API}/comments/{shared_c['id']}/share", headers=alex))
    assert undone["shared_by_id"] is None
    assert undone["shared_at"] is None

    # Everything hides again cleanly.
    assert _ok(client.get(f"{API}/items/{card['id']}/comments", headers=gh)) == []
    assert _ok(client.get(f"{API}/items/{card['id']}/attachments", headers=gh)) == []
    assert client.get(f"{API}/attachments/{shared_att['id']}", headers=gh).status_code == 404
    assert _ok(client.get(f"{API}/search", params={"q": draft_phrase}, headers=gh))["hits"] == []
    exp_undone = _ok(client.get(f"{API}/export", params={"format": "json"}, headers=gh))
    assert exp_undone["comments"] == []
    assert draft_phrase not in json.dumps(exp_undone)

    # Live EventGate projects comment.unshared as comment.deleted with NO text or agent trace,
    # and replaying the earlier comment.shared after undo emits nothing.
    owner_events_2 = _ok(client.get(f"{API}/items/{card['id']}/events", headers=alex))
    unshare_ev_row = next(e for e in owner_events_2 if e["type"] == "comment.unshared")
    with SessionLocal() as s:
        unshare_obj = s.scalar(select(Event).where(Event.id == unshare_ev_row["id"]))
        share_obj = s.scalar(select(Event).where(Event.id == share_ev_row["id"]))
        assert unshare_obj is not None and share_obj is not None
        proj_del = gate.project(s, event_payload(unshare_obj))
        assert proj_del is not None
        assert proj_del["type"] == "comment.deleted"
        assert proj_del["subject_id"] == shared_c["id"]
        assert draft_phrase not in json.dumps(proj_del)
        assert agent["id"] not in json.dumps(proj_del)
        assert "comment.unshared" not in json.dumps(proj_del)
        # Replaying the undone share event drops it completely.
        assert gate.project(s, event_payload(share_obj)) is None


def test_share_comment_permissions_and_agent_rules(client, alex):
    env = _setup_project(client, alex)
    card = env["card"]
    ah, mh, gh = env["ah"], env["mh"], env["gh"]

    # Create an admin-scoped workspace agent to verify agent_rules "share" enforcement.
    admin_agent, admin_ah = _account(
        client,
        alex,
        "other-agent",
        "Other Agent",
        "agent",
        "admin",
        scopes=["read", "write", "admin"],
    )
    _ok(
        client.put(
            f"{API}/shares",
            json={
                "account_id": admin_agent["id"],
                "scope_kind": "section",
                "scope_id": env["sec"]["id"],
                "level": "edit",
            },
            headers=alex,
        )
    )

    answer = _ok(
        client.post(
            f"{API}/items/{card['id']}/comments",
            json={"body_md": "Here is the summary."},
            headers=ah,
        )
    )
    # Agent's question (structured ask) and person comment cannot be shared.
    _ok(
        client.post(
            f"{API}/items/{card['id']}/report",
            json={"state": "blocked", "waiting_on": "alex", "question": "Approve budget?"},
            headers=ah,
        )
    )
    ask_comment = _ok(client.get(f"{API}/items/{card['id']}/comments", headers=alex))[-1]
    person_comment = _ok(
        client.post(
            f"{API}/items/{card['id']}/comments",
            json={"body_md": "Human note"},
            headers=alex,
        )
    )
    to_agent = _ok(
        client.post(
            f"{API}/items/{card['id']}/comments",
            json={"body_md": "Please check", "assignee": "my-agent"},
            headers=alex,
        )
    )

    # Member and guest cannot share.
    assert client.post(f"{API}/comments/{answer['id']}/share", headers=mh).status_code == 403
    assert client.post(f"{API}/comments/{answer['id']}/share", headers=gh).status_code == 403

    # Admin agent cannot share under default agent rules ("share" is denied).
    r_agent = client.post(f"{API}/comments/{answer['id']}/share", headers=admin_ah)
    assert r_agent.status_code == 403
    assert "sharing" in r_agent.text.lower()

    # Non-answer comments are refused with 422.
    assert client.post(f"{API}/comments/{ask_comment['id']}/share", headers=alex).status_code == 422
    assert (
        client.post(f"{API}/comments/{person_comment['id']}/share", headers=alex).status_code == 422
    )
    assert client.post(f"{API}/comments/{to_agent['id']}/share", headers=alex).status_code == 422

    # Once a person explicitly allows agents to share in agent rules, an admin agent may share,
    # and the guest still sees zero workspace-agent identity.
    rules = _ok(client.get(f"{API}/settings/agents", headers=alex))
    without_share = [k for k in rules["denied"] if k != "share"]
    _ok(client.put(f"{API}/settings/agents", json={"denied": without_share}, headers=alex))

    _ok(client.post(f"{API}/comments/{answer['id']}/share", headers=admin_ah))
    g_comments = _ok(client.get(f"{API}/items/{card['id']}/comments", headers=gh))
    assert len(g_comments) == 1
    assert g_comments[0]["author_id"] is None
    assert g_comments[0]["author_handle"] is None
    assert g_comments[0]["author_kind"] == "person"
    assert admin_agent["id"] not in json.dumps(g_comments)
    assert env["agent"]["id"] not in json.dumps(g_comments)

    # Undo also works.
    _ok(client.delete(f"{API}/comments/{answer['id']}/share", headers=admin_ah))
    assert _ok(client.get(f"{API}/items/{card['id']}/comments", headers=gh)) == []
