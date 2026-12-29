"""The runner's state file is rewritten every time the stream moves on, so what it holds stays
small however many cards the agent has finished, and nothing a run still needs is dropped."""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import API
from test_clients import Runner, _assign, _runner

from slate_runner import DELIVERED_KEPT  # isort: skip (test_clients puts it on the path)

REPLY = "word " * 3800  # as long as a reply may be


def _offline(tmp_path, answer=lambda request: httpx.Response(200, json={})):
    """A runner on this folder's state file whose server is `answer`."""
    return Runner(
        "http://slate.example.com",
        "t",
        "true",
        state_path=tmp_path / "runner.json",
        client=httpx.Client(transport=httpx.MockTransport(answer)),
        log=lambda msg: None,
    )


def _finish(runner, key, run_id=None):
    run_id = run_id or f"run-{key}"
    runner._record(key, run_id=run_id, state="running", remote_state="unknown")
    body = {"outcome": "done", "reply": REPLY, "run_id": run_id}
    return runner._deliver(key, f"/work/{key}/finish", body)


def _saved(runner):
    return json.loads(runner.state_path.read_text(encoding="utf-8"))["runs"]


def test_the_state_file_does_not_grow_with_finished_cards(tmp_path):
    runner = _offline(tmp_path)
    sizes = []
    for n in range(DELIVERED_KEPT * 3):
        assert _finish(runner, f"card{n:04d}") == "done"
        sizes.append(runner.state_path.stat().st_size)
    assert sizes[-1] == sizes[DELIVERED_KEPT] < 10_000
    newest = [f"card{n:04d}" for n in range(DELIVERED_KEPT * 2, DELIVERED_KEPT * 3)]
    assert list(_saved(runner)) == list(runner._records) == newest
    assert runner._records[newest[-1]] == {
        "run_id": f"run-{newest[-1]}",
        "state": "delivered",
        "remote_state": "terminal",
    }


def test_a_card_finished_again_counts_as_new(tmp_path):
    runner = _offline(tmp_path)
    for n in range(DELIVERED_KEPT):
        _finish(runner, f"card{n}")
    _finish(runner, "card0", run_id="second")
    _finish(runner, "another")
    assert "card1" not in runner._records
    assert runner._records["card0"]["run_id"] == "second"


def test_an_older_runners_file_is_trimmed_when_read(tmp_path):
    result = {"outcome": "done", "reply": REPLY, "run_id": "r"}
    whole = {"run_id": "r", "remote_state": "terminal", "path": "/p", "result": result}
    kept = {
        "undelivered": {**whole, "state": "delivery_failed"},
        "lost": {"run_id": "r", "state": "reconciliation_required", "remote_state": "unknown"},
    }
    retained = [{"key": "k", "run_id": "r", "path": "/p", "result": result, "reason": "x", "at": 1}]
    runs = {
        **kept,
        "cut-off": {**whole, "state": "delivered", "cut_offs": 2},
        **{f"card{n}": {**whole, "state": "delivered"} for n in range(1000)},
    }
    path = tmp_path / "runner.json"
    path.write_text(json.dumps({"cursor": "c1", "runs": runs, "retained": retained}))

    runner = _offline(tmp_path)
    short = {"run_id": "r", "remote_state": "terminal", "state": "delivered"}
    newest = {f"card{n}": short for n in range(1000 - DELIVERED_KEPT, 1000)}
    expected = {**kept, "cut-off": {**short, "cut_offs": 2}, **newest}
    assert runner._records == expected
    assert runner.cursor() == "c1"
    runner.save_cursor("c2")
    saved = json.loads(path.read_text())
    assert saved == {"cursor": "c2", "runs": expected, "retained": retained}


