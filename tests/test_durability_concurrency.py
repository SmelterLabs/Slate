"""Durability, concurrency, transactional upgrade, backup/restore, outbox & quarantine tests."""

from __future__ import annotations

import asyncio
import threading
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from slate import cli, db
from slate.api import uploads
from slate.models import (
    AutomationActionReceipt,
    Base,
    Comment,
    Item,
    PoisonEvent,
    Source,
    StatusKind,
    WebhookOutbox,
    utcnow,
)
from slate.service import (
    accounts,
    automations,
    chat_files,
    cursors,
    doc_files,
    doc_pages,
    due,
    health,
    items,
    lists,
    sections,
)
from slate.service.core import Actor, apply_change, write_lock
from slate.service.errors import Invalid, Unavailable
from slate.settings import settings

# --- Helpers ----------------------------------------------------------------------------------


def _file_session_factory(tmp_path: Path):
    """Create a real WAL file-based SQLite engine & sessionmaker for true concurrency tests."""
    db_path = tmp_path / "concurrent.db"
    eng = db.make_engine(f"sqlite+pysqlite:///{db_path.as_posix()}")
    Base.metadata.create_all(eng)
    return eng, sessionmaker(bind=eng, expire_on_commit=False), db_path


def _seed_two_lists(session):
    owner, _, _ = accounts.bootstrap(session, handle="alex", display_name="Alex")
    actor = Actor(account_id=owner.id, source=Source.api)
    sec = sections.create_section(session, actor, name="Work", audience="work")
    l1 = lists.create_list(session, actor, section_id=sec.id, name="Alpha")
    l2 = lists.create_list(session, actor, section_id=sec.id, name="Beta")
    item = items.create_item(session, actor, list_id=l1.id, title="Task")
    return owner, actor, sec, l1, l2, item


# --- 1. Write-lock TOCTOU races & DB status/list invariant ------------------------------------


def test_db_triggers_reject_cross_list_status_commit(db):
    _owner, _actor, _sec, l1, l2, item = _seed_two_lists(db)
    l2_status = lists.statuses_of(db, l2.id)[0]

    with pytest.raises(Exception) as exc_info, db.get_bind().begin() as conn:
        conn.execute(
            text("UPDATE items SET status_id = :sid WHERE id = :iid"),
            {"sid": l2_status.id, "iid": item.id},
        )
    assert "item status does not belong to item list" in str(exc_info.value)


def test_move_item_to_status_rejects_wrong_list(db):
    _owner, actor, _sec, _l1, l2, item = _seed_two_lists(db)
    l2_status = lists.statuses_of(db, l2.id)[0]

    with pytest.raises(Invalid, match="does not belong to list"), apply_change(db, actor) as cx:
        lists.move_item_to_status(cx, item, l2_status)


def test_update_item_resolves_status_against_current_list_after_concurrent_move(tmp_path):
    """If an item moves to list B while Thread 2 waits on write_lock, Thread 2 resolves
    `status` against list B (refusing list A's status id, and resolving a status name in B)."""
    eng, Factory, _db_path = _file_session_factory(tmp_path)
    try:
        with Factory() as s:
            _owner, actor, _sec, l1, l2, item = _seed_two_lists(s)
            l1_done = next(st for st in lists.statuses_of(s, l1.id) if st.kind == StatusKind.done)
            l2_done = next(st for st in lists.statuses_of(s, l2.id) if st.kind == StatusKind.done)
            item_id, l2_id, l1_done_id, l2_done_id = item.id, l2.id, l1_done.id, l2_done.id

        # Hold write_lock while Thread 2 starts update_item with list 1's status ID.
        entered = threading.Event()
        errors: list[Exception] = []

        def worker_id():
            with Factory() as s2:
                # Open a stale read snapshot BEFORE acquiring write_lock.
                assert s2.get(Item, item_id).list_id != l2_id
                entered.set()
                try:
                    items.update_item(s2, actor, item_id, {"status": l1_done_id})
                except Exception as exc:  # noqa: BLE001
                    errors.append(exc)

        with write_lock:
            t = threading.Thread(target=worker_id)
            t.start()
            entered.wait(timeout=5)
            # Move item to l2 while worker_id is waiting for write_lock.
            with Factory() as s1:
                items.bulk_update(s1, actor, [item_id], {"list_id": l2_id})
        t.join(timeout=5)

        assert len(errors) == 1 and isinstance(errors[0], Invalid)
        with Factory() as check:
            reloaded = check.get(Item, item_id)
            assert reloaded.list_id == l2_id
            assert reloaded.status_id != l1_done_id

        # Now update by status NAME ("Done"): resolves against current list (l2).
        with Factory() as s3:
            items.update_item(s3, actor, item_id, {"status": "Done"})
            assert s3.get(Item, item_id).status_id == l2_done_id
    finally:
        eng.dispose()


