"""Deterministic proof, delivery, capability and drain contract tests."""

import io
import json
import os
from types import SimpleNamespace

import httpx
import pytest

from measure import ARRIVES, HELD
from test_clients import _assign, _finishes, _runner
from test_runner_lifecycle import Child, _thread


@pytest.mark.parametrize("chat", [False, True])
@pytest.mark.parametrize(
    "code,result",
    [(0, None), (7, {"outcome": "done", "reply": "Looks done"}), (7, {"outcome": "review"})],
)
def test_incomplete_or_failed_command_never_succeeds(
    client, make_account, tmp_path, chat, code, result
):
    _, h = make_account("worker")
    runner = _runner(client, h, tmp_path)
    task = {"chat": {}} if chat else {"item": {"assignees": []}}
    body = (
        runner._chat_result(code, result, "plain stdout", "failed")
        if chat
        else runner._result(task, code, result, "stdout", "failed")
    )
    assert body["outcome"] == ("release" if chat else "failed")
    assert not body.get("reply")
    assert "waiting_on" not in body


@pytest.mark.parametrize("status", [401, 403, 409, 426, 500, "transport"])
def test_finish_failure_is_not_success_or_unsafe_fallback(
    client, alex, todo, make_account, tmp_path, monkeypatch, status
):
    import slate_runner

    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    task = runner.take(item["id"])
    child = Child()
    child.stdout = io.StringIO('{"outcome":"done","reply":"Finished"}\n')
    child.finish()
    monkeypatch.setattr(slate_runner.subprocess, "Popen", lambda *a, **k: child)
    original = runner.call
    attempts = []

    def fail(method, path, body=None):
        if path.endswith("/finish"):
            attempts.append(body)
            if status == "transport":
                raise httpx.ReadError("response lost")
            raise slate_runner.SlateHTTPError(status, "test refusal")
        return original(method, path, body)

    monkeypatch.setattr(runner, "call", fail)
    assert runner.run(task) == "delivery_failed"
    assert attempts and all(p == attempts[0] for p in attempts)
    assert all(p["run_id"] == task["lease"]["run_id"] for p in attempts)
    assert not client.get(f"/api/v1/items/{item['id']}", headers=alex).json()["completed_at"]
    saved = json.loads(runner.state_path.read_text())
    assert saved["runs"][item["id"]]["state"] == "delivery_failed"


@pytest.mark.parametrize("chat", [False, True])
def test_delivery_receipt_survives_response_loss_and_runner_restart(
    client, alex, todo, make_account, tmp_path, monkeypatch, chat
):
    import slate_runner

    _, h = make_account("agent")
    if chat:
        client.post(
            "/api/v1/channels/general/messages",
            headers=alex,
            json={"body_md": "@agent hello"},
        )
    else:
        _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    task = runner.take()
    key = slate_runner.task_key(task)
    child = Child()
    child.stdout = io.StringIO('{"outcome":"done","reply":"Exactly once"}\n')
    child.finish()
    monkeypatch.setattr(slate_runner.subprocess, "Popen", lambda *a, **k: child)
    original = runner.call

    def lose_response(method, path, body=None):
        result = original(method, path, body)
        if path.endswith("/finish"):
            raise httpx.ReadError("response lost after server committed")
        return result

    monkeypatch.setattr(runner, "call", lose_response)
    assert runner.run(task) == "delivery_failed"
    restarted = _runner(client, h, tmp_path)
    restarted.drain_path.write_text("upgrade")
    assert not restarted.drain_status()["drained"]
    monkeypatch.setattr(
        slate_runner.subprocess, "Popen", lambda *a, **k: pytest.fail("retry relaunched command")
    )
    saved = json.loads(restarted.state_path.read_text())["runs"][key]["result"]
    attempts = []
    replay = restarted.call

    def capture(method, path, body=None):
        attempts.append(body)
        return replay(method, path, body)

    monkeypatch.setattr(restarted, "call", capture)
    assert restarted.retry_delivery(key) == "done"
    assert attempts == [saved]
    assert restarted.drain_status()["drained"]
    if chat:
        messages = client.get("/api/v1/channels/general/messages", headers=alex).json()
        assert sum(m["body_md"] == "Exactly once" for m in messages) == 1
    else:
        events = client.get(f"/api/v1/items/{key}/events", headers=alex).json()
        assert sum(e["type"] == "item.work_finished" for e in events) == 1


