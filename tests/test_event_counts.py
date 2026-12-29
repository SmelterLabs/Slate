"""How many events there are (`GET /stats`, `GET /health`): the number a reader's filter gives,
without opening the log to get it."""

from __future__ import annotations

import pytest
from sqlalchemy import func, insert, select

from conftest import API
from measure import steps
from slate.docgen import EVENT_DOCS
from slate.ids import new_id
from slate.models import Account, Event, Source, Token, utcnow
from slate.service import access, health
from slate.service.core import Actor, apply_change


@pytest.fixture
def actor(client, alex) -> Actor:
    return Actor(client.get(f"{API}/me", headers=alex).json()["account"]["id"], Source.api)


def _log(db, actor, rows):
    """Events as given, over the defaults of an ordinary one."""
    base = {"actor_id": actor.account_id, "source": Source.api, "at": utcnow()}
    with apply_change(db, actor) as cx:
        db.execute(insert(Event), [base | {"id": "0" + new_id()[1:]} | row for row in rows])
        cx.record("test.seeded")


@pytest.mark.parametrize("path", ["/stats", "/health"])
def test_a_longer_log_does_not_slow_the_reports(client, alex, actor, db, path):
    def read():
        r = client.get(f"{API}{path}", headers=alex)
        assert r.status_code == 200, r.text
        return r.json()

    def grow(n):
        _log(db, actor, [{"type": "item.updated", "subject_id": new_id()} for _ in range(n)])

    grow(100)
    read()
    _, few = steps(db, read)
    grow(2000)
    _, many = steps(db, read)
    assert many < few * 1.5 + 200, f"{few} -> {many}"


def _private_things(client, headers, card, name):
    """A saved view and a template nobody else may see, and a shared one of each."""
    view = {"scope_kind": "everything", "config": {"layout": "list"}}
    for shared in (False, True):
        for path, body in (("views", view), (f"templates/from-item/{card['id']}", {})):
            r = client.post(
                f"{API}/{path}",
                json={"name": f"{name} {shared}", "shared": shared, **body},
                headers=headers,
            )
            assert r.status_code == 201, r.text


def test_the_count_is_what_the_reader_may_see(client, alex, todo, make_account, actor, db):
    card = client.post(
        f"{API}/items", json={"list_id": todo["id"], "title": "Milk"}, headers=alex
    ).json()
    people = {"alex": alex}
    for handle, role in (("second-admin", "admin"), ("member", "member"), ("guest", "guest")):
        account, _ = make_account(handle, kind="person")
        url = f"{API}/accounts/{account['id']}"
        r = client.put(f"{url}/role", json={"role": role}, headers=alex)
        assert r.status_code == 200, r.text
        scopes = ["read", "write", "admin"] if role == "admin" else ["read", "write"]
        token = client.post(f"{url}/tokens", json={"scopes": scopes}, headers=alex).json()
        people[handle] = {"Authorization": f"Bearer {token['token']}"}
        if role != "guest":
            _private_things(client, people[handle], card, handle)
    _private_things(client, alex, card, "alex")
    db.expire_all()
    # One of every type there is, by somebody else: a filter on a new type must be counted too.
    member = db.scalar(select(Account.id).where(Account.handle == "member"))
    _log(db, actor, [{"type": type_, "actor_id": member} for type_ in EVENT_DOCS])
    # Rows as an older version or an import may have left them: nothing to say whose they are.
    odd = [None, {}, {"shared": None}, {"shared": False}, {"shared": True}, [], "gone"]
    _log(
        db,
        actor,
        [
            {"type": f"{kind}.updated", "after_json": body}
            for kind in ("view", "template")
            for body in odd
        ]
        + [{"type": "view.updated"}, {"type": "template.updated"}]
        + [{"type": "viewer.noted"}, {"type": "view"}, {"type": "templates.noted"}],
    )
    filtered = select(func.count()).select_from(Event)
    total = db.scalar(filtered)
    assert access.count_events(db) == total  # Slate itself reads everything

    counts = {}
    for account in db.scalars(select(Account)).all():
        for token in (
            None,
            Token(scopes="read"),
            Token(scopes="admin", limit_json={"level": "view"}),
        ):
            with access.reading_as(db, access.compute(db, account, token)):
                seen = access.count_events(db)
                assert seen == db.scalar(filtered), (account.handle, token and token.scopes)
            if token is None:
                counts[account.handle] = seen
    # Somebody else's private view and template are left out of an owner's number too.
    assert counts["guest"] < counts["member"] < counts["alex"] < total
    assert counts["second-admin"] < total

    # The reports give that number, to those who may read them.
    for handle in ("alex", "second-admin"):
        me = db.scalar(select(Account).where(Account.handle == handle))
        for path, find in (
            ("stats", lambda b: b["events"]),
            ("health", lambda b: b["db"]["events"]),
        ):
            body = client.get(f"{API}/{path}", headers=people[handle])
            assert body.status_code == 200, body.text
            with access.reading_as(db, me):
                assert find(body.json()) == db.scalar(filtered), (handle, path)
    for handle in ("member", "guest"):
        for path in ("stats", "health"):
            assert client.get(f"{API}/{path}", headers=people[handle]).status_code == 403


def test_the_open_health_address_says_only_the_verdict(client, alex):
    assert set(client.get("/health").json()) == {"status", "at"}


def test_removed_push_devices_are_the_viewers_own_of_the_past_week(
    client, alex, make_account, actor, db
):
    other = make_account("member", kind="person")[0]["id"]
    old = utcnow().replace(year=utcnow().year - 1)
    _log(
        db,
        actor,
        [
            {"type": "push.expired"},
            {"type": "push.expired"},
            {"type": "push.expired", "at": old},
            {"type": "push.expired", "actor_id": other},
            {"type": "push.subscribed"},
        ],
    )
    viewer = db.get(Account, actor.account_id)
    checks = {c["key"]: c for c in health.report(db, viewer=viewer)["checks"]}
    assert checks["push_removed_7d"]["detail"] == "2"
