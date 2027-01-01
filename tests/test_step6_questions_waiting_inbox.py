"""Step 6: person-to-person question answering, Waiting on others, and scrubbed Inbox excerpts.

Tests:
- Answering a person's question via explicit `answers_comment_id`, leaving it open without it
  (REST default unchanged, including `keep_open`), reopening as asker, and `Resolve` vs `Answered`.
- Agent questions and questions to agents remain completely unchanged.
- `GET /today/waiting` ("Waiting on others") for an owner and for a guest: grouped by person,
  oldest first, never includes workspace agents or adds notifications.
- Inbox excerpts for comments, questions, and chat messages, including a guest never receiving
  an excerpt from a hidden workspace-agent author or leaking a hidden agent handle.
"""

from __future__ import annotations

from conftest import API
from test_assigned_comments import _comment, _item


def _share_private_project(client, alex, make_account):
    """Create a private project shared with a guest `sam` and a workspace agent `my-agent`."""
    sec = client.post(
        f"{API}/sections",
        json={"name": "Kitchen", "audience": "personal", "project": True},
        headers=alex,
    ).json()
    lst = client.post(
        f"{API}/lists", json={"section_id": sec["id"], "name": "Tasks"}, headers=alex
    ).json()
    bot, bot_h = make_account("my-agent", kind="agent")
    client.patch(
        f"{API}/sections/{sec['id']}",
        json={"private": True},
        headers=alex,
    ).raise_for_status()
    client.put(
        f"{API}/shares",
        json={
            "account_id": bot["id"],
            "scope_kind": "section",
            "scope_id": sec["id"],
            "level": "edit",
        },
        headers=alex,
    ).raise_for_status()
    sam, sam_h = make_account("sam", kind="person")
    client.patch(
        f"{API}/accounts/{sam['id']}",
        json={"display_name": "Sam"},
        headers=alex,
    ).raise_for_status()
    client.put(
        f"{API}/accounts/{sam['id']}/role",
        json={"role": "guest"},
        headers=alex,
    ).raise_for_status()
    client.put(
        f"{API}/shares",
        json={
            "account_id": sam["id"],
            "scope_kind": "section",
            "scope_id": sec["id"],
            "level": "edit",
        },
        headers=alex,
    ).raise_for_status()
    sam = client.get(f"{API}/me", headers=sam_h).json()["account"]
    return sec, lst, bot, bot_h, sam, sam_h


def test_person_question_answer_keep_open_reopen_and_resolve(client, alex, todo, make_account):
    sam, sam_h = make_account("sam", kind="person")
    item = _item(client, alex, todo["id"], title="Pick cabinets")

    # Alex asks Sam a question.
    q = _comment(client, alex, item["id"], "Oak or maple?", assignee="sam")
    assert q["assignee_id"] == sam["id"]
    assert q["resolved_at"] is None
    assert q["resolved_reason"] is None

    # Default REST comment (and keep_open=True/False) never closes the question.
    _comment(client, sam_h, item["id"], "Need a day to check")
    _comment(client, sam_h, item["id"], "Still checking", keep_open=True)
    comments = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    q_now = next(c for c in comments if c["id"] == q["id"])
    assert q_now["resolved_at"] is None
    assert q_now["resolved_reason"] is None

    # Explicit answers_comment_id marks the person-to-person question Answered in one change.
    r = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Maple, matte finish.", "answers_comment_id": q["id"]},
        headers=sam_h,
    )
    assert r.status_code == 201, r.text
    comments = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    q_answered = next(c for c in comments if c["id"] == q["id"])
    assert q_answered["resolved_at"] is not None
    assert q_answered["resolved_by_id"] == sam["id"]
    assert q_answered["resolved_reason"] == "answered"

    # Card is off Sam's open_asks.
    card = client.get(f"{API}/items/{item['id']}", headers=sam_h).json()
    assert sam["id"] not in card["open_asks"]

    # Asker (Alex) reopens it with one click (PATCH assignee back to sam).
    reopened = client.patch(f"{API}/comments/{q['id']}", json={"assignee": sam["id"]}, headers=alex)
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["resolved_at"] is None
    assert reopened.json()["resolved_reason"] is None
    card = client.get(f"{API}/items/{item['id']}", headers=sam_h).json()
    assert sam["id"] in card["open_asks"]

    # Resolve closes without an answer (`resolved_reason == "resolved"`).
    resolved = client.post(f"{API}/comments/{q['id']}/resolve", headers=alex)
    assert resolved.status_code == 200, resolved.text
    assert resolved.json()["resolved_at"] is not None
    assert resolved.json()["resolved_reason"] == "resolved"


