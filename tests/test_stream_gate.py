"""The live stream rechecks credentials on every event but recomputes access only when reach
may have changed, and one token cannot hold an unbounded number of streams."""

from __future__ import annotations

from datetime import UTC, timedelta

import pytest
from sqlalchemy import event, select

from conftest import raw_write
from slate import db as slate_db
from slate.api import events as events_api
from slate.models import ISO_FORMAT, Event, Source, Token, utcnow
from slate.service import access
from slate.service.bus import bus
from slate.service.core import Actor, apply_change

API = "/api/v1"


def _gate(client, headers):
    me = client.get(f"{API}/me", headers=headers).json()
    with slate_db.SessionLocal() as s:
        token_id = s.scalar(
            select(Token.id).where(Token.account_id == me["account"]["id"]).limit(1)
        )
        mark = events_api._reach_mark()
        gate = access.EventGate(me["account"]["id"], token_id)
        gate.load(s)
    events_api._fresh(gate, mark)
    return gate, token_id


def _burst(gate, size):
    """Record `size` events in one change; the cursor before them and their ids."""
    with slate_db.SessionLocal() as s:
        since = s.scalar(select(Event.id).order_by(Event.id.desc()).limit(1))
        with apply_change(s, Actor(account_id=gate.account_id, source=Source.api)) as cx:
            for n in range(size):
                cx.record("item.updated", after={"n": n})
        return since, list(s.scalars(select(Event.id).where(Event.id > since).order_by(Event.id)))


def _statements(run):
    """`run()` and the `(statement, parameters)` it sent."""
    ran = []

    def on_exec(_conn, _cursor, statement, params, *_):
        ran.append((statement, params))

    event.listen(slate_db.engine, "before_cursor_execute", on_exec)
    try:
        return run(), ran
    finally:
        event.remove(slate_db.engine, "before_cursor_execute", on_exec)


def _payload(kind="item.updated"):
    return {"id": "zzzzzzzzzzzz", "type": kind, "item_id": None, "subject_id": None}


def test_live_events_do_not_recompute_access_each_time(client, alex, monkeypatch, make_account):
    _, member = make_account("member", ("read",), kind="person")
    gate, token_id = _gate(client, member)
    calls = []
    real = access.compute
    monkeypatch.setattr(access, "compute", lambda *a, **k: calls.append(1) or real(*a, **k))
    for _ in range(50):
        events_api._gate_check(gate, _payload())
    assert calls == []
    events_api._gate_check(gate, _payload("share.created"))  # reach may have changed
    assert len(calls) == 1
    # A reach change anywhere in Slate (one this stream was never sent) counts too.
    monkeypatch.setitem(bus.last_id_by_family, "share", "zzzzzzzzzzzz")
    events_api._gate_check(gate, _payload())
    assert len(calls) == 2
    events_api._gate_check(gate, _payload())
    assert len(calls) == 2


def test_a_revoked_token_is_cut_off_at_the_next_event(client, alex, make_account):
    _, member = make_account("member", ("read",), kind="person")
    gate, token_id = _gate(client, member)
    events_api._gate_check(gate, _payload())
    assert not gate.denied
    assert client.delete(f"{API}/tokens/{token_id}", headers=alex).status_code == 204
    events_api._gate_check(gate, _payload())
    assert gate.denied


def test_one_account_holds_a_bounded_number_of_streams(client, alex, monkeypatch):
    gate, _ = _gate(client, alex)
    monkeypatch.setattr(events_api.open_streams, "each", 1)
    with events_api.open_streams.hold(gate.account_id):
        for path in ("events", "checkin"):  # one count for both doors
            r = client.get(f"{API}/{path}/stream", headers=alex)
            assert r.status_code == 429 and "streams" in r.json()["detail"]


def test_a_heartbeat_seeks_both_ends_of_the_log_and_never_scans_it(client, alex):
    """Every open stream runs `_db_state` every 15 s, so its cost must not grow with the log."""
    gate, _ = _gate(client, alex)
    _burst(gate, 20)
    with slate_db.SessionLocal() as s:
        ids = list(s.scalars(select(Event.id).order_by(Event.id)))
    state, ran = _statements(lambda: events_api._db_state(ids[3], gate))
    assert state == (ids[-1], ids[0], True, False)
    assert len(ran) == 1  # the log, the cursor, the account and the token together

    with slate_db.engine.connect() as conn:
        plan = [
            row[3]
            for statement, params in ran
            for row in conn.exec_driver_sql(f"EXPLAIN QUERY PLAN {statement}", params)
        ]
    on_log = [step for step in plan if " events" in step]
    assert len(on_log) == 3  # the oldest id, the newest id, the cursor
    assert all(step.startswith("SEARCH events") for step in on_log), on_log


def test_an_empty_log_has_no_newest_id_and_no_generation(db):
    assert events_api._db_state() == ("", "", True, False)
    assert events_api._db_state("0") == ("", "", True, False)
    assert events_api._db_state("missing") == ("", "", False, False)


