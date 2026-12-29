"""Reusable conformance test harness for Slate Runner Adapter Contract v1.

Any runtime adapter (Hermes, Claude Code, Codex, Gemini CLI, Antigravity, community
adapters) can be verified against this harness without touching Slate core (`src/`).
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from measure import ARRIVES, STARTS

ADAPTER_CONTRACT_VERSION = 1
VALID_WORK_KINDS = frozenset({"task", "chat", "doc"})
VALID_RESUME_MODES = frozenset({"session", "fresh-process", "agent-conversation"})
VALID_APPROVAL_MODES = frozenset({"inline-and-native", "native-ui-only", "none"})
VALID_OUTCOMES = frozenset(
    {"done", "review", "later", "ask", "answered", "failed", "blocked", "release"}
)


def validate_capabilities(caps: Any) -> list[str]:
    """Validate an adapter's `--capabilities` JSON object against Adapter Contract v1."""
    errors: list[str] = []
    if not isinstance(caps, dict):
        return ["capabilities must be a JSON object"]
    if not isinstance(caps.get("adapter"), str) or not caps["adapter"].strip():
        errors.append("capabilities.adapter must be a non-empty string")
    version = caps.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        errors.append("capabilities.version must be a positive integer")
    work_kinds = caps.get("work_kinds")
    if (
        not isinstance(work_kinds, list)
        or not work_kinds
        or not all(isinstance(k, str) and k in VALID_WORK_KINDS for k in work_kinds)
        or len(set(work_kinds)) != len(work_kinds)
    ):
        errors.append(
            "capabilities.work_kinds must be a non-empty unique subset of "
            f"{sorted(VALID_WORK_KINDS)}"
        )
    if caps.get("resume") not in VALID_RESUME_MODES:
        errors.append(f"capabilities.resume must be one of {sorted(VALID_RESUME_MODES)}")
    if caps.get("approvals") not in VALID_APPROVAL_MODES:
        errors.append(f"capabilities.approvals must be one of {sorted(VALID_APPROVAL_MODES)}")
    if not isinstance(caps.get("remote_stop"), bool):
        errors.append("capabilities.remote_stop must be a boolean")
    probe = caps.get("probe")
    if probe is not None and probe != "nonce-v1":
        errors.append("capabilities.probe must be 'nonce-v1' or omitted/null")
    for flag in ("mid_run_messages", "on_close", "settle"):
        if flag in caps and not isinstance(caps[flag], bool):
            errors.append(f"capabilities.{flag} must be a boolean when present")
    return errors


def validate_result(out: Any, *, work_kind: str = "task") -> list[str]:
    """Validate a structured result JSON object emitted by an adapter turn."""
    errors: list[str] = []
    if not isinstance(out, dict):
        return ["result must be a JSON object"]
    outcome = out.get("outcome")
    if outcome not in VALID_OUTCOMES:
        errors.append(f"result.outcome must be one of {sorted(VALID_OUTCOMES)}, got {outcome!r}")
        return errors
    if work_kind in ("chat", "doc"):
        if outcome == "done":
            if not isinstance(out.get("reply"), str) or not out["reply"].strip():
                errors.append(f"{work_kind} outcome 'done' requires a non-empty reply string")
        elif outcome not in ("release", "review", "blocked"):
            errors.append(f"{work_kind} outcome must be 'done' or 'release' (not {outcome!r})")
    elif work_kind == "task":
        if outcome == "failed":
            if not isinstance(out.get("note"), str) or not out["note"].strip():
                errors.append("task outcome 'failed' requires a non-empty note")
            if out.get("waiting_on"):
                errors.append("task outcome 'failed' must never set waiting_on")
        elif outcome == "ask":
            if not isinstance(out.get("waiting_on"), str) or not out["waiting_on"].strip():
                errors.append("task outcome 'ask' requires waiting_on")
            has_single = isinstance(out.get("question"), str) and bool(out["question"].strip())
            has_multi = isinstance(out.get("questions"), list) and len(out["questions"]) >= 1
            if not (has_single or has_multi):
                errors.append("task outcome 'ask' requires question or questions")
    return errors


@dataclass
class TurnTranscript:
    returncode: int
    progress: list[dict[str, Any]]
    result: dict[str, Any] | None
    stdout: str
    stderr: str


