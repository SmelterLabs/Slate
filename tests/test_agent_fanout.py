"""An event wakes only the agents it may concern (`checkin.may_concern`), and never misses one.

The agent stream and the long-polls skip an event whose payload does not name the account and
whose task has no tie to it. The tests here compare that with the full answer of `_judge`, and
fail when an event type or a column tying an account to a task is added without a decision."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import JSON, Boolean, Integer, insert, update
from sqlalchemy import event as sa_event

from conftest import API, raw_write
from measure import ARRIVES, HELD, until
from slate import db as slate_db
from slate import docgen
from slate.api import checkin as checkin_api
from slate.api import events as events_api
from slate.api import longpoll
from slate.db import Base
from slate.models import Account, Item, UTCDateTime, utcnow
from slate.service import access, checkin, work
from slate.service.bus import bus
from slate.service.core import apply_change
from test_agent_stream import _agent, _setup
from test_agent_stream import _item as _live_item
from test_api_events import _bearer, live  # noqa: F401 (live is a fixture)
from test_work import _finish, _item, _link, _next

# Always looked at in full: they change who may see or take what, name the account in a way of
# their own, or are too rare to matter. A new event type goes here or in
# `checkin.SKIPPABLE_TYPES`; it is safe there only if it concerns nobody but the accounts its
# payload names and those `checkin.may_concern` finds tied to its task.
FULL_LOOK = {
    "account.created",
    "account.digest",
    "account.disabled",
    "account.enabled",
    "account.erased",
    "account.oidc_linked",
    "account.password_changed",
    "account.prefs_changed",
    "account.role_changed",
    "account.updated",
    "agent.connection_checked",
    "agent.connection_connected",
    "agent.connection_created",
    "agent.connection_revoked",
    "auth.magic_link_cancelled",
    "auth.magic_link_created",
    "auth.magic_link_used",
    "automation.created",
    "automation.deleted",
    "automation.secret_rotated",
    "automation.updated",
    "calendar_feed.created",
    "calendar_feed.revoked",
    "doc.archived",
    "doc.created",
    "doc.deleted",
    "doc.file_added",
    "doc.file_removed",
    "doc.moved",
    "doc.pinned_to_top",
    "doc.revision_added",
    "doc.revision_pinned",
    "doc.revision_unpinned",
    "doc.suggestion_accepted",
    "doc.unarchived",
    "doc.unpinned_from_top",
    "doc.version_restored",
    "favorite.added",
    "favorite.moved",
    "favorite.removed",
    "health.alert",
    "health.recovered",
    "inbox.escalated",
    "invitation.accepted",
    "invitation.created",
    "invitation.revoked",
    "item.activity",
    "items.changed",
    "list.archived",
    "list.created",
    "list.statuses_changed",
    "list.unarchived",
    "list.updated",
    "message.file_discarded",
    "message.file_uploaded",
    "oauth.client_created",
    "oauth.client_revoked",
    "oauth.code_issued",
    "oauth.code_used",
    "push.expired",
    "push.subscribed",
    "push.unsubscribed",
    "recurrence.advanced",
    "recurrence.created",
    "recurrence.ended",
    "recurrence.paused",
    "recurrence.reopened",
    "recurrence.resumed",
    "recurrence.rolled_forward",
    "recurrence.skipped",
    "recurrence.spawned",
    "recurrence.updated",
    "section.archived",
    "section.created",
    "section.participants_changed",
    "section.unarchived",
    "section.updated",
    "session.created",
    "session.expiring",
    "session.extended",
    "settings.changed",
    "share.changed",
    "share.granted",
    "share.revoked",
    "tag.created",
    "tag.deleted",
    "tag.updated",
    "template.created",
    "template.deleted",
    "token.created",
    "token.revoked",
    "updates.available",
    "view.archived",
    "view.created",
    "view.unarchived",
    "view.updated",
}

# Every column that ties an account to a task: whether a change to the task may concern it.
TIES = {
    "item_assignees.account_id": True,
    "item_watchers.account_id": True,
    "items.waiting_on_account_id": True,
    "comments.assignee_id": True,
    "agent_threads.account_id": True,
    "items.agent_state_by": False,
    "items.created_by": False,
    "attachments.uploaded_by": False,
    "body_versions.author_id": False,
    "checklist_items.assignee_id": False,
    "comment_runs.account_id": False,
    "comments.author_id": False,
    "comments.resolved_by_id": False,
    "item_links.created_by": False,
    "item_reads.account_id": False,
    "messages.author_id": False,
    "reminders.account_id": False,
    "reminders.created_by": False,
    "work_leases.account_id": False,
}


def _points_at(column, table: str) -> bool:
    return any(fk.column.table.name == table for fk in column.foreign_keys)


def _account_columns():
    """`(table, column)` for every account named on a task or on a row that belongs to one."""
    for table in Base.metadata.tables.values():
        if table.name == "items" or any(_points_at(c, "items") for c in table.c):
            for column in table.c:
                if _points_at(column, "accounts"):
                    yield table, column


def test_every_event_type_is_decided():
    decided = checkin.SKIPPABLE_TYPES | FULL_LOOK
    assert not checkin.SKIPPABLE_TYPES & FULL_LOOK
    assert decided == set(docgen.EVENT_DOCS), (
        "decide in tests/test_agent_fanout.py or checkin.SKIPPABLE_TYPES: "
        f"{sorted(decided ^ set(docgen.EVENT_DOCS))}"
    )


def test_every_tie_between_an_account_and_a_task_is_decided():
    found = {f"{table.name}.{column.name}" for table, column in _account_columns()}
    assert found == set(TIES), f"decide in TIES and checkin._TIED: {sorted(found ^ set(TIES))}"


def _tie(table, column, agent_id: str, ids: dict[str, str]) -> None:
    """Tie the agent to `ids["items"]` through this one column."""
    if table.name == "items":
        raw_write(update(table).where(table.c.id == ids["items"]).values({column.name: agent_id}))
        return
    row = {column.name: agent_id}
    tasks = [ids["items"], ids["other"]]
    for c in table.c:
        if c.name in row or c.nullable or c.default is not None:
            continue
        target = next((fk.column.table.name for fk in c.foreign_keys), None)
        if target == "items":
            row[c.name] = tasks.pop(0)
        elif target:
            row[c.name] = ids[target]
        elif getattr(c.type, "enums", None):
            row[c.name] = c.type.enums[0]
        else:
            samples = {UTCDateTime: utcnow(), Integer: 1, Boolean: False, JSON: {}}
            row[c.name] = next((v for t, v in samples.items() if isinstance(c.type, t)), "x")
    if table.name == "messages":
        row["item_id"] = ids["items"]
    raw_write(insert(table).values(row))


def _payload(kind: str, item_id: str, actor: str, **kw) -> dict:
    return {
        "id": "zzzzzzzzzzzz",
        "type": kind,
        "item_id": item_id,
        "subject_id": item_id,
        "actor_id": actor,
        "field": None,
        "before": None,
        "after": None,
        **kw,
    }


def _full(monkeypatch, *args) -> list:
    """What `_judge` says when nothing is skipped."""
    with monkeypatch.context() as patched:
        patched.setattr(checkin, "may_concern", lambda *_a, **_k: True)
        return [(m.event, m.data) for m in checkin_api._judge(*args)]


def test_a_task_concerns_the_accounts_tied_to_it_and_no_others(
    client, alex, todo, make_account, monkeypatch
):
    """One agent per column, tied to a task of its own by that column alone, against every
    skippable type: a skipped event is one `_judge` has nothing to say about."""
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    done = next(s["id"] for s in todo["statuses"] if s["kind"] == "done")
    other = _item(client, alex, todo["id"], "Other")
    said = client.post(
        f"{API}/items/{other['id']}/comments", json={"body_md": "Hello"}, headers=alex
    ).json()
    checklist = client.post(
        f"{API}/items/{other['id']}/checklists", json={"name": "Steps"}, headers=alex
    ).json()
    gate = access.EventGate(None)
    says: dict[str, set[str]] = {}
    for n, (table, column) in enumerate(_account_columns()):
        name = f"{table.name}.{column.name}"
        agent, _ = make_account(f"tied-{n}")
        task = _item(client, alex, todo["id"], name, assignees=["alex"])
        ids = {"items": task["id"], "other": other["id"], "accounts": me}
        ids |= {"comments": said["id"], "lists": todo["id"], "checklists": checklist["id"]}
        _tie(table, column, agent["id"], ids)
        who = checkin_api._me(agent["id"])
        for kind in sorted(checkin.SKIPPABLE_TYPES):
            after = done if kind == "item.status_changed" else None
            payload = _payload(kind, task["id"], me, after=after)
            with slate_db.SessionLocal() as s:
                looks = checkin.may_concern(s, who, payload, pool=False)
            assert looks == TIES[name], f"{name}: {kind}"
            if not looks or kind == "item.status_changed":
                said_ = _full(monkeypatch, gate, who, False, payload, set())
                says.setdefault(name, set()).update(event for event, _ in said_)
    # An untied column that made `_judge` speak would be a missed wake-up.
    assert {name for name, events in says.items() if events} == {
        n for n, tied in TIES.items() if tied
    }


def test_an_unassigned_task_concerns_agents_that_take_from_the_pool(
    client, alex, todo, make_account
):
    agent, _ = make_account("my-agent")
    who = checkin_api._me(agent["id"])
    free = _item(client, alex, todo["id"], "Free")
    taken = _item(client, alex, todo["id"], "Taken", assignees=["alex"])
    with slate_db.SessionLocal() as s:
        for task, pool, expected in (
            (free, True, True),
            (free, False, False),
            (taken, True, False),
        ):
            payload = _payload("item.updated", task["id"], "someone")
            assert checkin.may_concern(s, who, payload, pool=pool) is expected


def test_a_task_held_by_an_agent_a_guest_cannot_see_is_not_skipped(
    client, alex, todo, make_account, monkeypatch
):
    """A guest is not shown a workspace agent's assignment, so with `pool` the task looks free to
    it, and to an agent of its own."""
    make_account("my-agent")
    task = _item(client, alex, todo["id"], "Task", assignees=["my-agent"])
    guest = client.post(
        f"{API}/accounts",
        json={"handle": "pat", "display_name": "Pat", "kind": "person", "role": "guest"},
        headers=alex,
    ).json()
    share = {"account_id": guest["id"], "scope_kind": "list", "scope_id": todo["id"]}
    r = client.put(f"{API}/shares", json={**share, "level": "edit"}, headers=alex)
    assert r.status_code == 200, r.text
    own, _ = make_account("other-agent")
    raw_write(
        "UPDATE accounts SET owner_account_id = :owner WHERE id = :id",
        {"owner": guest["id"], "id": own["id"]},
    )
    payload = _payload("item.updated", task["id"], "someone")
    for account in (guest, own):
        gate, who = access.EventGate(account["id"]), checkin_api._me(account["id"])
        with slate_db.SessionLocal() as s:
            gate.load(s)
        full = _full(monkeypatch, gate, who, True, payload, set())
        assert [event for event, _ in full] == ["work"], account["handle"]
        got = [(m.event, m.data) for m in checkin_api._judge(gate, who, True, payload, set())]
        assert got == full, account["handle"]


def test_what_is_not_understood_is_looked_at_in_full(client, alex, todo, make_account):
    agent, _ = make_account("my-agent")
    who = checkin_api._me(agent["id"])
    task = _item(client, alex, todo["id"], "Task", assignees=["alex"])
    with slate_db.SessionLocal() as s:

        def looks(**kw) -> bool:
            return checkin.may_concern(
                s, who, {**_payload("item.updated", task["id"], "someone"), **kw}, pool=False
            )

        assert not looks()
        assert looks(type="item.invented") and looks(type=None)
        assert looks(item_id=None)  # an item event that names no item
        assert checkin.may_concern(s, who, {"_wake": True}, pool=False)
        for named in ({"deep": [{"er": agent["id"]}]}, ["my-agent"], agent["id"], {agent["id"]: 1}):
            assert looks(after=named) and looks(before=named)
        assert looks(actor_id=agent["id"]) and looks(subject_id=agent["id"])


class Watch:
    """Several agents following the log: every new event is judged for each of them, with and
    without the skip, at the moment it happens."""

    def __init__(self, monkeypatch, accounts: list[dict]) -> None:
        self.monkeypatch = monkeypatch
        self.agents = [(access.EventGate(a["id"], None), a) for a in accounts]
        self.since = events_api._newest_id()
        self.said: set[tuple[str, str, str]] = set()  # (handle, message, why or event type)
        self.skipped = 0

    def check(self) -> None:
        since, self.since = self.since, events_api._newest_id()
        assert self.since > since
        for gate, account in self.agents:
            who = checkin_api._me(account["id"])
            for payload in events_api._read_live_batch(since, gate)[0]:
                for pool in (False, True):
                    args = (gate, who, pool, payload)
                    full = _full(self.monkeypatch, *args, set())
                    got = [(m.event, m.data) for m in checkin_api._judge(*args, set())]
                    assert got == full, (account["handle"], payload["type"], pool)
                    with slate_db.SessionLocal() as s:
                        self.skipped += not checkin.may_concern(s, who, payload, pool=pool)
                    for message, data in full:
                        news = json.loads(data)
                        about = news.get("why") or news["type"]
                        self.said.add((account["handle"], message, about))


def test_real_changes_reach_every_agent_they_reached_before(
    client, alex, todo, make_account, monkeypatch, db
):
    """Assignment, delegation, waiting on, questions, mentions, watchers, the pool, a dependency
    coming free, dates, Run now, Stop, closing, moving, chat and a member's own agent."""
    first, h1 = make_account("my-agent")
    second, h2 = make_account("other-agent")
    own, h3 = make_account("own-agent")
    pat, member = make_account("pat", kind="person")
    raw_write(
        "UPDATE accounts SET owner_account_id = :owner WHERE id = :id",
        {"owner": pat["id"], "id": own["id"]},
    )
    task = _item(client, alex, todo["id"], "Task")
    blocker = _item(client, alex, todo["id"], "Blocker", assignees=["alex"])
    elsewhere = client.post(
        f"{API}/lists", json={"section_id": todo["section_id"], "name": "Later"}, headers=alex
    ).json()
    done = next(s["name"] for s in todo["statuses"] if s["kind"] == "done")
    opened = next(s["name"] for s in todo["statuses"] if s["kind"] != "done")
    watch = Watch(monkeypatch, [first, second, own])
    path = f"/items/{task['id']}"

    def do(method: str, url: str, body: dict | None = None, headers=alex) -> dict:
        r = client.request(method, f"{API}{url}", json=body, headers=headers)
        assert r.status_code < 300, (url, body, r.text)
        db.expire_all()
        watch.check()
        return r.json() if r.content else {}

    def edit(headers=alex, **fields) -> None:
        do("PATCH", path, fields, headers)

    edit(title="In the pool")
    edit(assignees=["my-agent"])
    edit(headers=h1, assignees=["other-agent"])  # one agent hands it to another
    edit(headers=member, assignees=["own-agent"])
    edit(assignees=[])
    edit(waiting_on_account_id=first["id"])
    edit(waiting_on_account_id=None)
    do("POST", f"{path}/comments", {"body_md": "@other-agent please look"})
    asked = do("POST", f"{path}/comments", {"body_md": "Which one?", "assignee": "my-agent"})
    do("POST", f"/comments/{asked['id']}/resolve", {})
    do("PUT", f"{path}/watchers", {"watchers": ["other-agent"]})
    edit(title="Watched")
    edit(assignees=["my-agent"], priority="high")
    _link(client, alex, blocker["id"], task["id"])
    watch.check()
    do("PATCH", f"/items/{blocker['id']}", {"status": done})  # comes free
    edit(start_at=(utcnow() + timedelta(days=2)).isoformat())
    edit(start_at=None)
    edit(due_at=(utcnow() + timedelta(days=2)).isoformat())
    do("POST", f"{path}/run", {})
    edit(due_at=None)

    assert _next(client, h1)["item"]["id"] == task["id"]
    watch.check()
    do("POST", f"{path}/comments", {"body_md": "One more thing", "assignee": "my-agent"})
    do("POST", f"{path}/stop", {})
    client.post(
        f"{API}{path}/report",
        json={"state": "working", "thread": {"ref": "t1"}, "comment": False},
        headers=h1,
    )
    _finish(client, h1, task["id"], outcome="release", thread={"ref": "t1"})
    watch.check()
    do("POST", "/items/bulk", {"ids": [task["id"]], "changes": {"list_id": elsewhere["id"]}})
    do("POST", "/items/bulk", {"ids": [task["id"]], "changes": {"list_id": todo["id"]}})
    edit(status=done)
    edit(status=opened)
    do("POST", f"{path}/archive")
    do("POST", f"{path}/unarchive")
    do("POST", f"{path}/trash")
    do("POST", f"{path}/restore")
    said = do("POST", "/channels/general/messages", {"body_md": "@my-agent @other-agent hi"})
    reply = {"body_md": "here", "parent_id": said["id"]}
    do("POST", "/channels/general/messages", reply, h2)
    do("POST", "/channels/general/messages", {**reply, "body_md": "thanks"})
    do("POST", f"{path}/reminders", {"at": (utcnow() + timedelta(days=1)).isoformat()}, h1)

    assert watch.skipped > 50
    expected = {
        ("my-agent", "news", "assigned"),
        ("own-agent", "news", "unassigned"),
        ("other-agent", "news", "assigned"),
        ("other-agent", "work", "item.assigned"),
        ("own-agent", "news", "assigned"),
        ("own-agent", "work", "item.assigned"),
        ("own-agent", "work", "item.updated"),  # from the pool
        ("my-agent", "news", "waiting_on_you"),
        ("other-agent", "news", "mentioned"),
        ("my-agent", "news", "asked"),
        ("my-agent", "work", "comment.assigned"),
        ("other-agent", "news", "watching"),
        ("my-agent", "news", "on_your_item"),
        ("my-agent", "work", "item.unblocked"),
        ("my-agent", "work", "item.run_requested"),
        ("my-agent", "control", "comment.assigned"),
        ("my-agent", "control", "item.stop_requested"),
        ("my-agent", "closed", "item.status_changed"),
        ("my-agent", "closed", "item.archived"),
        ("my-agent", "work", "item.restored"),
        ("my-agent", "work", "message.mentioned_agent"),
        ("other-agent", "news", "reply"),
    }
    assert expected <= watch.said, sorted(expected - watch.said)


