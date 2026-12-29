"""`/events/stream?coalesce=true`: a board that was away hears which cards changed, once, instead
of every step on the way there (docs/live-stream.md "Catching a board up").

`Away` is a board as the wire sees it: it holds what `GET /items` gave it, sleeps, and catches up
the way `web/src/lib/board` does, by fetching the ids it is told. It is right when it then holds
exactly what a fresh load holds, whoever is looking."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import event, select

from slate import db as slate_db
from slate.api import events as events_api
from slate.models import Event, Token
from slate.service import access
from slate.service.core import event_payload

API = "/api/v1"


# --- a board that sleeps ---------------------------------------------------------------------


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json() if r.content else None


class World:
    """One shared project and one the member and the guest cannot see, over REST as the owner."""

    def __init__(self, client, alex, make_account):
        self.client, self.alex = client, alex
        self.shared = self.post("/sections", name="Shared", audience="work")["id"]
        self.hidden = self.post("/sections", name="Hidden", audience="work")["id"]
        self.list = self.post("/lists", section_id=self.shared, name="Open")
        self.other = self.post("/lists", section_id=self.shared, name="Other")
        self.secret = self.post("/lists", section_id=self.hidden, name="Secret")
        self.patch(f"/sections/{self.hidden}", private=True)
        self.member, member = make_account("member", ("read", "write"), kind="person")
        self.guest, guest = make_account("guest", ("read", "write"), kind="person")
        self.agent, self.robot = make_account("my-agent", ("read", "write"))
        _ok(
            client.put(
                f"{API}/accounts/{self.guest['id']}/role", json={"role": "guest"}, headers=alex
            )
        )
        self.share(self.guest, "section", self.shared, "edit")
        self.who = {"owner": alex, "member": member, "guest": guest}

    def call(self, method, path, body=None, h=None):
        return _ok(self.client.request(method, f"{API}{path}", json=body, headers=h or self.alex))

    def post(self, path, **body):
        return self.call("POST", path, body)

    def patch(self, path, **body):
        return self.call("PATCH", path, body)

    def share(self, account, kind, scope, level):
        body = {"account_id": account["id"], "scope_kind": kind, "scope_id": scope, "level": level}
        self.call("PUT", "/shares", body)

    def card(self, title, list_=None, **fields):
        return self.post("/items", list_id=(list_ or self.list)["id"], title=title, **fields)["id"]

    def get(self, h, path):
        return self.call("GET", path, h=h)


@pytest.fixture
def world(client, alex, make_account) -> World:
    return World(client, alex, make_account)


def _cursor() -> str:
    with slate_db.SessionLocal() as s:
        return s.scalar(select(Event.id).order_by(Event.id.desc()).limit(1))


class Away:
    def __init__(self, world: World, who: str):
        self.world, self.h, self.since = world, world.who[who], _cursor()
        self.cards = {i["id"]: i for i in world.get(self.h, "/items")}

    def replay(self, coalesce=True, since=None):
        """What the stream sends before it goes live, and its `ready`."""
        me = self.world.get(self.h, "/me")
        with slate_db.SessionLocal() as s:
            token = s.scalar(select(Token.id).where(Token.account_id == me["account"]["id"]))
            gate = access.EventGate(me["account"]["id"], token)
            gate.load(s)

        async def read():
            out = []
            stream = events_api.payloads(
                since or self.since, events_api.Filters(), gate, coalesce=coalesce
            )
            async for m in stream:
                if isinstance(m, events_api.Ready):
                    await stream.aclose()
                    return out, m
                out.append(m)
            raise AssertionError("the stream ended before it was ready")

        return asyncio.run(read())

    def wake(self) -> list[str] | None:
        """Catch up. Returns the ids it was told (None: load everything; [] when no card moved)."""
        sent, _ = self.replay()
        told = [m for m in sent if m["type"] == "items.changed"]
        assert len(told) <= 1
        ids = told[0]["ids"] if told else []
        if ids is None:
            self.cards = {i["id"]: i for i in self.world.get(self.h, "/items")}
            return None
        for k in range(0, len(ids), 200):
            chunk = ids[k : k + 200]
            path = f"/items?ids={','.join(chunk)}&include_archived=true"
            found = {i["id"]: i for i in self.world.get(self.h, path)}
            for i in chunk:
                if i in found:
                    self.cards[i] = found[i]
                else:
                    self.cards.pop(i, None)
        return ids

    def assert_right(self):
        fresh = {i["id"]: i for i in self.world.get(self.h, "/items")}
        held = {k: v for k, v in self.cards.items() if not v["archived_at"]}
        assert set(held) == set(fresh)
        for k, card in fresh.items():
            assert held[k] == card, card["title"]


ROLES = ("owner", "member", "guest")


# --- the same cards as a fresh load ----------------------------------------------------------


def _subtasks(w: World):
    parents = [w.card(f"Parent {n}") for n in range(4)]
    kids = [w.post("/items", parent_id=p, title="Kid")["id"] for p in parents[:3]]
    yield
    w.post(f"/items/{kids[0]}/archive")
    w.post(f"/items/{kids[1]}/trash")
    w.call("DELETE", f"/items/{kids[2]}")
    w.post("/items", parent_id=parents[3], title="New kid")


def _links(w: World):
    first, waits, near = w.card("First"), w.card("Waits"), w.card("Near")
    freed, holds = w.card("Freed"), w.card("Holds")
    w.post(f"/items/{first}/links", kind="blocks", item_id=waits)
    w.post(f"/items/{holds}/links", kind="blocks", item_id=freed)
    yield
    done = next(s for s in w.list["statuses"] if s["kind"] == "done")
    w.patch(f"/items/{first}", status=done["id"])
    w.post(f"/items/{waits}/links", kind="relates", item_id=near)
    w.post(f"/items/{holds}/trash")
    w.post(f"/items/{holds}/purge")


def _gone(w: World):
    ids = [w.card(f"Card {n}") for n in range(5)]
    yield
    w.post(f"/items/{ids[0]}/archive")
    w.post(f"/items/{ids[1]}/trash")
    w.call("DELETE", f"/items/{ids[2]}")
    w.post(f"/items/{ids[3]}/trash")
    w.post(f"/items/{ids[3]}/purge")
    w.post(f"/items/{ids[4]}/archive")
    w.post(f"/items/{ids[4]}/unarchive")


def _moved(w: World):
    out, back = w.card("Goes away"), w.card("Comes in", w.secret)
    linked = w.card("Linked")
    w.post("/items", parent_id=out, title="Goes with its parent")
    w.post(f"/items/{out}/links", kind="blocks", item_id=linked)
    yield
    w.post("/items/bulk", ids=[out], changes={"list_id": w.secret["id"]})
    w.patch(f"/items/{out}", title="Renamed where nobody sees")
    w.post("/items/bulk", ids=[back], changes={"list_id": w.list["id"]})


def _words(w: World):
    w.card("Tagged", tags=["old"])
    w.card("Tagged too", w.other, tags=["old", "kept"])
    named = w.card("Merged", tags=["twin"])
    yield
    w.patch("/tags/old", name="new")
    w.post("/tags/twin/merge", into="kept")
    w.patch(f"/items/{named}", title="Merged and renamed")
    w.patch(f"/lists/{w.list['id']}", name="Renamed list")
    w.patch(f"/sections/{w.shared}", name="Renamed section")


def _parts(w: World):
    card = w.card("Busy")
    yield
    w.post(f"/items/{card}/comments", body_md="Hello")
    steps = w.post(f"/items/{card}/checklists", name="Steps", items=["One", "Two"])
    w.patch(f"/checklist-items/{steps['items'][0]['id']}", done=True)
    w.patch(f"/items/{card}", priority="high", due_at="2030-01-02", assignees=["member"])
    # A workspace agent's edit reaches a guest's connected board without its name.
    w.call("PATCH", f"/items/{card}", {"title": "By the agent"}, h=w.robot)


CASES = {f.__name__.strip("_"): f for f in (_subtasks, _links, _gone, _moved, _words, _parts)}


@pytest.mark.parametrize("who", ROLES)
@pytest.mark.parametrize("case", CASES)
def test_a_board_that_was_away_holds_what_a_fresh_load_holds(world, case, who):
    steps = CASES[case](world)
    next(steps)
    board = Away(world, who)
    next(steps, None)
    assert board.wake()
    board.assert_right()


@pytest.mark.parametrize("who", ("member", "guest"))
def test_access_that_changed_while_away_loads_the_board_again_and_names_no_card(world, who):
    account = getattr(world, who)
    kept, lost = world.card("Kept"), world.card("Lost", world.other)
    board = Away(world, who)
    world.patch(f"/items/{kept}", title="Kept, renamed")
    world.patch(f"/lists/{world.other['id']}", private=True)
    world.patch(f"/items/{lost}", title="Renamed where nobody sees")
    assert board.wake() is None
    assert lost not in board.cards
    board.assert_right()

    board.since = _cursor()
    world.share(account, "list", world.secret["id"], "view")
    world.card("Now shared", world.secret)
    assert board.wake() is None
    board.assert_right()


def test_a_card_that_left_before_the_share_is_not_named_to_the_one_it_was_shared_with(world):
    """A guest given a list hears of no card that had already been moved out of it."""
    before = world.card("Moved out early", world.secret)
    board = Away(world, "guest")
    third = world.post("/lists", section_id=world.hidden, name="Third")
    world.post("/items/bulk", ids=[before], changes={"list_id": third["id"]})
    world.share(world.guest, "list", world.secret["id"], "view")
    sent, _ = board.replay()
    assert before not in str(sent)


def test_a_guest_learns_nothing_of_a_workspace_agent_or_of_a_hidden_list(world):
    card, hidden = world.card("Shared"), world.card("Hidden", world.secret, tags=["quiet"])
    world.patch(f"/items/{card}", assignees=["my-agent"])
    board = Away(world, "guest")
    robot = world.robot
    world.call("POST", f"/items/{card}/report", {"state": "working", "note": "Busy"}, h=robot)
    world.call("POST", f"/items/{card}/comments", {"body_md": "Note to the team"}, h=robot)
    world.post(f"/items/{card}/comments", body_md="Please look", assignee="my-agent")
    world.patch(f"/items/{hidden}", title="Still hidden")
    world.patch("/tags/quiet", name="silent")
    world.patch(f"/lists/{world.secret['id']}", name="Still secret")
    sent, _ = board.replay()
    assert sent == []

    member, _ = Away(world, "member").replay(since=board.since)
    assert hidden not in str(member)
    assert [m["ids"] for m in member if m["type"] == "items.changed"] == [[card]]


def test_a_workspace_agents_change_to_a_list_reaches_a_guest_that_was_away(world):
    """The replay leaves it out of a guest's events, since it names the agent; a connected guest
    hears it without the name."""
    board = Away(world, "guest")
    world.call("PATCH", f"/lists/{world.secret['id']}", {"name": "Unseen"}, h=world.alex)
    world.call("PATCH", f"/lists/{world.list['id']}", {"name": "By the agent"}, h=world.robot)
    assert board.replay()[0] == [{"type": "items.changed", "ids": None}]


@pytest.mark.parametrize("who", ("member", "guest"))
def test_a_share_changed_by_a_workspace_agent_loads_the_board_again(world, who):
    """The replay leaves the agent's share events out of a guest's, but its reach did change."""
    world.call("PUT", "/settings/agents", {"denied": []})  # the owner lets agents share
    robot = world.post(
        "/accounts", handle="other-agent", display_name="Other", kind="agent", role="admin"
    )
    token = world.post(f"/accounts/{robot['id']}/tokens", scopes=["admin"])["token"]
    admin = {"Authorization": f"Bearer {token}"}
    account = getattr(world, who)
    body = {"account_id": account["id"], "scope_kind": "list", "scope_id": world.secret["id"]}
    card = world.card("Shared by the agent", world.secret)
    board = Away(world, who)
    for level in ("view", "edit", None):  # granted, changed, revoked
        board.since = _cursor()
        if level:
            share = world.call("PUT", "/shares", {**body, "level": level}, h=admin)
        else:
            world.call("DELETE", f"/shares/{share['id']}", h=admin)
        assert board.wake() is None, level
        assert (card in board.cards) == bool(level)
        board.assert_right()

    # Someone else's share is no news to this reader.
    board.since = _cursor()
    other = world.member if who == "guest" else world.guest
    world.call("PUT", "/shares", {**body, "account_id": other["id"], "level": "view"}, h=admin)
    assert board.wake() == []


# --- the wire --------------------------------------------------------------------------------


def _busy(world: World, cards: int, rounds: int, who: str = "owner") -> tuple[Away, list[str]]:
    ids = [world.card(f"Card {n}") for n in range(cards)]
    board = Away(world, who)
    for n in range(rounds):
        for i in ids:
            world.patch(f"/items/{i}", body_md=f"Round {n}. " + "word " * 80)
            world.post(f"/items/{i}/comments", body_md=f"Round {n}. " + "said " * 80)
    return board, ids


def _counted(run):
    ran = []

    def on_exec(_conn, _cursor, statement, params, *_):
        ran.append((statement, params))

    event.listen(slate_db.engine, "before_cursor_execute", on_exec)
    try:
        return run(), ran
    finally:
        event.remove(slate_db.engine, "before_cursor_execute", on_exec)


@pytest.mark.parametrize("who", ROLES)
def test_catching_up_costs_the_cards_that_changed_not_the_steps(world, who):
    board, ids = _busy(world, cards=3, rounds=2, who=who)
    (first, _), few = _counted(board.replay)
    for n in range(20):
        for i in ids:
            world.patch(f"/items/{i}", title=f"Again {n} {i}")
    (second, _), many = _counted(board.replay)
    assert [m["ids"] for m in first] == [m["ids"] for m in second] == [ids]
    assert len(few) == len(many)

    plain, _ = board.replay(coalesce=False)
    assert len(str(plain)) > 50 * len(str(second))

    with slate_db.engine.connect() as conn:
        plan = [
            row[3]
            for statement, params in many
            if statement.lstrip().startswith(("SELECT", "WITH"))
            for row in conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", params)
        ]
    log = [step for step in plan if " events" in step]
    assert log and all(step.startswith("SEARCH events") for step in log), log


def test_everything_that_is_not_a_card_change_is_replayed_as_before(world):
    board = Away(world, "owner")
    card = world.card("Work")
    world.post("/channels/general/messages", body_md="Hello all")
    world.patch(f"/lists/{world.list['id']}", name="Renamed")
    world.post(f"/items/{card}/read")
    plain, was_ready = board.replay(coalesce=False)
    sent, ready = board.replay()
    assert sent[0] == {"type": "items.changed", "ids": [card]}
    assert "id" not in sent[0]  # never the cursor of a reconnect
    card_types = {"item.created", "item.updated", "item.assigned"}
    assert sent[1:] == [m for m in plain if m["type"] not in card_types]
    assert ready == was_ready


def test_only_a_reader_that_asks_and_follows_everything_is_told_this_way(world, client, alex):
    board, _ = _busy(world, cards=1, rounds=1)
    plain, _ = board.replay(coalesce=False)
    assert [m["type"] for m in plain if m["type"] == "items.changed"] == []

    async def filtered():
        gate = access.EventGate(world.get(alex, "/me")["account"]["id"])
        with slate_db.SessionLocal() as s:
            gate.load(s)
        filters = events_api.Filters.parse("item.updated", None)
        out = []
        stream = events_api.payloads(board.since, filters, gate, coalesce=True)
        async for m in stream:
            if isinstance(m, events_api.Ready):
                await stream.aclose()
                return out
            out.append(m["type"])

    assert set(asyncio.run(filtered())) == {"item.updated"}


def test_a_cursor_the_log_no_longer_holds_still_resets(world):
    board, _ = _busy(world, cards=1, rounds=1)
    sent, ready = board.replay(since="000000000001")
    assert sent == [] and ready.reset
    assert board.replay(since=_cursor()) == ([], events_api.Ready(_cursor(), ready.generation))


def test_a_change_made_while_catching_up_is_not_lost(world, monkeypatch):
    """A card changed after the ids were read and before the rest was: it is neither in the ids
    nor left out of what follows, because the replay stops where the ids stop."""
    board, (card,) = _busy(world, cards=1, rounds=1)
    late = []
    read = events_api._read_page

    def racing(since, filters, gate=None):
        if not late:
            late.append(world.card("Made meanwhile"))
        return read(since, filters, gate)

    monkeypatch.setattr(events_api, "_read_page", racing)
    sent, ready = board.replay()
    assert sent == [{"type": "items.changed", "ids": [card]}]
    monkeypatch.undo()
    after, _ = board.replay(since=ready.cursor)
    assert after[0] == {"type": "items.changed", "ids": late}


# --- the board that stayed connected -----------------------------------------------------------


@pytest.mark.parametrize("purged", (False, True))
def test_a_connected_guest_hears_of_a_card_deleted_for_good_only_in_its_own_lists(world, purged):
    ids = [world.card("Theirs"), world.card("Not theirs", world.secret)]
    if purged:
        for i in ids:
            world.post(f"/items/{i}/trash")
    since = _cursor()
    for i in ids:
        if purged:
            world.post(f"/items/{i}/purge")
        else:
            world.call("DELETE", f"/items/{i}")
    with slate_db.SessionLocal() as s:
        gate = access.EventGate(world.guest["id"])
        gate.load(s)
        gone = s.scalars(select(Event).where(Event.id > since, Event.item_id.in_(ids))).all()
        heard = [ev.item_id for ev in gone if gate.project(s, event_payload(ev)) is not None]
    assert len(gone) == 2
    assert heard == ids[:1]