def test_a_burst_checks_the_credentials_once_not_once_per_event(client, make_account):
    _, member = make_account("member", ("read",), kind="person")
    gate, _ = _gate(client, member)
    counts = []
    for size in (5, 60):
        since, ids = _burst(gate, size)
        (out, cursor, more, cut_off), ran = _statements(
            lambda since=since: events_api._read_live_batch(since, gate)
        )
        assert [p["id"] for p in out] == ids
        assert (cursor, more, cut_off) == (ids[-1], False, False)
        counts.append(len(ran))
    assert counts[0] == counts[1]


@pytest.mark.parametrize(
    "lapse",
    [
        "UPDATE tokens SET revoked_at = '2020-01-01T00:00:00Z' WHERE id = :token",
        "UPDATE tokens SET expires_at = '2020-01-01T00:00:00Z' WHERE id = :token",
        "UPDATE accounts SET disabled_at = '2020-01-01T00:00:00Z' WHERE id = :account",
    ],
)
@pytest.mark.parametrize("reload", [False, True])
@pytest.mark.parametrize("at", [1, 5])
def test_a_lapse_while_a_burst_is_read_sends_none_of_it(
    client, make_account, monkeypatch, lapse, at, reload
):
    """Written behind the service layer, so no event says so: only the check itself can tell."""
    _, member = make_account("member", ("read",), kind="person")
    gate, token_id = _gate(client, member)
    since, ids = _burst(gate, 5)
    if reload:  # the burst recomputes access first, which reads the same two rows
        del events_api._gate_loaded[gate]
    real, seen = gate.project, []

    def project(session, payload):
        seen.append(payload["id"])
        if len(seen) == at:
            params = {"token": token_id, "account": gate.account_id}
            raw_write(lapse, {k: v for k, v in params.items() if f":{k}" in lapse})
        return real(session, payload)

    monkeypatch.setattr(gate, "project", project)
    assert events_api._read_live_batch(since, gate) == ([], ids[-1], False, True)
    assert gate.denied and len(seen) >= at


REVOKED = "UPDATE tokens SET revoked_at = '2020-01-01T00:00:00.000000Z' WHERE id = :token"
EXPIRES = "UPDATE tokens SET expires_at = :at WHERE id = :token"
DISABLED = "UPDATE accounts SET disabled_at = '2020-01-01T00:00:00.000000Z' WHERE id = :account"


def _write(gate, sql, **params):
    """Behind the service layer, so that no event says so."""
    known = {"token": gate.token_id, "account": gate.account_id, **params}
    raw_write(sql, {k: v for k, v in known.items() if f":{k}" in sql})


def _stored(at):
    return at.astimezone(UTC).strftime(ISO_FORMAT)


@pytest.mark.parametrize("cursor", [None, "", "0", "newest", "zzzzzzzzzzzz"])
def test_a_heartbeat_tells_who_is_cut_off_whatever_the_cursor(client, alex, make_account, cursor):
    now = utcnow()
    changes = {
        "nothing": (None, False),
        "expires later": ((EXPIRES, _stored(now + timedelta(minutes=5))), False),
        "revoked": ((REVOKED, None), True),
        "expired": ((EXPIRES, _stored(now - timedelta(seconds=1))), True),
        "disabled": ((DISABLED, None), True),
    }
    gates = {}
    for n, (name, (change, _)) in enumerate(changes.items()):
        _, headers = make_account(f"reader-{n}", ("read",))
        gates[name], _ = _gate(client, headers)
        if change:
            _write(gates[name], change[0], at=change[1])
    account = gates["nothing"].account_id
    gates["no token"] = access.EventGate(account)
    gates["unknown token"] = access.EventGate(account, "zzzzzzzzzzzz")
    gates["unknown account"] = access.EventGate("zzzzzzzzzzzz")
    gates["disabled, no token"] = access.EventGate(gates["disabled"].account_id)
    newest = events_api._newest_id()
    valid = cursor != "zzzzzzzzzzzz"
    said = {
        name: events_api._db_state(newest if cursor == "newest" else cursor, gate)
        for name, gate in gates.items()
    }
    assert {state[2] for state in said.values()} == {valid}
    assert {name for name, state in said.items() if not state[3]} == {
        "nothing",
        "expires later",
        "no token",
    }


@pytest.mark.parametrize("lapse", [REVOKED, EXPIRES, DISABLED])
async def test_a_quiet_stream_ends_at_the_first_heartbeat_after_a_lapse(
    client, make_account, monkeypatch, lapse
):
    """No event wakes the stream, so only the heartbeat can notice."""
    monkeypatch.setattr(events_api, "PING_SECONDS", 0.01)
    _, member = make_account("member", ("read",), kind="person")
    gate, _ = _gate(client, member)
    frames = events_api.payloads(None, events_api.Filters(), gate)
    assert isinstance(await anext(frames), events_api.Ready)
    for _ in range(3):
        assert isinstance(await anext(frames), events_api.Heartbeat)
    _write(gate, lapse, at=_stored(utcnow()))
    assert await anext(frames, None) is None