def _parse_json_lines(stdout: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    progress: list[dict[str, Any]] = []
    result: dict[str, Any] | None = None
    for line in stdout.splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if "outcome" in obj:
            result = obj
        else:
            progress.append(obj)
    return progress, result


def sample_task_payload(item_id: str = "item-1", title: str = "Example task") -> dict[str, Any]:
    return {
        "item": {"id": item_id, "title": title, "list_id": "list-1"},
        "lease": {"run_id": "run-1", "claimed_at": "2026-12-01T12:00:00Z"},
        "context": [],
        "asks": [],
    }


def sample_chat_payload(channel: str = "section:sec-1") -> dict[str, Any]:
    return {
        "item": None,
        "lease": None,
        "why": "mentioned",
        "chat": {
            "channel": channel,
            "channel_name": "Example Project",
            "thread_id": None,
            "message_id": "msg-1",
            "since_id": "msg-1",
            "message": {
                "id": "msg-1",
                "body_md": "@my-agent what is the status?",
                "author_id": "person-1",
                "author_handle": "alex",
                "author_kind": "person",
            },
            "messages": [
                {
                    "id": "msg-1",
                    "body_md": "@my-agent what is the status?",
                    "author_id": "person-1",
                    "author_handle": "alex",
                    "author_kind": "person",
                }
            ],
            "lease": {"account_id": "agent-1", "run_id": "run-chat-1"},
        },
    }


def sample_doc_payload(doc_id: str = "doc-1") -> dict[str, Any]:
    return {
        "item": None,
        "chat": None,
        "lease": None,
        "why": "mentioned",
        "doc": {
            "doc_id": doc_id,
            "title": "Plan",
            "kind": "page",
            "path": [{"id": "sec-1", "title": "Example Project"}],
            "thread_id": None,
            "comment_id": None,
            "mention": {
                "excerpt": "Ask @my-agent to review the milestones.",
                "by_id": "person-1",
                "by_handle": "alex",
                "by_kind": "person",
                "comment": None,
            },
            "section_md": "## Milestones\n\nAsk @my-agent to review the milestones.\n",
            "body_chars": 64,
            "comments": [],
            "may": {"reply": True, "edit": False},
            "lease": {"account_id": "agent-1", "run_id": "run-doc-1"},
        },
    }


class StubSlateServer:
    """Minimal loopback HTTP server serving `/api/v1/items/{id}/brief` for conformance tests."""

    def __init__(
        self,
        *,
        brief_text: str = "Task: Example task\n\nFinish the checklist.",
        brief_status: int = 200,
    ) -> None:
        self.brief_text = brief_text
        self.brief_status = brief_status
        self.requests: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer.requests.append(self.path)
                if "/brief" in self.path:
                    body = json.dumps(
                        {"text": outer.brief_text}
                        if outer.brief_status == 200
                        else {"detail": "Forbidden"}
                    ).encode("utf-8")
                    self.send_response(outer.brief_status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, format, *args):  # noqa: A002
                return

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def __enter__(self) -> StubSlateServer:
        self._thread.start()
        return self

    def __exit__(self, *args) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(ARRIVES)


class AdapterHarness:
    """Drives any runner adapter subprocess through the Adapter Contract v1 checks."""

    def __init__(
        self,
        argv: list[str],
        *,
        base_env: dict[str, str] | None = None,
        cwd: Path | None = None,
    ) -> None:
        self.argv = list(argv)
        self.base_env = dict(os.environ if base_env is None else base_env)
        self.cwd = cwd

    def _clean_env(self, extra: dict[str, str] | None = None, *, strip_slate: bool = False):
        env = dict(self.base_env)
        if strip_slate:
            env = {k: v for k, v in env.items() if not k.startswith("SLATE_")}
        if extra:
            env.update(extra)
        return env

    def probe_capabilities(self, *, timeout: float = STARTS) -> dict[str, Any]:
        proc = subprocess.run(
            [*self.argv, "--capabilities"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            cwd=str(self.cwd) if self.cwd else None,
            env=self._clean_env(strip_slate=True),
            check=False,
        )
        assert proc.returncode == 0, f"--capabilities failed ({proc.returncode}): {proc.stderr}"
        caps = json.loads(proc.stdout)
        errors = validate_capabilities(caps)
        assert not errors, f"invalid capabilities: {errors}"
        return caps

    def run_probe(
        self,
        nonce: str | None = None,
        *,
        env: dict[str, str] | None = None,
        timeout: float = STARTS,
    ) -> dict[str, Any]:
        token = nonce or secrets.token_hex(16)
        proc = subprocess.run(
            [*self.argv, "--probe"],
            input=json.dumps({"nonce": token}),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            cwd=str(self.cwd) if self.cwd else None,
            env=self._clean_env(env, strip_slate=True),
            check=False,
        )
        assert proc.returncode == 0, (
            f"--probe failed ({proc.returncode}): {proc.stdout} {proc.stderr}"
        )
        proof = json.loads(proc.stdout)
        assert isinstance(proof, dict), "probe output must be a JSON object"
        assert proof.get("ok") is True, f"probe not ok: {proof}"
        assert proof.get("nonce") == token, f"probe nonce mismatch: {proof}"
        return proof

    def run_turn(
        self,
        payload: dict[str, Any],
        *,
        env: dict[str, str],
        timeout: float = STARTS,
    ) -> TurnTranscript:
        proc = subprocess.run(
            self.argv,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            cwd=str(self.cwd) if self.cwd else None,
            env=self._clean_env(env),
            check=False,
        )
        progress, result = _parse_json_lines(proc.stdout)
        return TurnTranscript(
            returncode=proc.returncode,
            progress=progress,
            result=result,
            stdout=proc.stdout,
            stderr=proc.stderr,
        )

    def run_turn_with_stop(
        self,
        payload: dict[str, Any],
        *,
        env: dict[str, str],
        stop_after: float = 0.4,
        timeout: float = STARTS,
    ) -> TurnTranscript:
        """Start a turn, write a Stop control event to SLATE_CONTROL, and wait for clean exit."""
        with tempfile.TemporaryDirectory() as tmp:
            control = Path(tmp) / "control.jsonl"
            control.write_text("", encoding="utf-8")
            run_env = self._clean_env({**env, "SLATE_CONTROL": str(control)})
            proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                cwd=str(self.cwd) if self.cwd else None,
                env=run_env,
            )
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(payload))
            proc.stdin.close()
            proc.stdin = None  # communicate() would flush the closed pipe
            time.sleep(stop_after)
            with control.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"stop": {"by": "alex", "at": "2026-12-01T12:00:05Z"}}) + "\n")
                fh.flush()
            stdout, stderr = proc.communicate(timeout=timeout)
        progress, result = _parse_json_lines(stdout)
        return TurnTranscript(
            returncode=proc.returncode,
            progress=progress,
            result=result,
            stdout=stdout,
            stderr=stderr,
        )