def test_an_edit_plans_no_work_for_the_agents_it_does_not_concern(
    client, alex, todo, make_account, monkeypatch
):
    """What a connected agent costs for an event that is nothing to it: one small read."""
    task = _item(client, alex, todo["id"], "Task", assignees=["alex"])
    agents = [make_account(f"agent-{n}")[0] for n in range(5)]
    me = client.get(f"{API}/me", headers=alex).json()["account"]["id"]
    monkeypatch.setattr(work, "is_takeable", lambda *_a, **_k: pytest.fail("planned its work"))
    ran: list[str] = []

    def on_exec(_conn, _cursor, statement, *_):
        ran.append(statement)

    whos = [checkin_api._me(a["id"]) for a in agents]
    sa_event.listen(slate_db.engine, "before_cursor_execute", on_exec)
    try:
        for who in whos:
            payload = _payload("item.updated", task["id"], me, field="title", after="New")
            for pool in (False, True):
                args = (access.EventGate(None), who, pool, payload, set())
                assert checkin_api._judge(*args) == []
    finally:
        sa_event.remove(slate_db.engine, "before_cursor_execute", on_exec)
    assert len(ran) == 2 * len(agents)


# --- the long-polls ---------------------------------------------------------------------------


class Poll:
    """One waiting long-poll for an agent, counting how often it looks."""

    def __init__(self, live, agent: dict, *, pool: bool = False) -> None:  # noqa: F811
        self.live, self.agent, self.pool = live, agent, pool
        self.looks = 0
        self.answer: str | None = None

    def look(self) -> str | None:
        self.looks += 1
        return self.answer

    async def __aenter__(self) -> Poll:
        self.session = self.live.Session()
        account = self.session.get(Account, self.agent["id"])
        access.attach(self.session, access.compute(self.session, account))
        before = bus.subscriber_count
        self.task = asyncio.create_task(
            longpoll.wait_async(self.look, HELD, self.session, pool=self.pool)
        )
        async with asyncio.timeout(ARRIVES):
            while bus.subscriber_count == before or not self.looks:
                await asyncio.sleep(0.01)
        return self

    async def __aexit__(self, *_exc) -> None:
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.session.close()


