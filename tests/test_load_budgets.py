"""The load test's regression check fails for a slower Slate and not for a machine that pauses."""

from __future__ import annotations

import copy
import importlib.util
import json
from itertools import chain, repeat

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
