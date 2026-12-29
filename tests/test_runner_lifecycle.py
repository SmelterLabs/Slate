"""Deterministic runner lifecycle races; all HTTP goes to the isolated test app."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from datetime import timedelta

import httpx
import pytest

from measure import ARRIVES, HELD
from test_clients import _assign, _runner


class Child:
    """A controllable Popen boundary: no real process or timing-dependent sleeps."""

    def __init__(self):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        self.returncode = None
        self.exited = threading.Event()
        self.waiting = threading.Event()
        self.timeouts = 0

    def wait(self, timeout=None):
        if self.timeouts:
            self.timeouts -= 1
            raise subprocess.TimeoutExpired("test child", timeout)
        self.waiting.set()
        assert self.exited.wait(HELD), "test must release the child"
        return self.returncode

    def poll(self):
        return self.returncode

    def finish(self, code=0):
        self.returncode = code
        self.exited.set()

    def terminate(self):
        self.finish(-15)

    def kill(self):
        self.finish(-9)


def _thread(fn):
    errors = []
    done = threading.Event()

    def run():
        try:
            fn()
        except BaseException as error:
            errors.append(error)
        finally:
            done.set()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, done, errors


@pytest.mark.parametrize("source", ["periodic", "stdout"])
def test_heartbeat_transport_failure_keeps_child_reserved_and_recovers(
    client, alex, todo, make_account, tmp_path, monkeypatch, source
):
    _, headers = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    child = Child()
    if source == "periodic":
        child.stdout = io.StringIO('{"outcome":"done"}\n')
        child.timeouts = 2
    else:
        child.stdout = io.StringIO('{"note": "First"}\n{"note": "Recovered"}\n{"outcome":"done"}\n')
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)
    call = runner.call
    beats = []
    recovered = threading.Event()

    def flaky(method, path, body=None):
        if path.endswith("/heartbeat"):
            beats.append(path)
            if len(beats) == 1:
                raise httpx.ReadError("temporary transport failure")
        result = call(method, path, body)
        if path.endswith("/heartbeat"):
            recovered.set()
        return result

    monkeypatch.setattr(runner, "call", flaky)
    thread, done, errors = _thread(lambda: runner.run(task))
    try:
        # Either the run dies (the bug) or it recovers and reaches its next child wait.
        assert child.waiting.wait(ARRIVES) or done.is_set()
        assert not done.is_set(), errors
        assert item["id"] in runner._claimed
        assert runner.take(item["id"]) is None
        assert recovered.wait(ARRIVES)
        assert len(beats) == 2
    finally:
        child.finish()
        thread.join(ARRIVES)
    assert not thread.is_alive() and not errors
    assert not runner.running and not runner._claimed
    assert client.get(f"/api/v1/items/{item['id']}", headers=alex).json()["completed_at"]


def test_unexpected_run_failure_does_not_make_a_live_child_takeable_again(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    _, headers = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    child = Child()

    def fail(task):
        runner.running[item["id"]] = child
        raise httpx.ReadError("unexpected failure with the child still alive")

    monkeypatch.setattr(runner, "_run", fail)
    monkeypatch.setattr("slate_runner.STOP_GRACE", 0)
    try:
        with pytest.raises(httpx.ReadError):
            runner.run(task)
        assert item["id"] in runner._claimed
        assert runner.take(item["id"]) is None
        runner._claimed.clear()  # running is also an independent last-resort duplicate guard
        assert runner.take(item["id"]) is None
        assert runner.take() is None
    finally:
        runner._claimed.add(item["id"])
        child.finish(-15)
        runner.stop()
    assert not runner.running and not runner._claimed


def test_hint_queued_during_empty_take_is_handed_off_before_worker_retires(
    client, make_account, tmp_path, monkeypatch
):
    _, headers = make_account("agent")
    runner = _runner(client, headers, tmp_path)
    empty_take = threading.Event()
    return_empty = threading.Event()
    ran = []

    def take(item_id=None):
        if item_id is None:
            empty_take.set()
            assert return_empty.wait(HELD)
            return None
        return {"item": {"id": item_id}}

    def run(task):
        ran.append(task["item"]["id"])
        runner.stopping.set()

    monkeypatch.setattr(runner, "take", take)
    monkeypatch.setattr(runner, "run", run)
    runner._workers = 1
    thread, _, errors = _thread(lambda: runner._work(None))
    try:
        assert empty_take.wait(ARRIVES)
        runner.dispatch("just-became-due")
        assert list(runner.pending) == ["just-became-due"]
        return_empty.set()
        thread.join(ARRIVES)
        with runner._state_lock:
            runner._state_lock.wait_for(lambda: runner._workers == 0, timeout=ARRIVES)
        assert ran == ["just-became-due"]
        assert not runner.pending and runner._workers == 0
        assert not errors
    finally:
        return_empty.set()
        runner.stopping.set()
        thread.join(ARRIVES)


@pytest.mark.parametrize("preheld", [False, True])
def test_startup_fills_free_slots_but_never_adopts_unproven_leases(
    client, alex, todo, make_account, tmp_path, monkeypatch, preheld
):
    _, headers = make_account("agent")
    items = [_assign(client, alex, todo, title=f"Held {i}") for i in range(4)]
    for item in items if preheld else []:
        response = client.post("/api/v1/work/next", json={"item_id": item["id"]}, headers=headers)
        assert response.status_code == 200 and response.json()["item"]["id"] == item["id"]
    runner = _runner(client, headers, tmp_path, parallel=4)
    children = []
    launched = threading.Condition()
    stream_ready = threading.Event()
    stream_end = threading.Event()

    def spawn(*args, **kwargs):
        child = Child()
        with launched:
            children.append(child)
            launched.notify_all()
        return child

    def stream():
        stream_ready.set()
        assert stream_end.wait(HELD)
        return iter(())

    monkeypatch.setattr("slate_runner.subprocess.Popen", spawn)
    monkeypatch.setattr(runner, "stream", stream)
    thread, _, errors = _thread(runner.forever)
    try:
        assert stream_ready.wait(ARRIVES)
        if preheld:
            with runner._state_lock:
                assert runner._state_lock.wait_for(lambda: runner._workers == 0, timeout=ARRIVES)
            assert children == [] and not runner._claimed
        else:
            with launched:
                assert launched.wait_for(lambda: len(children) == 4, timeout=ARRIVES), len(children)
            assert {i["id"] for i in items} == runner._claimed
            assert all(child.returncode is None for child in children)
    finally:
        runner.stopping.set()
        stream_end.set()
        for child in children:
            child.finish()
        thread.join(ARRIVES)
        runner.stop()
    assert not errors


@pytest.mark.parametrize("pause_at", ["take", "before_run"])
def test_stop_waits_for_inflight_take_without_spawning_or_unassigning(
    client, alex, todo, make_account, tmp_path, monkeypatch, pause_at
):
    _, headers = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, headers, tmp_path)
    taken = threading.Event()
    return_take = threading.Event()
    call = runner.call
    spawned = []

    def delayed(method, path, body=None):
        result = call(method, path, body)
        if path == "/work/next" and pause_at == "take":
            taken.set()
            assert return_take.wait(HELD)
        return result

    run = runner.run

    def delayed_run(task):
        if pause_at == "before_run":
            taken.set()
            assert return_take.wait(HELD)
        return run(task)

    monkeypatch.setattr(runner, "call", delayed)
    monkeypatch.setattr(runner, "run", delayed_run)
    monkeypatch.setattr("slate_runner.STOP_GRACE", 0)
    monkeypatch.setattr(runner, "_run", lambda task: spawned.append(task))
    runner._workers = 1
    worker, _, errors = _thread(lambda: runner._work(item["id"]))
    stopper = None
    try:
        assert taken.wait(ARRIVES)
        stopper, stopped, stop_errors = _thread(runner.stop)
        assert runner.stopping.wait(ARRIVES)
        assert not stopped.wait(0.05), "stop must wait for the outstanding take"
        return_take.set()
        stopper.join(ARRIVES)
        worker.join(ARRIVES)
        assert stopped.is_set() and not stop_errors and not errors
        assert spawned == []
        runner.dispatch(item["id"])
        assert runner.take(item["id"]) is None
        assert not runner.pending
        assert runner._workers == 0 and not runner._claimed and not runner.running
        held = client.get("/api/v1/work", headers=headers).json()
        assert [lease["item_id"] for lease in held] == [item["id"]]
        view = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
        assert [a["handle"] for a in view["assignees"]] == ["agent"]
        assert view["agent"]["state"] == "working" and not view["completed_at"]
        assert _runner(client, headers, tmp_path).take(item["id"]) is None
    finally:
        return_take.set()
        worker.join(ARRIVES)
        if stopper:
            stopper.join(ARRIVES)


@pytest.mark.parametrize("takeover", [False, True])
def test_forced_stop_leaves_lease_and_assignment_untouched(
    client, alex, todo, make_account, tmp_path, monkeypatch, takeover
):
    from slate.db import SessionLocal
    from slate.models import utcnow
    from slate.service import work

    _, headers = make_account("agent")
    item = _assign(client, alex, todo, who=("agent", "alex"))
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    child = Child()
    child.pid = -12345
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)
    monkeypatch.setattr("slate_runner.os.killpg", lambda *a: child.terminate(), raising=False)
    monkeypatch.setattr("slate_runner.subprocess.run", lambda *a, **kw: child.terminate())
    monkeypatch.setattr("slate_runner.STOP_GRACE", 0)
    thread, _, errors = _thread(lambda: runner.run(task))
    try:
        assert child.waiting.wait(ARRIVES)
        owner_headers = headers
        if takeover:
            # Expire the former holder deterministically while its local child still runs.
            _, owner_headers = make_account("replacement")
            with SessionLocal() as session:
                assert work.expire_leases(session, utcnow() + timedelta(hours=1)) == 1
            response = client.patch(
                f"/api/v1/items/{item['id']}",
                json={"assignees": ["agent", "alex", "replacement"]},
                headers=alex,
            )
            assert response.status_code == 200
            replacement = _runner(client, owner_headers, tmp_path)
            assert replacement.take(item["id"]) is None
        before = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
        held = client.get("/api/v1/work", headers=owner_headers).json()
        events = client.get(f"/api/v1/items/{item['id']}/events", headers=alex).json()
        runner.stop()
        thread.join(ARRIVES)
        assert not thread.is_alive() and not errors
        assert child.poll() is not None
        assert not runner.running and not runner._claimed
        assert client.get("/api/v1/work", headers=owner_headers).json() == held
        view = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
        assert view == before
        assert {"agent", "alex"} <= {a["handle"] for a in view["assignees"]}
        assert view["agent"]["state"] == ("blocked" if takeover else "working")
        assert not view["completed_at"]
        assert client.get(f"/api/v1/items/{item['id']}/events", headers=alex).json() == events
        assert client.get(f"/api/v1/items/{item['id']}/comments", headers=alex).json() == []
        if takeover:
            assert _runner(client, headers, tmp_path).take(item["id"]) is None
        resumed = _runner(client, owner_headers, tmp_path).take(item["id"])
        assert resumed is None
    finally:
        child.finish(-15)
        thread.join(ARRIVES)


def test_exited_parent_with_sleeping_descendant_has_bounded_drain_and_no_late_heartbeat(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    _, headers = make_account("agent")
    item = _assign(client, alex, todo)
    gate = tmp_path / "descendant-exit"
    script = tmp_path / "inherited_pipes.py"
    script.write_text(
        "import json, pathlib, subprocess, sys, time\n"
        "if len(sys.argv) == 2:\n"
        "    json.load(sys.stdin)\n"
        "    subprocess.Popen([sys.executable, __file__, sys.argv[1], 'descendant'],\n"
        "                     stdin=subprocess.DEVNULL)\n"
        "    print(json.dumps({'outcome': 'review', 'note': 'Parent finished'}), flush=True)\n"
        "else:\n"
        "    deadline = time.monotonic() + 60\n"
        "    while not pathlib.Path(sys.argv[1]).exists() and time.monotonic() < deadline:\n"
        "        time.sleep(0.02)\n"
        "    print(json.dumps({'note': 'Late heartbeat'}), flush=True)\n"
        "    print(json.dumps({'outcome': 'done'}), flush=True)\n"
        "    print('Late plain output', flush=True)\n"
        "    print('Late error', file=sys.stderr, flush=True)\n"
    )
    runner = _runner(client, headers, tmp_path, f'"{sys.executable}" "{script}" "{gate}"')
    task = runner.take(item["id"])
    popen = subprocess.Popen
    thread_type = threading.Thread
    spawned = threading.Event()
    parents = []
    readers = []
    heartbeats = []

    def spawn(*args, **kwargs):
        proc = popen(*args, **kwargs)
        parents.append(proc)
        spawned.set()
        return proc

    def track_thread(*args, **kwargs):
        thread = thread_type(*args, **kwargs)
        if getattr(kwargs.get("target"), "__name__", "") in ("read_stdout", "read_stderr"):
            readers.append(thread)
        return thread

    heartbeat = runner.heartbeat

    def progress(*args, **kwargs):
        heartbeats.append(kwargs)
        heartbeat(*args, **kwargs)

    monkeypatch.setattr("slate_runner.subprocess.Popen", spawn)
    monkeypatch.setattr("slate_runner.threading.Thread", track_thread)
    monkeypatch.setattr("slate_runner.STOP_GRACE", 0)
    monkeypatch.setattr(runner, "heartbeat", progress)
    outcomes = []
    worker, done, errors = _thread(lambda: outcomes.append(runner.run(task)))
    stopper = None
    try:
        assert spawned.wait(ARRIVES)
        assert parents[0].wait(ARRIVES) == 0
        stopper, stopped, stop_errors = _thread(runner.stop)
        assert done.wait(ARRIVES), "an exited parent must not wait for descendant pipe EOF"
        assert stopped.wait(ARRIVES), "stop must not wait for descendant pipe EOF"
        assert not errors and not stop_errors
        # A review with no standing line stays in review and requests clarification.
        assert outcomes == ["review"]
        assert not runner.running and not runner._claimed
        assert any(reader.is_alive() for reader in readers), "descendant must still hold pipes"
        before = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
        events = client.get(f"/api/v1/items/{item['id']}/events", headers=alex).json()
        assert before["agent"]["state"] == "review"
        gate.touch()
        for reader in readers:
            reader.join(ARRIVES)
            assert not reader.is_alive()
        assert heartbeats == [], "late progress must not recreate the finished lease"
        assert client.get("/api/v1/work", headers=headers).json() == []
        assert client.get(f"/api/v1/items/{item['id']}", headers=alex).json() == before
        assert client.get(f"/api/v1/items/{item['id']}/events", headers=alex).json() == events
    finally:
        gate.touch()
        worker.join(ARRIVES)
        if stopper:
            stopper.join(ARRIVES)
        for reader in readers:
            reader.join(ARRIVES)


def test_forced_stop_reaps_real_shell_command_before_returning(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    _, headers = make_account("agent")
    item = _assign(client, alex, todo)
    gate = tmp_path / "exit"
    script = tmp_path / "wait_for_stop.py"
    script.write_text(
        "import json, pathlib, sys, time\n"
        "json.load(sys.stdin)\n"
        "print(json.dumps({'note': 'Child started'}), flush=True)\n"
        "deadline = time.monotonic() + 60\n"
        "while not pathlib.Path(sys.argv[1]).exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.02)\n"
    )
    runner = _runner(client, headers, tmp_path, f'"{sys.executable}" "{script}" "{gate}"')
    ready = threading.Event()
    heartbeat = runner.heartbeat

    def progress(*args, **kwargs):
        heartbeat(*args, **kwargs)
        ready.set()

    monkeypatch.setattr(runner, "heartbeat", progress)
    monkeypatch.setattr("slate_runner.STOP_GRACE", 0)
    task = runner.take(item["id"])
    worker, _, errors = _thread(lambda: runner.run(task))
    stopper = None
    try:
        assert ready.wait(ARRIVES)
        stopper, stopped, stop_errors = _thread(runner.stop)
        assert stopped.wait(ARRIVES), "the shell's child kept stdout/stderr open after termination"
        worker.join(ARRIVES)
        assert not errors and not stop_errors and not worker.is_alive()
        view = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
        assert [a["handle"] for a in view["assignees"]] == ["agent"]
        assert view["agent"]["state"] == "working" and not view["completed_at"]
    finally:
        gate.touch()
        worker.join(ARRIVES)
        if stopper:
            stopper.join(ARRIVES)


@pytest.mark.parametrize("kind", ["task", "chat", "doc"])
def test_slow_stdout_updates_past_drain_grace_still_report_terminal_outcome(
    client, alex, todo, make_account, tmp_path, monkeypatch, kind
):
    """Delaying activity, approval, and heartbeat past DRAIN_GRACE must not drop the terminal
    outcome for task, chat, or doc runs, and must not send late heartbeats after finish."""
    import time

    import slate_runner

    monkeypatch.setattr(slate_runner, "DRAIN_GRACE", 0.15)
    delay = slate_runner.DRAIN_GRACE + 0.15

    _, headers = make_account("agent")
    channel = f"list:{todo['id']}"
    item = page = None
    if kind == "task":
        item = _assign(client, alex, todo, title="Slow network task")
    elif kind == "chat":
        r = client.post(
            f"/api/v1/channels/{channel}/messages",
            json={"body_md": "@agent please check"},
            headers=alex,
        )
        assert r.status_code == 201, r.text
    else:
        r = client.post(
            "/api/v1/docs",
            json={"title": "Spec", "body_md": "Ask @agent to review."},
            headers=alex,
        )
        assert r.status_code == 201, r.text
        page = r.json()

    script = tmp_path / f"emit_{kind}.py"
    script.write_text(
        "import json, sys\n"
        "json.load(sys.stdin)\n"
        "print(json.dumps({'activity': ['terminal: echo hi']}), flush=True)\n"
        "print(json.dumps({'approval': {'request_id': 'ap-1', 'tool': 'terminal', "
        "'command': 'echo hi'}}), flush=True)\n"
        "print(json.dumps({'note': 'Working on it'}), flush=True)\n"
        "print(json.dumps({'outcome': 'done', 'reply': 'Finished cleanly'}), flush=True)\n"
    )
    runner = _runner(client, headers, tmp_path, f'"{sys.executable}" "{script}"')
    real_call = runner.call
    real_request = runner.http.request
    events_lock = threading.Lock()
    finished = False
    late_heartbeats: list[str] = []

    def spy_request(method, url, **kwargs):
        nonlocal finished
        path = url.split("/api/v1", 1)[-1]
        with events_lock:
            if finished and path.endswith("/heartbeat"):
                late_heartbeats.append(path)
        response = real_request(method, url, **kwargs)
        if path.endswith("/finish"):
            with events_lock:
                finished = True
        return response

    def slow_call(method, path, body=None):
        if path.endswith(("/activity", "/approval", "/heartbeat")):
            time.sleep(delay)
        return real_call(method, path, body)

    monkeypatch.setattr(runner.http, "request", spy_request)
    monkeypatch.setattr(runner, "call", slow_call)
    assert runner.once() == 0
    # Give any stalled background thread time to finish and verify zero late heartbeats.
    time.sleep(delay + 0.05)
    assert late_heartbeats == []

    if kind == "task":
        view = client.get(f"/api/v1/items/{item['id']}", headers=alex).json()
        assert view["completed_at"] is not None
        comments = client.get(f"/api/v1/items/{item['id']}/comments", headers=alex).json()
        assert any(c["body_md"] == "Finished cleanly" for c in comments)
    elif kind == "chat":
        msgs = client.get(f"/api/v1/channels/{channel}/messages", headers=alex).json()
        assert any(m["body_md"] == "Finished cleanly" for m in msgs)
    else:
        comments = client.get(f"/api/v1/docs/{page['id']}/comments", headers=alex).json()
        assert any(c["body_md"] == "Finished cleanly" for c in comments)


def test_emitter_coalesces_activity_preserves_approvals_and_accumulates_seen(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """Under load, superseded activity payloads coalesce, approval transitions stay ordered,
    and every `seen` comment ID is accumulated and flushed before finish."""
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Coalesce and seen", who=("agent", "alex"))
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    c1 = client.post(
        f"/api/v1/items/{item['id']}/comments",
        json={"body_md": "First note", "assignee": "agent"},
        headers=alex,
    ).json()
    c2 = client.post(
        f"/api/v1/items/{item['id']}/comments",
        json={"body_md": "Second note", "assignee": "agent"},
        headers=alex,
    ).json()

    child = Child()
    lines = [
        '{"note": "Starting"}\n',
        *[f'{{"activity": ["step-{i}"]}}\n' for i in range(25)],
        '{"approval": {"request_id": "ap-1", "tool": "terminal", "command": "ls"}}\n',
        '{"approval": null}\n',
        '{"approval": {"request_id": "ap-2", "tool": "terminal", "command": "pwd"}}\n',
        f'{{"seen": ["{c1["id"]}"], "note": "Read first"}}\n',
        f'{{"seen": ["{c2["id"]}"], "note": "Read second"}}\n',
        '{"outcome": "done", "reply": "Handled both"}\n',
    ]
    child.stdout = io.StringIO("".join(lines))
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    first_beat_entered = threading.Event()
    release_first_beat = threading.Event()
    approvals_seen: list[str | None] = []
    activities_seen: list[list[str]] = []
    seen_ids_sent: list[str] = []
    all_approvals_delivered = threading.Event()
    real_call = runner.call

    def spy_call(method, path, body=None):
        if path.endswith("/heartbeat"):
            if not first_beat_entered.is_set():
                first_beat_entered.set()
                assert release_first_beat.wait(HELD)
            for sid in (body or {}).get("seen") or []:
                seen_ids_sent.append(sid)
        elif path.endswith("/approval"):
            ap = (body or {}).get("approval")
            approvals_seen.append(ap["request_id"] if isinstance(ap, dict) else None)
            if len(approvals_seen) == 3:
                all_approvals_delivered.set()
        elif path.endswith("/activity"):
            activities_seen.append(list((body or {}).get("lines") or []))
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", spy_call)
    outcomes: list[str] = []
    thread, _, errors = _thread(lambda: outcomes.append(runner.run(task)))
    try:
        assert first_beat_entered.wait(ARRIVES)
        assert child.waiting.wait(ARRIVES)
        # All 25 activity lines were enqueued while the first heartbeat blocked the emitter.
        release_first_beat.set()
        assert all_approvals_delivered.wait(ARRIVES)
        child.finish(0)
        thread.join(ARRIVES)
        assert not thread.is_alive() and not errors
    finally:
        release_first_beat.set()
        child.finish(0)
        thread.join(ARRIVES)

    assert outcomes == ["done"]
    assert approvals_seen == ["ap-1", None, "ap-2"]
    assert len(activities_seen) <= 8
    assert activities_seen[-1] == ["step-24"]
    assert set(seen_ids_sent) == {c1["id"], c2["id"]}
    rows = client.get(f"/api/v1/items/{item['id']}/comments", headers=alex).json()
    by_id = {c["id"]: c for c in rows}
    assert by_id[c1["id"]]["seen_at"] is not None
    assert by_id[c2["id"]]["seen_at"] is not None


def test_best_effort_stdout_calls_use_shorter_timeout(tmp_path, monkeypatch):
    """Best-effort stdout calls (activity, approval, progress-only heartbeat) use
    BEST_EFFORT_TIMEOUT (< 30s), while finish and periodic heartbeats keep the default."""
    import slate_runner

    recorded: list[tuple[str, float | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        if path == "/work/next":
            return httpx.Response(
                200,
                json={
                    "item": {"id": "it1", "list_id": "l1", "title": "T"},
                    "lease": {"run_id": "r1"},
                },
            )
        return httpx.Response(200, json={})

    http = httpx.Client(transport=httpx.MockTransport(handler), timeout=30.0)
    real_request = http.request

    def spy_request(method, url, **kwargs):
        recorded.append((url.split("/api/v1", 1)[-1], kwargs.get("timeout")))
        return real_request(method, url, **kwargs)

    monkeypatch.setattr(http, "request", spy_request)
    runner = slate_runner.Runner(
        "http://testserver",
        "tok",
        "true",
        state_path=tmp_path / "runner.json",
        client=http,
        log=lambda msg: None,
    )
    task = runner.take("it1")
    child = Child()
    child.stdout = io.StringIO(
        '{"activity": ["step"]}\n'
        '{"approval": {"request_id": "ap-1", "tool": "terminal"}}\n'
        '{"note": "Working"}\n'
        '{"outcome": "done", "reply": "Done"}\n'
    )
    child.timeouts = 1  # trigger one periodic heartbeat before exit
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    saw_approval = threading.Event()
    real_approval = runner.approval

    def track_approval(*args, **kwargs):
        real_approval(*args, **kwargs)
        saw_approval.set()

    monkeypatch.setattr(runner, "approval", track_approval)
    thread, _, errors = _thread(lambda: runner.run(task))
    try:
        assert child.waiting.wait(ARRIVES)
        assert saw_approval.wait(ARRIVES)
        child.finish(0)
        thread.join(ARRIVES)
        assert not thread.is_alive() and not errors
    finally:
        child.finish(0)
        thread.join(ARRIVES)
        http.close()

    by_path: dict[str, list[float | None]] = {}
    for path, timeout in recorded:
        by_path.setdefault(path, []).append(timeout)

    assert slate_runner.BEST_EFFORT_TIMEOUT < 30.0
    assert by_path["/work/it1/activity"] == [slate_runner.BEST_EFFORT_TIMEOUT]
    assert by_path["/work/it1/approval"] == [slate_runner.BEST_EFFORT_TIMEOUT]
    # One progress-only heartbeat (short timeout) and one periodic heartbeat (default timeout).
    assert slate_runner.BEST_EFFORT_TIMEOUT in by_path["/work/it1/heartbeat"]
    assert None in by_path["/work/it1/heartbeat"]
    assert by_path["/work/it1/finish"] == [None]


def test_stop_does_not_block_on_stalled_best_effort_update(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """Runner.stop() must return promptly even while a best-effort activity call is stalled."""
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Stalled activity")
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    child = Child()
    child.pid = -12345
    child.stdout = io.StringIO('{"activity": ["slow step"]}\n')
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)
    monkeypatch.setattr("slate_runner.os.killpg", lambda *a: child.terminate(), raising=False)
    monkeypatch.setattr("slate_runner.subprocess.run", lambda *a, **kw: child.terminate())
    monkeypatch.setattr("slate_runner.STOP_GRACE", 0)

    activity_started = threading.Event()
    release_activity = threading.Event()
    real_call = runner.call

    def stalled_activity(method, path, body=None):
        if path.endswith("/activity"):
            activity_started.set()
            release_activity.wait(HELD)
            return None
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", stalled_activity)
    worker, _, errors = _thread(lambda: runner.run(task))
    stopper = None
    try:
        assert activity_started.wait(ARRIVES)
        assert child.waiting.wait(ARRIVES)
        stopper, stopped, stop_errors = _thread(runner.stop)
        assert stopped.wait(ARRIVES), "Runner.stop() blocked on a stalled best-effort HTTP update"
        worker.join(ARRIVES)
        assert not worker.is_alive() and not errors and not stop_errors
    finally:
        release_activity.set()
        child.finish(-15)
        worker.join(ARRIVES)
        if stopper:
            stopper.join(ARRIVES)


def test_delayed_emitter_409_heartbeat_does_not_kill_followup_run(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """A delayed 409 heartbeat from run 1's _UpdateEmitter after run 2 has started must leave
    run 2's state, _interrupted, and child process untouched."""
    monkeypatch.setattr("slate_runner.DRAIN_GRACE", 0.1)
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Emitter 409 race", who=("agent", "alex"))
    runner = _runner(client, headers, tmp_path)

    child1 = Child()
    child1.stdout = io.StringIO(
        '{"note": "Run 1 progress"}\n{"outcome": "answered", "reply": "Run 1 done"}\n'
    )
    child2 = Child()
    child2.stdout = io.StringIO('{"outcome": "done", "reply": "Run 2 done"}\n')
    children = iter([child1, child2])
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: next(children))

    stopped_procs: list[object] = []
    real_stop_local = runner._stop_local

    def spy_stop_local(proc):
        stopped_procs.append(proc)
        real_stop_local(proc)

    monkeypatch.setattr(runner, "_stop_local", spy_stop_local)

    emitters: list[object] = []
    real_emitter_cls = sys.modules["slate_runner"]._UpdateEmitter

    def track_emitter(*args, **kwargs):
        em = real_emitter_cls(*args, **kwargs)
        emitters.append(em)
        return em

    monkeypatch.setattr("slate_runner._UpdateEmitter", track_emitter)

    task1 = runner.take(item["id"])
    assert task1 is not None
    run_id_1 = task1["lease"]["run_id"]

    stale_entered = threading.Event()
    release_stale = threading.Event()
    stale_status: list[int] = []
    real_call = runner.call

    def intercept_call(method, path, body=None):
        if path == f"/work/{item['id']}/heartbeat" and (body or {}).get("run_id") == run_id_1:
            stale_entered.set()
            assert release_stale.wait(HELD)
            try:
                with runner._call_options(cancel=None):
                    return real_call(method, path, body)
            except Exception as exc:
                stale_status.append(getattr(exc, "status", -1))
                raise
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", intercept_call)

    outcomes1: list[str] = []
    worker1, _, errors1 = _thread(lambda: outcomes1.append(runner.run(task1)))
    worker2 = None
    try:
        assert stale_entered.wait(ARRIVES), "_UpdateEmitter heartbeat did not start"
        assert child1.waiting.wait(ARRIVES)

        # Finish run 1 while its _UpdateEmitter heartbeat is still stalled in flight.
        child1.finish(0)
        worker1.join(ARRIVES)
        assert not worker1.is_alive() and not errors1
        assert outcomes1 == ["answered"]

        # Start run 2 on the same item.
        r = client.post(
            f"/api/v1/items/{item['id']}/comments",
            json={"body_md": "Second pass", "assignee": "agent"},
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

        # Release run 1's stalled emitter heartbeat -> server returns 409 Conflict.
        release_stale.set()
        emitters[0]._thread.join(ARRIVES)
        assert not emitters[0]._thread.is_alive()
        assert stale_status == [409]

        # Run 2 must remain completely unaffected.
        assert runner._records[item["id"]]["run_id"] == run_id_2
        assert runner._records[item["id"]]["state"] == "running"
        assert item["id"] not in runner._interrupted
        assert runner.running.get(item["id"]) is child2
        assert child2.poll() is None
        assert stopped_procs == []

        # Run 2 completes cleanly and its emitter thread is joined before run() returns.
        child2.finish(0)
        worker2.join(ARRIVES)
        assert not worker2.is_alive() and not errors2
        assert outcomes2 == ["done"]
        assert not emitters[1]._thread.is_alive()
        assert runner._records[item["id"]]["run_id"] == run_id_2
        assert runner._records[item["id"]]["state"] == "delivered"
    finally:
        release_stale.set()
        child1.finish(0)
        child2.finish(0)
        worker1.join(ARRIVES)
        if worker2 is not None:
            worker2.join(ARRIVES)


def test_matching_run_id_409_heartbeat_interrupts_active_run(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """A 409 heartbeat whose run_id matches the active run must still mark the record
    reconciliation_required, add the key to _interrupted, and stop the child process."""
    from slate.db import SessionLocal
    from slate.models import utcnow
    from slate.service import work

    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Active lease loss")
    runner = _runner(client, headers, tmp_path)

    child = Child()
    child.pid = -12345
    child.timeouts = 1  # trigger a periodic heartbeat after lease expiry
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)
    monkeypatch.setattr("slate_runner.os.killpg", lambda *a: child.terminate(), raising=False)
    monkeypatch.setattr("slate_runner.subprocess.run", lambda *a, **kw: child.terminate())

    task = runner.take(item["id"])
    assert task is not None
    run_id = task["lease"]["run_id"]

    # Expire the lease on the server before the periodic heartbeat fires.
    with SessionLocal() as session:
        assert work.expire_leases(session, utcnow() + timedelta(hours=1)) == 1

    outcome = runner.run(task)
    assert outcome == "reconciliation_required"
    assert runner._records[item["id"]]["run_id"] == run_id
    assert runner._records[item["id"]]["state"] == "reconciliation_required"
    assert runner._records[item["id"]]["remote_state"] == "unknown"
    assert item["id"] in runner._interrupted
    assert child.poll() is not None


@pytest.mark.parametrize(
    "first_error",
    [
        lambda: __import__("slate_runner").SlateHTTPError(503, "service unavailable"),
        lambda: httpx.TimeoutException("timed out"),
    ],
)
def test_approval_retries_transient_error_logs_and_populates_liveactivity(
    client, alex, todo, make_account, tmp_path, monkeypatch, first_error
):
    """A transient 503 or httpx.TimeoutException on POST /work/{item_id}/approval logs the failure
    and retries with backoff until Slate accepts it and populates liveactivity.live."""
    monkeypatch.setattr("slate_runner.APPROVAL_RETRY_FIRST", 0.02)
    monkeypatch.setattr("slate_runner.APPROVAL_RETRY_MAX", 0.08)
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Approval retry")
    logs: list[str] = []
    runner = _runner(client, headers, tmp_path)
    runner.log = logs.append
    task = runner.take(item["id"])
    child = Child()
    child.stdout = io.StringIO(
        '{"approval": {"request_id": "ap-retry", "tool": "terminal", "command": "rm -rf /tmp/x"}}\n'
        '{"outcome": "done", "reply": "Approved and completed"}\n'
    )
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    attempts = 0
    delivered = threading.Event()
    real_call = runner.call

    def flaky_approval(method, path, body=None):
        nonlocal attempts
        if path.endswith("/approval"):
            attempts += 1
            if attempts == 1:
                raise first_error()
            out = real_call(method, path, body)
            delivered.set()
            return out
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", flaky_approval)
    outcomes: list[str] = []
    worker, _, errors = _thread(lambda: outcomes.append(runner.run(task)))
    try:
        assert child.waiting.wait(ARRIVES)
        assert delivered.wait(ARRIVES), "approval retry did not succeed"
        live = client.get(f"/api/v1/work/{item['id']}/activity", headers=alex).json()
        assert live["approval"] is not None
        assert live["approval"]["request_id"] == "ap-retry"
        child.finish(0)
        worker.join(ARRIVES)
        assert not worker.is_alive() and not errors
    finally:
        child.finish(0)
        worker.join(ARRIVES)

    assert outcomes == ["done"]
    assert attempts == 2
    assert any("approval" in m and "failed" in m for m in logs)


def test_approval_does_not_retry_non_retryable_4xx(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """Non-retryable 4xx on approval is logged once and not retried."""
    import slate_runner

    monkeypatch.setattr("slate_runner.APPROVAL_RETRY_FIRST", 0.02)
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Approval 4xx")
    logs: list[str] = []
    runner = _runner(client, headers, tmp_path)
    runner.log = logs.append
    task = runner.take(item["id"])
    child = Child()
    child.stdout = io.StringIO(
        '{"approval": {"request_id": "ap-409", "tool": "terminal"}}\n'
        '{"outcome": "done", "reply": "Done"}\n'
    )
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    attempts = 0
    first_seen = threading.Event()
    real_call = runner.call

    def conflict_approval(method, path, body=None):
        nonlocal attempts
        if path.endswith("/approval"):
            attempts += 1
            first_seen.set()
            raise slate_runner.SlateHTTPError(409, "stale lease")
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", conflict_approval)
    worker, _, errors = _thread(lambda: runner.run(task))
    try:
        assert child.waiting.wait(ARRIVES)
        assert first_seen.wait(ARRIVES)
        time.sleep(0.08)
        assert attempts == 1
        child.finish(0)
        worker.join(ARRIVES)
        assert not worker.is_alive() and not errors
    finally:
        child.finish(0)
        worker.join(ARRIVES)

    assert any("409" in m for m in logs)


def test_approval_retry_stops_when_cleared_by_child(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """Emitting `{"approval": null}` stops retrying a failed earlier approval."""
    import slate_runner

    monkeypatch.setattr("slate_runner.APPROVAL_RETRY_FIRST", 0.1)
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Approval clear stops retry")
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])

    r_fd, w_fd = os.pipe()
    child = Child()
    child.stdout = os.fdopen(r_fd, "r", encoding="utf-8")
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    sent: list[str | None] = []
    first_failed = threading.Event()
    cleared = threading.Event()
    real_call = runner.call

    def spy_call(method, path, body=None):
        if path.endswith("/approval"):
            ap = (body or {}).get("approval")
            req_id = ap["request_id"] if isinstance(ap, dict) else None
            sent.append(req_id)
            if req_id == "ap-old":
                first_failed.set()
                raise slate_runner.SlateHTTPError(503, "transient")
            out = real_call(method, path, body)
            cleared.set()
            return out
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", spy_call)
    worker, _, errors = _thread(lambda: runner.run(task))
    try:
        with os.fdopen(w_fd, "w", encoding="utf-8") as w:
            w.write('{"approval": {"request_id": "ap-old", "tool": "terminal"}}\n')
            w.flush()
            assert first_failed.wait(ARRIVES)
            w.write('{"approval": null}\n')
            w.flush()
            assert cleared.wait(ARRIVES)
            time.sleep(0.15)
            w.write('{"outcome": "done", "reply": "Done"}\n')
            w.flush()
        assert child.waiting.wait(ARRIVES)
        child.finish(0)
        worker.join(ARRIVES)
        assert not worker.is_alive() and not errors
    finally:
        child.finish(0)
        worker.join(ARRIVES)

    # A slow machine may retry it before the clear is written; never after.
    assert sent[0] == "ap-old" and sent.count(None) == 1 and sent[-1] is None


def test_late_seen_during_slow_activity_settles_ask_on_finish(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """A late `{"seen": ["c1"]}` emitted while a slow activity call is in flight still settles
    Ask c1 via FinishIn.seen on POST /work/{item_id}/finish, leaving zero pending Asks."""
    monkeypatch.setattr("slate_runner.EMIT_FLUSH_GRACE", 0.15)
    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Slow activity seen", who=("agent", "alex"))
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    ask = client.post(
        f"/api/v1/items/{item['id']}/comments",
        json={"body_md": "Steer mid-run", "assignee": "agent"},
        headers=alex,
    ).json()

    r_fd, w_fd = os.pipe()
    child = Child()
    child.stdout = os.fdopen(r_fd, "r", encoding="utf-8")
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    activity_entered = threading.Event()
    release_activity = threading.Event()
    finish_bodies: list[dict] = []
    real_call = runner.call

    def slow_activity(method, path, body=None):
        if path.endswith("/activity"):
            activity_entered.set()
            release_activity.wait(HELD)
            return None
        if path.endswith("/finish"):
            finish_bodies.append(dict(body or {}))
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", slow_activity)
    outcomes: list[str] = []
    worker, _, errors = _thread(lambda: outcomes.append(runner.run(task)))
    try:
        with os.fdopen(w_fd, "w", encoding="utf-8") as w:
            w.write('{"activity": ["long step"]}\n')
            w.flush()
            assert activity_entered.wait(ARRIVES)
            assert child.waiting.wait(ARRIVES)
            # Emit seen and terminal outcome while activity is stalled, then exit immediately.
            w.write(json.dumps({"seen": [ask["id"]]}) + "\n")
            w.write('{"outcome": "done", "reply": "Handled steered ask"}\n')
            w.flush()
        child.finish(0)
        worker.join(ARRIVES)
        assert not worker.is_alive() and not errors
    finally:
        release_activity.set()
        child.finish(0)
        worker.join(ARRIVES)

    assert outcomes == ["done"]
    assert finish_bodies and finish_bodies[0].get("seen") == [ask["id"]]
    rows = client.get(f"/api/v1/items/{item['id']}/comments", headers=alex).json()
    by_id = {c["id"]: c for c in rows}
    assert by_id[ask["id"]]["seen_at"] is not None
    assert by_id[ask["id"]]["resolved_at"] is not None
    # Zero pending Asks remain for a duplicate turn.
    assert runner.take(item["id"]) is None


def test_failed_heartbeat_seen_still_settles_via_finish_and_falls_back_on_422(
    client, alex, todo, make_account, tmp_path, monkeypatch
):
    """When heartbeat(seen=...) fails transiently, finish delivers seen atomically. If an older
    server rejects FinishIn.seen with 422, the runner falls back to heartbeat(seen=...) plus
    finish without seen."""
    import slate_runner

    _, headers = make_account("agent")
    item = _assign(client, alex, todo, title="Failed heartbeat seen", who=("agent", "alex"))
    runner = _runner(client, headers, tmp_path)
    task = runner.take(item["id"])
    ask = client.post(
        f"/api/v1/items/{item['id']}/comments",
        json={"body_md": "Mid-run steer", "assignee": "agent"},
        headers=alex,
    ).json()

    child = Child()
    child.stdout = io.StringIO(
        json.dumps({"seen": [ask["id"]], "note": "Read it"})
        + "\n"
        + '{"outcome": "done", "reply": "Done"}\n'
    )
    monkeypatch.setattr("slate_runner.subprocess.Popen", lambda *a, **kw: child)

    hb_calls: list[dict] = []
    finish_calls: list[dict] = []
    real_call = runner.call

    def old_server_call(method, path, body=None):
        if path.endswith("/heartbeat"):
            hb_calls.append(dict(body or {}))
            if len(hb_calls) == 1:
                raise slate_runner.SlateHTTPError(503, "transient")
        elif path.endswith("/finish"):
            finish_calls.append(dict(body or {}))
            if "seen" in (body or {}):
                raise slate_runner.SlateHTTPError(
                    422, [{"loc": ["body", "seen"], "msg": "Extra inputs are not permitted"}]
                )
        return real_call(method, path, body)

    monkeypatch.setattr(runner, "call", old_server_call)
    outcomes: list[str] = []
    worker, _, errors = _thread(lambda: outcomes.append(runner.run(task)))
    try:
        assert child.waiting.wait(ARRIVES)
        child.finish(0)
        worker.join(ARRIVES)
        assert not worker.is_alive() and not errors
    finally:
        child.finish(0)
        worker.join(ARRIVES)

    assert outcomes == ["done"]
    assert len(finish_calls) == 2
    assert finish_calls[0].get("seen") == [ask["id"]]
    assert "seen" not in finish_calls[1]
    assert len(hb_calls) >= 2 and hb_calls[-1].get("seen") == [ask["id"]]
    rows = client.get(f"/api/v1/items/{item['id']}/comments", headers=alex).json()
    by_id = {c["id"]: c for c in rows}
    assert by_id[ask["id"]]["seen_at"] is not None
    assert by_id[ask["id"]]["resolved_at"] is not None
    assert runner.take(item["id"]) is None