def test_answers_comment_id_rejects_agent_questions_and_other_recipients(
    client, alex, todo, make_account
):
    _, sam_h = make_account("sam", kind="person")
    _, pat_h = make_account("pat", kind="person")
    _, bot_h = make_account("my-agent", kind="agent")
    item = _item(client, alex, todo["id"], title="Check plumbing")

    # Question to an agent cannot be closed via answers_comment_id.
    q_to_agent = _comment(client, alex, item["id"], "Draft the quote", assignee="my-agent")
    r = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Done", "answers_comment_id": q_to_agent["id"]},
        headers=bot_h,
    )
    assert r.status_code == 422

    # Question from an agent keeps its own rules and cannot be closed via answers_comment_id.
    q_from_agent = _comment(client, bot_h, item["id"], "Approve budget?", assignee="alex")
    r = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Yes", "answers_comment_id": q_from_agent["id"]},
        headers=alex,
    )
    assert r.status_code == 422

    # Person-to-person question addressed to Sam cannot be answered via answers_comment_id by Pat.
    q_to_sam = _comment(client, alex, item["id"], "What size?", assignee="sam")
    r = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Medium", "answers_comment_id": q_to_sam["id"]},
        headers=pat_h,
    )
    assert r.status_code == 403

    # Answering a question from another card is refused.
    other = _item(client, alex, todo["id"], title="Other card")
    r = client.post(
        f"{API}/items/{other['id']}/comments",
        json={"body_md": "Wrong card", "answers_comment_id": q_to_sam["id"]},
        headers=sam_h,
    )
    assert r.status_code == 422


def test_waiting_on_others_for_owner_and_guest(client, alex, make_account):
    _, lst, bot, bot_h, sam, sam_h = _share_private_project(client, alex, make_account)
    pat, pat_h = make_account("pat", kind="person")
    alex_id = client.get(f"{API}/me", headers=alex).json()["account"]["id"]

    # Empty at start.
    assert client.get(f"{API}/today/waiting", headers=alex).json() == []
    assert client.get(f"{API}/today/waiting", headers=sam_h).json() == []

    # Card 1: Alex asks Sam (oldest), and also asks my-agent (agent must NOT appear).
    c1 = _item(client, alex, lst["id"], title="Cabinet quote")
    q1 = _comment(client, alex, c1["id"], "Can you confirm the finish?", assignee="sam")
    _comment(client, alex, c1["id"], "Check measurements", assignee="my-agent")

    # Card 2: Alex marks card waiting on Pat (second person).
    c2 = _item(client, alex, lst["id"], title="Electrical permit")
    client.patch(
        f"{API}/items/{c2['id']}", json={"waiting_on_account_id": pat["id"]}, headers=alex
    ).raise_for_status()

    # Card 3: Sam (guest) asks Alex a question (appears in Sam's Waiting on others, NOT Alex's).
    c3 = _item(client, sam_h, lst["id"], title="Floor tile sample")
    q3 = _comment(client, sam_h, c3["id"], "Which sample do you prefer?", assignee="alex")

    # Owner's Waiting on others: Sam first (oldest), then Pat; never my-agent, never Alex.
    alex_waiting = client.get(f"{API}/today/waiting", headers=alex).json()
    assert [g["person_id"] for g in alex_waiting] == [sam["id"], pat["id"]]
    assert alex_waiting[0]["person_name"] == "Sam"
    assert alex_waiting[0]["entries"][0]["kind"] == "question"
    assert alex_waiting[0]["entries"][0]["comment_id"] == q1["id"]
    assert "confirm the finish" in alex_waiting[0]["entries"][0]["text"]
    assert alex_waiting[1]["person_name"].lower() == "pat"
    assert alex_waiting[1]["entries"][0]["kind"] == "waiting"
    assert alex_waiting[1]["entries"][0]["item_id"] == c2["id"]
    assert all(g["person_id"] != bot["id"] for g in alex_waiting)

    # Guest's Waiting on others: Alex only (from q3), zero trace of Pat or my-agent.
    sam_waiting = client.get(f"{API}/today/waiting", headers=sam_h).json()
    assert [g["person_id"] for g in sam_waiting] == [alex_id]
    assert sam_waiting[0]["entries"][0]["comment_id"] == q3["id"]
    assert "sample do you prefer" in sam_waiting[0]["entries"][0]["text"]

    # Answering q1 removes Sam from Alex's Waiting on others.
    client.post(
        f"{API}/items/{c1['id']}/comments",
        json={"body_md": "Matte maple works.", "answers_comment_id": q1["id"]},
        headers=sam_h,
    ).raise_for_status()
    alex_waiting_after = client.get(f"{API}/today/waiting", headers=alex).json()
    assert [g["person_id"] for g in alex_waiting_after] == [pat["id"]]