@pytest.mark.parametrize("status", [401, 403, 409, 426])
def test_definitive_heartbeat_loss_stops_local_child_and_quarantines_remote_unknown(
    client, alex, todo, make_account, tmp_path, monkeypatch, status
):
    import slate_runner

    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    task = runner.take(item["id"])
    child = Child()
    child.pid = -12345
    child.timeouts = 1
    monkeypatch.setattr(slate_runner.subprocess, "Popen", lambda *a, **k: child)
    monkeypatch.setattr(slate_runner.os, "killpg", lambda *a: child.terminate(), raising=False)
    monkeypatch.setattr(slate_runner.subprocess, "run", lambda *a, **k: child.terminate())
    original = runner.call

    def refuse(method, path, body=None):
        if path.endswith("/heartbeat"):
            raise slate_runner.SlateHTTPError(status, "permission/ownership lost")
        return original(method, path, body)

    monkeypatch.setattr(runner, "call", refuse)
    assert runner.run(task) == "reconciliation_required"
    assert child.poll() is not None
    assert runner.take(item["id"]) is None
    state = json.loads(runner.state_path.read_text())["runs"][item["id"]]
    assert state["state"] == "reconciliation_required"
    assert state["remote_state"] == "unknown"


def test_runner_does_not_adopt_another_same_account_lease(
    client, alex, todo, make_account, tmp_path
):
    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    one = _runner(client, h, tmp_path / "one")
    two = _runner(client, h, tmp_path / "two")
    assert one.take(item["id"])
    assert two.take(item["id"]) is None


def test_generic_take_fills_distinct_chat_slots(client, alex, todo, make_account, tmp_path):
    _, h = make_account("agent")
    for ch in ["general", f"list:{todo['id']}"]:
        assert client.post(
            f"/api/v1/channels/{ch}/messages", headers=alex, json={"body_md": "@agent hello"}
        ).is_success
    runner = _runner(client, h, tmp_path, parallel=2)
    first, second = runner.take(), runner.take()
    assert first and second and first["chat"]["channel"] != second["chat"]["channel"]


def test_old_server_without_proof_fails_closed(client, make_account, tmp_path, monkeypatch):
    _, h = make_account("agent")
    runner = _runner(client, h, tmp_path)
    monkeypatch.setattr(runner, "call", lambda *a, **kw: {"item": {"id": "legacy"}, "lease": {}})
    with pytest.raises(Exception, match="fenc|proof|protocol"):
        runner.take()


@pytest.mark.parametrize("pause_at", ["before_lock", "on_wire", "before_spawn"])
def test_drain_admission_race_never_launches_after_close(
    client, alex, todo, make_account, tmp_path, monkeypatch, pause_at
):
    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    original = runner.call

    def take_call(method, path, body=None):
        result = original(method, path, body)
        if path == "/work/next" and pause_at == "on_wire":
            runner.drain_path.write_text("upgrade")
        return result

    monkeypatch.setattr(runner, "call", take_call)
    monkeypatch.setattr(
        "slate_runner.subprocess.Popen", lambda *a, **kw: pytest.fail("closed admission spawned")
    )
    if pause_at == "before_lock":
        runner.drain_path.write_text("upgrade")
    task = runner.take(item["id"])
    if task:
        runner.drain_path.write_text("upgrade")
        runner.run(task)
    assert runner.drain_status()["drained"]
    runner.drain_path.unlink()
    assert runner.take() is None, "admission must stay closed until process replacement"


def test_runner_work_kind_hook_is_sent_before_taking(client, alex, todo, make_account, tmp_path):
    _, h = make_account("agent")
    _assign(client, alex, todo)
    client.post(
        f"/api/v1/channels/list:{todo['id']}/messages", headers=alex, json={"body_md": "@agent hi"}
    )
    runner = _runner(client, h, tmp_path, env={"SLATE_WORK_KINDS": "chat"})
    assert runner.take()["chat"] is not None


@pytest.mark.parametrize("generic", [False, True])
def test_hint_arriving_during_empty_take_is_not_lost(
    client, alex, todo, make_account, tmp_path, monkeypatch, generic
):
    import threading

    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    checking, release, launched = threading.Event(), threading.Event(), threading.Event()
    original = runner.take
    first = True

    def delayed_take(key=None):
        nonlocal first
        if first:
            first = False
            checking.set()
            assert release.wait(HELD)
            return None
        return original(key)

    monkeypatch.setattr(runner, "take", delayed_take)
    monkeypatch.setattr(runner, "run", lambda task: launched.set())
    runner.dispatch(None)
    assert checking.wait(ARRIVES)
    runner.dispatch(None if generic else item["id"])
    release.set()
    assert launched.wait(ARRIVES), "a hint dropped while an empty take was in flight"
    with runner._state_lock:
        assert runner._state_lock.wait_for(lambda: runner._workers == 0, timeout=ARRIVES)