async def _quiet(poll: Poll) -> None:
    """Let whatever was published reach the waiter."""
    await asyncio.sleep(0.3)
    assert not poll.task.done()


@pytest.fixture
def no_late_look(monkeypatch):
    """Put off the look owed for a skipped event, so each look here is one an event brought."""
    monkeypatch.setattr(longpoll, "SKIPPED_LOOK", HELD)


async def test_a_waiting_agent_looks_again_only_for_what_concerns_it(live, no_late_look):  # noqa: F811
    admin = _bearer(live.admin_token)
    async with live.client() as client:
        todo = await _setup(client, live.admin_token)
        agent, _ = await _agent(client, live.admin_token, "agent")
        task = await _live_item(client, live.admin_token, todo["id"], "A", assignees=["alex"])
        async with Poll(live, agent) as poll:
            for n in range(5):
                await client.patch(
                    f"{API}/items/{task['id']}", json={"title": f"A {n}"}, headers=admin
                )
            await _quiet(poll)
            assert poll.looks == 1
            poll.answer = "mine"
            await client.patch(
                f"{API}/items/{task['id']}", json={"assignees": ["agent"]}, headers=admin
            )
            assert await asyncio.wait_for(poll.task, ARRIVES) == "mine"
            assert poll.looks == 2


@pytest.mark.parametrize("cause", ["access", "unknown", "wake", "burst", "pool"])
async def test_a_waiting_agent_looks_again_when_it_cannot_tell(live, no_late_look, cause):  # noqa: F811
    admin = _bearer(live.admin_token)
    async with live.client() as client:
        todo = await _setup(client, live.admin_token)
        agent, _ = await _agent(client, live.admin_token, "agent")
        assignees = [] if cause == "pool" else ["alex"]
        task = await _live_item(client, live.admin_token, todo["id"], "A", assignees=assignees)
        async with Poll(live, agent, pool=cause == "pool") as poll:
            poll.answer = "looked"
            if cause == "access":
                await client.patch(f"{API}/lists/{todo['id']}", json={"name": "B"}, headers=admin)
            elif cause == "unknown":
                live.ping(type_="test.pinged")
            elif cause == "wake":
                bus.wake()
            elif cause == "burst":
                with live.Session() as s, apply_change(s, live.actor) as cx:
                    for _ in range(longpoll.BURST + 1):
                        cx.record("item.updated", item_id=task["id"], after={})
            else:
                await client.patch(f"{API}/items/{task['id']}", json={"title": "C"}, headers=admin)
            assert await asyncio.wait_for(poll.task, ARRIVES) == "looked"


