"""Two people do the same, or the opposite, at the same moment. Each request first runs up to the
write lock, so both have looked before either has written; then they go one after the other. The
second must be judged by what the first one left, and must never end in a server error."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import sessionmaker

from measure import ARRIVES, wait_until
from slate import db
from slate.models import (
    Account,
    Base,
    Comment,
    Doc,
    Event,
    Favorite,
    Item,
    ItemLink,
    List,
    Message,
    MessageReaction,
    PushSubscription,
    Recurrence,
    Reminder,
    Section,
    Share,
    Source,
    Status,
    WorkspaceSetting,
)
from slate.service import (
    access,
    accounts,
    chat,
    checklists,
    collaboration,
    comments,
    core,
    doc_pages,
    favorites,
    human_auth,
    items,
    links,
    lists,
    permissions,
    push,
    recurrences,
    reminders,
    sections,
    tags,
    trash,
    watchers,
    workspace_settings,
)
from slate.service.core import Actor
from slate.service.errors import Conflict, Invalid, NotFound

HELD_ROWS = (Account, Section, List, Status, Item, ItemLink, Comment, Message, Recurrence, Share)


class Door:
    """The write lock, counting who has come to it."""

    def __init__(self, lock) -> None:
        self.lock, self.came = lock, set()

    def __enter__(self):
        self.came.add(threading.current_thread())
        return self.lock.__enter__()

    def __exit__(self, *exc):
        return self.lock.__exit__(*exc)

    def acquire(self, blocking: bool = True) -> bool:
        return self.lock.acquire(blocking=blocking)

    def release(self) -> None:
        self.lock.release()


@pytest.fixture
def at(tmp_path, monkeypatch):
    """A workspace in a file, so that every request has a connection of its own."""
    engine = db.make_engine(f"sqlite+pysqlite:///{(tmp_path / 'slate.db').as_posix()}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    door = Door(core.write_lock)
    monkeypatch.setattr(core, "write_lock", door)

    def together(*calls):
        """What each call returned or raised, when all looked before any of them wrote."""
        got: list = [None] * len(calls)
        done = set()

        def run(n, call):
            try:
                with Session() as s:
                    # A request may hold any row from before the lock: what it knows is old.
                    held = [s.scalars(select(model)).all() for model in HELD_ROWS]
                    got[n] = call(s)
                    del held
            except Exception as exc:  # noqa: BLE001 - what it raised is the answer
                got[n] = exc
            finally:
                done.add(threading.current_thread())

        door.came.clear()
        threads = [threading.Thread(target=run, args=pair) for pair in enumerate(calls)]
        with door.lock:
            for thread in threads:
                thread.start()
            wait_until(lambda: len(door.came | done) == len(calls), "every call at the lock")
        for thread in threads:
            thread.join(ARRIVES)
            assert not thread.is_alive()
        return got

    home = threading.current_thread()
    with Session() as s:
        owner, token, _ = accounts.bootstrap(
            s, handle="alex", display_name="Alex", seed_starter=False
        )
        me = Actor(owner.id, Source.api)
        section = sections.create_section(s, me, name="Work", audience="work")
        board = lists.create_list(s, me, section_id=section.id, name="Board")
        cards = [items.create_item(s, me, list_id=board.id, title=f"Card {n}").id for n in range(4)]
        agent = accounts.create_account(
            s, me, handle="my-agent", display_name="My agent", kind="agent"
        )

        @event.listens_for(s, "do_orm_execute")
        def _own_thread_only(_state) -> None:
            # A row of this session read by a call would be two threads on one connection.
            assert threading.current_thread() is home, "a call reads through the test's session"

        owner_id, token_id = owner.id, token.id

        def by(session):
            """Alex signed in on `session`, as each request loads its own caller."""
            return accounts.Principal(
                account=session.get(Account, owner_id),
                scopes=frozenset({"admin"}),
                token_id=token_id,
            )

        yield SimpleNamespace(
            s=s,
            me=me,
            by=by,
            agent=agent.id,
            robot=Actor(agent.id, Source.api),
            section=section.id,
            board=board.id,
            cards=cards,
            together=together,
            events=lambda *types: s.scalar(
                select(func.count()).select_from(Event).where(Event.type.in_(types))
            ),
            count=lambda model, *where: s.scalar(
                select(func.count()).select_from(model).where(*where)
            ),
        )
    engine.dispose()


def twice(at, call):
    return at.together(call, call)


def refused(got, kind=Invalid):
    """One went through, and the other was told why not."""
    assert sorted(isinstance(g, Exception) for g in got) == [False, True], got
    assert [type(g) for g in got if isinstance(g, Exception)] == [kind], got


def both(got):
    assert not [g for g in got if isinstance(g, Exception)], got


# --- Links ---------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["blocks", "relates", "duplicate_of"])
def test_the_same_link_twice_is_one_link(at, kind):
    a, b, *_ = at.cards
    both(twice(at, lambda s: links.add_link(s, at.me, a, kind=kind, other_id=b).id))
    assert at.count(ItemLink) == 1
    assert at.events("item.linked") == 2  # one on each side, once


def test_the_same_link_from_its_two_ends_is_one_link(at):
    a, b, *_ = at.cards
    both(
        at.together(
            lambda s: links.add_link(s, at.me, a, kind="blocks", other_id=b).id,
            lambda s: links.add_link(s, at.me, b, kind="blocked_by", other_id=a).id,
        )
    )
    assert at.count(ItemLink) == 1


@pytest.mark.parametrize("size", [2, 3, 4])
def test_links_that_close_a_loop_are_not_all_taken(at, size):
    ring = at.cards[:size]
    got = at.together(
        *(
            lambda s, a=a, b=b: links.add_link(s, at.me, a, kind="blocks", other_id=b).id
            for a, b in zip(ring, ring[1:] + ring[:1], strict=True)
        )
    )
    assert [type(g) for g in got if isinstance(g, Exception)] == [Invalid], got
    assert at.count(ItemLink) == size - 1
    blocked = at.s.scalars(select(Item.id).where(Item.blocked_since.is_not(None))).all()
    assert len(blocked) == size - 1  # so one card is free to start


def test_a_link_removed_twice_is_removed_once(at):
    a, b, *_ = at.cards
    links.add_link(at.s, at.me, a, kind="blocks", other_id=b)
    both(twice(at, lambda s: links.remove_link(s, at.me, a, kind="blocks", other_id=b).id))
    assert at.count(ItemLink) == 0 and at.events("item.unlinked") == 2


def test_a_link_to_a_card_deleted_meanwhile_is_refused(at):
    a, b, *_ = at.cards
    got = at.together(
        lambda s: items.delete_item(s, at.me, b),
        lambda s: links.add_link(s, at.me, a, kind="blocks", other_id=b).id,
    )
    assert at.count(ItemLink) == 0
    assert [type(g) for g in got if isinstance(g, Exception)] in ([], [NotFound]), got


def test_inside_a_larger_change_what_it_did_so_far_stays(at):
    a, b, *_ = at.cards
    with core.apply_change(at.s, at.me) as cx:
        cx.set(at.s.get(Item, a), "title", "Renamed", "item.updated")
        links.add_link(at.s, at.me, a, kind="blocks", other_id=b)
        assert at.s.get(Item, a).title == "Renamed"
    at.s.expire_all()
    assert at.s.get(Item, a).title == "Renamed" and at.count(ItemLink) == 1


# --- A name, an address or a place only one can have ---------------------------------------


def test_a_name_taken_meanwhile_is_a_conflict(at):
    make = {
        "tag": lambda s: tags.create_tag(s, at.me, name="urgent").id,
        "section": lambda s: sections.create_section(s, at.me, name="Home", audience="work").id,
        "list": lambda s: lists.create_list(s, at.me, section_id=at.section, name="Ideas").id,
        "account": lambda s: (
            accounts.create_account(
                s, at.me, handle="other-agent", display_name="Other", kind="agent"
            ).id
        ),
        "personal agent": lambda s: (
            accounts.create_personal_agent(
                s, at.me, by=at.by(s), handle="helper-agent", display_name="Helper"
            ).id
        ),
        "address": lambda s: (
            collaboration.issue(
                s,
                at.me,
                by=at.by(s),
                handle=f"sam-{threading.get_ident()}",
                display_name="Sam",
                role="member",
                email="sam@example.com",
            )[0].id
        ),
    }
    for what, call in make.items():
        try:
            refused(twice(at, call), Conflict)
        except AssertionError as exc:
            raise AssertionError(f"{what}: {exc}") from exc


def test_an_address_two_accounts_ask_for_is_a_conflict(at):
    people = [
        accounts.create_account(at.s, at.me, handle=h, display_name=h, kind="person").id
        for h in ("sam", "kim")
    ]
    got = at.together(
        *(
            lambda s, p=p: (
                human_auth.set_email(s, at.me, account_id=p, email="us@example.com", by=at.by(s)).id
            )
            for p in people
        )
    )
    refused(got, Conflict)


def test_new_cards_with_the_same_new_tag_share_it(at):
    both(
        twice(
            at,
            lambda s: items.create_item(s, at.me, list_id=at.board, title="New", tags=["fresh"]).id,
        )
    )
    assert at.events("tag.created") == 1


def test_what_is_added_at_once_gets_a_place_of_its_own(at):
    cl = checklists.create_checklist(at.s, at.me, at.cards[0]).id
    entries = twice(at, lambda s: checklists.add_entry(s, at.me, cl, title="Step").position)
    assert sorted(entries) == [0, 1]
    pages = twice(at, lambda s: doc_pages.create_doc(s, at.me, title="P", list_id=at.board).id)
    both(pages)
    assert sorted(at.s.scalars(select(Doc.position))) == [0, 1]
    kids = twice(
        at,
        lambda s: [i.position for i in items.split(s, at.me, at.cards[0], [{"title": "x"}] * 2)],
    )
    both(kids)
    assert len({p for made in kids for p in made}) == 4
    n = iter(range(9))
    got = twice(
        at,
        lambda s: sections.create_section(s, at.me, name=f"Part {next(n)}", audience="work").id,
    )
    both(got)
    places = [sections.get_section(at.s, i).position for i in got]
    assert len(set(places)) == 2
    got = twice(
        at,
        lambda s: lists.create_list(s, at.me, section_id=at.section, name=f"Part {next(n)}").id,
    )
    both(got)
    assert len({lists.get_list(at.s, i).position for i in got}) == 2


# --- Done twice is the same as done once ---------------------------------------------------


def test_a_double_tap_is_one_tap(at, monkeypatch):
    monkeypatch.setattr(push, "endpoint_allowed", lambda host: True)
    monkeypatch.setattr(push, "_check_keys", lambda *_: None)
    monkeypatch.setattr(push.outbound, "check_target", lambda *_: None)
    card = at.cards[0]
    note = comments.add_comment(at.s, at.me, card, body_md="Hello").id
    said = chat.post(at.s, at.me, "general", body_md="Hello").id
    items.update_item(at.s, at.me, card, {"due_at": "2030-01-01T10:00:00Z"})
    share = {"account_id": at.agent, "scope_kind": "list", "scope_id": at.board}
    taps = {
        "comment.reacted": lambda s: comments.react(s, at.me, note, emoji="👍").id,
        "comment.unreacted": lambda s: comments.unreact(s, at.me, note, emoji="👍").id,
        "message.reacted": lambda s: chat.react(s, at.me, said, emoji="👍").id,
        "message.unreacted": lambda s: chat.unreact(s, at.me, said, emoji="👍").id,
        "item.watched": lambda s: len(watchers.watch(s, at.me, card, "my-agent")),
        "item.unwatched": lambda s: len(watchers.unwatch(s, at.me, card, "my-agent")),
        "favorite.added": lambda s: favorites.add_favorite(s, at.me, kind="item", target_id=card),
        "item.reminder_set": lambda s: reminders.add_reminder(s, at.me, card, before_minutes=5),
        "share.granted": lambda s: permissions.share(s, at.me, by=at.by(s), level="edit", **share),
        "share.revoked": lambda s: permissions.share(s, at.me, by=at.by(s), level=None, **share),
    }
    for kind, call in taps.items():
        before = at.events(kind)
        got = twice(at, call)
        assert not [g for g in got if isinstance(g, Exception)], (kind, got)
        assert at.events(kind) == before + 1, kind
    assert at.count(Favorite) == at.count(Reminder) == 1
    assert at.count(MessageReaction) == at.count(Share) == 0
    keys = {"endpoint": "https://push.example.com/x", "p256dh": "k", "auth": "a"}
    both(twice(at, lambda s: push.subscribe(s, at.me, **keys).id))
    assert at.count(PushSubscription) == 1


def test_a_message_becomes_one_task(at):
    said = chat.post(at.s, at.me, "general", body_md="Fix the gate").id
    refused(twice(at, lambda s: chat.make_task(s, at.me, said, list_id=at.board).id))
    assert at.events("message.task_created") == 1


def test_a_deleted_message_keeps_no_words(at):
    said = chat.post(at.s, at.me, "general", body_md="Secret").id
    got = at.together(
        lambda s: chat.delete(s, at.me, said).id,
        lambda s: chat.edit(s, at.me, said, body_md="Secret, again").id,
    )
    assert [type(g) for g in got if isinstance(g, Exception)] in ([], [Invalid]), got
    kept = at.s.get(Message, said, populate_existing=True)
    assert kept.deleted_at is not None and kept.body_md == ""


def test_a_question_is_answered_once(at):
    card = at.cards[0]
    ask = comments.add_comment(
        at.s,
        at.robot,
        card,
        body_md="Red or blue?",
        assignee="alex",
        ask={"questions": [{"question": "Red or blue?", "options": ["red", "blue"]}]},
    )
    ask_id = ask.id
    got = at.together(
        *(
            lambda s, o=o: comments.answer(s, at.me, ask_id, option=o).body_md
            for o in ("red", "blue")
        )
    )
    refused(got, Conflict)
    assert at.count(Comment, Comment.author_id == at.me.account_id) == 1


def test_two_answers_to_different_questions_are_both_kept(at):
    ask = comments.add_comment(
        at.s,
        at.robot,
        at.cards[0],
        body_md="Two things",
        assignee="alex",
        ask={
            "questions": [
                {"id": "colour", "question": "Colour?", "options": ["red", "blue"]},
                {"id": "size", "question": "Size?", "options": ["small", "large"]},
            ]
        },
    )
    ask_id = ask.id
    both(
        at.together(
            lambda s: comments.answer(s, at.me, ask_id, question_id="colour", option="red").id,
            lambda s: comments.answer(s, at.me, ask_id, question_id="size", option="large").id,
        )
    )
    at.s.refresh(ask)
    assert {q["id"]: q["answer"] for q in ask.ask_json["questions"]} == {
        "colour": "red",
        "size": "large",
    }
    assert ask.resolved_at is not None


def test_two_settings_changed_at_once_are_both_kept(at):
    both(
        at.together(
            lambda s: workspace_settings.set_schedule(s, at.me, timezone="Europe/Paris"),
            lambda s: workspace_settings.set_schedule(s, at.me, agent_start_time="07:30"),
        )
    )
    kept = at.s.get(WorkspaceSetting, workspace_settings.KEY).value_json
    assert (kept["timezone"], kept["agent_start_time"]) == ("Europe/Paris", "07:30")
    both(
        at.together(
            lambda s: accounts.set_prefs(s, at.me, {"theme": "dark"}),
            lambda s: accounts.set_prefs(s, at.me, {"density": "compact"}),
        )
    )
    prefs = at.s.get(Account, at.me.account_id, populate_existing=True).prefs_json
    assert (prefs.get("theme"), prefs.get("density")) == ("dark", "compact")


# --- Limits on where things may be ---------------------------------------------------------


def test_a_project_agent_stays_in_one_project(at):
    robot = accounts.create_account(
        at.s, at.me, handle="other-agent", display_name="Other", kind="agent", role="guest"
    ).id
    home = sections.create_section(at.s, at.me, name="Home", audience="work").id
    got = at.together(
        *(
            lambda s, p=p: (
                permissions.share(
                    s,
                    at.me,
                    by=at.by(s),
                    account_id=robot,
                    scope_kind="section",
                    scope_id=p,
                    level="edit",
                ).id
            )
            for p in (at.section, home)
        )
    )
    refused(got)
    assert len(access.agent_projects(at.s, robot)) == 1


def test_an_agent_made_a_guest_has_one_project(at):
    home = sections.create_section(at.s, at.me, name="Home", audience="work").id
    grant = {"account_id": at.agent, "scope_kind": "section", "level": "edit"}
    permissions.share(at.s, at.me, by=at.by(at.s), scope_id=home, **grant)
    refused(
        at.together(
            lambda s: permissions.share(s, at.me, by=at.by(s), scope_id=at.section, **grant).id,
            lambda s: (
                permissions.set_role(s, at.me, by=at.by(s), account_id=at.agent, role="guest").id
            ),
        )
    )


def test_a_subtask_lives_where_its_parent_went(at):
    other = lists.create_list(at.s, at.me, section_id=at.section, name="Other").id
    card = at.cards[0]
    for add in (
        lambda s: items.create_item(s, at.me, parent_id=card, title="Sub").id,
        lambda s: items.split(s, at.me, card, [{"title": "Sub"}])[0].id,
    ):
        both(
            at.together(
                lambda s, to=other: items.bulk_update(s, at.me, [card], {"list_id": to})[0].id,
                add,
            )
        )
        rows = at.s.execute(select(Item.list_id).where(Item.parent_id == card)).scalars()
        assert set(rows) == {other}
        other = at.board


def test_a_card_deleted_while_it_gets_a_subtask(at):
    for card, add in zip(
        at.cards,
        (
            lambda s, c: items.create_item(s, at.me, parent_id=c, title="Sub").id,
            lambda s, c: items.split(s, at.me, c, [{"title": "Sub"}])[0].id,
        ),
        strict=False,
    ):
        got = at.together(
            lambda s, c=card: items.delete_item(s, at.me, c),
            lambda s, c=card, add=add: add(s, c),
        )
        assert [type(g) for g in got if isinstance(g, Exception)] in ([Invalid], [NotFound]), got


def test_a_card_restored_meanwhile_is_not_deleted_for_good(at):
    for purge in (
        lambda s, card: trash.purge_item(s, at.me, card),
        lambda s, card: trash.empty_trash(s, at.me),
    ):
        card = items.create_item(at.s, at.me, list_id=at.board, title="Keep me").id
        trash.trash_items(at.s, at.me, [at.s.get(Item, card)])
        with core.write_lock.lock:
            core.write_lock.came.clear()
            failed = []

            def run(card=card, purge=purge, failed=failed):
                with sessionmaker(bind=at.s.get_bind(), expire_on_commit=False)() as s:
                    try:
                        purge(s, card)
                    except Invalid as exc:
                        failed.append(exc)

            thread = threading.Thread(target=run)
            thread.start()
            wait_until(lambda: core.write_lock.came, "the purge at the lock")
            trash.restore_items(at.s, at.me, [at.s.get(Item, card)])
        thread.join(ARRIVES)
        at.s.expire_all()
        assert at.s.get(Item, card) is not None and at.s.get(Item, card).trashed_at is None


def test_a_list_with_a_new_card_does_not_become_a_drawer(at):
    empty = lists.create_list(at.s, at.me, section_id=at.section, name="Empty").id
    refused(
        at.together(
            lambda s: items.create_item(s, at.me, list_id=empty, title="New").id,
            lambda s: lists.update_list(s, at.me, empty, kind="drawer").id,
        )
    )


def test_a_page_deleted_while_it_gets_a_subpage(at):
    page = doc_pages.create_doc(at.s, at.me, title="Plan", list_id=at.board).id
    doc_pages.archive_doc(at.s, at.me, page)
    got = at.together(
        lambda s: doc_pages.delete_doc(s, at.me, page),
        lambda s: doc_pages.create_doc(s, at.me, title="Part", parent_id=page).id,
    )
    assert [type(g) for g in got if isinstance(g, Exception)] in ([], [Invalid]), got


def test_a_card_put_on_a_status_while_it_is_removed(at):
    rows = lists.statuses_of(at.s, at.board)
    first, second = rows[0].id, rows[1].id
    items.update_item(at.s, at.me, at.cards[0], {"status": first})
    for card in at.cards[1:]:
        items.update_item(at.s, at.me, card, {"status": first})
    kept = [{"id": r.id, "name": r.name, "kind": r.kind.value} for r in rows if r.id != second]
    got = at.together(
        lambda s: items.update_item(s, at.me, at.cards[0], {"status": second}).id,
        lambda s: len(lists.set_statuses(s, at.me, at.board, kept)),
    )
    refused(got)
    assert at.count(Item, Item.status_id.not_in(select(Status.id))) == 0


def test_two_people_editing_the_statuses_at_once(at):
    rows = [
        {"id": r.id, "name": r.name, "kind": r.kind.value}
        for r in lists.statuses_of(at.s, at.board)
    ]
    both(
        twice(
            at,
            lambda s: len(
                lists.set_statuses(
                    s, at.me, at.board, [*rows[:1], {"name": "Waiting", "kind": "open"}, *rows[1:]]
                )
            ),
        )
    )
    assert at.count(Status, Status.list_id == at.board) == len(rows) + 1
    assert at.count(List, List.default_status_id.not_in(select(Status.id))) == 0


def test_a_card_is_one_rules_occurrence(at):
    rules = [
        recurrences.create_recurrence(
            at.s,
            at.me,
            list_id=at.board,
            title_template="Water",
            rrule="FREQ=DAILY",
            dtstart="2030-01-01",
        ).id
        for _ in range(2)
    ]
    for card in at.cards:
        items.update_item(at.s, at.me, card, {"due_at": "2030-01-05"})
    one, two, three, _ = at.cards
    refused(  # two cards of one day for one rule
        at.together(
            *(
                lambda s, c=c: recurrences.adopt_instance(s, at.me, rules[0], c).id
                for c in (one, two)
            )
        ),
        Conflict,
    )
    items.update_item(at.s, at.me, three, {"due_at": "2030-01-06"})
    refused(  # one card for two rules
        at.together(
            *(lambda s, r=r: recurrences.adopt_instance(s, at.me, r, three).id for r in rules)
        )
    )