def test_stream_ready_refills_all_slots(client, make_account, tmp_path, monkeypatch):
    _, h = make_account("agent")
    runner = _runner(client, h, tmp_path, parallel=3)
    dispatched = []
    monkeypatch.setattr(runner, "dispatch", dispatched.append)
    runner.on_message({"event": "ready", "data": {}})
    assert dispatched == [None, None, None]


def test_a_quiet_stream_still_moves_the_saved_cursor(client, make_account, tmp_path, monkeypatch):
    """Nothing concerned this agent, but it is caught up: the next start must not replay it all."""
    _, h = make_account("agent")
    runner = _runner(client, h, tmp_path)
    monkeypatch.setattr(runner, "dispatch", lambda key: None)
    for event, cursor in (("ready", "Aaaaaaaaaaaa"), ("heartbeat", "Baaaaaaaaaaa")):
        runner.on_message({"event": event, "data": {"cursor": cursor, "generation": "g"}})
        assert _runner(client, h, tmp_path).cursor() == cursor
    runner.on_message({"event": "ready", "data": {}})  # an older server names no cursor
    assert runner.cursor() == "Baaaaaaaaaaa"


def test_restart_with_unstarted_take_cannot_claim_drained(
    client, alex, todo, make_account, tmp_path
):
    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    original = _runner(client, h, tmp_path)
    assert original.take(item["id"])
    restarted = _runner(client, h, tmp_path)
    restarted.drain_path.write_text("upgrade")
    assert restarted.drain_status() == {"admission_closed": True, "drained": False}


@pytest.fixture
def receipts(client, make_account, tmp_path, monkeypatch):
    """A runner on a clock the test moves: `tick()` is one pass of the live loop, and
    `written` holds the time of every receipt that reached the disk."""
    import slate_runner

    _, h = make_account("agent")
    clock = SimpleNamespace(now=1000.0, written=[], held=False)
    monkeypatch.setattr(slate_runner.time, "monotonic", lambda: clock.now)
    monkeypatch.setattr(slate_runner.time, "time", lambda: clock.now)
    real = slate_runner.swap

    def swap(tmp, path):
        if path == clock.runner.status_path:
            if clock.held:
                raise PermissionError(5, "Access is denied")
            clock.written.append(clock.now)
        real(tmp, path)

    def tick():
        clock.now += 1
        clock.runner.drain_status()
        return json.loads(clock.runner.status_path.read_text())

    monkeypatch.setattr(slate_runner, "swap", swap)
    clock.runner = _runner(client, h, tmp_path)
    clock.tick = tick
    return clock


def test_an_idle_runner_rarely_writes_its_receipt_and_still_reads_as_alive(receipts):
    ages = []
    for _ in range(3600):
        said = receipts.tick()
        ages.append(receipts.now - said["at"])
    assert len(receipts.written) <= 120  # an hour of one-second passes
    assert max(ages) <= 30


def test_a_drain_is_answered_on_the_next_pass_and_kept_fresh_every_second(receipts):
    runner = receipts.runner
    assert receipts.tick()["admission_closed"] is False
    runner.running["it1"] = object()
    runner.drain_path.write_text("upgrade")
    for _ in range(5):
        said = receipts.tick()
        assert said == {
            "admission_closed": True,
            "drained": False,
            "pid": os.getpid(),
            "at": receipts.now,
        }
    del runner.running["it1"]
    for _ in range(5):
        said = receipts.tick()
        assert said["drained"] is True and said["at"] == receipts.now


def test_a_new_runner_replaces_a_dead_ones_receipt_on_its_first_pass(receipts):
    path = receipts.runner.status_path
    path.write_text(json.dumps({"admission_closed": True, "drained": True, "pid": 1, "at": 999.0}))
    said = receipts.tick()
    assert said["pid"] == os.getpid() and said["admission_closed"] is False


def test_a_receipt_a_reader_held_open_is_written_on_the_next_pass(receipts):
    receipts.tick()
    receipts.now += 60
    receipts.held = True
    assert receipts.tick()["at"] < receipts.now  # refused: the old one is still there
    receipts.held = False
    assert receipts.tick()["at"] == receipts.now