def test_concurrent_bulk_add_tags_preserves_both_deltas(tmp_path):
    """Two concurrent bulk_update(add_tags=...) calls must not clobber each other's tag."""
    eng, Factory, _db_path = _file_session_factory(tmp_path)
    try:
        with Factory() as s:
            _owner, actor, _sec, _l1, _l2, item = _seed_two_lists(s)
            item_id = item.id

        barrier = threading.Barrier(2)
        errs: list[Exception] = []

        def add_one(tag_name: str):
            with Factory() as sx:
                # Force a pre-lock read transaction on both sessions.
                assert sx.get(Item, item_id) is not None
                barrier.wait(timeout=5)
                try:
                    items.bulk_update(sx, actor, [item_id], {"add_tags": [tag_name]})
                except Exception as exc:  # noqa: BLE001
                    errs.append(exc)

        t1 = threading.Thread(target=add_one, args=("alpha",))
        t2 = threading.Thread(target=add_one, args=("beta",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert not errs
        with Factory() as check:
            view = items.views(check, [check.get(Item, item_id)])[0]
            assert sorted(view["tags"]) == ["alpha", "beta"]
    finally:
        eng.dispose()


# --- 2. Durable SQLite, transactional migrations & verifiable backups -------------------------


def test_sqlite_synchronous_defaults_to_full(tmp_path):
    assert settings.sqlite_synchronous == "FULL"
    eng, _Factory, _db_path = _file_session_factory(tmp_path)
    try:
        with eng.connect() as conn:
            # SQLite PRAGMA synchronous: 0=OFF, 1=NORMAL, 2=FULL, 3=EXTRA
            val = conn.exec_driver_sql("PRAGMA synchronous").scalar()
            assert val == 2
    finally:
        eng.dispose()


def test_cli_backup_and_restore_verify(tmp_path, monkeypatch):
    """`slate backup` creates a verified backup + status file; `slate restore --verify` checks
    it read-only and rejects corrupted files."""
    import os
    import subprocess
    import sys

    db_path = tmp_path / "slate.db"
    env = {**os.environ, "SLATE_DATABASE_PATH": str(db_path)}
    up = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert up.returncode == 0, up.stderr

    monkeypatch.setattr(settings, "database_path", db_path)
    backup_out = tmp_path / "backups" / "snap.db"
    assert cli.main(["backup", str(backup_out)]) == 0
    assert backup_out.is_file()
    assert (tmp_path / "backup-status.json").is_file()

    assert cli.main(["restore", str(backup_out), "--verify"]) == 0

    # Corrupt backup fails verification
    bad = tmp_path / "corrupt.db"
    bad.write_bytes(b"not a sqlite file")
    assert cli.main(["restore", str(bad), "--verify"]) == 1

    # Restore to a new target path succeeds
    restored = tmp_path / "restored.db"
    assert cli.main(["restore", str(backup_out), "--target", str(restored)]) == 0
    assert restored.is_file()
    # Refuses overwrite without --force
    assert cli.main(["restore", str(backup_out), "--target", str(restored)]) == 1
    assert cli.main(["restore", str(backup_out), "--target", str(restored), "--force"]) == 0


# --- 3. Atomic automation action ledger & webhook outbox --------------------------------------


def test_automation_action_receipt_prevents_replay_after_mid_rule_crash(db):
    owner, actor, _sec, l1, _l2, item = _seed_two_lists(db)
    rule = automations.create_automation(
        db,
        actor,
        name="Two comments",
        list_id=l1.id,
        trigger={"type": "task_created"},
        conditions=[],
        actions=[
            {"type": "comment", "body": "first"},
            {"type": "comment", "body": "second"},
        ],
    )
    ev = db.scalars(
        select(__import__("slate.models", fromlist=["Event"]).Event).where(
            __import__("slate.models", fromlist=["Event"]).Event.item_id == item.id
        )
    ).first()
    assert ev is not None

    # Simulate a crash after action 0 committed its side effect & receipt, before action 1 ran:
    # pre-run action 0 only via a crashing second action.
    real_do = automations._do
    calls = 0

    def crash_on_second(session, act, action, itm, handle, guest_id, chosen_by):
        nonlocal calls
        calls += 1
        if action.get("body") == "second" and calls == 2:
            raise RuntimeError("simulated mid-rule crash")
        return real_do(session, act, action, itm, handle, guest_id, chosen_by)

    with patch.object(automations, "_do", side_effect=crash_on_second):
        automations.run_rule(db, rule, item, event=ev, triggered_by=owner.id)

    # Action 0 succeeded and has a receipt; action 1 failed and has a failed receipt.
    receipts = list(
        db.scalars(
            select(AutomationActionReceipt)
            .where(AutomationActionReceipt.automation_id == rule.id)
            .order_by(AutomationActionReceipt.action_index)
        )
    )
    assert [(r.action_index, r.status) for r in receipts] == [(0, "ok"), (1, "failed")]

    # Delete action 1's failed receipt to simulate a hard kill BEFORE action 1 even ran,
    # then re-run run_rule for the same (rule, event): action 0 MUST NOT duplicate its comment!
    db.delete(receipts[1])
    db.commit()

    run2 = automations.run_rule(db, rule, item, event=ev, triggered_by=owner.id)
    assert run2.status == "ok"
    comments = list(db.scalars(select(Comment).where(Comment.item_id == item.id)))
    assert sorted(c.body_md for c in comments) == ["first", "second"]


def test_webhook_outbox_marks_ambiguous_failure_uncertain_and_does_not_blindly_replay(db):
    owner, actor, _sec, l1, _l2, item = _seed_two_lists(db)
    rule = automations.create_automation(
        db,
        actor,
        name="Hook",
        list_id=l1.id,
        trigger={"type": "task_created"},
        conditions=[],
        actions=[{"type": "webhook", "url": "https://hooks.example.com/notify"}],
    )
    from slate.models import Event

    ev = db.scalars(select(Event).where(Event.item_id == item.id)).first()
    assert ev is not None

    attempts = 0

    def ambiguous_timeout(url, payload, secret):
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("timed out waiting for response")

    run = automations.run_rule(
        db, rule, item, event=ev, triggered_by=owner.id, send=ambiguous_timeout
    )
    assert run.status == "failed"
    assert run.results_json[0]["uncertain"] is True
    assert run.results_json[0]["idempotency_key"] == f"auto:{rule.id}:{ev.id}:0"

    outbox = db.scalar(
        select(WebhookOutbox).where(WebhookOutbox.idempotency_key == f"auto:{rule.id}:{ev.id}:0")
    )
    assert outbox is not None
    assert outbox.state == "uncertain"
    assert outbox.attempts == 1

    # Health surfaces the uncertain webhook delivery.
    rep = health.report(db)
    assert rep["automations"]["uncertain_webhooks"] == 1
    auto_check = {c["key"]: c for c in rep["checks"]}["automations"]
    assert auto_check["status"] == "warn"
    assert "uncertain" in auto_check["detail"]

    # Draining the outbox or re-running the rule MUST NOT blindly replay an uncertain delivery.
    assert automations.drain_webhook_outbox(db, sender=ambiguous_timeout) == 0
    automations.run_rule(db, rule, item, event=ev, triggered_by=owner.id, send=ambiguous_timeout)
    assert attempts == 1


# --- 4. Poison-event quarantine, upload bounds, quotas, due revalidation, event-loop ----------


def test_poison_event_quarantine_health_and_replay(db):
    _owner, _actor, _sec, _l1, _l2, item = _seed_two_lists(db)
    from slate.models import Event

    ev = db.scalars(select(Event).where(Event.item_id == item.id)).first()
    assert ev is not None
    # Seed cursor before ev so follow() processes ev.
    cur = cursors.engine_cursor(db, "automations")
    cur.event_id = None
    db.commit()

    def bad_handler(e):
        if e.id == ev.id:
            raise ValueError("poison boom")
        return False

    cursors.follow(db, "automations", now=utcnow(), window=None, handle=bad_handler)

    quarantined = cursors.list_quarantined(db, engine_name="automations")
    assert len(quarantined) == 1
    assert quarantined[0].event_id == ev.id
    assert "ValueError: poison boom" in quarantined[0].error

    # Health surfaces the quarantined event.
    rep = health.report(db)
    assert rep["quarantined_events"]["count"] == 1
    q_check = {c["key"]: c for c in rep["checks"]}["quarantine"]
    assert q_check["status"] == "warn"

    # Replay once the handler succeeds clears the quarantine.
    replayed_ids: list[str] = []

    def good_handler(e):
        replayed_ids.append(e.id)
        return True

    outcome = cursors.replay_quarantined(db, "automations", good_handler, event_id=ev.id)
    assert outcome == {"replayed": 1, "failed": 0, "missing": 0}
    assert replayed_ids == [ev.id]
    assert cursors.list_quarantined(db, engine_name="automations") == []
    replayed_at = db.scalar(select(PoisonEvent.replayed_at).where(PoisonEvent.event_id == ev.id))
    assert replayed_at is not None


def test_upload_memory_budget_rejects_over_budget(monkeypatch):
    monkeypatch.setattr(settings, "upload_max_concurrent_bytes", 1024)

    class FakeRequest:
        headers: dict[str, str] = {}

        def __init__(self, chunks: list[bytes]):
            self._chunks = chunks

        async def stream(self):
            for c in self._chunks:
                yield c

    async def run():
        # Fits within budget
        data = await uploads.read_body(FakeRequest([b"a" * 512, b"b" * 512]), limit=4096)
        assert len(data) == 1024
        # Exceeds global concurrent budget
        with pytest.raises(Unavailable, match="memory budget"):
            await uploads.read_body(FakeRequest([b"x" * 2048]), limit=4096)

    asyncio.run(run())


def test_concurrent_uploads_enforce_storage_quota_under_write_lock(tmp_path, monkeypatch):
    """Two concurrent uploads whose combined size exceeds storage_per_account_bytes: exactly one
    commits and the other is rejected with Invalid."""
    monkeypatch.setattr(settings, "storage_per_account_bytes", 1500)
    eng, Factory, _db_path = _file_session_factory(tmp_path)
    try:
        with Factory() as s:
            owner, owner_actor, sec, l1, _l2, _item = _seed_two_lists(s)
            member = accounts.create_account(
                s, owner_actor, handle="member", display_name="Member", kind="person"
            )
            member_actor = Actor(account_id=member.id, source=Source.api)
            doc = doc_pages.create_doc(
                s, owner_actor, kind="page", title="Notes", section_id=sec.id
            )
            ch_key = f"list:{l1.id}"
            doc_id = doc.id

        barrier = threading.Barrier(2)
        results: list[str] = []

        def upload_doc(name: str):
            with Factory() as sx:
                barrier.wait(timeout=5)
                try:
                    doc_files.add_file(sx, member_actor, doc_id, filename=name, data=b"x" * 1000)
                    results.append("ok")
                except Invalid:
                    results.append("quota")

        t1 = threading.Thread(target=upload_doc, args=("a.txt",))
        t2 = threading.Thread(target=upload_doc, args=("b.txt",))
        t1.start()
        t2.start()
        t1.join(timeout=10)
        t2.join(timeout=10)

        assert sorted(results) == ["ok", "quota"]

        # Same transactional quota check for chat_files.upload (already used 1000 bytes, cap 1500).
        with Factory() as sx, pytest.raises(Invalid, match="storage limit"):
            chat_files.upload(sx, member_actor, ch_key, filename="c.txt", data=b"y" * 600)
    finally:
        eng.dispose()


def test_due_checks_revalidate_under_write_lock_when_closed_concurrently(tmp_path):
    """If an item is closed while due.run_due_checks waits for write_lock, no due event fires."""
    eng, Factory, _db_path = _file_session_factory(tmp_path)
    try:
        now = utcnow()
        with Factory() as s:
            _owner, actor, _sec, l1, _l2, item = _seed_two_lists(s)
            items.update_item(s, actor, item.id, {"due_at": (now - timedelta(hours=1)).isoformat()})
            done_st = next(st for st in lists.statuses_of(s, l1.id) if st.kind == StatusKind.done)
            item_id, done_id = item.id, done_st.id

        # Close the item right before apply_change inside run_due_checks.
        original_apply = due.apply_change

        def close_then_apply(session, act):
            with Factory() as other:
                items.update_item(other, actor, item_id, {"status": done_id})
            return original_apply(session, act)

        with (
            patch.object(due, "apply_change", side_effect=close_then_apply),
            Factory() as s_due,
        ):
            emitted = due.run_due_checks(s_due, now=now)
        assert emitted == 0
    finally:
        eng.dispose()


def test_auth_and_fastlane_offload_sqlite_reads_to_threadpool(client, alex):
    """Verify fastlane Conditional middleware and api.auth.require offload SQLite reads via
    run_in_threadpool instead of executing sync SQLite on the asyncio event loop."""
    from slate import fastlane
    from slate.api import auth

    calls: list[str] = []
    real_fastlane_tp = fastlane.run_in_threadpool
    real_auth_tp = auth.run_in_threadpool

    async def spy_fastlane(fn, *args, **kwargs):
        calls.append(f"fastlane:{fn.__name__}")
        return await real_fastlane_tp(fn, *args, **kwargs)

    async def spy_auth(fn, *args, **kwargs):
        calls.append(f"auth:{fn.__name__}")
        return await real_auth_tp(fn, *args, **kwargs)

    with (
        patch.object(fastlane, "run_in_threadpool", side_effect=spy_fastlane),
        patch.object(auth, "run_in_threadpool", side_effect=spy_auth),
    ):
        r = client.get("/api/v1/lists", headers=alex)
        assert r.status_code == 200
        etag = r.headers["etag"]
        r304 = client.get("/api/v1/lists", headers={**alex, "If-None-Match": etag})
        assert r304.status_code == 304

    assert "fastlane:current_cursor" in calls
    assert "fastlane:_valid_bearer" in calls
    assert "auth:_authenticate_and_bind" in calls
    assert "auth:_bind_and_release" in calls
