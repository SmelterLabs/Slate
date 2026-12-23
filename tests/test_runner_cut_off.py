"""A run cut off with its runner (the machine restarted) is given back and taken again once the
command proves it is over; without proof, or after a person's Stop, the card waits for a person."""

from __future__ import annotations

import json
import sys

import pytest

from conftest import API
from slate.models import WorkLease
from test_assigned_comments import _comment
from test_clients import _assign, _events, _runner

PROOF = {"settled": True, "evidence": "The runtime restarted"}


def _command(tmp_path, answer=PROOF, **caps):
    """A command that answers `settle` with `answer` and finishes any card `done`."""
    script = tmp_path / "agent.py"
    script.write_text(
        "import json, os, sys\n"
        f"caps = { ({'settle': True, **caps})!r}\n"
        f"answer = {answer!r}\n"
        "if '--capabilities' in sys.argv: print(json.dumps(caps)); sys.exit()\n"
        "task = json.loads(sys.stdin.read())\n"
        "if os.environ.get('SLATE_EVENT') == 'settle':\n"
        "    assert task['kind'] == 'settle' and task['item_id'] == os.environ['SLATE_ITEM_ID']\n"
        "    print(json.dumps(answer))\n"
        "else: print(json.dumps({'outcome': 'done'}))\n",
        encoding="utf-8",
    )
    return f'"{sys.executable}" "{script}"'


def _cut_off(client, h, tmp_path, item, command, **record):
    """Take the card, start its command, and lose the runner: a new process reads its state."""
    before = _runner(client, h, tmp_path, command=command)
    assert before.take(item["id"])
    before._record(item["id"], state="running", remote_state="unknown", **record)
    return _runner(client, h, tmp_path, command=command)


@pytest.fixture
def card(client, alex, todo, make_account):
    _, h = make_account("agent")
    return h, _assign(client, alex, todo)


def test_a_proved_cut_off_run_is_given_back_and_the_card_taken_again(client, alex, card, tmp_path):
    h, item = card
    runner = _cut_off(client, h, tmp_path, item, _command(tmp_path))
    assert runner.take() is None  # still held
    ask = _comment(client, alex, item["id"], "Hello?", assignee="agent")

    assert runner.settle_cut_off() == [item["id"]]
    ended = [e for e in _events(client, alex, item["id"]) if e["type"] == "item.work_finished"]
    assert ended[-1]["after"]["evidence"] == PROOF["evidence"]
    again = runner.take(item["id"])
    assert [a["id"] for a in again["asks"]] == [ask["id"]]  # what waited behind it is answered
    assert runner.run(again) == "done"
    assert "cut_offs" not in runner._records[item["id"]]


@pytest.mark.parametrize("answer", [{"settled": False}, {"settled": True}, {}])
def test_without_proof_the_card_stays_held(client, card, tmp_path, db, answer):
    h, item = card
    runner = _cut_off(client, h, tmp_path, item, _command(tmp_path, answer))
    assert runner.settle_cut_off() == []
    assert db.get(WorkLease, item["id"]) is not None and runner.take() is None


def test_a_command_without_the_hook_is_never_asked(client, card, tmp_path, db):
    h, item = card
    runner = _cut_off(client, h, tmp_path, item, _command(tmp_path, settle=False))
    assert runner.settle_cut_off() == []
    assert db.get(WorkLease, item["id"]) is not None


def test_a_command_too_slow_to_say_what_it_can_do_is_asked_again(
    client, card, tmp_path, monkeypatch
):
    import slate_runner

    h, item = card
    runner = _cut_off(client, h, tmp_path, item, _command(tmp_path))
    real = slate_runner.subprocess.run

    def slow(argv, **kw):  # a machine still starting up
        raise slate_runner.subprocess.TimeoutExpired(argv, kw["timeout"])

    monkeypatch.setattr(slate_runner.subprocess, "run", slow)
    assert runner.settle_cut_off() == []
    monkeypatch.setattr(slate_runner.subprocess, "run", real)
    assert runner.settle_cut_off() == [item["id"]]


def test_a_take_that_never_started_needs_no_proof(client, card, tmp_path):
    h, item = card
    command = _command(tmp_path, {"settled": False}, settle=False)
    assert _runner(client, h, tmp_path, command=command).take(item["id"])
    runner = _runner(client, h, tmp_path, command=command)
    assert runner.settle_cut_off() == [item["id"]]
    assert runner.take(item["id"])


def test_a_run_a_person_stopped_is_not_started_again(client, alex, card, tmp_path, db):
    h, item = card
    command = _command(tmp_path)
    before = _runner(client, h, tmp_path, command=command)
    task = before.take(item["id"])
    before._record(item["id"], state="running", remote_state="unknown")
    before._open_control(item["id"], run_id=task["lease"]["run_id"])
    assert client.post(f"{API}/items/{item['id']}/stop", headers=alex).is_success
    before.heartbeat(item["id"])  # brings the Stop; the runner is lost before it ends the run
    before._close_control(item["id"])

    runner = _runner(client, h, tmp_path, command=command)
    assert runner.settle_cut_off() == []
    assert db.get(WorkLease, item["id"]) is not None


def test_a_card_that_keeps_being_cut_off_waits_for_a_person(client, card, tmp_path):
    from slate_runner import CUT_OFF_MAX

    h, item = card
    command = _command(tmp_path)
    for _ in range(CUT_OFF_MAX):
        runner = _cut_off(client, h, tmp_path, item, command)
        assert runner.settle_cut_off() == [item["id"]]
    runner = _cut_off(client, h, tmp_path, item, command)
    assert runner.settle_cut_off() == []
    saved = json.loads(runner.state_path.read_text())["runs"][item["id"]]
    assert saved["cut_offs"] == CUT_OFF_MAX