async def test_steady_traffic_does_not_put_off_the_look(live, monkeypatch):  # noqa: F811
    """A steady run of events that are not the caller's never pushes the look they owe past
    `SKIPPED_LOOK`."""
    monkeypatch.setattr(longpoll, "SKIPPED_LOOK", 0.5)
    monkeypatch.setattr(longpoll, "BURST", 10_000)  # a slow machine gathers many at once
    async with live.client() as client:
        todo = await _setup(client, live.admin_token)
        agent, _ = await _agent(client, live.admin_token, "agent")
        task = await _live_item(client, live.admin_token, todo["id"], "A", assignees=["alex"])
        async with Poll(live, agent) as poll:
            poll.answer = "looked"
            quiet = _payload("item.updated", task["id"], "someone")
            start = asyncio.get_running_loop().time()
            async with asyncio.timeout(ARRIVES):
                while not poll.task.done():
                    bus.publish(quiet)
                    await asyncio.sleep(0.02)
            assert poll.task.result() == "looked" and poll.looks == 2
            assert asyncio.get_running_loop().time() - start >= 0.5  # owed, not brought by one


async def test_a_skipped_event_still_brings_a_look_soon(live, monkeypatch):  # noqa: F811
    """A start date passing writes no event. The next change anywhere used to show it to a
    waiting agent, so a skipped one is followed by a look within `SKIPPED_LOOK` seconds."""
    monkeypatch.setattr(longpoll, "SKIPPED_LOOK", 0.6)
    async with live.client() as client:
        todo = await _setup(client, live.admin_token)
        _, token = await _agent(client, live.admin_token, "agent")
        other = await _live_item(client, live.admin_token, todo["id"], "B", assignees=["alex"])
        task = await _live_item(
            client,
            live.admin_token,
            todo["id"],
            "A",
            assignees=["agent"],
            start_at=(utcnow() + timedelta(days=1)).isoformat(),
        )
        waiting = asyncio.create_task(
            client.post(f"{API}/work/next", json={"wait": HELD}, headers=_bearer(token))
        )
        await until(lambda: longpoll.waits._held.total(), "the agent to wait")
        with live.Session.kw["bind"].begin() as conn:  # the day comes, and no event says so
            passed = utcnow() - timedelta(minutes=1)
            conn.execute(update(Item).where(Item.id == task["id"]).values(start_at=passed))
        assert not waiting.done()
        await client.patch(
            f"{API}/items/{other['id']}", json={"title": "C"}, headers=_bearer(live.admin_token)
        )
        r = await asyncio.wait_for(waiting, ARRIVES)
        assert r.json()["item"]["id"] == task["id"]
