"""The runner while a task runs: a new message and Stop reach the command through its control
file, a `seen` line marks the message on the card, and a command that ignores Stop is ended."""

from __future__ import annotations

import sys
import threading
import time

from conftest import API
from conftest import item_events as _events
from measure import ARRIVES, HELD
from test_clients import _assign, _finishes, _runner

# Reads the control file: marks each message seen, and ends with its own result on Stop.
COOPERATIVE = """
import json, os, sys, time
json.load(sys.stdin)
path, seen = os.environ["SLATE_CONTROL"], []
print(json.dumps({"note": "Working"}), flush=True)
end = time.time() + 30
while time.time() < end:
    for line in open(path, encoding="utf-8"):
        obj = json.loads(line)
        message = obj.get("message")
        if message and message["id"] not in seen:
            seen.append(message["id"])
            print(json.dumps({"seen": [message["id"]]}), flush=True)
        if obj.get("stop"):
            print(json.dumps({"outcome": "blocked", "waiting_on": obj["stop"]["by"],
                              "reply": "Stopped after reading %d message(s)" % len(seen)}))
            sys.exit(0)
    time.sleep(0.05)
sys.exit(3)
"""

DEAF = """
import json, sys, time
json.load(sys.stdin)
print(json.dumps({"note": "Working"}), flush=True)
time.sleep(60)
"""


def _start(client, h, tmp_path, item_id, script):
    """Run the command in a thread. The test client is not shared across threads safely, so
    the test never calls Slate while the runner might: it waits on the runner's own heartbeats
    (`beats`: one entry per heartbeat that carried something) instead of polling the API."""
    path = tmp_path / "command.py"
    path.write_text(script, encoding="utf-8")
    runner = _runner(client, h, tmp_path, f'"{sys.executable}" "{path}"')
    beats: list[dict] = []
    real = runner.heartbeat

    def heartbeat(item, **body):
        real(item, **body)
        if any(v is not None for v in body.values()):
            beats.append(body)

    runner.heartbeat = heartbeat
    done: list[int] = []
    thread = threading.Thread(target=lambda: done.append(runner.once(item_id)), daemon=True)
    thread.start()
    _wait(lambda: any(b.get("note") == "Working" for b in beats), "the command to start")
    return runner, thread, done, beats


def _wait(check, what, seconds=30.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


def _control(runner, item_id, type_):
    """What the agent stream would send: the runner heartbeats at once."""
    runner.on_message({"event": "control", "id": None, "data": {"item_id": item_id, "type": type_}})


def test_a_message_then_stop_reach_the_command_and_show_on_the_card(
    client, alex, todo, make_account, tmp_path
):
    _, h = make_account("agent")
    item = _assign(client, alex, todo, title="Draft the notice", who=("agent", "alex"))
    runner, thread, done, beats = _start(client, h, tmp_path, item["id"], COOPERATIVE)
    sent = _finishes(runner)

    new = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Use the short version", "assignee": "agent"},
        headers=alex,
    ).json()
    _control(runner, item["id"], "comment.assigned")
    _wait(lambda: any(b.get("seen") == [new["id"]] for b in beats), "the message to be seen")
    assert len(_events(client, alex, item["id"], "comment.seen")) == 1
    rows = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    assert next(c for c in rows if c["id"] == new["id"])["seen_at"] is not None

    assert client.post(f"{API}/items/{item['id']}/stop", headers=alex).status_code == 202
    _control(runner, item["id"], "item.stop_requested")
    thread.join(ARRIVES)
    assert done[0] == 1
    [saved] = sent
    assert saved["outcome"] == "answered"
    assert saved["reply"] == "Stopped after reading 1 message(s)"
    assert "waiting_on" not in saved
    assert runner._control == {}  # the control file is gone with the run
    # The message it read is settled: nothing is left to run.
    assert runner.once() == 2


