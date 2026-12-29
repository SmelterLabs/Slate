"""The load test's regression check fails for a slower Slate and not for a machine that pauses."""

from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import socket
import subprocess
import threading
from itertools import chain, repeat

import pytest

from conftest import ROOT

_spec = importlib.util.spec_from_file_location("load_test", ROOT / "scripts" / "load_test.py")
load_test = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(load_test)

BUDGETS = json.loads((ROOT / "bench" / "budgets.json").read_text())
BATCH = "agent POST /batch (5 changes)"


def _result(**batch) -> dict:
    ms = {"p50": 70.0, "p95": 150.0}
    calls = {name: dict(ms) for name in BUDGETS["times_baseline"]["calls"]}
    calls[BATCH].update(batch)
    return {
        "calls": calls,
        "fanout_ms": dict(ms),
        "events_missed": 0,
        "errors": 0,
        "rss_mb": {"peak": 210.0},
    }


def _check(*current: dict) -> tuple[int, list[str]]:
    """`current` are this commit's runs, the last one repeated; the baseline's never vary."""
    runs = chain(current, repeat(current[-1]))
    rounds, broken = load_test.regression_check(
        BUDGETS, lambda: {"baseline": _result(), "current": next(runs)}
    )
    return len(rounds), broken


def test_the_same_speed_passes_in_one_round():
    assert _check(_result()) == (1, [])


def test_a_pause_in_one_run_is_measured_again():
    assert _check(_result(p95=1454.0), _result()) == (2, [])
    # Another measure slow in the next round is another pause, not the same slowdown.
    assert _check(_result(p95=1454.0), _result(p50=900.0), _result()) == (2, [])


def test_a_slower_call_fails_when_every_round_says_so():
    rounds, broken = _check(_result(p50=200.0))
    assert rounds == load_test.ROUNDS
    assert len(broken) == 1 and broken[0].startswith(f"{BATCH} p50: 200.0 ms")


def test_a_wrong_result_fails_at_once():
    lost, unmeasured = _result(), copy.deepcopy(_result())
    lost["events_missed"] = 1
    del unmeasured["calls"][BATCH]
    assert _check(lost) == (1, ["events_missed 1 > 0"])
    assert _check(unmeasured) == (1, [f"{BATCH}: not measured"])


def _git(folder, *args) -> str:
    who = ["-c", "user.name=ci", "-c", "user.email=ci@example.com", "-c", "commit.gpgsign=false"]
    done = subprocess.run(
        ["git", "-C", str(folder), *who, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.fixture
def shallow(tmp_path, monkeypatch):
    """A clone that holds only the newest commit, as CI's checkouts do, and the older one's id."""
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    _git(origin, "init", "-q")
    for text in ("before", "after"):
        (origin / "speed.txt").write_text(text)
        _git(origin, "add", ".")
        _git(origin, "commit", "-q", "-m", text)
    baseline = _git(origin, "rev-parse", "HEAD~1")
    _git(tmp_path, "clone", "-q", "--depth", "1", origin.as_uri(), str(clone))
    monkeypatch.setattr(load_test, "ROOT", clone)
    return clone, baseline


def _worktrees(clone) -> int:
    return _git(clone, "worktree", "list", "--porcelain").count("worktree ")


@pytest.mark.parametrize("ends", [None, RuntimeError, KeyboardInterrupt, SystemExit])
def test_the_baseline_is_fetched_and_its_folder_goes_however_the_run_ends(shallow, ends):
    clone, baseline = shallow
    assert _git(clone, "rev-list", "--count", "HEAD") == "1"

    def run():
        with load_test.checked_out(baseline) as folder:
            folders.append(folder)
            assert (folder / "speed.txt").read_text() == "before"
            (folder / "made-by-the-run").write_text("x")
            if ends:
                raise ends

    folders = []
    if ends:
        with pytest.raises(ends):
            run()
    else:
        run()
    assert not folders[0].parent.exists()
    assert _worktrees(clone) == 1
    assert (clone / "speed.txt").read_text() == "after"


@pytest.mark.parametrize("folder_left", [True, False])
def test_what_a_killed_run_left_does_not_stop_the_next(shallow, tmp_path, folder_left):
    clone, baseline = shallow
    killed = tmp_path / "killed" / "baseline"
    _git(clone, "fetch", "-q", "--depth", "1", "origin", baseline)
    _git(clone, "worktree", "add", "-q", "--detach", str(killed), baseline)
    if not folder_left:
        shutil.rmtree(killed)
    with load_test.checked_out(baseline) as folder:
        assert (folder / "speed.txt").read_text() == "before"
    assert _worktrees(clone) == 2  # the leftover is not this run's to delete


def test_a_port_a_killed_run_still_holds_is_waited_for():
    with socket.create_server(("127.0.0.1", 0)) as held:
        port = held.getsockname()[1]
        with pytest.raises(SystemExit, match=f"port {port} is in use"):
            load_test.wait_for_port(port, patience=0)
        threading.Timer(0.2, held.close).start()
        load_test.wait_for_port(port)
