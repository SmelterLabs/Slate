"""A turn cut off by a gateway restart: the `settle` hook proves it is over, and the card goes on in
a new session, because Hermes keeps the old one paused on the lost turn and runs nothing sent to
it. Against the fake gateway; never a live Hermes."""

from __future__ import annotations

import pytest
import run_task
from test_hermes_adapter import ITEM
from test_late_turn import DONE, REPLY, chat, go, strand

RESTARTED = "2026-11-08T22:00:00Z"
CARD = {"item": ITEM, "thread": {"ref": "sess-new"}}


def ask_settled(gw, settings, item_id="it1"):
    task = {"kind": "settle", "item_id": item_id}
    return run_task.run(task, settings, slate=None, hermes=gw.client())


def test_the_adapter_declares_the_hook():
    assert run_task.CAPABILITIES["settle"] is True


def test_settle_proves_a_turn_over_after_a_restart_and_keeps_its_marker(tmp_path):
    gw, settings = strand(tmp_path)
    gw.health = [RESTARTED]
    out = ask_settled(gw, settings)
    assert out["settled"] is True and "restarted" in out["evidence"]
    assert run_task.load_pending(settings, "it1")["session_id"] == "sess-new"


def test_settle_waits_while_the_run_is_going_and_follows_it_to_its_end(tmp_path):
    gw, settings = strand(tmp_path, status="running")
    gw.active = 0
    assert ask_settled(gw, settings) == {"settled": False}
    gw.runs["r1"] = {"status": "completed", "output": DONE}
    assert ask_settled(gw, settings)["settled"] is True


@pytest.mark.parametrize("why", ["no marker", "gateway down"])
def test_settle_claims_nothing_without_proof(tmp_path, why):
    gw, settings = strand(tmp_path)
    gw.down = why == "gateway down"
    out = ask_settled(gw, settings, "other" if why == "no marker" else "it1")
    assert out == {"settled": False}


@pytest.mark.parametrize("reply", [None, REPLY])
def test_a_cut_off_card_goes_on_in_a_new_session_that_knows_why(tmp_path, reply):
    gw, settings = strand(tmp_path)
    gw.health = [RESTARTED]
    made = len(gw.created)
    out, _, _ = go(gw, tmp_path, {**CARD, **({"reply": reply} if reply else {})})
    assert out["outcome"] == "done" and len(gw.created) == made + 1
    assert gw.turns[-1]["message"].startswith(run_task.CUT_OFF.format(session="sess-new"))
    assert run_task.load_pending(settings, "it1") is None


def test_a_failed_new_session_does_not_lead_back_to_the_paused_one(tmp_path):
    gw, _ = strand(tmp_path)
    gw.health = [RESTARTED]
    made, turns, gw.create_status = len(gw.created), len(gw.turns), 500
    out, _, _ = go(gw, tmp_path, CARD)
    assert out["outcome"] == "failed" and len(gw.turns) == turns
    gw.create_status = 201
    out, _, _ = go(gw, tmp_path, CARD)
    assert out["outcome"] == "done" and len(gw.created) == made + 2


def test_a_turn_that_ended_by_itself_keeps_its_session(tmp_path):
    gw, _ = strand(tmp_path, status="cancelled")
    made = len(gw.created)
    out, _, _ = go(gw, tmp_path, {**CARD, "reply": REPLY})
    assert out["outcome"] == "done" and len(gw.created) == made


def test_a_cut_off_chat_goes_on_in_a_new_session(tmp_path):
    from test_late_turn import Runs

    gw = Runs(stream=[[(0, ("run.started", {"run_id": "r1"})), (61, None)]])
    assert chat(gw, tmp_path)["outcome"] == "release"
    made = len(gw.created)
    gw.health = [RESTARTED]
    gw.events = [("assistant.completed", {"content": DONE}), ("run.completed", {})]
    assert chat(gw, tmp_path) == {"outcome": "done", "reply": "Sent it."}
    assert len(gw.created) == made + 1