def test_a_command_that_ignores_stop_is_ended_and_the_card_says_who_stopped_it(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    monkeypatch.setattr("slate_runner.STOP_WAIT", 0.3)
    _, h = make_account("agent")
    item = _assign(client, alex, todo, title="Crawl the archive", who=("agent", "alex"))
    runner, thread, done, beats = _start(client, h, tmp_path, item["id"], DEAF)

    assert client.post(f"{API}/items/{item['id']}/stop", headers=alex).status_code == 202
    _control(runner, item["id"], "item.stop_requested")
    thread.join(30)
    # Killing a local process without remote confirmation never fabricates an `answered` finish:
    # the attempt enters reconciliation hold (outcome unknown) until confirmed stopped.
    assert done[0] == 3
    view = client.get(f"{API}/items/{item['id']}", headers=alex).json()
    assert view["agent"]["state"] == "blocked"
    assert view["agent"]["reconciliation_required"] is True
    assert "Stop requested — outcome unknown" in view["agent"]["note"]
    assert view["waiting_on_account_id"] is None
    comments = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    assert not any("Stopped at" in c["body_md"] for c in comments)


def test_delayed_watch_control_409_heartbeat_does_not_kill_followup_run(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """A delayed 409 heartbeat from run 1's watch_control thread after run 2 has started must
    not overwrite run 2's record, mark it interrupted, write to run 2's control file, or stop
    run 2's child process."""
    import io

    from test_runner_lifecycle import Child, _thread

    monkeypatch.setattr("slate_runner.DRAIN_GRACE", 0.1)
    _, h = make_account("agent")
    item = _assign(client, alex, todo, title="Follow-up race", who=("agent", "alex"))
    runner = _runner(client, h, tmp_path)

    child1 = Child()
    child1.stdout = io.StringIO('{"outcome": "answered", "reply": "First run done"}\n')
    child2 = Child()
    child2.stdout = io.StringIO('{"outcome": "done", "reply": "Second run done"}\n')
    children = iter([child1, child2])
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: next(children))

    stopped_procs: list[object] = []
    real_stop_local = runner._stop_local

    def spy_stop_local(proc):
        stopped_procs.append(proc)
        real_stop_local(proc)

    monkeypatch.setattr(runner, "_stop_local", spy_stop_local)

    task1 = runner.take(item["id"])
    assert task1 is not None
    run_id_1 = task1["lease"]["run_id"]

    stale_entered = threading.Event()
    release_stale = threading.Event()
    stale_status: list[int] = []
    stale_done = threading.Event()
    real_call = runner.call

    def intercept_call(method, path, body=None):
        if path == f"/work/{item['id']}/heartbeat" and (body or {}).get("run_id") == run_id_1:
            stale_entered.set()
            assert release_stale.wait(HELD)
            try:
                # Hit the real server without cancel so _holding() returns a real 409 Conflict.
                with runner._call_options(cancel=None):
                    return real_call(method, path, body)
            except Exception as exc:
                stale_status.append(getattr(exc, "status", -1))
                raise
            finally:
                stale_done.set()
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", intercept_call)

    outcomes1: list[str] = []
    worker1, _, errors1 = _thread(lambda: outcomes1.append(runner.run(task1)))
    worker2 = None
    try:
        assert child1.waiting.wait(ARRIVES)
        _control(runner, item["id"], "comment.assigned")
        assert stale_entered.wait(ARRIVES), "watch_control heartbeat did not start"

        # Finish run 1 while its watch_control heartbeat is still stalled in flight.
        child1.finish(0)
        worker1.join(ARRIVES)
        assert not worker1.is_alive() and not errors1
        assert outcomes1 == ["answered"]

        # Trigger a follow-up run on the same item via a new assigned comment.
        r = client.post(
            f"{API}/items/{item['id']}/comments",
            json={"body_md": "Please finish the second pass", "assignee": "agent"},
            headers=alex,
        )
        assert r.status_code == 201, r.text
        task2 = runner.take(item["id"])
        assert task2 is not None
        run_id_2 = task2["lease"]["run_id"]
        assert run_id_2 != run_id_1

        outcomes2: list[str] = []
        worker2, _, errors2 = _thread(lambda: outcomes2.append(runner.run(task2)))
        assert child2.waiting.wait(ARRIVES)

        # A stale control payload carrying run_id_1 must not write into run 2's control file.
        runner._tell(
            item["id"],
            {
                "messages": [{"id": "stale-msg", "body_md": "from run 1"}],
                "stop": {"by": "alex"},
            },
            run_id=run_id_1,
        )
        control2 = runner._control[item["id"]]
        assert control2["path"].read_text(encoding="utf-8") == ""
        assert control2["stop"] is None

        # Now release run 1's stalled watch_control heartbeat -> server returns 409 Conflict.
        release_stale.set()
        assert stale_done.wait(ARRIVES)
        assert stale_status == [409]

        # Wait briefly for heartbeat()'s except block to finish _lost_execution() check.
        _wait(
            lambda: runner._records[item["id"]]["run_id"] == run_id_2,
            "run 2 record to remain intact",
        )
        assert runner._records[item["id"]]["run_id"] == run_id_2
        assert runner._records[item["id"]]["state"] == "running"
        assert item["id"] not in runner._interrupted
        assert runner.running.get(item["id"]) is child2
        assert child2.poll() is None
        assert stopped_procs == []

        # Run 2 finishes normally and delivers its result.
        child2.finish(0)
        worker2.join(ARRIVES)
        assert not worker2.is_alive() and not errors2
        assert outcomes2 == ["done"]
        assert runner._records[item["id"]]["run_id"] == run_id_2
        assert runner._records[item["id"]]["state"] == "delivered"
    finally:
        release_stale.set()
        child1.finish(0)
        child2.finish(0)
        worker1.join(ARRIVES)
        if worker2 is not None:
            worker2.join(ARRIVES)


def test_watch_control_wakes_immediately_and_exits_before_run_returns(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """Setting ended + control['kick'] wakes watch_control immediately without waiting for
    CONTROL_POLL, and Runner._run() joins it before returning."""
    import io

    from test_runner_lifecycle import Child

    monkeypatch.setattr("slate_runner.CONTROL_POLL", HELD)
    _, h = make_account("agent")
    item = _assign(client, alex, todo, title="Quick exit", who=("agent", "alex"))
    runner = _runner(client, h, tmp_path)

    child = Child()
    child.stdout = io.StringIO('{"outcome": "done", "reply": "Done"}\n')
    child.finish(0)
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    watchers: list[threading.Thread] = []
    real_thread = threading.Thread

    def track_thread(*args, **kwargs):
        thread = real_thread(*args, **kwargs)
        if getattr(kwargs.get("target"), "__name__", "") == "watch_control":
            watchers.append(thread)
        return thread

    monkeypatch.setattr("slate_runner.threading.Thread", track_thread)

    task = runner.take(item["id"])
    assert task is not None
    started = time.monotonic()
    assert runner.run(task) == "done"
    elapsed = time.monotonic() - started

    assert len(watchers) == 1
    assert not watchers[0].is_alive(), "watch_control thread must exit before run() returns"
    assert elapsed < ARRIVES, (
        f"watch_control waited for CONTROL_POLL instead of waking ({elapsed:.2f}s)"
    )


def test_finish_seen_settles_steered_ask_atomically_in_one_transaction(
    client, alex, todo, make_account
):
    """POST /work/{item_id}/finish with `seen` records comment.seen and settles the steered Ask
    in the same transaction, leaving zero pending Asks for a duplicate turn, and replays cleanly."""
    _, h = make_account("agent")
    item = _assign(client, alex, todo, title="Atomic finish seen", who=("agent", "alex"))
    taken = client.post(
        f"{API}/work/next", json={"item_id": item["id"], "lease_seconds": 300}, headers=h
    ).json()
    run_id = taken["lease"]["run_id"]

    steered = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Also include summary", "assignee": "agent"},
        headers=alex,
    ).json()

    finish_body = {
        "run_id": run_id,
        "outcome": "done",
        "reply": "Done including summary",
        "seen": [steered["id"]],
    }
    res = client.post(f"{API}/work/{item['id']}/finish", json=finish_body, headers=h)
    assert res.status_code == 200
    assert len(_events(client, alex, item["id"], "comment.seen")) == 1
    rows = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    by_id = {c["id"]: c for c in rows}
    assert by_id[steered["id"]]["seen_at"] is not None
    assert by_id[steered["id"]]["resolved_at"] is not None
    # Replaying the identical finish body is idempotent.
    replay = client.post(f"{API}/work/{item['id']}/finish", json=finish_body, headers=h)
    assert replay.status_code == 200
    assert len(_events(client, alex, item["id"], "comment.seen")) == 1
    # No duplicate turn is available.
    next_turn = client.post(f"{API}/work/next", json={"lease_seconds": 300}, headers=h)
    assert next_turn.status_code == 200
    assert next_turn.json()["item"] is None


def test_finish_failed_with_seen_leaves_ask_pending_for_retry(client, alex, todo, make_account):
    """A failed finish carrying `seen` never marks Asks as seen or resolves them."""
    _, h = make_account("agent")
    item = _assign(client, alex, todo, title="Failed finish seen", who=("agent", "alex"))
    taken = client.post(
        f"{API}/work/next", json={"item_id": item["id"], "lease_seconds": 300}, headers=h
    ).json()
    run_id = taken["lease"]["run_id"]

    steered = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "Check edge case", "assignee": "agent"},
        headers=alex,
    ).json()

    res = client.post(
        f"{API}/work/{item['id']}/finish",
        json={
            "run_id": run_id,
            "outcome": "failed",
            "note": "child exited 1",
            "seen": [steered["id"]],
        },
        headers=h,
    )
    assert res.status_code == 200
    assert _events(client, alex, item["id"], "comment.seen") == []
    rows = client.get(f"{API}/items/{item['id']}/comments", headers=alex).json()
    by_id = {c["id"]: c for c in rows}
    assert by_id[steered["id"]]["seen_at"] is None
    assert by_id[steered["id"]]["resolved_at"] is None
