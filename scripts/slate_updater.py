#!/usr/bin/env python3
"""Optional host-side updater helper so a Dockerized Slate can apply updates with one click.

Runs on the Docker host outside the container, bound to loopback or the Docker bridge address only
(never 0.0.0.0). Requires `SLATE_UPDATER_TOKEN` in its environment; refuses to start without one.

Exposes only two endpoints:
  GET  /status  -> current update job state and recent log lines
  POST /update  -> runs `deploy/server/deploy.sh <ref>` in the background (backup -> pull/build ->
                   restart -> verify /healthz)

Usage:
    SLATE_UPDATER_TOKEN=... SLATE_HOME=/opt/slate \\
        python3 scripts/slate_updater.py --host 172.17.0.1 --port 11436
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import subprocess
import sys
import threading
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

MAX_BODY = 16 * 1024
LOG_TAIL_LIMIT = 25
REF_RE = re.compile(r"^[A-Za-z0-9._/-]+$")

TOKEN = os.environ.get("SLATE_UPDATER_TOKEN", "").strip()
SLATE_HOME = Path(os.environ.get("SLATE_HOME", "/opt/slate"))

_lock = threading.Lock()
_state: dict[str, Any] = {
    "state": "idle",
    "stage": "idle",
    "ref": None,
    "started_at": None,
    "finished_at": None,
    "error": None,
    "log_tail": [],
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _stage_from_line(line: str) -> str | None:
    low = line.lower()
    if "fetching" in low or "checking out" in low or "cloning" in low or "pulling" in low:
        return "fetching"
    if "backing up" in low:
        return "backing_up"
    if "enabling and starting" in low or "reloading" in low or "building" in low:
        return "restarting"
    if "waiting up to" in low and "healthz" in low:
        return "verifying"
    if low.startswith("==> done:"):
        return "done"
    return None


def _valid_ref(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    ref = raw.strip()
    if not ref or len(ref) > 120 or ref.startswith("-") or ".." in ref:
        return None
    if not REF_RE.match(ref):
        return None
    return ref


def _run_deploy(ref: str, deploy_script: Path, home: Path) -> None:
    env = os.environ.copy()
    env["SLATE_HOME"] = str(home)
    try:
        proc = subprocess.Popen(
            ["bash", str(deploy_script), ref],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=env,
        )
    except OSError as exc:
        with _lock:
            _state["state"] = "failed"
            _state["stage"] = "failed"
            _state["finished_at"] = _now_iso()
            _state["error"] = f"Could not start deploy.sh: {exc}"
        return

    assert proc.stdout is not None
    for raw_line in proc.stdout:
        line = raw_line.rstrip("\r\n")
        if not line:
            continue
        stage = _stage_from_line(line)
        with _lock:
            tail: list[str] = _state["log_tail"]
            tail.append(line)
            if len(tail) > LOG_TAIL_LIMIT:
                del tail[: len(tail) - LOG_TAIL_LIMIT]
            if stage:
                _state["stage"] = stage

    code = proc.wait()
    with _lock:
        _state["finished_at"] = _now_iso()
        if code == 0:
            _state["state"] = "done"
            _state["stage"] = "done"
            _state["error"] = None
        else:
            _state["state"] = "failed"
            _state["stage"] = "failed"
            last = _state["log_tail"][-1] if _state["log_tail"] else f"exit code {code}"
            _state["error"] = f"deploy.sh failed ({code}): {last}"


def _snapshot() -> dict[str, Any]:
    with _lock:
        return {**_state, "log_tail": list(_state["log_tail"])}


def _check_auth(header: str | None) -> bool:
    if not TOKEN or not header or not header.startswith("Bearer "):
        return False
    supplied = header[7:].strip()
    return bool(supplied) and hmac.compare_digest(supplied, TOKEN)


class UpdaterHandler(BaseHTTPRequestHandler):
    deploy_script: Path = SLATE_HOME / "repo" / "deploy" / "server" / "deploy.sh"
    slate_home: Path = SLATE_HOME

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[slate-updater] {self.address_string()} - {fmt % args}\n")

    def _send_json(self, code: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:  # noqa: N802
        if not _check_auth(self.headers.get("Authorization")):
            self._send_json(401, {"detail": "unauthorized"})
            return
        if self.path == "/status":
            self._send_json(200, _snapshot())
            return
        self._send_json(404, {"detail": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not _check_auth(self.headers.get("Authorization")):
            self._send_json(401, {"detail": "unauthorized"})
            return
        if self.path != "/update":
            self._send_json(404, {"detail": "not found"})
            return

        length = int(self.headers.get("Content-Length") or "0")
        if length < 0 or length > MAX_BODY:
            self._send_json(413, {"detail": "body too large"})
            return
        body = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(body.decode("utf-8"))
        except ValueError:
            self._send_json(400, {"detail": "invalid JSON"})
            return

        ref = _valid_ref(data.get("ref") or "main")
        if not ref:
            self._send_json(422, {"detail": "invalid ref"})
            return
        if not self.deploy_script.is_file():
            self._send_json(500, {"detail": f"missing deploy script: {self.deploy_script}"})
            return

        with _lock:
            if _state["state"] == "running":
                self._send_json(409, {**_state, "log_tail": list(_state["log_tail"])})
                return
            _state.update(
                {
                    "state": "running",
                    "stage": "starting",
                    "ref": ref,
                    "started_at": _now_iso(),
                    "finished_at": None,
                    "error": None,
                    "log_tail": [],
                }
            )
            snap = {**_state, "log_tail": []}

        t = threading.Thread(
            target=_run_deploy,
            args=(ref, self.deploy_script, self.slate_home),
            daemon=True,
        )
        t.start()
        self._send_json(202, snap)


def main() -> int:
    parser = argparse.ArgumentParser(description="Slate host-side updater helper")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address (never 0.0.0.0)")
    parser.add_argument("--port", type=int, default=11436, help="Listen port (default 11436)")
    args = parser.parse_args()

    if not TOKEN:
        sys.stderr.write("SLATE_UPDATER_TOKEN is required; refusing to start.\n")
        return 2
    if args.host in ("0.0.0.0", "::", ""):
        sys.stderr.write("Refusing to bind to all interfaces; use 127.0.0.1 or docker0 IP.\n")
        return 2

    UpdaterHandler.slate_home = Path(os.environ.get("SLATE_HOME", "/opt/slate"))
    UpdaterHandler.deploy_script = (
        UpdaterHandler.slate_home / "repo" / "deploy" / "server" / "deploy.sh"
    )
    server = ThreadingHTTPServer((args.host, args.port), UpdaterHandler)
    sys.stderr.write(f"[slate-updater] listening on http://{args.host}:{args.port}\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