def test_inbox_excerpts_and_guest_hidden_author_scrub(client, alex, make_account):
    sec, lst, _bot, bot_h, _sam, sam_h = _share_private_project(client, alex, make_account)
    item = _item(client, alex, lst["id"], title="Lighting plan")
    # Sam watches the card by commenting first, then Alex comments, asks, and posts in section chat.
    _comment(client, sam_h, item["id"], "Following this card")
    _comment(client, alex, item["id"], "Let us pick warm white bulbs for the kitchen.")
    _comment(
        client,
        alex,
        item["id"],
        "Can you check dimmer switch availability? @my-agent internal note",
        assignee="sam",
    )
    client.post(
        f"{API}/channels/section:{sec['id']}/messages",
        json={"body_md": "@sam Please check the chandelier height before Friday."},
        headers=alex,
    ).raise_for_status()

    # Workspace agent also posts an unshared comment on the card and in section chat.
    _comment(client, bot_h, item["id"], "SECRET AGENT DRAFT NEVER FOR GUESTS")
    client.post(
        f"{API}/channels/section:{sec['id']}/messages",
        json={"body_md": "SECRET AGENT CHAT NOTE"},
        headers=bot_h,
    ).raise_for_status()

    entries = client.get(f"{API}/inbox", headers=sam_h).json()
    by_type = {e["event"]["type"]: e for e in entries}

    # Comment excerpt present.
    assert "warm white bulbs" in (by_type["item.commented"]["excerpt"] or "")
    # Question excerpt present and hidden workspace agent handle scrubbed.
    q_excerpt = by_type["comment.assigned"]["excerpt"] or ""
    assert "dimmer switch availability" in q_excerpt
    assert "my-agent" not in q_excerpt.lower()
    # Chat excerpt present.
    assert "chandelier height" in (by_type["message.posted"]["excerpt"] or "")
    # Nothing from the hidden workspace agent appears in guest's inbox, excerpts, or mentions.
    blob = str(entries)
    assert "SECRET AGENT" not in blob
    assert "My Agent" not in blob
    assert all("my-agent" not in (e.get("excerpt") or "").lower() for e in entries)
    assert all(
        "my-agent" not in ((e["event"].get("after") or {}).get("mentions") or [])
        for e in entries
        if isinstance(e["event"].get("after"), dict)
    )


