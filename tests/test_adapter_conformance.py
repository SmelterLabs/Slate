"""Tests for the versioned Runner Adapter Contract v1 and its reusable conformance harness.

This module uses an in-test reference adapter so it passes with no optional adapter installed
(AGENTS.md rule 5).
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from adapter_conformance import (
    ADAPTER_CONTRACT_VERSION,
    AdapterHarness,
    StubSlateServer,
    sample_chat_payload,
    sample_doc_payload,
    sample_task_payload,
    validate_capabilities,
    validate_result,
)

REFERENCE_ADAPTER = """\
import json, os, sys, time
from pathlib import Path
import httpx

CAPS = {
    "adapter": "reference-mock",
    "version": 1,
    "work_kinds": ["task", "chat"],
    "resume": "session",
    "approvals": "none",
    "remote_stop": True,
    "probe": "nonce-v1",
}

if "--capabilities" in sys.argv[1:]:
    print(json.dumps(CAPS), flush=True)
    raise SystemExit(0)

if "--probe" in sys.argv[1:]:
    assert not any(k.startswith("SLATE_") for k in os.environ)
    data = json.loads(sys.stdin.read() or "{}")
    print(json.dumps({"ok": True, "nonce": data.get("nonce")}), flush=True)
    raise SystemExit(0)

payload = json.loads(sys.stdin.read() or "{}")
if not payload.get("item") and payload.get("doc") is not None:
    print(json.dumps({"outcome": "release", "note": "Docs unsupported."}), flush=True)
    raise SystemExit(0)

if not payload.get("item") and payload.get("chat") is not None:
    print(json.dumps({"outcome": "done", "reply": "All good in chat."}), flush=True)
    raise SystemExit(0)

item_id = (payload.get("item") or {}).get("id")
with httpx.Client(trust_env=False, timeout=10) as _c:
    r = _c.get(
        f"{os.environ['SLATE_URL']}/api/v1/items/{item_id}/brief",
        headers={"Authorization": f"Bearer {os.environ['SLATE_TOKEN']}"},
    )
if r.status_code != 200:
    print(json.dumps({"outcome": "failed", "note": "Brief unreadable."}), flush=True)
    raise SystemExit(0)

print(json.dumps({"note": "Working on task"}), flush=True)
ctrl = os.environ.get("SLATE_CONTROL")
if os.environ.get("MOCK_WAIT_FOR_STOP") == "1" and ctrl:
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        text = Path(ctrl).read_text(encoding="utf-8") if Path(ctrl).exists() else ""
        if '"stop"' in text:
            msg = {"outcome": "answered", "reply": "Stopped at alex's request."}
            print(json.dumps(msg), flush=True)
            raise SystemExit(0)
        time.sleep(0.05)

print(json.dumps({"outcome": "done", "reply": "Finished.", "status": "All done."}), flush=True)
"""


def test_validate_capabilities_and_result_rules():
    assert ADAPTER_CONTRACT_VERSION == 1
    good = {
        "adapter": "my-runtime",
        "version": 1,
        "work_kinds": ["task", "chat", "doc"],
        "resume": "session",
        "approvals": "native-ui-only",
        "remote_stop": True,
        "probe": "nonce-v1",
    }
    assert validate_capabilities(good) == []
    assert validate_capabilities({**good, "version": 0})
    assert validate_capabilities({**good, "work_kinds": []})
    assert validate_capabilities({**good, "work_kinds": ["task", "unknown"]})
    assert validate_capabilities({**good, "remote_stop": "yes"})
    assert validate_capabilities({**good, "probe": "bad"})

    assert validate_result({"outcome": "done", "reply": "ok"}, work_kind="chat") == []
    assert validate_result({"outcome": "done", "reply": ""}, work_kind="chat")
    assert validate_result({"outcome": "failed", "note": "boom"}, work_kind="task") == []
    assert validate_result(
        {"outcome": "failed", "note": "boom", "waiting_on": "alex"}, work_kind="task"
    )
    assert (
        validate_result(
            {"outcome": "ask", "waiting_on": "alex", "question": "Proceed?"}, work_kind="task"
        )
        == []
    )
    assert validate_result({"outcome": "ask", "waiting_on": "alex"}, work_kind="task")


def test_reference_adapter_passes_conformance_harness(tmp_path: Path):
    script = tmp_path / "mock_adapter.py"
    script.write_text(REFERENCE_ADAPTER, encoding="utf-8")
    harness = AdapterHarness([sys.executable, str(script)], cwd=tmp_path)

    caps = harness.probe_capabilities()
    assert caps["adapter"] == "reference-mock"
    assert caps["work_kinds"] == ["task", "chat"]

    proof = harness.run_probe()
    assert proof["ok"] is True

    with StubSlateServer() as slate:
        env = {"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token"}
        task_tx = harness.run_turn(sample_task_payload(), env=env)
        assert task_tx.returncode == 0
        assert task_tx.progress == [{"note": "Working on task"}]
        assert task_tx.result is not None
        assert validate_result(task_tx.result, work_kind="task") == []
        assert task_tx.result["outcome"] == "done"

        chat_tx = harness.run_turn(sample_chat_payload(), env=env)
        assert chat_tx.returncode == 0
        assert validate_result(chat_tx.result, work_kind="chat") == []
        assert chat_tx.result["outcome"] == "done"

        # Unsupported work kind (`doc`) releases cleanly without error.
        doc_tx = harness.run_turn(sample_doc_payload(), env=env)
        assert doc_tx.returncode == 0
        assert doc_tx.result is not None
        assert doc_tx.result["outcome"] == "release"

        # Stop control terminates cleanly as answered.
        stop_tx = harness.run_turn_with_stop(
            sample_task_payload(),
            env={**env, "MOCK_WAIT_FOR_STOP": "1"},
            stop_after=0.2,
        )
        assert stop_tx.returncode == 0
        assert stop_tx.result is not None
        assert stop_tx.result["outcome"] == "answered"

    with StubSlateServer(brief_status=403) as slate:
        fail_tx = harness.run_turn(
            sample_task_payload(),
            env={"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token"},
        )
        assert fail_tx.returncode == 0
        assert fail_tx.result is not None
        assert validate_result(fail_tx.result, work_kind="task") == []
        assert fail_tx.result["outcome"] == "failed"
