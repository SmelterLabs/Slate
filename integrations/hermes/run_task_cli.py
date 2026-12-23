"""Run one turn of a Slate task as one Hermes CLI command: no gateway, no long-lived session.

A `--exec` command for clients/python/slate_runner.py (docs/agents/runner.md), for an agent
that must keep working when the gateway is down:

    python slate_runner.py --url $SLATE_URL --token-env SLATE_TOKEN \\
        --exec "python integrations/hermes/run_task_cli.py"

Same stdin/stdout contract as run_task.py (docs/agents/runner.md "The command's contract").
Each turn is a fresh process:

    $HERMES_CLI --profile $HERMES_PROFILE chat --quiet --max-turns $HERMES_MAX_TURNS \\
        --query-file -

with `HERMES_HOME` removed from the child's environment (the profile picks its own home). The
query goes in on stdin, never on the command line, which every account on the machine can read
(a Hermes without `--query-file` needs an update). It is Slate's brief
(`GET /items/{id}/brief`). On a reply turn (`reply` on stdin) it is the answer on the card, then
"continue", then the brief again: nothing persists between turns.

The result comes from the `SLATE:` closing line or trailing ask lines at the end of the
command's stdout (the same parser as run_task.py). Text after the colon is the status.
A review line with none is done.
No line: `answered`, with the stdout as the reply, waiting on nobody.
A non-zero exit or a turn longer than `HERMES_TURN_TIMEOUT` seconds: `failed`, with the
machine text as `note`. Nothing adds a person as `waiting_on`.

Env: `HERMES_CLI` (default `hermes`; may hold arguments, e.g. a python interpreter and a
script), `HERMES_PROFILE` (omitted from the command when unset), `HERMES_MAX_TURNS` (default
50), `HERMES_TURN_TIMEOUT` (seconds, default 600), `HERMES_ASK` (passed to the brief when set),
plus the runner's `SLATE_URL`, `SLATE_TOKEN`.
Needs only `httpx`. See README.md: "CLI adapter". Slate itself knows nothing of this file.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:  # the gateway adapter beside this file: run_task.py, or a copy named hermes_run_task.py
    from run_task import CONTINUE, ENDINGS, emit_stdout, quoted, task_result
except ImportError:
    from hermes_run_task import CONTINUE, ENDINGS, emit_stdout, quoted, task_result

TAIL = 2000
CAPABILITIES = {
    "adapter": "hermes-cli",
    "version": 1,
    "work_kinds": ["task"],
    "resume": "fresh-process",
    "approvals": "native-ui-only",
    "remote_stop": False,
}


def command(env: dict[str, str]) -> list[str]:
    """The child's argv. `HERMES_CLI` may be several words; quotes group a path with spaces."""
    cli = env.get("HERMES_CLI") or "hermes"
    if os.name == "nt":  # posix splitting would eat the backslashes of a Windows path
        argv = [
            w[1:-1] if len(w) > 1 and w[0] == w[-1] == '"' else w
            for w in shlex.split(cli, posix=False)
        ]
        # An install may be `hermes.cmd`, which Windows does not start by its bare name.
        found = shutil.which(argv[0])
        if found and os.path.isabs(found):
            argv[0] = found
    else:
        argv = shlex.split(cli)
    if env.get("HERMES_PROFILE"):
        argv += ["--profile", env["HERMES_PROFILE"]]
    argv += ["chat", "--quiet", "--max-turns", str(env.get("HERMES_MAX_TURNS") or 50)]
    return [*argv, "--query-file", "-"]


def child_env(env: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in env.items() if k != "HERMES_HOME"}


def query_for(task: dict[str, Any], brief: str) -> str:
    """The brief on a first turn; on a reply turn the answer, "continue", and the brief again."""
    reply = task.get("reply")
    if not isinstance(reply, dict) or not str(reply.get("body_md") or "").strip():
        return f"{brief}\n\n{ENDINGS}"
    said = quoted(reply)
    return f"{said}\n\n{CONTINUE}\n\nThe task, for reference:\n\n{brief}\n\n{ENDINGS}"


def _tail(text: str | bytes | None) -> str:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    return (text or "").strip()[-TAIL:]


def run(
    task: dict[str, Any], env: dict[str, str], *, slate: httpx.Client, emit=emit_stdout
) -> dict:
    if not task.get("item") and task.get("chat") is not None:
        return {"outcome": "release", "note": "Chat is unsupported by the Hermes CLI adapter."}
    if not task.get("item") and task.get("doc") is not None:
        return {
            "outcome": "release",
            "note": "Doc turns are unsupported by the Hermes CLI adapter.",
        }
    item = task.get("item") or {}
    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
        return {"outcome": "release", "note": "Unsupported work: a card item id is required."}
    item_id = item["id"]
    try:
        params = {"ask": env["HERMES_ASK"]} if env.get("HERMES_ASK") else None
        r = slate.get(f"/api/v1/items/{item_id}/brief", params=params)
        r.raise_for_status()
        brief = r.json()["text"]
        if not isinstance(brief, str) or not brief.strip():
            raise ValueError("empty brief")
    except (httpx.HTTPError, KeyError, ValueError, TypeError):
        return {
            "outcome": "failed",
            "note": "Could not read the authorized Slate brief; no runtime turn was started.",
        }
    timeout = float(env.get("HERMES_TURN_TIMEOUT") or 600)
    emit({"note": "Session started"})
    try:
        done = subprocess.run(
            command(env),
            input=query_for(task, brief),
            env=child_env(env),
            cwd=env.get("HERMES_CWD") or env.get("SLATE_WORK_DIR") or None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as e:
        why = f"The Hermes command ran past {timeout:g} seconds and was stopped."
        tail = _tail(e.stderr)
        return {"outcome": "failed", "note": f"{why}\n\n{tail}".strip()[:4000]}
    except OSError as e:
        return {"outcome": "failed", "note": f"Could not run Hermes: {e}"[:4000]}
    if done.returncode != 0:
        why = f"The Hermes command exited with {done.returncode}."
        tail = _tail(done.stderr) or _tail(done.stdout)
        return {"outcome": "failed", "note": f"{why}\n\n{tail}".strip()[:4000]}
    return task_result(done.stdout)


def main() -> int:
    if "--capabilities" in sys.argv[1:]:
        emit_stdout(CAPABILITIES)
        return 0
    # Windows would run a program lying in the current folder, which is the project's.
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"  # noqa: SIM112 - Windows' own spelling
    env = dict(os.environ)
    task = json.loads(sys.stdin.read() or "{}")
    with httpx.Client(
        base_url=env.get("SLATE_URL", ""),
        headers={"Authorization": f"Bearer {env.get('SLATE_TOKEN', '')}"},
        timeout=30,
    ) as slate:
        out = run(task, env, slate=slate)
    emit_stdout(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