def test_scrub_excerpt_hides_hidden_author_for_guest(db):
    """Direct boundary check: a guest gets None when an excerpt comes from a hidden workspace
    agent (unless shared), and hidden `@handles` are scrubbed from visible text."""
    from types import SimpleNamespace

    from slate.models import Account, Role, Source
    from slate.service import access, accounts, permissions, sections
    from slate.service.core import Actor

    owner = accounts.bootstrap(db, handle="alex", display_name="Alex")[0]
    owner_principal = SimpleNamespace(account=owner, is_admin=True)
    actor = Actor(owner.id, Source.api)
    bot = accounts.create_account(
        db, actor, handle="my-agent", display_name="My Agent", kind="agent"
    )
    sec = sections.create_section(db, actor, name="Kitchen", audience="personal")
    guest = accounts.create_account(db, actor, handle="sam", display_name="Sam", kind="person")
    permissions.set_role(db, actor, by=owner_principal, account_id=guest.id, role=Role.guest)
    permissions.set_private(
        db, actor, by=owner_principal, scope_kind="section", scope_id=sec.id, private=True
    )
    permissions.share(
        db,
        actor,
        by=owner_principal,
        account_id=guest.id,
        scope_kind="section",
        scope_id=sec.id,
        level="edit",
    )
    guest_row = db.get(Account, guest.id)
    assert guest_row is not None
    guest_access = access.compute(db, guest_row)

    with access.reading_as(db, guest_access):
        # Unshared message from hidden workspace agent -> None.
        assert access.scrub_excerpt(db, "Agent secret draft", author_id=bot.id) is None
        # Shared answer from workspace agent -> readable, still scrubbing any hidden handle.
        assert (
            access.scrub_excerpt(db, "Cabinet quote ready @my-agent", author_id=bot.id, shared=True)
            == "Cabinet quote ready"
        )
        # Person message mentioning a hidden agent -> handle scrubbed.
        assert (
            access.scrub_excerpt(db, "Ask @my-agent about tile?", author_id=owner.id)
            == "Ask about tile?"
        )
        # Person message mentioning only the hidden agent -> None.
        assert access.scrub_excerpt(db, "@my-agent", author_id=owner.id) is None


def test_inbox_waiting_excerpt_ignores_already_answered_questions(client, alex, todo, make_account):
    """A manual waiting_on after an older question was answered must not quote the old question."""
    sam, sam_h = make_account("sam", kind="person")
    item = _item(client, alex, todo["id"], title="Verify permits")
    q = _comment(client, alex, item["id"], "Old resolved question text", assignee="sam")
    client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Already answered.", "answers_comment_id": q["id"]},
        headers=sam_h,
    ).raise_for_status()
    client.post(f"{API}/inbox/clear", json={"all": True}, headers=sam_h).raise_for_status()

    # Later, Alex manually sets waiting_on_account_id to Sam with no open question.
    client.patch(
        f"{API}/items/{item['id']}",
        json={"waiting_on_account_id": sam["id"]},
        headers=alex,
    ).raise_for_status()
    entries = client.get(f"{API}/inbox", headers=sam_h).json()
    waiting = [e for e in entries if e["reason"] == "waiting"]
    assert len(waiting) == 1
    assert waiting[0]["excerpt"] is None


def test_inbox_excerpt_resolves_linked_card_ids_to_titles(client, alex, todo, make_account):
    """A `#<card id>` in a chat or comment excerpt resolves to `#<card title>`."""
    _, bot_h = make_account("my-agent", kind="agent")
    item = _item(client, alex, todo["id"], title="Renew the permit")
    client.post(
        f"{API}/channels/general/messages",
        json={"body_md": f"@alex I took #{item['id']}"},
        headers=bot_h,
    ).raise_for_status()
    entries = client.get(f"{API}/inbox", headers=alex).json()
    chat_entry = next(e for e in entries if e["event"]["type"] == "message.posted")
    assert "#Renew the permit" in (chat_entry["excerpt"] or "")
    assert item["id"] not in (chat_entry["excerpt"] or "")
