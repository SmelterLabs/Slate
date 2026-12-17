"""Run the reusable Adapter Contract v1 conformance suite against all bundled adapters."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from adapter_conformance import (
    AdapterHarness,
    StubSlateServer,
    sample_chat_payload,
    sample_doc_payload,
    sample_task_payload,
    validate_result,
)

INTEGRATIONS = Path(__file__).resolve().parent

ALL_ADAPTERS = [
    ("hermes-gateway", INTEGRATIONS / "hermes/run_task.py"),
    ("hermes-cli", INTEGRATIONS / "hermes/run_task_cli.py"),
    ("claude-code", INTEGRATIONS / "claude-code/run_task.py"),
    ("codex", INTEGRATIONS / "codex/run_task.py"),
    ("runner-example", INTEGRATIONS / "runner-example/run_task.py"),
]

FAKE_CLAUDE = """\
import json, os, sys, time
prompt = sys.stdin.read()
if os.environ.get("FAKE_NOISY_BYTES"):
    n = int(os.environ["FAKE_NOISY_BYTES"])
    sys.stderr.write("x" * n + "\\n")
    sys.stderr.flush()
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
if os.environ.get("FAKE_FAIL") == "1":
    print("boom", file=sys.stderr)
    raise SystemExit(1)
if "Connection test only." in prompt:
    nonce = prompt.rsplit(":", 1)[-1].strip()
    print(json.dumps({"result": nonce, "session_id": "sess-probe", "is_error": False}))
    raise SystemExit(0)
if "Slate chat" in prompt:
    out = {"result": "Chat answer from Claude.", "session_id": "sess-chat", "is_error": False}
    print(json.dumps(out))
    raise SystemExit(0)
if "Slate page" in prompt:
    out = {"result": "Doc answer from Claude.", "session_id": "sess-doc", "is_error": False}
    print(json.dumps(out))
    raise SystemExit(0)
reply = "Completed the checklist.\\nSLATE: done: Checklist complete."
print(json.dumps({"result": reply, "session_id": "sess-task-1", "is_error": False}))
"""

FAKE_CODEX = """\
import os, sys, time
from pathlib import Path
prompt = sys.stdin.read()
out_path = None
for i, arg in enumerate(sys.argv[1:]):
    if arg == "--output-last-message" and i + 2 < len(sys.argv):
        out_path = Path(sys.argv[i + 2])
if os.environ.get("FAKE_NOISY_BYTES"):
    n = int(os.environ["FAKE_NOISY_BYTES"])
    sys.stderr.write("x" * n + "\\n")
    sys.stderr.flush()
if os.environ.get("FAKE_SLEEP"):
    time.sleep(float(os.environ["FAKE_SLEEP"]))
if os.environ.get("FAKE_FAIL") == "1":
    print("codex boom", file=sys.stderr)
    raise SystemExit(1)
if "Connection test only." in prompt:
    text = prompt.rsplit(":", 1)[-1].strip()
elif "Slate chat" in prompt:
    text = "Chat answer from Codex."
elif "Slate page" in prompt:
    text = "Doc answer from Codex."
else:
    text = "Completed the checklist.\\nSLATE: done: Checklist complete."
if out_path is not None:
    out_path.write_text(text, encoding="utf-8")
else:
    print(text)