def test_an_undelivered_result_outlives_newer_cards_and_a_restart(tmp_path):
    sent = []

    def answer(request):
        if request.url.path.endswith("/work/waiting/finish"):
            sent.append(json.loads(request.content))
            return httpx.Response(503 if len(sent) <= 3 else 200, json={})
        return httpx.Response(200, json={})

    runner = _offline(tmp_path, answer)
    assert _finish(runner, "waiting") == "delivery_failed"
    for n in range(DELIVERED_KEPT + 5):
        _finish(runner, f"card{n}")

    restarted = _offline(tmp_path, answer)
    assert restarted.retry_delivery("waiting") == "done"
    assert len(sent) == 4 and all(body == sent[0] for body in sent)
    assert "result" not in _saved(restarted)["waiting"]


def test_a_runner_lost_in_mid_delivery_still_has_the_whole_result(tmp_path):
    class Lost(BaseException):
        pass

    def lose(request):
        raise Lost  # the process ends with the finish on the wire

    with pytest.raises(Lost):
        _finish(_offline(tmp_path, lose), "card")

    sent = []

    def answer(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    restarted = _offline(tmp_path, answer)
    assert restarted.retry_delivery("card") == "done"
    assert sent == [{"outcome": "done", "reply": REPLY, "run_id": "run-card"}]


def test_a_late_refusal_for_a_forgotten_run_changes_nothing(tmp_path):
    """A heartbeat still on the wire when its run finished may be refused long afterwards."""

    def answer(request):
        refused = request.url.path.endswith("/heartbeat")
        return httpx.Response(409 if refused else 200, json={"detail": "no such run"})

    runner = _offline(tmp_path, answer)
    _finish(runner, "card")
    for n in range(DELIVERED_KEPT):
        _finish(runner, f"card{n}")
    assert "card" not in runner._records
    with runner._call_options(run_id="run-card"):
        assert runner.heartbeat("card") is False
    assert "card" not in runner._records and not runner._interrupted
    with pytest.raises(ValueError):
        runner.retry_delivery("card")


def test_a_forgotten_card_granted_again_is_run_and_delivered(
    client, alex, todo, make_account, tmp_path
):
    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    assert runner.once(item["id"]) == 0
    for n in range(DELIVERED_KEPT):
        runner._record(f"card{n}", run_id=f"r{n}", state="delivered")
    assert item["id"] not in runner._records

    r = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "@agent once more", "assignee": "agent"},
        headers=alex,
    )
    assert r.status_code == 201, r.text
    restarted = _runner(client, h, tmp_path)
    again = restarted.take(item["id"])
    assert again and restarted.run(again) == "done"
    assert restarted._records[item["id"]]["run_id"] == again["lease"]["run_id"]
    assert client.get(f"{API}/work", headers=h).json() == []


def test_a_resend_that_crosses_a_new_grant_leaves_the_new_run_alone(
    client, alex, todo, make_account, tmp_path
):
    """Slate has the first result but its answer was lost, so the runner resends it. While that
    is on the wire the card is granted again: the new run must still start and be delivered."""
    _, h = make_account("agent")
    item = _assign(client, alex, todo)
    runner = _runner(client, h, tmp_path)
    call = runner.call

    def unheard(method, path, body=None):
        got = call(method, path, body)
        if path.endswith("/finish"):
            raise httpx.ReadTimeout("the answer was lost")
        return got

    runner.call = unheard
    assert runner.once(item["id"]) == 3
    r = client.post(
        f"{API}/items/{item['id']}/comments",
        json={"body_md": "@agent once more", "assignee": "agent"},
        headers=alex,
    )
    assert r.status_code == 201, r.text

    granted = []

    def crossed(method, path, body=None):
        if path.endswith("/finish") and not granted:
            granted.append(runner.take(item["id"]))
        return call(method, path, body)

    runner.call = crossed
    runner.retry_delivery(item["id"])
    assert granted[0]
    assert runner._records[item["id"]]["run_id"] == granted[0]["lease"]["run_id"]
    assert runner._records[item["id"]]["state"] == "taken"
    assert runner.run(granted[0]) == "done"