def test_drain_closes_admission_but_never_kills_existing_work(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    import slate_runner

    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    task = runner.take(item["id"])
    child = Child()
    child.stdout = io.StringIO('{"outcome":"done"}\n')
    monkeypatch.setattr(slate_runner.subprocess, "Popen", lambda *a, **kw: child)
    worker, _, errors = _thread(lambda: runner.run(task))
    try:
        assert child.waiting.wait(ARRIVES)
        runner.drain_path.write_text("upgrade")
        assert runner.take() is None
        assert not runner.drain_status()["drained"]
        assert child.poll() is None
        child.finish()
        worker.join(ARRIVES)
        assert not errors
        assert runner.drain_status() == {"admission_closed": True, "drained": True}
        assert runner.take() is None
    finally:
        child.finish()
        worker.join(ARRIVES)


def _later_run(client, alex, todo, make_account, tmp_path, monkeypatch, due_at=None, moved_to=None):
    import slate_runner

    _, h = make_account("agent")
    make_account("member", kind="person")
    body = {"list_id": todo["id"], "title": "Post hours", "assignees": ["agent", "member"]}
    if due_at:
        body["due_at"] = due_at
    item = client.post("/api/v1/items", json=body, headers=alex).json()
    if due_at:
        assert client.post(f"/api/v1/items/{item['id']}/run", headers=alex).status_code == 202
    runner = _runner(client, h, tmp_path)
    task = runner.take(item["id"])
    if moved_to:  # the agent schedules its next check during the run
        moved = client.patch(f"/api/v1/items/{item['id']}", json={"due_at": moved_to}, headers=h)
        assert moved.status_code == 200, moved.text
    child = Child()
    child.stdout = io.StringIO('{"outcome":"later","reply":"Posting at the due time."}\n')
    child.finish()
    monkeypatch.setattr(slate_runner.subprocess, "Popen", lambda *a, **k: child)
    sent = _finishes(runner)
    outcome = runner.run(task)
    [saved] = sent
    view = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
    return outcome, view, saved


def test_runner_delivers_later(client, alex, todo, make_account, tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    due = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    outcome, view, saved = _later_run(client, alex, todo, make_account, tmp_path, monkeypatch, due)
    assert outcome == "later" and saved["outcome"] == "later"
    assert "waiting_on" not in saved
    assert view["agent"] is None and view["waiting_on_account_id"] is None
    assert view["completed_at"] is None


def test_runner_delivers_later_when_the_run_moved_the_due_time(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """Taken with no due time still to come, then the agent sets the next one during the
    run: the finish is `later`, read against the card as it is now, not as it was taken."""
    from datetime import UTC, datetime, timedelta

    moved = (datetime.now(UTC) + timedelta(hours=12)).isoformat()
    outcome, view, saved = _later_run(
        client, alex, todo, make_account, tmp_path, monkeypatch, moved_to=moved
    )
    assert outcome == "later" and saved["outcome"] == "later"
    assert view["agent"] is None and view["completed_at"] is None


def test_runner_sends_later_without_a_due_time_as_answered(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """No due time still to come: the finish is `answered` and names nobody. This server
    rejects that outcome, so the saved body is the proof; a server that accepts it returns it."""
    outcome, view, saved = _later_run(client, alex, todo, make_account, tmp_path, monkeypatch)
    assert saved["outcome"] == "answered"
    assert saved["reply"].startswith("Posting at the due time.")
    assert "waiting_on" not in saved
    if outcome == "answered":
        assert view["waiting_on_account_id"] is None
    else:
        assert outcome == "delivery_failed"


def test_runner_maps_each_ending_and_never_invents_who_is_waited_on(client, make_account, tmp_path):
    """One row per finish the runner decides itself. `waiting_on` is present only when the
    command's own result named it."""
    from datetime import UTC, datetime, timedelta

    _, h = make_account("worker")
    runner = _runner(client, h, tmp_path)
    task = {"item": {"assignees": []}}

    failed_exit = runner._result(task, 7, {"outcome": "done", "reply": "x"}, "", "boom")
    assert failed_exit["outcome"] == "failed"
    assert failed_exit["note"] == "Run failed (exit 7): boom"

    missing = runner._result(task, 0, None, "plain stdout", "")
    assert missing["outcome"] == "failed"
    assert "without an explicit terminal result" in missing["note"]

    unknown = runner._result(task, 0, {"outcome": "finished", "reply": "x"}, "", "")
    assert unknown["outcome"] == "failed" and unknown["note"].startswith("Unknown outcome")

    ask = runner._result(
        task, 0, {"outcome": "ask", "question": "Start now?", "waiting_on": "alex"}, "", ""
    )
    assert ask["outcome"] == "ask" and ask["question"] == "Start now?"
    assert ask["waiting_on"] == "alex" and "options" not in ask

    questions = [{"question": "Start now?", "options": ["Yes", "No"]}, {"question": "Which file?"}]
    ask = runner._result(task, 0, {"outcome": "ask", "questions": questions}, "", "")
    assert ask == {"outcome": "ask", "questions": questions}

    ask_opts = runner._result(
        task,
        0,
        {
            "outcome": "ask",
            "question": "Start now?",
            "options": ["Yes", "No"],
            "waiting_on": "alex",
        },
        "",
        "",
    )
    assert ask_opts["options"] == ["Yes", "No"] and ask_opts["waiting_on"] == "alex"

    answered = runner._result(task, 0, {"outcome": "answered", "reply": "Noted."}, "", "")
    assert answered == {"outcome": "answered", "reply": "Noted."}

    bare = runner._result(task, 0, {"outcome": "blocked", "reply": "Stuck."}, "", "")
    assert bare == {"outcome": "blocked", "reply": "Stuck."}

    named = runner._result(
        task, 0, {"outcome": "blocked", "waiting_on": "alex", "reply": "Q"}, "", ""
    )
    assert named["waiting_on"] == "alex"

    for body in (failed_exit, missing, unknown, answered, bare):
        assert "waiting_on" not in body

    stop = runner._stopped_result({"by": "alex"})
    assert stop["outcome"] == "answered"
    assert stop["reply"].startswith("Stopped at @alex's request")
    assert "waiting_on" not in stop
    anon = runner._stopped_result({})
    assert anon["outcome"] == "answered" and anon["reply"].startswith("Stopped on request")
    assert "waiting_on" not in anon

    sent, refused = runner._later_plan(
        {"item": {}},
        {"outcome": "later", "reply": "Posting at the due time.", "waiting_on": "alex"},
    )
    assert refused is None and sent["outcome"] == "answered"
    assert sent["reply"] == "Posting at the due time." and "waiting_on" not in sent

    future = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    sent, refused = runner._later_plan(
        {"item": {"due_at": future}}, {"outcome": "later", "reply": "Later."}
    )
    assert sent["outcome"] == "later" and refused is not None
    assert refused["outcome"] == "answered" and "waiting_on" not in refused

    sent, _refused = runner._later_plan({"item": {}}, {"outcome": "later"})
    assert sent["reply"] == "No due time is still to come." and "waiting_on" not in sent


def test_runner_sends_a_standing_line_and_keeps_review_without_one_in_review(
    client, make_account, tmp_path
):
    """`status` is the one-line standing. `review` with none stays `review` so Slate can ask for
    clarification rather than auto-completing. `ask` carries no status."""
    _, h = make_account("worker")
    runner = _runner(client, h, tmp_path)
    task = {"item": {"assignees": []}}

    bare = runner._result(task, 0, {"outcome": "review", "reply": "Draft."}, "", "")
    assert bare["outcome"] == "review" and bare["reply"] == "Draft." and "status" not in bare

    blank = runner._result(
        task, 0, {"outcome": "review", "reply": "Draft.", "status": "  "}, "", ""
    )
    assert blank["outcome"] == "review" and "status" not in blank

    named = runner._result(
        task,
        0,
        {"outcome": "review", "reply": "Draft.", "status": " Check the draft linked above. "},
        "",
        "",
    )
    assert named["outcome"] == "review" and named["status"] == "Check the draft linked above."

    done = runner._result(
        task,
        0,
        {
            "outcome": "done",
            "reply": "Sent.",
            "status": "Sent the invoice. Nothing needed from you.",
        },
        "",
        "",
    )
    assert done["outcome"] == "done"
    assert done["status"] == "Sent the invoice. Nothing needed from you."

    long = runner._result(
        task, 0, {"outcome": "later", "status": "x" * 200, "reply": "Later."}, "", ""
    )
    assert long["outcome"] == "later" and len(long["status"]) == 140

    ask = runner._result(
        task,
        0,
        {
            "outcome": "ask",
            "question": "Start now?",
            "waiting_on": "alex",
            "status": "Start now?",
        },
        "",
        "",
    )
    assert ask["outcome"] == "ask" and ask["question"] == "Start now?" and "status" not in ask
