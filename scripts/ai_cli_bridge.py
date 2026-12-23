#!/usr/bin/env python3
"""Optional local host bridge so a Dockerized Slate can call host-installed `claude` or `codex`
CLIs (using the host user's own signed-in subscription).

It needs a token: set `SLATE_BRIDGE_TOKEN=<long random secret>` in its environment and enter the
same value as the Bridge token in Slate's Settings. Without one it refuses to start.

Run on the Docker host, bound to loopback or the Docker bridge address only (never 0.0.0.0):
    SLATE_BRIDGE_TOKEN=... python3 scripts/ai_cli_bridge.py --host 172.17.0.1 --port 11435

Then in Slate Settings > AI Task Creation, pick "Claude (CLI Subscription)" or "Codex (CLI
Subscription)", set Bridge URL to `http://host.docker.internal:11435` and paste the token.

The CLI runs with every tool off, in an empty folder, with a trimmed environment, so text sent
to it can only produce text: the same command Slate runs itself (`slate.service.aiadd.CLI_ARGS`).
Slate sends the token from its Settings, or from `SLATE_BRIDGE_TOKEN` in its own `.env`.
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 256 * 1024
MAX_TIMEOUT = 300.0
# CLI runs at once; a request past this gets 503 instead of another process.
RUNNING = threading.BoundedSemaphore(4)
TOKEN = os.environ.get("SLATE_BRIDGE_TOKEN", "").strip()
# Kept equal to `slate.service.aiadd.CLI_ARGS` and `CLI_ENV` (tests/test_ai_cli_bridge.py).
CLI_ARGS: dict[str, tuple[str, ...]] = {
    "claude": ("claude", "-p", "--tools", "", "--strict-mcp-config"),
    "codex": (
        "codex",
        "exec",
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--sandbox",
        "read-only",
        *(
            arg
            for feature in (
                "shell_tool",
                "unified_exec",
                "code_mode_host",
                "apps",
                "browser_use",
                "computer_use",
                "in_app_browser",
            )
            for arg in ("--disable", feature)
        ),
    ),
}
CLI_ENV = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "COMSPEC",
        "TEMP",
        "TMP",
        "TMPDIR",
        "LANG",
        "LC_ALL",
        "ANTHROPIC_API_KEY",
        "CLAUDE_CODE_OAUTH_TOKEN",
        "OPENAI_API_KEY",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
    }
)


def _ensure_cli_path() -> None:
    """Include common user-local CLI install directories (e.g. ~/.local/bin) in PATH."""
    home = Path.home()
    extra = [
        str(home / ".local" / "bin"),
        str(home / ".npm-global" / "bin"),
        "/usr/local/bin",
    ]
    current = os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    for d in extra:
        if d not in parts and Path(d).is_dir():
            parts.insert(0, d)
    os.environ["PATH"] = os.pathsep.join(parts)


_ensure_cli_path()


def _claude_models() -> list[dict[str, str]]:
    cfg = Path.home() / ".claude.json"
    if not cfg.is_file():
        return []
    try:
        raw = cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    found: dict[str, tuple[int, int, int, str]] = {}
    fam_rank = {"sonnet": 0, "opus": 1, "haiku": 2, "fable": 3}
    for m in re.finditer(
        r"\b(claude-(sonnet|opus|haiku|fable)-(\d+)(?:-(\d+))?(?:-\d{8})?)\b", raw, re.I
    ):
        mid = m.group(1).lower()
        if re.search(r"-\d{8}$", mid):
            continue
        fam = m.group(2).lower()
        major = int(m.group(3))
        minor = int(m.group(4) or 0)
        ver_label = f"{major}.{minor}" if m.group(4) else str(major)
        found[mid] = (major, minor, -fam_rank[fam], f"Claude {fam.title()} {ver_label} ({mid})")
    for mid, info in sorted(found.items(), key=lambda kv: kv[1][:3], reverse=True):
        seen.add(mid)
        out.append({"id": mid, "label": info[3]})
    try:
        data = json.loads(raw)
        for opt in data.get("additionalModelOptionsCache") or []:
            if not isinstance(opt, dict):
                continue
            val = str(opt.get("value") or "").strip()
            if not val or val in seen:
                continue
            seen.add(val)
            desc = str(opt.get("description") or "").split("·")[0].strip()
            lbl = desc or str(opt.get("label") or val).strip()
            out.append({"id": val, "label": f"{lbl} ({val})"})
    except ValueError:
        pass
    return out


def _codex_models() -> list[dict[str, str]]:
    cache = Path.home() / ".codex" / "models_cache.json"
    if not cache.is_file():
        return []
    try:
        data = json.loads(cache.read_text(encoding="utf-8"))
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for m in data.get("models") or []:
            slug = str(m.get("slug") or "").strip()
            if not slug or slug in seen or m.get("visibility") == "hide":
                continue
            seen.add(slug)
            out.append({"id": slug, "label": str(m.get("display_name") or slug).strip()})
        return out
    except Exception:  # noqa: BLE001
        return []


def cli_prompt(system: str, prompt: str) -> str:
    """What a CLI is given. Claude Code reads the file an `@path` names and adds it to the prompt
    before any tool switch counts, so no at sign reaches it. (`slate.service.aiadd` has the same
    function; a test keeps the two equal.)"""
    whole = f"{system}\n\n---\n\n{prompt}".replace("@", "\\u0040")
    return f"In this message \\u0040 stands for the at sign; write the sign itself.\n\n{whole}"


def _run_cli(cli: str, model: str, system: str, prompt: str, timeout: float) -> str:
    if cli not in CLI_ARGS:
        raise ValueError(f"unsupported cli: {cli}")
    cmd = [*CLI_ARGS[cli]]
    if model and model != "default":
        cmd += ["--model", model]
    cmd.append("-")
    env = {k: v for k, v in os.environ.items() if k.upper() in CLI_ENV}
    with tempfile.TemporaryDirectory(prefix="slate-ai-") as empty:
        env["CLAUDE_CONFIG_DIR"] = empty
        env["CODEX_HOME"] = empty
        env["XDG_CONFIG_HOME"] = empty
        proc = subprocess.run(
            cmd,
            input=cli_prompt(system, prompt),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            cwd=empty,
            env=env,
        )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:300]
        raise RuntimeError(f"{cli} exited {proc.returncode}: {detail}")
    return proc.stdout.strip()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: object) -> None:  # noqa: A002
        return

    def _send(self, code: int, body: dict) -> None:
        raw = json.dumps(body).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _authorized(self) -> bool:
        auth = self.headers.get("Authorization", "").encode()
        return hmac.compare_digest(auth, f"Bearer {TOKEN}".encode())

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorized():
            return self._send(401, {"error": "unauthorized"})
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/health":
            return self._send(
                200,
                {
                    "ok": True,
                    "claude": shutil.which("claude") is not None,
                    "codex": shutil.which("codex") is not None,
                },
            )
        if parsed.path == "/models":
            cli = (urllib.parse.parse_qs(parsed.query).get("cli") or ["claude"])[0]
            models = _claude_models() if cli == "claude" else _codex_models()
            return self._send(200, {"models": models})
        return self._send(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorized():
            return self._send(401, {"error": "unauthorized"})
        if self.path != "/complete":
            return self._send(404, {"error": "not found"})
        # JSON only: a browser cannot send this type cross-site without a preflight.
        ctype = self.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return self._send(415, {"error": "send application/json"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._send(413, {"error": "payload too large"})
        if not RUNNING.acquire(blocking=False):
            return self._send(503, {"error": "busy, try again"})
        try:
            req = json.loads(self.rfile.read(length))
            text = _run_cli(
                str(req.get("cli") or "claude"),
                str(req.get("model") or ""),
                str(req.get("system") or ""),
                str(req.get("prompt") or ""),
                min(float(req.get("timeout") or 60.0), MAX_TIMEOUT),
            )
            return self._send(200, {"text": text})
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": str(exc)})
        finally:
            RUNNING.release()


def main() -> None:
    ap = argparse.ArgumentParser(description="Host CLI bridge for Dockerized Slate AI add")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=11435)
    args = ap.parse_args()
    if not TOKEN:
        sys.exit("Set SLATE_BRIDGE_TOKEN to a long random secret; the bridge does not run open.")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Slate AI CLI bridge listening on http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