"""


@pytest.mark.parametrize("name,script", ALL_ADAPTERS, ids=[a[0] for a in ALL_ADAPTERS])
def test_bundled_adapters_expose_valid_capabilities(name: str, script: Path):
    harness = AdapterHarness([sys.executable, str(script)])
    caps = harness.probe_capabilities()
    assert caps["adapter"] == name
    assert caps["version"] == 1
    assert "task" in caps["work_kinds"]


def test_hermes_cli_releases_unsupported_work_kinds_and_fails_on_unreadable_brief():
    harness = AdapterHarness([sys.executable, str(INTEGRATIONS / "hermes/run_task_cli.py")])
    with StubSlateServer(brief_status=403) as slate:
        env = {"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token"}
        for kind, payload in [("chat", sample_chat_payload()), ("doc", sample_doc_payload())]:
            tx = harness.run_turn(payload, env=env)
            assert tx.returncode == 0
            assert tx.result is not None
            assert validate_result(tx.result, work_kind=kind) == []
            assert tx.result["outcome"] == "release"
        fail_tx = harness.run_turn(sample_task_payload(), env=env)
        assert fail_tx.returncode == 0
        assert fail_tx.result is not None
        assert validate_result(fail_tx.result, work_kind="task") == []
        assert fail_tx.result["outcome"] == "failed"


def test_claude_code_adapter_full_conformance(tmp_path: Path):
    fake = tmp_path / "fake_claude.py"
    fake.write_text(FAKE_CLAUDE, encoding="utf-8")
    cli = f'"{sys.executable}" "{fake}"'
    harness = AdapterHarness(
        [sys.executable, str(INTEGRATIONS / "claude-code/run_task.py")],
        cwd=tmp_path,
    )
    caps = harness.probe_capabilities()
    assert caps["work_kinds"] == ["task", "chat", "doc"]
    assert caps["probe"] == "nonce-v1"
    assert caps["remote_stop"] is True

    proof = harness.run_probe(env={"CLAUDE_CLI": cli})
    assert proof["adapter"] == "claude-code"

    with StubSlateServer() as slate:
        env = {"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token", "CLAUDE_CLI": cli}
        # Task turn
        task_tx = harness.run_turn(sample_task_payload(), env=env)
        assert task_tx.returncode == 0
        assert task_tx.progress
        assert task_tx.result is not None
        assert validate_result(task_tx.result, work_kind="task") == []
        assert task_tx.result["outcome"] == "done"
        assert task_tx.result["status"] == "Checklist complete."
        assert task_tx.result["thread"] == {"ref": "sess-task-1"}

        # Chat turn
        chat_tx = harness.run_turn(sample_chat_payload(), env=env)
        assert chat_tx.returncode == 0
        assert chat_tx.result is not None
        assert validate_result(chat_tx.result, work_kind="chat") == []
        assert chat_tx.result["outcome"] == "done"
        assert "Chat answer from Claude." in chat_tx.result["reply"]

        # Doc turn
        doc_tx = harness.run_turn(sample_doc_payload(), env=env)
        assert doc_tx.returncode == 0
        assert doc_tx.result is not None
        assert validate_result(doc_tx.result, work_kind="doc") == []
        assert doc_tx.result["outcome"] == "done"
        assert "Doc answer from Claude." in doc_tx.result["reply"]

        # Large stderr (> 1 MB) must not deadlock on OS pipe buffers
        noisy_tx = harness.run_turn(
            sample_task_payload(),
            env={**env, "FAKE_NOISY_BYTES": str(1_500_000)},
            timeout=20.0,
        )
        assert noisy_tx.returncode == 0
        assert noisy_tx.result is not None
        assert noisy_tx.result["outcome"] == "done"

        # Runtime failure -> failed for task, release for chat
        # Large stderr (> 1 MB) must not deadlock on OS pipe buffers
        noisy_tx = harness.run_turn(
            sample_task_payload(),
            env={**env, "FAKE_NOISY_BYTES": str(1_500_000)},
            timeout=20.0,
        )
        assert noisy_tx.returncode == 0
        assert noisy_tx.result is not None
        assert noisy_tx.result["outcome"] == "done"

        fail_task = harness.run_turn(sample_task_payload(), env={**env, "FAKE_FAIL": "1"})
        assert fail_task.result is not None
        assert validate_result(fail_task.result, work_kind="task") == []
        assert fail_task.result["outcome"] == "failed"

        fail_chat = harness.run_turn(sample_chat_payload(), env={**env, "FAKE_FAIL": "1"})
        assert fail_chat.result is not None
        assert fail_chat.result["outcome"] == "release"

        # Stop control verification
        stop_tx = harness.run_turn_with_stop(
            sample_task_payload(),
            env={**env, "FAKE_SLEEP": "15"},
            stop_after=0.3,
        )
        assert stop_tx.returncode == 0
        assert stop_tx.result is not None
        assert stop_tx.result["outcome"] == "answered"
        assert "Stopped at alex's request" in stop_tx.result["reply"]

    with StubSlateServer(brief_status=403) as slate:
        denied = harness.run_turn(
            sample_task_payload(),
            env={"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token", "CLAUDE_CLI": cli},
        )
        assert denied.result is not None
        assert denied.result["outcome"] == "failed"


def test_codex_adapter_full_conformance(tmp_path: Path):
    fake = tmp_path / "fake_codex.py"
    fake.write_text(FAKE_CODEX, encoding="utf-8")
    cli = f'"{sys.executable}" "{fake}"'
    harness = AdapterHarness(
        [sys.executable, str(INTEGRATIONS / "codex/run_task.py")],
        cwd=tmp_path,
    )
    caps = harness.probe_capabilities()
    assert caps["work_kinds"] == ["task", "chat", "doc"]
    assert caps["probe"] == "nonce-v1"
    assert caps["remote_stop"] is True

    proof = harness.run_probe(env={"CODEX_CLI": cli})
    assert proof["adapter"] == "codex"

    with StubSlateServer() as slate:
        env = {"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token", "CODEX_CLI": cli}
        task_tx = harness.run_turn(sample_task_payload(), env=env)
        assert task_tx.returncode == 0
        assert task_tx.progress
        assert task_tx.result is not None
        assert validate_result(task_tx.result, work_kind="task") == []
        assert task_tx.result["outcome"] == "done"
        assert task_tx.result["status"] == "Checklist complete."

        chat_tx = harness.run_turn(sample_chat_payload(), env=env)
        assert chat_tx.returncode == 0
        assert chat_tx.result is not None
        assert validate_result(chat_tx.result, work_kind="chat") == []
        assert chat_tx.result["outcome"] == "done"
        assert "Chat answer from Codex." in chat_tx.result["reply"]

        doc_tx = harness.run_turn(sample_doc_payload(), env=env)
        assert doc_tx.returncode == 0
        assert doc_tx.result is not None
        assert validate_result(doc_tx.result, work_kind="doc") == []
        assert doc_tx.result["outcome"] == "done"
        assert "Doc answer from Codex." in doc_tx.result["reply"]

        # Large stderr (> 1 MB) must not deadlock on OS pipe buffers
        noisy_tx = harness.run_turn(
            sample_task_payload(),
            env={**env, "FAKE_NOISY_BYTES": str(1_500_000)},
            timeout=20.0,
        )
        assert noisy_tx.returncode == 0
        assert noisy_tx.result is not None
        assert noisy_tx.result["outcome"] == "done"

        fail_task = harness.run_turn(sample_task_payload(), env={**env, "FAKE_FAIL": "1"})
        assert fail_task.result is not None
        assert validate_result(fail_task.result, work_kind="task") == []
        assert fail_task.result["outcome"] == "failed"

        fail_doc = harness.run_turn(sample_doc_payload(), env={**env, "FAKE_FAIL": "1"})
        assert fail_doc.result is not None
        assert fail_doc.result["outcome"] == "release"

        stop_tx = harness.run_turn_with_stop(
            sample_task_payload(),
            env={**env, "FAKE_SLEEP": "15"},
            stop_after=0.3,
        )
        assert stop_tx.returncode == 0
        assert stop_tx.result is not None
        assert stop_tx.result["outcome"] == "answered"
        assert "Stopped at alex's request" in stop_tx.result["reply"]

    with StubSlateServer(brief_status=403) as slate:
        denied = harness.run_turn(
            sample_task_payload(),
            env={"SLATE_URL": slate.url, "SLATE_TOKEN": "test-token", "CODEX_CLI": cli},
        )
        assert denied.result is not None
        assert denied.result["outcome"] == "failed"


def test_hermes_gateway_unreadable_brief_conformance():
    harness = AdapterHarness([sys.executable, str(INTEGRATIONS / "hermes/run_task.py")])
    with StubSlateServer(brief_status=403) as slate:
        tx = harness.run_turn(
            sample_task_payload(),
            env={
                "SLATE_URL": slate.url,
                "SLATE_TOKEN": "test-token",
                "HERMES_API_URL": "http://127.0.0.1:9",
            },
        )
        assert tx.returncode == 0
        assert tx.result is not None
        assert validate_result(tx.result, work_kind="task") == []
        assert tx.result["outcome"] == "failed"
        assert json.dumps(tx.result)
