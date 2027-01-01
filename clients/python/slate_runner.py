"""slate_runner: runs an agent's Slate tasks by itself. One file; it needs only `httpx`.

    python slate_runner.py --url https://slate.example.com --token-env SLATE_TOKEN \\
        --exec "python run_one.py" [--parallel 1] [--lease 900] [--state ~/.slate-runner.json] \\
        [--once [--item ID]]
    python slate_runner.py --config runner.toml      # every agent on this machine, one process

`--config`: one runner per machine. The TOML file lists the agents (`[[agent]]`: name, token,
command, env), and each gets its own stream and runs in this one process (`load_config`,
`serve`; example: runner.example.toml). Each agent's command gets only its own token and
environment: the runner's basic variables (`BASE_ENV`: PATH, home, temp, locale, proxies), the
agent's own `env_file` and `env` table. The shared top-level `env_file` and the rest of the
runner's environment only fill `${VAR}` and `token_env`, and no other agent's token reaches a
command wherever it was put.

It holds the agent's live stream (`GET /checkin/stream`) and, for each `work` hint (a task was
assigned, came due, or someone pressed Run now), takes that task (`POST /work/next {item_id}`)
and runs `--exec` for it. Slate is the doorbell; this is the one place that launches anything,
and the command is the only agent-specific part.

A chat mention is work too: a `work` hint with `channel` (and `thread_id`) means a person
@mentioned the agent in a chat; the runner takes that turn (`POST /work/next {channel,
thread_id}`) and runs the same command with `chat` instead of `item` on stdin (the channel, the
thread, the mention and the recent messages) and env `SLATE_CHANNEL`, `SLATE_THREAD_ID`,
`SLATE_CHAT_URL`. The result line's `reply` is posted as the agent's message in that channel or
thread (`POST /work/chat/finish`); `done` without a reply or `release` ends the turn with
nothing posted, and so does a failed run (nothing is written into a shared chat by mistake).
One turn per channel-thread at a time: a mention while one runs joins it.

A page mention is the same shape: a `work` hint with `doc_id` (and `thread_id`) means a person
@mentioned the agent on a page or in one of its comment threads; the runner takes it (`POST
/work/next {doc_id, thread_id}`) and runs the command with `doc` on stdin (the page's title and
path, the section around the mention, the thread's comments, the mention and what it may do)
and env `SLATE_DOC_ID`, `SLATE_THREAD_ID`, `SLATE_DOC_URL`. The result line's `reply` becomes
the agent's comment in that thread, or a new discussion thread for a mention in the page body
(`POST /work/doc/finish`); anything else posts nothing, as in chat.

The command gets the task (the `/work/next` answer: `item`, `lease`, `context`) as JSON on
stdin, and env `SLATE_URL`, `SLATE_TOKEN`, `SLATE_ITEM_ID`, `SLATE_ITEM_URL` (the board link).
Card text (the title, comments) is only on stdin: the command runs through a shell, and a title
in its environment could be expanded into the command line, so an `exec` that names
`SLATE_ITEM_TITLE` is refused. While it runs:

- every stdout line that is a JSON object without `outcome` is progress, sent at once as a
  heartbeat: `{"note": "Opened chat", "url": "https://...", "thread": {"ref": "<session id>"}}`,
  plus `progress` (0-100) only when the agent can measure it (the card shows the note, and
  `url` as an Open link; `thread` is the agent's own session for this task, handed back as
  `thread` on the next run);
- a line with `activity` (a string or a list of strings) says what the agent is doing right
  now (`{"activity": ["terminal: uv run pytest -q"]}`): the task window shows these in a small
  box while the agent works. They are not history and not stored (`POST
  /work/{id}/activity`); a server too old for them is asked once and then left alone;
- the runner heartbeats every `lease/3` seconds anyway, so the task stays yours.

When it exits, the last stdout line that is a JSON object with `outcome` is the result:
`{"outcome": "done|review|later|ask|answered|failed|blocked|release", "reply": "...",
"status": "Sent the invoice.", "questions": [{"question": "...", "options": ["Yes", "No"]}],
"waiting_on": "alex", "url": "...", "thread": {"ref": "..."}}`. `reply` is the agent's
answer for this turn, one comment on the card (the card is the conversation); `status` is
one line of where the card stands (at most 140 characters). `note` is the older, labelled
form, and for `failed` it is the machine's words (stored on the finish, not posted).
Use `ask` for anything a person must answer or decide, even after finishing the work. Send
one to four `questions`, or `question` and optional `options` for a single question. The
headline supplies the standing. `review` is for inspecting finished work and cannot carry
questions; a `review` missing `status` stays in `review` and requests clarification rather than
closing as `done`. A task that waits on
someone's answer comes back with `reply` (their comment) and `thread` on stdin when they
answer. An explicit valid result and exit zero are both required for success. A non-zero
exit, a missing result or an unknown outcome is `failed` with that machine text as `note`
(chat and doc: `release`, and nothing from stdout is posted). The runner never adds anyone
as `waiting_on`. `later` on a card with no due time still to come is sent as `answered`.
The retained per-attempt proof is sent on heartbeat/finish and in env `SLATE_RUN_ID`.

While a task runs, what a person does on its card reaches the command through the control file
(env `SLATE_CONTROL`, JSON lines the runner appends; a command that never reads it loses
nothing). The stream's `control` message makes the runner heartbeat at once, and the answer
carries the news:

- `{"message": {...}}`: a comment addressed to the agent since the run began (the comment as
  Slate returns it). A command that hands it to its running agent prints `{"seen": ["<comment
  id>"]}`; the runner reports that, the card shows the message as seen, and this run's finish
  settles it. A message never marked seen is the agent's next turn, as if sent after the run.
- `{"stop": {"by": "alex"}}`: someone pressed Stop. A command that confirms stopping exits 0
  with a structured result line and finishes `answered`; one still running after `STOP_WAIT`
  seconds is stopped locally and placed into reconciliation hold (`reconciliation_required`,
  remote outcome unknown) rather than falsely reported `answered`.
`SLATE_WORK_KINDS` (a comma list of task, chat, doc; default all three) restricts admission
before a lease is taken; connection setup must configure this to the adapter's actually
supported work kinds. A server too old for `doc` refuses it (422): the runner then drops `doc`
for the rest of its life and carries on with the others.

On start it also takes whatever is already free (anything that came due while it was down).
After each task it takes the next free one. The stream cursor is kept in `--state`, so a
restart replays what it missed. SIGTERM or Ctrl-C: running commands get 30 s, then they are
stopped locally; remote state remains unknown and requires explicit reconciliation, not
automatic same-account resume. Definitive auth/control refusal stops the local child too.
Upgrade without interruption: create the state path with suffix `.drain`, wait for the
matching `.status.json` receipt (fresh pid/at, admission_closed=true, drained=true), then stop
the process. Admission is latched closed. A caller may time out but must not kill active jobs.
Failed result delivery is saved durably and resent (`retry_due`, from the live loop, backing
off from 5 s to 5 min; `--retry-delivery KEY` by hand) as the identical body, without
relaunching the command; it never falls back to unfenced reports or comments. A fresh grant for
a key whose earlier result is still undelivered means the server settled that run (its lease
ran out and a person cleared it, or a person asked again): the earlier result is kept for
review (`_retain_late`) and the grant is run. A lost or undelivered task attempt the server no
longer holds (`GET /work`, asked once a minute) is settled, and its record is forgotten. A
record a dead process left `taken` or `running` is unknown remote state, read as
`reconciliation_required` on start.

A task run cut off that way (this machine restarted, say) does not have to wait for a person: once
a minute the runner asks a command that declares `"settle": true` whether that run is over
(`settle_cut_off`), and only on its proof gives the attempt back and takes the card again. A run a
person asked to stop, and a card cut off `CUT_OFF_MAX` times in a row, wait for a person.

`--once`: take one task (`--item` for a given one), run it, exit. Exit codes: 0 the task
finished done, review or later; 1 it finished ask, answered, failed, blocked or released;
2 nothing was free; 3 an error.

Docs: docs/agents/runner.md. Tested in tests/test_clients.py.
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import hashlib
import json
import os
import re
import secrets
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

# Raise with slate.runner_compat.MIN_RUNNER_PROTOCOL when an API change breaks older runners.
RUNNER_PROTOCOL = 3
# The server pings every live stream every 15 s. A stream that hears nothing (not even a ping)
# for this long is a dead connection that never closed (a sleeping host, a dropped tunnel), so it
# is abandoned and reconnected instead of waiting forever.
STREAM_READ_TIMEOUT = 60.0
__version__ = "0.3.2"  # 0.<RUNNER_PROTOCOL>.<patch>; the package version (pyproject)

TAIL = 2000
NOTE_MAX = 4000
STOP_GRACE = 30
# After a person's Stop reaches the command: how long it has to end its run and print a result
# before the runner stops it locally. How often a running command's loop looks for a stream
# `control` message, a due heartbeat and that deadline.
STOP_WAIT = 30.0
CONTROL_POLL = 0.5
DRAIN_GRACE = 1.0
EMIT_FLUSH_GRACE = 1.0
BEST_EFFORT_TIMEOUT = 5.0
APPROVAL_RETRY_FIRST = 0.25
APPROVAL_RETRY_MAX = 8.0
SEEN_MAX = 50
ACTIVITY_QUEUE_MAX = 8
PROGRESS_QUEUE_MAX = 16
REPLY_MAX = 19000
CHAT_PREFIX = "chat:"
DOC_PREFIX = "doc:"
WORK_KINDS = ("task", "chat", "doc")
OUTCOMES = ("done", "review", "later", "ask", "answered", "failed", "blocked", "release")
RESULT_KEYS = (
    "outcome",
    "note",
    "reply",
    "question",
    "questions",
    "options",
    "thread",
    "waiting_on",
    "url",
    "status",
    "hand_to",
    "progress",
)
PROGRESS_KEYS = ("note", "progress", "url", "thread", "seen")
# The runner's own environment variables a command needs to run at all (find programs, a home,
# temp files, the locale, proxies and CA bundles). In --config mode nothing else of the
# runner's environment reaches an agent's command. Names compare upper-case (Windows).
BASE_ENV = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "OS",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "TEMP",
        "TMP",
        "TMPDIR",
        "HOME",
        "USERPROFILE",
        "HOMEDRIVE",
        "HOMEPATH",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "USER",
        "USERNAME",
        "LOGNAME",
        "SHELL",
        "TERM",
        "LANG",
        "LANGUAGE",
        "TZ",
        "PYTHONUTF8",
        "PYTHONIOENCODING",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "SLATE_WORK_KINDS",  # the runner's own setting, read from the agent's environment
    }
)
BASE_ENV_PREFIXES = ("LC_", "XDG_")
# Windows looks for a program in the current folder before PATH, and an agent's command runs in a
# folder the agent (or anyone who commits to that project) can write. This turns it off, for this
# process and for every command it starts.
NO_CURRENT_DIR = "NoDefaultCurrentDirectoryInExePath"
CLOSED_MAX = 200  # closed cards waiting for the command's on_close hook
# Card text a shell could expand into the command line; it is on stdin only.
_CARD_TEXT = re.compile(r"%SLATE_ITEM_TITLE%|\$\{?SLATE_ITEM_TITLE\b")
RETRY_FIRST = 5.0
RETRY_MAX = 300.0
# How often the live loop asks the server whether a lost or undelivered attempt is settled.
SETTLE_EVERY = 60.0
# How old the drain receipt may grow while admission is open; once closed it is written every pass.
RECEIPT_EVERY = 30.0
# A card cut off this many times without one finished run waits for a person: its own work may be
# what keeps ending the run.
CUT_OFF_MAX = 3
# How many delivered records the state file keeps. Nothing needs one again: they are for a person
# reading the file.
DELIVERED_KEPT = 50


class SlateHTTPError(Exception):
    def __init__(self, status: int, detail: Any) -> None:
        self.status = status
        self.detail = detail
        super().__init__(f"{status}: {detail}")


def _is_unsupported_endpoint(err: SlateHTTPError) -> bool:
    """True when the server response indicates the route itself does not exist."""
    if err.status == 405:
        return True
    return (
        err.status == 404
        and isinstance(err.detail, str)
        and err.detail.strip().lower() == "not found"
    )


def _tail(text: str, n: int = TAIL) -> str:
    text = text.strip()
    return text if len(text) <= n else "…" + text[-(n - 1) :]


def chat_key(channel: str, thread_id: str | None) -> str:
    """The runner's reservation key for a chat turn (tasks use the item id)."""
    return f"{CHAT_PREFIX}{channel}|{thread_id or ''}"


def split_chat_key(key: str) -> tuple[str, str | None]:
    channel, _, thread = key[len(CHAT_PREFIX) :].partition("|")
    return channel, thread or None


def doc_key(doc_id: str, thread_id: str | None) -> str:
    """The runner's reservation key for a doc turn."""
    return f"{DOC_PREFIX}{doc_id}|{thread_id or ''}"


def swap(tmp: Path, path: Path) -> None:
    """Move `tmp` over `path` in one step. On Windows the move is refused while another
    process has `path` open (someone reading the file), so it is tried again for a second."""
    for attempt in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def fit_ask(body: dict[str, Any]) -> dict[str, Any]:
    """Fit an ask to what Slate accepts (one to four questions, each one line of at most 200
    characters, with no options or two to four of at most 40 characters), so a long question
    is asked instead of refused. Nothing is lost: a question cut short, options that do not
    fit and questions past the fourth go into the reply, in full."""
    if body.get("outcome") != "ask":
        return body
    raw = body.get("questions")
    if not isinstance(raw, list):
        raw = [{"question": body.get("question"), "options": body.get("options")}]
    kept: list[dict[str, Any]] = []
    extra: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        full = " ".join(str(entry.get("question") or "").split())
        if not full:
            continue
        options = entry.get("options")
        options = [str(o).strip() for o in options] if isinstance(options, list) else []
        options = [o for o in options if o]
        fits = 2 <= len(options) <= 4 and all(len(o) <= 40 and "\n" not in o for o in options)
        if len(kept) == 4:
            extra.append(full + (f" [{' | '.join(options)}]" if options else ""))
            continue
        if len(full) > 200:
            extra.append(full)
        if options and not fits:
            extra.append(f"Options for “{full[:60]}”: {' | '.join(options)}")
        question = full if len(full) <= 200 else full[:199] + "…"
        kept.append({"question": question, **({"options": options} if fits else {})})
    if not kept:
        return body  # no question at all: Slate's refusal says so
    for key in ("question", "options", "questions"):
        body.pop(key, None)
    if len(kept) == 1:
        body["question"] = kept[0]["question"]
        if kept[0].get("options"):
            body["options"] = kept[0]["options"]
    else:
        body["questions"] = kept
    if extra:
        text = "\n\n".join([str(body.get("reply") or "").strip(), *extra]).strip()
        body["reply"] = text if len(text) <= REPLY_MAX else text[: REPLY_MAX - 1] + "…"
    return body


def turn_ref(key: str) -> tuple[str, dict[str, Any]] | None:
    """A turn key's route kind and the fields naming it (`chat` -> channel, `doc` -> doc_id,
    both with thread_id); None for a task (an item id)."""
    for prefix, kind, field in ((CHAT_PREFIX, "chat", "channel"), (DOC_PREFIX, "doc", "doc_id")):
        if key.startswith(prefix):
            where, _, thread = key[len(prefix) :].partition("|")
            return kind, {field: where, "thread_id": thread or None}
    return None


def _proof(got: dict[str, Any]) -> str | None:
    lease = got.get("lease") or (got.get("chat") or got.get("doc") or {}).get("lease") or {}
    return lease.get("run_id")


_SAFE_ID = re.compile(r"[A-Za-z0-9_:-]{1,80}")


def _task_ids(task: dict[str, Any]) -> list[str]:
    """Every server-supplied id the command's environment carries (thread ids may be empty)."""
    if task.get("item"):
        return [task["item"]["id"], task["item"]["list_id"]]
    found = task.get("doc") or task.get("chat") or {}
    return [str(found[k]) for k in ("doc_id", "channel", "thread_id") if found.get(k)]


def task_key(task: dict[str, Any] | None) -> str | None:
    """What a `/work/next` answer is about: the item id, the chat turn's key, or None."""
    if not task:
        return None
    if task.get("item"):
        return task["item"]["id"]
    if task.get("chat"):
        return chat_key(task["chat"]["channel"], task["chat"].get("thread_id"))
    if task.get("doc"):
        return doc_key(task["doc"]["doc_id"], task["doc"].get("thread_id"))
    return None


def _json_object(line: str) -> dict[str, Any] | None:
    line = line.strip()
    if not (line.startswith("{") and line.endswith("}")):
        return None
    try:
        value = json.loads(line)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _merge_progress(older: dict[str, Any], newer: dict[str, Any]) -> dict[str, Any]:
    """Coalesce two progress payloads: newer non-None fields win and all `seen` IDs are
    accumulated in order without dropping any."""
    merged: dict[str, Any] = {
        k: (newer.get(k) if newer.get(k) is not None else older.get(k))
        for k in PROGRESS_KEYS
        if k != "seen"
    }
    seen_ids: list[Any] = []
    for src in (older.get("seen"), newer.get("seen")):
        if isinstance(src, list):
            for sid in src:
                if sid not in seen_ids:
                    seen_ids.append(sid)
        elif src is not None and src not in seen_ids:
            seen_ids.append(src)
    merged["seen"] = seen_ids if seen_ids else None
    return merged


def _is_seen_field_422(detail: Any) -> bool:
    return isinstance(detail, list) and any(
        isinstance(err, dict) and "seen" in (err.get("loc") or ()) for err in detail
    )


def _seen_ids(value: Any) -> list[str]:
    if isinstance(value, list):
        out: list[str] = []
        for sid in value:
            if sid is not None:
                s = str(sid)
                if s and s not in out:
                    out.append(s)
        return out
    if value is not None:
        s = str(value)
        if s:
            return [s]
    return []


class _UpdateEmitter:
    """Per-run asynchronous emitter for stdout `activity`, `approval`, and `progress` events.

    Keeps `read_stdout` non-blocking so slow or stalled HTTP calls never block draining the
    terminal `outcome` line from the child's stdout pipe.
    """

    def __init__(self, runner: Runner, item_id: str, run_id: str | None = None) -> None:
        self._runner = runner
        self._item_id = item_id
        self._run_id = run_id
        self._cond = threading.Condition()
        self._activities: deque[Any] = deque()
        self._approvals: deque[tuple[int, Any]] = deque()
        self._progress: deque[dict[str, Any]] = deque()
        self._approval_gen = 0
        self._active_approval: Any = None
        self._approval_retry_at: float | None = None
        self._approval_retry_delay = APPROVAL_RETRY_FIRST
        self._unconfirmed_seen: list[str] = []
        self._confirmed_seen: set[str] = set()
        self._flushing = False
        self._flush_deadline: float | None = None
        self._busy = False
        self._activity_cancel = threading.Event()
        self._fenced = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def enqueue(self, obj: dict[str, Any]) -> None:
        activity = obj.get("activity")
        has_approval = "approval" in obj
        has_progress = any(k in obj for k in PROGRESS_KEYS)
        if not (activity or has_approval or has_progress):
            return
        with self._cond:
            if self._fenced.is_set() or self._flushing:
                return
            if activity:
                if len(self._activities) >= ACTIVITY_QUEUE_MAX:
                    self._activities.popleft()
                self._activities.append(activity)
            if has_approval:
                self._approval_gen += 1
                prompt = obj["approval"]
                self._active_approval = prompt if isinstance(prompt, dict) else None
                self._approval_retry_at = None
                self._approval_retry_delay = APPROVAL_RETRY_FIRST
                self._approvals.append((self._approval_gen, prompt))
            if has_progress:
                for sid in _seen_ids(obj.get("seen")):
                    if sid not in self._confirmed_seen and sid not in self._unconfirmed_seen:
                        self._unconfirmed_seen.append(sid)
                entry = {k: obj.get(k) for k in PROGRESS_KEYS}
                if len(self._progress) >= PROGRESS_QUEUE_MAX:
                    oldest = self._progress.popleft()
                    self._progress[0] = _merge_progress(oldest, self._progress[0])
                self._progress.append(entry)
            self._cond.notify_all()

    def unconfirmed_seen(self) -> list[str]:
        with self._cond:
            return list(self._unconfirmed_seen)

    def flush(self, timeout: float) -> None:
        """Flush pending progress/seen updates (and activity while budget remains) within
        `timeout` seconds, drop any remaining best-effort items, and fence further sends."""
        deadline = time.monotonic() + max(0.0, timeout)
        try:
            with self._cond:
                if self._fenced.is_set():
                    return
                self._flushing = True
                self._flush_deadline = deadline
                self._approvals.clear()
                self._active_approval = None
                self._approval_retry_at = None
                if self._unconfirmed_seen:
                    self._activity_cancel.set()
                    self._activities.clear()
                while len(self._progress) > 1:
                    first = self._progress.popleft()
                    self._progress[0] = _merge_progress(first, self._progress[0])
                self._cond.notify_all()
                while self._has_work_locked() or self._busy:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        break
                    self._cond.wait(timeout=remaining)
        finally:
            self.fence()

    def fence(self) -> None:
        """Stop the emitter from sending any further updates (non-blocking)."""
        with self._cond:
            self._activity_cancel.set()
            self._fenced.set()
            self._activities.clear()
            self._approvals.clear()
            self._active_approval = None
            self._approval_retry_at = None
            self._progress.clear()
            self._cond.notify_all()

    def _has_work_locked(self) -> bool:
        if self._progress:
            return True
        if self._flushing:
            return bool(
                self._activities
                and not self._activity_cancel.is_set()
                and self._flush_deadline is not None
                and time.monotonic() < self._flush_deadline
            )
        if self._approvals:
            return True
        if (
            self._approval_retry_at is not None
            and self._active_approval is not None
            and time.monotonic() >= self._approval_retry_at
        ):
            return True
        return bool(self._activities and not self._activity_cancel.is_set())

    def _next_locked(self) -> tuple[str, Any] | None:
        if self._progress:
            payload = self._progress.popleft()
            if self._unconfirmed_seen:
                merged_seen = list(self._unconfirmed_seen)
                for sid in _seen_ids(payload.get("seen")):
                    if sid not in merged_seen:
                        merged_seen.append(sid)
                payload = {**payload, "seen": merged_seen[:SEEN_MAX]}
            return ("progress", payload)
        if not self._flushing:
            if self._approvals:
                return ("approval", self._approvals.popleft())
            if (
                self._approval_retry_at is not None
                and self._active_approval is not None
                and time.monotonic() >= self._approval_retry_at
            ):
                self._approval_retry_at = None
                return ("approval", (self._approval_gen, self._active_approval))
        if self._activities and not self._activity_cancel.is_set():
            if not self._flushing or (
                self._flush_deadline is not None and time.monotonic() < self._flush_deadline
            ):
                return ("activity", self._activities.popleft())
            self._activities.clear()
        return None

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._fenced.is_set() and not self._has_work_locked():
                    if self._flushing:
                        self._cond.notify_all()
                        self._cond.wait()
                    elif self._approval_retry_at is not None and self._active_approval is not None:
                        wait_for = self._approval_retry_at - time.monotonic()
                        if wait_for <= 0:
                            break
                        self._cond.wait(timeout=wait_for)
                    else:
                        self._cond.wait()
                if self._fenced.is_set():
                    return
                item = self._next_locked()
                if item is None:
                    self._cond.notify_all()
                    continue
                self._busy = True
            kind, payload = item
            try:
                if self._fenced.is_set():
                    return
                if kind == "progress":
                    timeout = None if payload.get("seen") else BEST_EFFORT_TIMEOUT
                    with self._runner._call_options(
                        timeout=timeout, cancel=self._fenced, run_id=self._run_id
                    ):
                        ok = self._runner.heartbeat(self._item_id, **payload)
                    if ok is not False and payload.get("seen"):
                        confirmed = set(_seen_ids(payload.get("seen")))
                        with self._cond:
                            self._confirmed_seen.update(confirmed)
                            self._unconfirmed_seen = [
                                sid
                                for sid in self._unconfirmed_seen
                                if sid not in self._confirmed_seen
                            ]
                elif kind == "approval":
                    gen, prompt = payload
                    with self._runner._call_options(
                        timeout=BEST_EFFORT_TIMEOUT, cancel=self._fenced, run_id=self._run_id
                    ):
                        status = self._runner.approval(self._item_id, prompt)
                    if status == "retry" and prompt is not None:
                        with self._cond:
                            if (
                                not self._fenced.is_set()
                                and not self._flushing
                                and gen == self._approval_gen
                                and self._active_approval is not None
                            ):
                                delay = self._approval_retry_delay
                                self._approval_retry_at = time.monotonic() + delay
                                self._approval_retry_delay = min(delay * 2, APPROVAL_RETRY_MAX)
                elif kind == "activity":
                    with self._runner._call_options(
                        timeout=BEST_EFFORT_TIMEOUT,
                        cancel=self._activity_cancel,
                        run_id=self._run_id,
                    ):
                        self._runner.activity(self._item_id, payload)
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()


def _trim_delivered(records: dict[str, dict[str, Any]]) -> None:
    """Keep the state file from growing with every finished card: it is rewritten each time the
    stream moves on. Slate has a delivered result, so its record drops it, and only the newest
    `DELIVERED_KEPT` of them (last in `records`) stay. A count of cut-off runs is still needed
    when the card is taken again, so that record is never dropped."""
    done = [k for k, r in records.items() if r.get("state") == "delivered"]
    for key in done:
        records[key].pop("path", None)
        records[key].pop("result", None)
    for key in [k for k in done if not records[k].get("cut_offs")][:-DELIVERED_KEPT]:
        del records[key]


def _digest_proof(value: str) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


class Runner:
    def __init__(
        self,
        url: str,
        token: str,
        command: str,
        *,
        parallel: int = 1,
        lease: int = 900,
        state_path: str | Path | None = None,
        client: httpx.Client | None = None,
        log: Any = None,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
    ) -> None:
        self.url = url.rstrip("/")
        self.api = self.url + "/api/v1"
        self.token = token
        self.command = command
        self.parallel = max(1, parallel)
        self.lease = lease
        self.state_path = Path(state_path).expanduser() if state_path else None
        self.http = client or httpx.Client(timeout=30)
        self.headers = {
            "Authorization": f"Bearer {token}",
            "X-Slate-Runner": f"slate-runner/{RUNNER_PROTOCOL}",
        }
        self.log = log or (lambda msg: print(f"slate-runner: {msg}", file=sys.stderr, flush=True))
        os.environ[NO_CURRENT_DIR] = "1"
        self.env = {**env, NO_CURRENT_DIR: "1"} if env is not None else None
        self.work_kinds = (
            (os.environ if env is None else env)
            .get("SLATE_WORK_KINDS", ",".join(WORK_KINDS))
            .split(",")
        )
        if not self.work_kinds or any(k not in WORK_KINDS for k in self.work_kinds):
            raise ValueError(
                "SLATE_WORK_KINDS is a comma list of task, chat, doc"
            )  # the command's environment (default: this process's)
        self.cwd = str(cwd) if cwd else None
        self._lock = threading.Lock()  # one HTTP call at a time (the client is shared)
        self._call_opts = threading.local()
        self._state_lock = threading.Condition()
        self._take_lock = threading.Lock()
        # Reserve across take -> spawn -> finish, not just while the child PID exists.
        self._claimed: set[str] = set()
        self._closed_cards: dict[str, dict[str, Any]] = {}  # waiting for on_close, oldest first
        self._closing = False  # a thread is telling the command about them
        self._runs = 0
        self._interrupted: set[str] = set()
        self.running: dict[str, subprocess.Popen] = {}
        # Per running task: its control file, what was written to it, and the stream's nudge.
        self._control: dict[str, dict[str, Any]] = {}
        self.pending: deque[str | None] = deque()
        self.stopping = threading.Event()
        self._workers = 0
        self._records: dict[str, dict[str, Any]] = {}
        self._retained: list[dict[str, Any]] = []
        self._cursor: str | None = None
        if self.state_path and self.state_path.exists():
            saved = json.loads(self.state_path.read_text(encoding="utf-8"))
            self._records = saved.get("runs", {})
            _trim_delivered(self._records)  # an older runner kept every one, whole
            self._retained = list(saved.get("retained") or [])
            self._cursor = saved.get("cursor")
            # A take or a run a dead process left behind: the server keeps that run until it
            # is reconciled or cleared, exactly like one this process stopped (`stop`).
            for row in self._records.values():
                if row.get("state") in ("taken", "running"):
                    # `running` is saved before the command is launched, so `taken` never was.
                    began = row["state"] == "running"
                    row.update(
                        state="reconciliation_required",
                        remote_state="unknown" if began else "not_started",
                    )
        # key -> (when the next delivery retry is due, the wait after that one)
        self._retry: dict[str, tuple[float, float]] = {}
        self.drain_path = self.state_path.with_suffix(".drain") if self.state_path else None
        self.status_path = self.state_path.with_suffix(".status.json") if self.state_path else None
        self._receipt_due = 0.0  # when the receipt is next written (monotonic)
        self._admission_closed = False
        self._no_activity = False  # set once a server answers that it has no live activity
        self._no_approval = False  # set once a server answers that it has no live approval endpoint
        self._no_claim_id = False  # set once an older server rejects claim_id on /work/next
        self._no_attempts = False  # set once an older server lacks GET /work/attempts
        self._no_late_result = False  # set once an older server lacks /late-result
        self._caps: dict[str, Any] | None = None  # the command's `--capabilities`, read once
        self._caps_lock = threading.Lock()

    # --- HTTP -------------------------------------------------------------------------------

    @contextlib.contextmanager
    def _call_options(
        self,
        *,
        timeout: float | None = None,
        cancel: threading.Event | None = None,
        run_id: str | None = None,
    ) -> Any:
        prev_timeout = getattr(self._call_opts, "timeout", None)
        prev_cancel = getattr(self._call_opts, "cancel", None)
        prev_run_id = getattr(self._call_opts, "run_id", None)
        self._call_opts.timeout = timeout
        self._call_opts.cancel = cancel
        if run_id is not None:
            self._call_opts.run_id = run_id
        try:
            yield
        finally:
            self._call_opts.timeout = prev_timeout
            self._call_opts.cancel = prev_cancel
            self._call_opts.run_id = prev_run_id

    def _run_id_for(self, key: str) -> str | None:
        bound = getattr(self._call_opts, "run_id", None)
        if bound is not None:
            return bound
        with self._state_lock:
            return self._records.get(key, {}).get("run_id")

    def call(self, method: str, path: str, body: Any = None) -> Any:
        timeout = getattr(self._call_opts, "timeout", None)
        cancel = getattr(self._call_opts, "cancel", None)
        with self._lock:
            if cancel is not None and cancel.is_set():
                return None
            kwargs: dict[str, Any] = {"json": body, "headers": self.headers}
            if timeout is not None and not hasattr(self.http, "app"):
                kwargs["timeout"] = timeout
            r = self.http.request(method, self.api + path, **kwargs)
        if r.status_code >= 400:
            try:
                detail = r.json().get("detail")
            except ValueError:
                detail = r.text
            raise SlateHTTPError(r.status_code, detail)
        return r.json() if r.content else None

    # --- cursor -----------------------------------------------------------------------------

    def cursor(self) -> str | None:
        if self.state_path is None or not self.state_path.exists():
            return None
        try:
            return json.loads(self.state_path.read_text()).get("cursor")
        except (OSError, ValueError):
            return None

    def save_cursor(self, cursor: str | None) -> None:
        if self.state_path is None or not cursor or cursor == self._cursor:
            return
        with self._state_lock:
            self._cursor = cursor
            self._save_state()

    def _save_state(self) -> None:
        if self.state_path:
            payload: dict[str, Any] = {"cursor": self._cursor, "runs": self._records}
            if self._retained:
                payload["retained"] = self._retained
            # Run ids prove this agent's attempts, and results wait here: the owner's eyes only.
            write_private(self.state_path, json.dumps(payload))

    def _record(self, key: str, **values: Any) -> None:
        with self._state_lock:
            self._records[key] = {**self._records.pop(key, {}), **values}  # newest last
            _trim_delivered(self._records)
            self._save_state()

    def _closed(self) -> bool:
        if self.drain_path and self.drain_path.exists():
            self._admission_closed = True
        return self.stopping.is_set() or self._admission_closed

    def drain_status(self) -> dict[str, bool]:
        """Admission-closed drain receipt; never assumes local stop proves remote stop."""
        with self._take_lock, self._state_lock:
            closed = self._closed()
            unknown = any(r.get("state") != "delivered" for r in self._records.values())
            result = {
                "admission_closed": closed,
                "drained": closed and not (self._claimed or self.running or self._runs or unknown),
            }
            # Open admission always reads the same, so only its time needs refreshing.
            now = time.monotonic()
            if self.status_path and (closed or now >= self._receipt_due):
                self.status_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.status_path.with_suffix(".tmp")
                tmp.write_text(json.dumps({**result, "pid": os.getpid(), "at": time.time()}))
                try:
                    swap(tmp, self.status_path)
                    self._receipt_due = now + RECEIPT_EVERY
                except PermissionError:
                    # Something is still reading the receipt. It stays due for the next pass,
                    # and this thread also resends results: it must not die for a receipt.
                    self.log("drain receipt is held open by a reader; written on the next pass")
            return result

    # --- one task ---------------------------------------------------------------------------

    def take(self, item_id: str | None = None) -> dict[str, Any] | None:
        """Take a task (that one, with `item_id`; a chat or doc turn with a `chat:` or `doc:`
        key): the `/work/next` answer, or None."""
        if self._closed():
            return None
        body: dict[str, Any] = {
            "lease_seconds": self.lease,
            "note": "Starting",
            "resume": False,
            "kinds": self.work_kinds,
        }
        if not self._no_claim_id:
            body["claim_id"] = secrets.token_urlsafe(16)
        ref = turn_ref(item_id) if item_id else None
        if ref is not None:
            if ref[0] not in self.work_kinds:
                return None
            body.update({k: v for k, v in ref[1].items() if v})
        elif item_id:
            body["item_id"] = item_id
        with self._take_lock:
            with self._state_lock:
                if self._closed():
                    return None
                # A `reconciliation_required` or undelivered record is no fence of its own: the
                # server keeps that attempt until it is settled, so a fresh grant for the key
                # proves it was (by this agent's reconcile or finish, a person's Clear, or a
                # person asking again). Only work this process holds right now is busy.
                active = self._claimed | self.running.keys()
                if item_id in active:
                    return None

            def post_next() -> Any:
                try:
                    return self.call("POST", "/work/next", body)
                except httpx.TransportError:
                    if "claim_id" not in body:
                        raise
                    return self.call("POST", "/work/next", body)

            try:
                got = post_next()
            except SlateHTTPError as e:
                if e.status == 422 and "claim_id" in body and "claim_id" in str(e.detail):
                    self._no_claim_id = True
                    body.pop("claim_id", None)
                    got = post_next()
                elif e.status == 422 and "doc" in self.work_kinds and len(self.work_kinds) > 1:
                    # A server from before doc turns: carry on with the kinds it knows.
                    self.log(
                        "this Slate does not hand out doc turns yet; taking task and chat only"
                    )
                    self.work_kinds = [k for k in self.work_kinds if k != "doc"]
                    if "doc_id" in body:
                        return None
                    body["kinds"] = self.work_kinds
                    got = post_next()
                else:
                    raise
            key = task_key(got)
            if key is None:
                return None
            proof = _proof(got)
            if not proof:
                raise SlateHTTPError(
                    426, "server lacks execution fencing proof; upgrade before running"
                )
            if key in active:
                # Never sit on a grant it will not run: an unworked lease expires into a
                # quarantine that holds the card ("Connection lost — outcome unknown").
                self._give_back(key, proof)
                return None
            prev_failed: dict[str, Any] | None = None
            with self._state_lock:
                old = self._records.get(key, {})
                if old.get("state") == "delivery_failed" and old.get("run_id") != proof:
                    prev_failed = dict(old)
                if old.get("state") in ("reconciliation_required", "delivery_failed"):
                    del self._records[key]  # settled remotely; start a clean record
                    self._retry.pop(key, None)
                # A new grant is a new execution. The fence a lost lease put on this key
                # belonged to the attempt that lost it; kept, it would run the new one to
                # the end and then drop its result.
                self._interrupted.discard(key)
            if prev_failed is not None:
                self._retain_late(
                    key,
                    prev_failed.get("path"),
                    prev_failed.get("result"),
                    reason="superseded_by_new_grant",
                )
            self._record(key, run_id=proof, state="taken", remote_state="not_started")
            with self._state_lock:
                self._claimed.add(key)
            return got

    def _env(self, task: dict[str, Any]) -> dict[str, str]:
        # Ids from the server go into a command run through a shell: only plain id characters
        # (a channel key's `:`), so a value never reads as shell syntax however it is quoted.
        bad = [v for v in _task_ids(task) if not _SAFE_ID.fullmatch(v)]
        if bad:
            raise SlateHTTPError(422, f"refusing a task whose ids are not plain ids: {bad!r}")
        base = os.environ if self.env is None else self.env
        env = {
            # The command's own token is SLATE_TOKEN; never another one this process can see.
            **{k: v for k, v in base.items() if not k.upper().startswith("SLATE_TOKEN")},
            "SLATE_URL": self.url,
            "SLATE_TOKEN": self.token,
            "SLATE_RUN_ID": self._records.get(task_key(task), {}).get("run_id", ""),
        }
        item = task.get("item")
        if item:
            control = self._control.get(item["id"])
            return {
                **env,
                **({"SLATE_CONTROL": str(control["path"])} if control else {}),
                "SLATE_ITEM_ID": item["id"],
                "SLATE_ITEM_URL": f"{self.url}/#/list/{item['list_id']}?task={item['id']}",
            }
        doc = task.get("doc")
        if doc:
            thread = doc.get("thread_id") or ""
            return {
                **env,
                "SLATE_DOC_ID": doc["doc_id"],
                "SLATE_THREAD_ID": thread,
                "SLATE_DOC_URL": f"{self.url}/#/docs/{doc['doc_id']}"
                + (f"?comment={thread}" if thread else ""),
            }
        chat = task["chat"]
        thread = chat.get("thread_id") or ""
        return {
            **env,
            "SLATE_CHANNEL": chat["channel"],
            "SLATE_THREAD_ID": thread,
            "SLATE_CHAT_URL": f"{self.url}/#/chat/{chat['channel']}"
            + (f"?thread={thread}" if thread else ""),
        }

    def heartbeat(self, item_id: str, **body: Any) -> bool:
        cancel = getattr(self._call_opts, "cancel", None)
        if cancel is not None and cancel.is_set():
            return False
        run_id = self._run_id_for(item_id)
        try:
            ref = turn_ref(item_id)
            if ref is not None:
                # A chat or doc turn's heartbeat only keeps the lease: there is no badge.
                self.call(
                    "POST",
                    f"/work/{ref[0]}/heartbeat",
                    {
                        **ref[1],
                        "lease_seconds": self.lease,
                        "run_id": run_id,
                    },
                )
                return not (cancel is not None and cancel.is_set())
            got = self.call(
                "POST",
                f"/work/{item_id}/heartbeat",
                {
                    "lease_seconds": self.lease,
                    **{k: v for k, v in body.items() if v is not None},
                    "run_id": run_id,
                },
            )
            if cancel is not None and cancel.is_set() and got is None:
                return False
            if isinstance(got, dict):
                self._tell(item_id, got, run_id=run_id)
            return True
        except (SlateHTTPError, httpx.HTTPError) as e:
            self.log(f"heartbeat for {item_id} failed: {e}")
            if isinstance(e, SlateHTTPError) and e.status in (401, 403, 404, 409, 410, 426):
                self._lost_execution(item_id, run_id=run_id)
            return False

    def activity(self, item_id: str, lines: Any) -> None:
        """What the agent is doing now, for the task window's live box. Best effort: never
        history, never a reason to stop a run. Chat and doc turns have no box."""
        if self._no_activity or turn_ref(item_id) is not None:
            return
        said = [str(x) for x in (lines if isinstance(lines, list) else [lines]) if x]
        if not said:
            return
        run_id = self._run_id_for(item_id)
        try:
            with self._call_options(
                timeout=getattr(self._call_opts, "timeout", None) or BEST_EFFORT_TIMEOUT,
                cancel=getattr(self._call_opts, "cancel", None),
            ):
                self.call(
                    "POST",
                    f"/work/{item_id}/activity",
                    {"run_id": run_id, "lines": said[-20:]},
                )
        except SlateHTTPError as e:
            if _is_unsupported_endpoint(e):  # a server from before live activity
                self._no_activity = True
        except httpx.HTTPError:
            pass

    def approval(self, item_id: str, prompt: Any) -> str:
        """Publish or clear a pending runtime approval prompt for the task window. Chat and doc
        turns have no inline approval card. Returns 'ok', 'retry', 'permanent', 'cancelled', or
        'skipped'."""
        if self._no_approval or turn_ref(item_id) is not None:
            return "skipped"
        if prompt is not None and not isinstance(prompt, dict):
            return "skipped"
        cancel = getattr(self._call_opts, "cancel", None)
        if cancel is not None and cancel.is_set():
            return "cancelled"
        run_id = self._run_id_for(item_id)
        try:
            with self._call_options(
                timeout=getattr(self._call_opts, "timeout", None) or BEST_EFFORT_TIMEOUT,
                cancel=cancel,
            ):
                self.call(
                    "POST",
                    f"/work/{item_id}/approval",
                    {"run_id": run_id, "approval": prompt},
                )
            if cancel is not None and cancel.is_set():
                return "cancelled"
            return "ok"
        except SlateHTTPError as e:
            if _is_unsupported_endpoint(e):
                self._no_approval = True
                return "permanent"
            self.log(f"approval for {item_id} failed: {e}")
            if e.status == 429 or e.status >= 500:
                return "retry"
            return "permanent"
        except httpx.HTTPError as e:
            self.log(f"approval for {item_id} failed: {e}")
            return "retry"

    def _open_control(self, item_id: str, run_id: str | None = None) -> None:
        """The running command's control file (`SLATE_CONTROL`), empty until there is news."""
        fd, path = tempfile.mkstemp(prefix="slate-control-", suffix=".jsonl")
        os.close(fd)
        self._control[item_id] = {
            "path": Path(path),
            "run_id": run_id,
            "lock": threading.Lock(),
            "sent": set(),
            "approvals_sent": set(),
            "stop": None,
            "stop_deadline": None,
            "kick": threading.Event(),
            "closed": False,
        }

    def _close_control(self, item_id: str) -> None:
        control = self._control.pop(item_id, None)
        if control is not None:
            with control["lock"]:
                control["closed"] = True
                with contextlib.suppress(OSError):
                    control["path"].unlink()

    def _tell(self, item_id: str, got: dict[str, Any], *, run_id: str | None = None) -> None:
        """Pass a heartbeat's news to the running command: each new message once, Stop once."""
        control = self._control.get(item_id)
        if control is None:
            return
        if run_id is not None and control.get("run_id") != run_id:
            return
        lines: list[dict[str, Any]] = []
        with control["lock"]:
            if control.get("closed"):
                return
            for message in got.get("messages") or []:
                if isinstance(message, dict) and message.get("id") not in control["sent"]:
                    control["sent"].add(message.get("id"))
                    lines.append({"message": message})
            for decision in got.get("approvals") or []:
                req = decision.get("request_id") if isinstance(decision, dict) else None
                if req and req not in control["approvals_sent"]:
                    control["approvals_sent"].add(req)
                    lines.append({"approval": decision})
                    who = decision.get("by")
                    self.log(f"approval {decision.get('choice')} for {item_id} ({req}) by {who}")
            stop = got.get("stop")
            if isinstance(stop, dict) and control["stop"] is None:
                control["stop"] = stop
                self._record(item_id, stop=True)  # outlives this process: never run it again alone
                control["stop_deadline"] = time.monotonic() + STOP_WAIT
                lines.append({"stop": stop})
                self.log(f"stop asked for {item_id} by {stop.get('by')}")
            if lines:
                with control["path"].open("a", encoding="utf-8") as f:
                    f.writelines(json.dumps(line) + "\n" for line in lines)

    def _stopped_result(self, stop: dict[str, Any]) -> dict[str, Any]:
        """The finish for a run a person stopped. The reply is posted; nobody is waited on."""
        who = stop.get("by")
        return {
            "outcome": "answered",
            "reply": (f"Stopped at @{who}'s request" if who else "Stopped on request")
            + " before it finished. Reply here to carry on, or press Run now.",
        }

    def _lost_execution(self, key: str, run_id: str | None = None) -> None:
        with self._state_lock:
            record = self._records.get(key, {})
            current = record.get("run_id")
            if run_id is not None and (
                current != run_id or record.get("state") in ("delivered", "delivery_failed")
            ):
                self.log(
                    f"ignoring stale heartbeat failure for {key} "
                    f"(run {run_id}, current {current}, state {record.get('state')})"
                )
                return
            self._records[key] = {
                **record,
                "state": "reconciliation_required",
                "remote_state": "unknown",
            }
            self._save_state()
            self._interrupted.add(key)
            proc = self.running.get(key)
        if proc is not None and proc.poll() is None:
            self._stop_local(proc)

    def _stop_local(self, proc: subprocess.Popen) -> None:
        """Local containment only. This is not remote cancellation confirmation."""
        if os.name == "posix":
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
        else:
            # shell=True means terminate() alone kills cmd.exe, not its command: end the tree so
            # the agent and its inherited output pipes are gone too.
            subprocess.run(
                [
                    str(Path(os.environ["SYSTEMROOT"]) / "System32" / "taskkill.exe"),
                    *("/PID", str(proc.pid), "/T", "/F"),
                ],
                capture_output=True,
                check=False,
                timeout=10,
            )
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            if os.name == "posix":
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait(timeout=5)

    def run(self, task: dict[str, Any]) -> str:
        """Run the command for a taken task (or chat or doc turn) and report back. Returns the
        outcome."""
        item_id = task_key(task) or ""
        with self._state_lock:
            self._runs += 1
        try:
            if self.stopping.is_set():
                self._leave_for_resume(item_id)
                return "release"
            return self._run(task)
        finally:
            with self._state_lock:
                proc = self.running.get(item_id)
                # Even an unexpected failure must not make a live child takeable twice.
                if proc is None or proc.poll() is not None:
                    self.running.pop(item_id, None)
                    self._claimed.discard(item_id)
                self._runs -= 1
                self._state_lock.notify_all()

    def _run(self, task: dict[str, Any]) -> str:
        item_id = task_key(task) or ""
        if task.get("item"):
            self.log(f"running {item_id} {task['item'].get('title')!r}")
        elif task.get("doc"):
            self.log(f"answering a mention on {task['doc'].get('title')!r}")
        else:
            self.log(f"answering a mention in #{task['chat'].get('channel_name') or item_id}")
        # Stop and spawn share this lock: a child is either registered before shutdown's
        # snapshot, or never launched. No HTTP call is made while holding the state lock.
        proof: str | None = None
        with self._state_lock:
            if self._closed():
                proc = None
            else:
                proof = _proof(task)
                owned = self._records.get(item_id, {})
                if not proof or proof != owned.get("run_id") or owned.get("state") != "taken":
                    raise SlateHTTPError(409, "attempt is not a locally unstarted, proved take")
                self._record(item_id, state="running", remote_state="unknown")
                if task.get("item"):
                    self._open_control(item_id, run_id=proof)
                # Python 3.12+ is required; encoding/errors are supported. self.command is
                # operator configuration, never chat text (which is supplied on stdin).
                proc = subprocess.Popen(  # nosemgrep: python.lang.compatibility.python36.python36-compatibility-Popen1, python.lang.compatibility.python36.python36-compatibility-Popen2  # noqa: E501
                    self.command,
                    shell=True,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=self._env(task),
                    cwd=self.cwd,
                    start_new_session=os.name == "posix",  # stop the whole command
                )
                self.running[item_id] = proc
        if proc is None:
            if self._admission_closed and not self.stopping.is_set():
                return self._release_unstarted(item_id)
            self._leave_for_resume(item_id)
            return "release"
        assert proof is not None
        result: dict[str, Any] | None = None
        plain: list[str] = []
        errors: list[str] = []
        output_lock = threading.Lock()
        output_closed = threading.Event()
        emitter = _UpdateEmitter(self, item_id, run_id=proof)
        emitter.start()

        def read_stdout() -> None:
            nonlocal result
            assert proc.stdout is not None
            with proc.stdout:
                for line in proc.stdout:
                    with output_lock:
                        if output_closed.is_set():
                            continue
                        obj = _json_object(line)
                        if obj is None:
                            plain.append(line)
                        elif "outcome" in obj:
                            result = obj
                        else:
                            emitter.enqueue(obj)

        def read_stderr() -> None:
            assert proc.stderr is not None
            with proc.stderr:
                for line in proc.stderr:
                    with output_lock:
                        if not output_closed.is_set():
                            errors.append(line)

        readers = [threading.Thread(target=f, daemon=True) for f in (read_stdout, read_stderr)]
        for t in readers:
            t.start()
        normal_exit = False
        forced_stop = threading.Event()
        control = self._control.get(item_id)
        ended = threading.Event()
        control_watcher: threading.Thread | None = None
        try:
            try:
                assert proc.stdin is not None
                proc.stdin.write(json.dumps(task))
                proc.stdin.close()
            except BrokenPipeError:
                pass
            except OSError as exc:
                # Windows reports EINVAL when a child exits without consuming stdin (the
                # same exception CPython's subprocess._stdin_write tolerates). Still require
                # the usual structured terminal proof; other I/O failures must propagate.
                if os.name != "nt" or exc.errno != errno.EINVAL:
                    raise
            beat = max(5.0, self.lease / 3)

            def watch_control() -> None:
                # The stream's doorbell (a new message, Stop): heartbeat now, not at the next
                # beat. A command still running STOP_WAIT after Stop is ended locally here,
                # which transitions the attempt to reconciliation hold (remote outcome unknown).
                while not ended.is_set():
                    if control["kick"].wait(CONTROL_POLL):
                        control["kick"].clear()
                        if not ended.is_set() and item_id in self.running:
                            with self._call_options(cancel=ended, run_id=proof):
                                self.heartbeat(item_id)
                    deadline = control["stop_deadline"]
                    if deadline is not None and time.monotonic() >= deadline:
                        if not ended.is_set():
                            forced_stop.set()
                            self.log(
                                f"{item_id} still running {STOP_WAIT:.0f}s after Stop; "
                                "stopping local wrapper (remote outcome unknown)"
                            )
                            self._stop_local(proc)
                        return

            if control is not None:
                control_watcher = threading.Thread(target=watch_control, daemon=True)
                control_watcher.start()
            try:
                while True:
                    try:
                        proc.wait(timeout=beat)
                        break
                    except subprocess.TimeoutExpired:
                        if item_id in self.running:
                            with self._call_options(run_id=proof):
                                self.heartbeat(item_id)
            finally:
                ended.set()
                if control is not None:
                    control["kick"].set()
            # A descendant may inherit the pipes after the shell exits. Drain only briefly.
            deadline = time.monotonic() + DRAIN_GRACE
            for t in readers:
                t.join(timeout=max(0, deadline - time.monotonic()))
            normal_exit = True
        finally:
            ended.set()
            if control is not None:
                control["kick"].set()
            # Fence both output and queued updates before finish (also on failure).
            # Remaining daemon readers only discard data until EOF; never close a pipe
            # from here, since close itself can block behind the reader's pending read.
            with output_lock:
                output_closed.set()
            with self._state_lock:
                interrupted = item_id in self._interrupted
            if normal_exit and not interrupted:
                emitter.flush(min(DRAIN_GRACE, EMIT_FLUSH_GRACE))
            else:
                emitter.fence()
            join_deadline = time.monotonic() + min(DRAIN_GRACE, 0.5)
            if control_watcher is not None:
                control_watcher.join(timeout=max(0.0, join_deadline - time.monotonic()))
            emitter._thread.join(timeout=max(0.0, join_deadline - time.monotonic()))
        stop = (self._control.get(item_id) or {}).get("stop")
        self._close_control(item_id)
        with self._state_lock:
            if item_id in self._interrupted:
                return "reconciliation_required"
        if stop is not None:
            # Verified stop requires clean exit with an explicit structured result from the
            # command itself. Killing a local wrapper or crashing never proves remote termination.
            if forced_stop.is_set() or proc.returncode != 0 or result is None:
                why = (
                    f"Local command killed after {STOP_WAIT:.0f}s Stop grace without "
                    "remote stop confirmation"
                    if forced_stop.is_set()
                    else f"Command exited ({proc.returncode}) after Stop without "
                    "structured stop confirmation"
                )
                self._quarantine_unknown(item_id, proof, why)
                return "reconciliation_required"
            body = self._stopped_result(stop)
            said = str(result.get("reply") or result.get("note") or "").strip()
            if said:
                body["reply"] = said if len(said) <= REPLY_MAX else said[: REPLY_MAX - 1] + "…"
            if isinstance(result.get("thread"), dict):
                body["thread"] = result["thread"]
        else:
            body = self._result(task, proc.returncode, result, "".join(plain), "".join(errors))
        body["run_id"] = proof
        path = f"/work/{item_id}/finish"
        ref = turn_ref(item_id)
        if ref is not None:
            path = f"/work/{ref[0]}/finish"
            body.update(ref[1])
        else:
            seen = emitter.unconfirmed_seen()
            if seen and body.get("outcome") != "failed":
                body["seen"] = seen[:SEEN_MAX]
        body, refused = self._later_plan(task, body)
        return self._deliver(item_id, path, body, refused=refused)

    def _later_plan(
        self, task: dict[str, Any], body: dict[str, Any]
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """`later` needs a due time still to come. Without one it is sent as `answered`.
        A `later` that still looks open keeps a same-proof `answered` body for a 422: the
        server is the judge of a date-only run time, and that refusal must not wait on anyone.
        The due time is read from the card now, not from the take: an agent that moved it
        during the run (the usual way to schedule its next check) ends `later` as it meant."""
        if body.get("outcome") != "later":
            return body, None
        said = str(body.get("reply") or body.get("note") or "").strip()
        answered = {k: v for k, v in body.items() if k not in ("waiting_on", "note")}
        answered["outcome"] = "answered"
        answered["reply"] = said or "No due time is still to come."
        item = task.get("item") or {}
        due = item.get("due_at")
        if item.get("id"):
            try:
                due = (self.call("GET", f"/items/{item['id']}") or {}).get("due_at")
            except (SlateHTTPError, httpx.HTTPError) as exc:
                self.log(f"{item['id']}: reading the current due time failed: {exc}")
        still = False
        if isinstance(due, str) and due:
            try:
                when = datetime.fromisoformat(due.replace("Z", "+00:00"))
            except ValueError:
                when = None
            if when is not None:
                if when.tzinfo is None:
                    when = when.replace(tzinfo=UTC)
                still = when > datetime.now(UTC)
        if not still:
            return answered, None
        return body, answered

    def _quarantine_unknown(self, key: str, proof: str, evidence: str) -> None:
        """Place the attempt into reconciliation hold on the server and locally when a local
        stop or exit cannot prove remote termination."""
        self._record(key, run_id=proof, state="reconciliation_required", remote_state="unknown")
        body: dict[str, Any] = {"run_id": proof, "state": "unknown", "evidence": evidence}
        path = f"/work/{key}/reconcile"
        ref = turn_ref(key)
        if ref is not None:
            body.update(ref[1])
            path = f"/work/{ref[0]}/reconcile"
        try:
            self.call("POST", path, body)
        except (SlateHTTPError, httpx.HTTPError) as exc:
            self.log(f"reporting unknown stop outcome for {key} failed: {exc}")

    def _retain_late(self, key: str, path: str | None, body: Any, *, reason: str) -> None:
        """Retain a valid terminal result that received 409 or whose attempt was settled remotely,
        both locally in `state_path` and on the server for review."""
        if not isinstance(body, dict) or "outcome" not in body:
            return
        run_id = body.get("run_id")
        if not isinstance(run_id, str) or not run_id:
            return
        # Reconcile payloads and empty releases have nothing for a person to review.
        has_result = body.get("outcome") != "release" or bool(body.get("reply") or body.get("note"))
        if not has_result:
            return
        with self._state_lock:
            already = any(r.get("key") == key and r.get("run_id") == run_id for r in self._retained)
            if not already:
                self._retained.append(
                    {
                        "key": key,
                        "run_id": run_id,
                        "path": path,
                        "result": body,
                        "reason": reason,
                        "at": time.time(),
                    }
                )
                if len(self._retained) > 50:
                    self._retained = self._retained[-50:]
                self._save_state()
        if self._no_late_result:
            return
        ref = turn_ref(key)
        if ref is not None:
            kind, loc = ref
            late_path = f"/work/{kind}/late-result"
            late_body: dict[str, Any] = {
                "run_id": run_id,
                **loc,
                "outcome": body["outcome"] if body["outcome"] in ("done", "release") else "release",
                **({"reply": body["reply"]} if body.get("reply") else {}),
                **({"note": body["note"]} if body.get("note") else {}),
            }
        else:
            late_path = f"/work/{key}/late-result"
            late_body = {
                k: body[k]
                for k in (
                    "run_id",
                    "outcome",
                    "reply",
                    "note",
                    "status",
                    "url",
                    "question",
                    "options",
                    "questions",
                )
                if body.get(k) is not None
            }
        try:
            self.call("POST", late_path, late_body)
            self.log(f"{key}: retained late result ({body.get('outcome')}) for review")
        except SlateHTTPError as exc:
            if _is_unsupported_endpoint(exc):
                self._no_late_result = True
            else:
                self.log(f"{key}: server late-result retention refused: {exc}")
        except httpx.HTTPError as exc:
            self.log(f"{key}: server late-result retention failed: {exc}")

    def _give_back(self, key: str, proof: str) -> None:
        """Release a grant for a key this runner is still busy with, without touching its
        local record (which may hold an undelivered result)."""
        body = {
            "run_id": proof,
            "state": "stopped",
            "evidence": "Granted while this runner holds an unsettled attempt for it; not started",
        }
        path = f"/work/{key}/reconcile"
        ref = turn_ref(key)
        if ref is not None:
            body.update(ref[1])
            path = f"/work/{ref[0]}/reconcile"
        try:
            self.call("POST", path, body)
        except (SlateHTTPError, httpx.HTTPError) as exc:
            self.log(f"giving back {key} failed: {exc}")

    def _release_unstarted(self, key: str) -> str:
        body = {
            "run_id": self._records[key]["run_id"],
            "state": "stopped",
            "evidence": "Admission closed before any command was spawned",
        }
        path = f"/work/{key}/reconcile"
        ref = turn_ref(key)
        if ref is not None:
            body.update(ref[1])
            path = f"/work/{ref[0]}/reconcile"
        self._record(
            key, state="delivery_failed", remote_state="not_started", path=path, result=body
        )
        try:
            self.call("POST", path, body)
        except (SlateHTTPError, httpx.HTTPError) as exc:
            self.log(f"unstarted take reconciliation failed: {exc}")
            return "delivery_failed"
        self._record(key, state="delivered", remote_state="not_started")
        return "release"

    def _deliver(
        self, key: str, path: str, body: dict[str, Any], refused: dict[str, Any] | None = None
    ) -> str:
        """Retry identical results only; never translate refusal into an unfenced report.
        A 422 says the body itself is wrong, so no resend will ever be accepted: `refused` is
        the fenced alternative to send then (a `later` with no due time), and without one a
        task's result is sent once more as `failed` (`_refused_as_failed`)."""
        self._record(key, state="delivery_failed", remote_state="terminal", path=path, result=body)
        for attempt in range(3):
            try:
                self.call("POST", path, body)
            except (SlateHTTPError, httpx.HTTPError) as exc:
                self.log(f"finish failed: {exc}")
                if isinstance(exc, SlateHTTPError) and exc.status == 422:
                    if (
                        body.get("seen")
                        and turn_ref(key) is None
                        and _is_seen_field_422(exc.detail)
                    ):
                        self.heartbeat(key, seen=body["seen"])
                        without_seen = {k: v for k, v in body.items() if k != "seen"}
                        refused_without_seen = (
                            {k: v for k, v in refused.items() if k != "seen"}
                            if refused is not None
                            else None
                        )
                        return self._deliver(key, path, without_seen, refused=refused_without_seen)
                    refused = refused or self._refused_as_failed(key, body, exc.detail)
                    if refused is not None:
                        return self._deliver(key, path, refused)
                if isinstance(exc, SlateHTTPError) and exc.status == 409:
                    self._retain_late(key, path, body, reason=str(exc.detail or "conflict"))
                    break
                if isinstance(exc, SlateHTTPError) and exc.status < 500 and exc.status != 429:
                    break
                if attempt < 2:
                    time.sleep(0.1 * (attempt + 1))
            else:
                with self._state_lock:
                    record = self._records.get(key, {})
                    # A resend can cross a new grant for the card: the record is that run's then.
                    if record.get("run_id") == body.get("run_id"):
                        for spent in ("stop", "cut_offs"):  # this run ended: they were about it
                            record.pop(spent, None)
                        self._record(key, state="delivered")
                outcome = body.get("outcome", "release")
                self.log(f"{key} {outcome} (delivered)")
                return outcome
        return "delivery_failed"

    def _refused_as_failed(
        self, key: str, body: dict[str, Any], detail: Any
    ) -> dict[str, Any] | None:
        """The `failed` finish for a task result Slate refused as malformed: the same run proof,
        Slate's reason first (the badge shows it), then what the agent said, so its words are
        kept on the card's history and the card is retried instead of waiting for the lease to
        run out. A chat or doc turn has no `failed`: its refused reply is sent once more as
        `release`, which posts nothing and ends the turn. None for a reconcile, or a result
        that is `failed` or `release` already (nothing simpler is left to send)."""
        if "outcome" not in body or body["outcome"] in ("failed", "release"):
            return None
        why = detail if isinstance(detail, str) else json.dumps(detail, default=str)
        ref = turn_ref(key)
        if ref is not None:
            out = {"run_id": body.get("run_id"), **ref[1]}  # the proof only, nothing it said
            note = f"Slate refused this turn's reply ({body['outcome']}): {_tail(why, 300)}"
            return {**out, "outcome": "release", "note": note[:NOTE_MAX]}
        asked = str(body.get("question") or "").strip()
        if isinstance(body.get("questions"), list):
            asked = "\n".join(
                str(q.get("question") or "").strip()
                for q in body["questions"]
                if isinstance(q, dict)
            )
        said = [
            f"{label}: {text}"
            for label, text in (
                ("It asked", asked),
                ("It said", str(body.get("reply") or body.get("note") or "").strip()),
            )
            if text
        ]
        note = "\n\n".join(
            [f"Slate refused this run's ending ({body['outcome']}): {_tail(why, 300)}", *said]
        )
        out: dict[str, Any] = {"outcome": "failed", "note": note[:NOTE_MAX]}
        for keep in ("run_id", "thread", "url"):
            if body.get(keep) is not None:
                out[keep] = body[keep]
        return out

    def retry_delivery(self, key: str) -> str:
        """Retry a saved result without executing again, including after restart."""
        row = self._records.get(key) or {}
        if row.get("state") != "delivery_failed":
            raise ValueError("no pending terminal delivery")
        return self._deliver(key, row["path"], row["result"])

    def retry_due(self, now: float | None = None) -> list[str]:
        """Resend every undelivered result whose retry is due (the live loop calls this each
        second): the first `RETRY_FIRST` seconds after it is seen, then backing off to
        `RETRY_MAX`. The body is identical and the server's receipt makes a resend of a result
        it already has harmless. Returns the keys tried."""
        now = time.monotonic() if now is None else now
        with self._state_lock:
            failed = [
                k
                for k, r in self._records.items()
                if r.get("state") == "delivery_failed" and k not in self._claimed
            ]
            for k in list(self._retry):
                if k not in failed:
                    del self._retry[k]
            for k in failed:
                self._retry.setdefault(k, (now + RETRY_FIRST, RETRY_FIRST))
            due = [k for k in failed if self._retry[k][0] <= now]
        tried = []
        for key in due:
            if self.stopping.is_set():
                break
            tried.append(key)
            try:
                outcome = self.retry_delivery(key)
            except ValueError:  # delivered or replaced meanwhile
                continue
            with self._state_lock:
                if outcome == "delivery_failed":
                    wait = min(self._retry.get(key, (0, RETRY_FIRST))[1] * 2, RETRY_MAX)
                    self._retry[key] = (now + wait, wait)
                else:
                    self._retry.pop(key, None)
        return tried

    def settle_released(self) -> list[str]:
        """Forget every task, chat or doc turn record whose attempt the server no longer holds.
        While the server still holds the attempt (live, or quarantined and waiting for `reconcile`
        or a person's Clear), the local record is kept for its run proof. Once `GET /work/attempts`
        no longer lists that attempt for this account, the attempt is settled; any undelivered
        valid result is retained for review before forgetting the record so drain completes."""

        def stale() -> dict[str, dict[str, Any]]:
            return {
                k: dict(r)
                for k, r in self._records.items()
                if r.get("state") in ("reconciliation_required", "delivery_failed")
                and k not in self._claimed
                and k not in self.running
            }

        with self._state_lock:
            before = stale()
        if not before:
            return []
        held_digests: dict[str, set[str | None]] = {}
        used_attempts = False
        if not self._no_attempts:
            try:
                rows = self.call("GET", "/work/attempts") or []
                used_attempts = True
                for row in rows:
                    k = row.get("key")
                    if k:
                        held_digests.setdefault(k, set()).add(row.get("run_digest"))
            except SlateHTTPError as exc:
                if _is_unsupported_endpoint(exc):
                    self._no_attempts = True
                else:
                    raise
        if not used_attempts:
            for row in self.call("GET", "/work") or []:
                k = row.get("item_id")
                if k:
                    held_digests.setdefault(k, set()).add(None)
        gone: list[str] = []
        to_retain: list[tuple[str, dict[str, Any]]] = []
        with self._state_lock:
            for key, rec in stale().items():
                proof = rec.get("run_id")
                if not used_attempts and turn_ref(key) is not None:
                    continue
                if key not in before or before[key].get("run_id") != proof:
                    continue
                digests = held_digests.get(key)
                proof_digest = _digest_proof(proof) if isinstance(proof, str) and proof else None
                if digests is not None and (None in digests or proof_digest in digests):
                    continue
                if rec.get("state") == "delivery_failed":
                    to_retain.append((key, rec))
                del self._records[key]
                self._retry.pop(key, None)
                gone.append(key)
            if gone:
                self._save_state()
        for key, rec in to_retain:
            self._retain_late(key, rec.get("path"), rec.get("result"), reason="settled_remotely")
        for key in gone:
            self.log(f"{key}: the server no longer holds that attempt; record forgotten")
        return gone

    def settle_cut_off(self) -> list[str]:
        """Give back the task runs that were cut off, once the command proves they are over, and
        take those cards again. Without proof the server keeps the card held, as before."""
        with self._state_lock:
            held = {
                k: dict(r)
                for k, r in self._records.items()
                if r.get("state") == "reconciliation_required"
                and turn_ref(k) is None  # a new mention settles a chat or doc turn by itself
                and not r.get("stop")
                and r.get("cut_offs", 0) < CUT_OFF_MAX
                and k not in self._claimed
                and k not in self.running
            }
        settled: list[str] = []
        for key, rec in held.items():
            if rec.get("remote_state") == "not_started":
                evidence = "The runner stopped before this run's command was started"
            else:
                out = self._call_hook("settle", key, {"kind": "settle", "item_id": key}) or ""
                said = next((o for o in map(_json_object, reversed(out.splitlines())) if o), {})
                evidence = str(said.get("evidence") or "").strip()
                if said.get("settled") is not True or not evidence:
                    continue
            body = {"run_id": rec["run_id"], "state": "stopped", "evidence": evidence[:2000]}
            try:
                self.call("POST", f"/work/{key}/reconcile", body)
            except SlateHTTPError as exc:
                self.log(f"giving back the cut-off run on {key} failed: {exc}")
                continue
            self._record(
                key,
                state="delivered",
                remote_state="terminal",
                cut_offs=rec.get("cut_offs", 0) + 1,
            )
            self.log(f"{key}: cut-off run is over ({evidence}); taking the card again")
            settled.append(key)
        return settled

    def _result(
        self,
        task: dict[str, Any],
        code: int,
        result: dict[str, Any] | None,
        out: str,
        err: str,
    ) -> dict[str, Any]:
        if task.get("chat") or task.get("doc"):
            return self._chat_result(code, result, out, err)
        if result is not None and code == 0:
            body = {k: result[k] for k in RESULT_KEYS if result.get(k) is not None}
            if body.get("outcome") not in OUTCOMES:
                body = {"outcome": "failed", "note": f"Unknown outcome in result: {result}"}
        elif code == 0:
            body = {
                "outcome": "failed",
                "note": "Command exited without an explicit terminal result",
            }
        else:
            note = _tail(err) or _tail(out) or f"exited with code {code}"
            body = {"outcome": "failed", "note": f"Run failed (exit {code}): {note}"}
        if body.get("note"):
            body["note"] = _tail(str(body["note"]), NOTE_MAX)
        else:
            body.pop("note", None)
        if body.get("reply"):
            text = str(body["reply"]).strip()
            body["reply"] = text if len(text) <= REPLY_MAX else text[: REPLY_MAX - 1] + "…"
        else:
            body.pop("reply", None)
        if not isinstance(body.get("thread"), dict):
            body.pop("thread", None)
        raw = body.get("status")
        standing = raw.strip()[:140] if isinstance(raw, str) else ""
        if standing and body.get("outcome") != "ask":
            body["status"] = standing
        else:
            body.pop("status", None)
        return fit_ask(body)

    def _chat_result(
        self, code: int, result: dict[str, Any] | None, out: str, err: str
    ) -> dict[str, Any]:
        """The `/work/chat/finish` (and `/work/doc/finish`) body: `done` with the result line's
        `reply` (posted in the channel or on the page), else `release` with a note for the
        history. A run without a result line, or
        one that failed, posts nothing: a shared chat never gets a stray stdout tail."""
        body: dict[str, Any]
        if result is not None and code == 0:
            outcome = result.get("outcome")
            reply = str(result.get("reply") or "").strip()
            note = result.get("note")
            if outcome == "done" and reply:
                body = {"outcome": "done"}
                if reply:
                    body["reply"] = (
                        reply if len(reply) <= REPLY_MAX else reply[: REPLY_MAX - 1] + "…"
                    )
                elif note:
                    body["note"] = note
            elif outcome in ("blocked", "release"):
                body = {"outcome": "release", "note": reply or note or f"The agent said {outcome}"}
            else:
                body = {"outcome": "release", "note": f"Unknown outcome in result: {result}"}
        elif code == 0:
            body = {
                "outcome": "release",
                "note": "Command exited without an explicit terminal reply",
            }
        else:
            note = _tail(err) or _tail(out) or f"exited with code {code}"
            body = {"outcome": "release", "note": f"Run failed (exit {code}): {note}"}
        if body.get("note"):
            body["note"] = _tail(str(body["note"]), NOTE_MAX)
        else:
            body.pop("note", None)
        return body

    # --- the loop ---------------------------------------------------------------------------

    def once(self, item_id: str | None = None) -> int:
        task = self.take(item_id)
        if task is None:
            self.log("nothing free")
            return 2
        outcome = self.run(task)
        return (
            0
            if outcome in ("done", "review", "later")
            else (3 if outcome in ("delivery_failed", "reconciliation_required") else 1)
        )

    def _work(self, item_id: str | None) -> None:
        """Take and run tasks until none is free: the hinted one first, then any others."""
        try:
            while not self.stopping.is_set():
                with self._state_lock:
                    if item_id is None and self.pending:
                        item_id = self.pending.popleft()
                task = self.take(item_id)
                if task is None:
                    if item_id is None:
                        return
                    item_id = None
                    continue
                self.run(task)
                item_id = None
        except (SlateHTTPError, httpx.HTTPError) as e:
            self.log(f"work loop error: {e}")
        finally:
            with self._state_lock:
                self._workers -= 1
                # A hint can arrive while an empty take is returning. Retire and hand it
                # off atomically with dispatch, including when this worker hit an error.
                if self.pending and not self.stopping.is_set():
                    self._start_worker(self.pending.popleft())
                self._state_lock.notify_all()

    def _start_worker(self, item_id: str | None) -> None:
        # Caller holds _state_lock, so shutdown cannot miss a worker about to start.
        self._workers += 1
        threading.Thread(target=self._work, args=(item_id,), daemon=True).start()

    def dispatch(self, item_id: str | None) -> None:
        """Answer a hint: start a worker if there is room, else remember the task."""
        with self._state_lock:
            if self.stopping.is_set() or item_id in self._claimed or item_id in self.running:
                return
            if self._workers >= self.parallel:
                if item_id not in self.pending:
                    self.pending.append(item_id)
                return
            self._start_worker(item_id)

    def _command_argv(self) -> list[str]:
        parts = shlex.split(self.command, posix=os.name != "nt")
        if os.name == "nt":
            return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] == '"' else p for p in parts]
        return parts

    def _declares(self, hook: str) -> bool:
        with self._caps_lock:
            if self._caps is not None:
                return self._caps.get(hook) is True
            self._caps = {}
            base = os.environ if self.env is None else self.env
            env = {k: v for k, v in base.items() if not k.upper().startswith("SLATE_TOKEN")}
            try:
                argv = self._command_argv()
                if not argv:
                    return False
                proc = subprocess.run(
                    [*argv, "--capabilities"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    cwd=self.cwd,
                    timeout=15,
                )
                caps = json.loads(proc.stdout) if proc.returncode == 0 else None
                self._caps = caps if isinstance(caps, dict) else {}
            except subprocess.TimeoutExpired:
                self._caps = None  # a machine still starting up: ask again next time
                return False
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            return self._caps.get(hook) is True

    def _queue_closed(self, item_id: str, data: dict[str, Any]) -> None:
        """Tell the command about closed cards one at a time: one bulk close names hundreds."""
        with self._state_lock:
            self._closed_cards.pop(item_id, None)
            self._closed_cards[item_id] = data
            if len(self._closed_cards) > CLOSED_MAX:
                dropped = next(iter(self._closed_cards))
                del self._closed_cards[dropped]
                self.log(f"too many cards closed at once: on_close skipped for {dropped}")
            if self._closing:
                return
            self._closing = True
        threading.Thread(target=self._tell_closed, daemon=True).start()

    def _tell_closed(self) -> None:
        while True:
            with self._state_lock:
                if not self._closed_cards or self.stopping.is_set():
                    self._closing = False
                    return
                item_id = next(iter(self._closed_cards))
                data = self._closed_cards.pop(item_id)
            self._notify_closed(item_id, data)

    def _notify_closed(self, item_id: str, data: dict[str, Any]) -> None:
        payload = {
            "kind": "item_closed",
            "item_id": item_id,
            "type": data.get("type"),
            "thread": data.get("thread"),
        }
        self._call_hook("on_close", item_id, payload)

    def _call_hook(self, hook: str, item_id: str, payload: dict[str, Any]) -> str | None:
        """Run the command once for a hook it declares, with no work taken: `payload` on stdin.
        Its stdout, or None when it does not declare the hook or the call failed."""
        if not _SAFE_ID.fullmatch(item_id) or not self._declares(hook):
            return None
        base = os.environ if self.env is None else self.env
        env = {
            **{k: v for k, v in base.items() if not k.upper().startswith("SLATE_TOKEN")},
            "SLATE_URL": self.url,
            "SLATE_TOKEN": self.token,
            "SLATE_ITEM_ID": item_id,
            "SLATE_EVENT": "closed" if hook == "on_close" else hook,
        }
        try:
            proc = subprocess.run(
                self._command_argv(),
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                cwd=self.cwd,
                timeout=30,
            )
            if proc.returncode == 0:
                return proc.stdout
            tail = _tail(proc.stderr or proc.stdout)
            self.log(f"{hook} for {item_id} exited {proc.returncode}: {tail}")
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            self.log(f"{hook} for {item_id} failed: {e}")
        return None

    def on_message(self, msg: dict[str, Any]) -> None:
        if msg.get("event") == "ready":
            data = msg.get("data") or {}
            if data.get("reset") and self.state_path is not None:
                with self._state_lock:
                    self._cursor = data.get("cursor") or None
                    self._save_state()
            # The live subscription is established. Refill after this boundary so work
            # between the initial sweep and subscribing cannot disappear without a cursor.
            for _ in range(self.parallel):
                self.dispatch(None)
        if msg.get("event") in ("ready", "heartbeat"):
            # Everything up to here was delivered, whether or not any of it concerned this agent.
            # Kept, or a quiet agent would replay weeks of other people's events at each start.
            self.save_cursor((msg.get("data") or {}).get("cursor"))
            return
        if msg.get("event") == "work":
            data = msg.get("data") or {}
            key = data.get("item_id")
            if not key and data.get("channel"):
                # A chat mention: the turn is keyed by channel and thread. A `queued` hint names
                # a turn already running here, and dispatch leaves it alone (no second run).
                key = chat_key(data["channel"], data.get("thread_id"))
            if not key and data.get("doc_id"):
                key = doc_key(data["doc_id"], data.get("thread_id"))
            if key and key not in self.running:
                self.dispatch(key)
        if msg.get("event") == "control":
            # A new message or Stop for a task running here: its loop heartbeats now and reads
            # the news from the answer (the stream is only the doorbell).
            control = self._control.get((msg.get("data") or {}).get("item_id"))
            if control is not None:
                control["kick"].set()
        if msg.get("event") == "closed":
            data = msg.get("data") or {}
            item_id = data.get("item_id")
            thread = data.get("thread")
            if (
                isinstance(item_id, str)
                and isinstance(thread, dict)
                and thread.get("ref")
                and not self.stopping.is_set()
            ):
                self._queue_closed(item_id, data)
        self.save_cursor(msg.get("id"))

    def stream(self) -> Any:
        """The agent stream as `{event, id, data}` dicts (SSE, parsed by hand)."""
        params: dict[str, str] = {"controls": "true", "slots": str(self.parallel)}
        if c := self.cursor():
            params["since"] = c
        headers = {**self.headers, "Accept": "text/event-stream"}
        with self.http.stream(
            "GET",
            self.api + "/checkin/stream",
            params=params,
            headers=headers,
            timeout=httpx.Timeout(30.0, read=STREAM_READ_TIMEOUT),
        ) as r:
            if r.status_code >= 400:
                r.read()
                raise SlateHTTPError(r.status_code, r.text)
            fields: dict[str, str] = {}
            for line in r.iter_lines():
                if self.stopping.is_set():
                    return
                if line.strip() == ": ready":
                    yield {"event": "ready", "data": {}}
                if line and not line.startswith(":"):
                    key, _, value = line.partition(":")
                    fields[key] = fields.get(key, "") + value.removeprefix(" ")
                elif not line and "data" in fields:
                    yield {
                        "event": fields.get("event", "message"),
                        "id": fields.get("id"),
                        "data": json.loads(fields["data"]),
                    }
                    fields = {}

    def forever(self) -> None:
        def monitor_drain():
            settle_at = 0.0
            while not self.stopping.wait(1):
                self.drain_status()
                if time.monotonic() >= settle_at:
                    settle_at = time.monotonic() + SETTLE_EVERY
                    try:
                        self.settle_released()
                        for key in self.settle_cut_off():
                            self.dispatch(key)
                    except (SlateHTTPError, httpx.HTTPError) as e:
                        self.log(f"settled-attempt check failed: {e}")
                try:
                    if self.retry_due() and not self._closed():
                        self.dispatch(None)  # a delivered result may free the next task
                except Exception as e:  # noqa: BLE001 - a retry must never stop the loop
                    self.log(f"delivery retry failed: {e}")

        threading.Thread(target=monitor_drain, daemon=True).start()
        for _ in range(self.parallel):
            self.dispatch(None)  # fill every slot with already-due work
        backoff = 1.0
        while not self.stopping.is_set():
            try:
                for msg in self.stream():
                    backoff = 1.0
                    self.on_message(msg)
            except (SlateHTTPError, httpx.HTTPError, ValueError) as e:
                if isinstance(e, SlateHTTPError) and e.status in (401, 403):
                    self.log(f"stream refused: {e}; check the token")
                    raise
                if isinstance(e, SlateHTTPError) and e.status == 426:
                    self.log(f"OUT OF DATE: {e.detail}")
                    raise  # the supervisor retries every 5 minutes, after an update
                self.log(f"stream dropped: {e}; reconnecting in {backoff:.0f}s")
            if self.stopping.wait(backoff):
                break
            backoff = min(backoff * 2, 60)
            for _ in range(self.parallel):
                self.dispatch(None)  # catch up every slot after reconnecting

    def _leave_for_resume(self, item_id: str) -> None:
        # Never mutate on interruption: idle can erase a replacement holder's lease,
        # and finish(release) unassigns. Its command was never launched, so the next start gives
        # the attempt back and takes the card again.
        self._record(item_id, state="reconciliation_required", remote_state="not_started")
        self.log(f"stopped before {item_id} was started; the next start takes it again")

    def stop(self) -> None:
        """Give commands STOP_GRACE seconds, then stop them without mutating interrupted tasks."""
        with self._state_lock:
            self.stopping.set()
            self.pending.clear()
        # A take that was already on the wire must settle before shutdown can finish.
        # Its worker will observe stopping before spawning and leave the lease intact.
        with self._take_lock:
            pass
        deadline = time.monotonic() + STOP_GRACE
        with self._state_lock:
            while self.running and time.monotonic() < deadline:
                self._state_lock.wait(timeout=max(0, deadline - time.monotonic()))
            stopped = {
                item_id: proc for item_id, proc in self.running.items() if proc.poll() is None
            }
            self._interrupted.update(stopped)
        for proc in stopped.values():
            self._stop_local(proc)
        with self._state_lock:
            self._state_lock.wait_for(lambda: self._workers == 0 and self._runs == 0)
            unfinished = self._claimed | stopped.keys()
        # Workers have settled and output is fenced. Do not alter any server-side lease.
        for item_id in unfinished:
            self._leave_for_resume(item_id)
        with self._state_lock:
            for item_id in unfinished:
                self.running.pop(item_id, None)
                self._claimed.discard(item_id)
            self._interrupted.clear()


# --- many agents, one process ---------------------------------------------------------------

_VAR = re.compile(r"\$\{(\w+)\}")


def read_env_file(path: Path) -> dict[str, str]:
    """`KEY=VALUE` lines (a `.env`): blank lines and `#` comments skipped, quotes trimmed."""
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip().removeprefix("export ").strip()] = value.strip().strip("\"'")
    return out


def _expand(value: str, env: dict[str, str]) -> str:
    return _VAR.sub(lambda m: env.get(m.group(1), ""), value)


def base_env(source: dict[str, str] | None = None) -> dict[str, str]:
    """The basic variables of `source` (default: this process's environment) a command needs to
    run at all (`BASE_ENV`)."""
    source = os.environ if source is None else source
    return {
        k: v
        for k, v in source.items()
        if k.upper() in BASE_ENV or k.upper().startswith(BASE_ENV_PREFIXES)
    }


def write_private(path: Path, text: str) -> None:
    """Replace `path` with a file only its owner can read, at no moment readable by others."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with open(
        os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    ) as f:
        f.write(text)
    swap(tmp, path)


def check_command(command: str) -> str:
    """Refuse an exec line that expands card text into the shell's command line."""
    if _CARD_TEXT.search(command):
        raise ValueError(
            "exec must not expand SLATE_ITEM_TITLE: card text is on stdin, never in the command "
            "line (a title could carry shell syntax)"
        )
    return command


def load_config(path: str | Path) -> list[dict[str, Any]]:
    """Read a runner config (TOML; docs/agents/runner.md) into one dict per agent: `name`,
    `url`, `token`, `command`, `env` (the command's whole environment), `parallel`, `lease`,
    `state` and `cwd`. Relative paths are relative to the config file. `${VAR}` in `exec`,
    `env` values and `url`, and `token_env`, are filled from this process's environment, then
    the top-level `env_file`, then the agent's own `env_file`, then the agent's `env` table.

    `cwd` is where the command starts (default: the config file's folder, which `exec` may name
    its script relative to). `SLATE_WORK_DIR` names a folder of the agent's own, `<name>-work`
    beside its state file: an agent runtime started there does not have every agent's token files
    around it, and the bundled command-line adapters start theirs there.

    The command's environment is narrower: `base_env()`, the agent's own `env_file` and its
    `env` table. The top-level `env_file` and the rest of this process's environment never
    reach a command, and every agent's token is dropped from every other agent's environment,
    by name (`token_env`, any `SLATE_TOKEN*`) and by value, wherever it was put."""
    import tomllib

    path = Path(path).expanduser().resolve()
    here = path.parent
    cfg = tomllib.loads(path.read_text(encoding="utf-8"))

    def rel(p: str) -> Path:
        q = Path(p).expanduser()
        return q if q.is_absolute() else here / q

    agents = cfg.get("agent") or []
    if not agents:
        raise ValueError(f"{path}: no [[agent]] entries")
    shared = dict(os.environ)
    if cfg.get("env_file"):
        shared.update(read_env_file(rel(cfg["env_file"])))
    out = []
    names: set[str] = set()
    for a in agents:
        name = a.get("name")
        if not name or name in names:
            raise ValueError(f"{path}: every [[agent]] needs a unique name (got {name!r})")
        names.add(name)
        own = read_env_file(rel(a["env_file"])) if a.get("env_file") else {}
        lookup = {**shared, **own}
        env = {**base_env(), **own}
        for k, v in (a.get("env") or {}).items():
            env[k] = lookup[k] = _expand(str(v), lookup)
        if a.get("token_file"):
            token = rel(a["token_file"]).read_text(encoding="utf-8").strip()
        else:
            token = lookup.get(a.get("token_env") or "SLATE_TOKEN", "")
        if not token:
            raise ValueError(f"{path}: no token for {name} (set token_env or token_file)")
        url = _expand(str(a.get("url") or cfg.get("url") or ""), lookup)
        command = a.get("exec") or cfg.get("exec")
        if not url or not command:
            raise ValueError(f"{path}: {name} needs url and exec")
        try:
            check_command(str(command))
        except ValueError as e:
            raise ValueError(f"{path}: {name}: {e}") from None
        state_dir = rel(cfg.get("state_dir") or ".")
        work_dir = state_dir / f"{name}-work"
        work_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        env.setdefault("SLATE_WORK_DIR", str(work_dir))
        out.append(
            {
                "name": name,
                "url": url,
                "token": token,
                "command": _expand(str(command), lookup),
                "env": env,
                "token_env": a.get("token_env") or "SLATE_TOKEN",
                "parallel": int(a.get("parallel") or cfg.get("parallel") or 1),
                "lease": int(a.get("lease") or cfg.get("lease") or 900),
                "state": rel(a["state"]) if a.get("state") else state_dir / f"{name}-state.json",
                "cwd": rel(a["cwd"]) if a.get("cwd") else here,
            }
        )
    # No agent's token reaches a command: by its variable's name, or by value under any name.
    token_names = {a.pop("token_env").upper() for a in out}
    tokens = {a["token"] for a in out}
    for a in out:
        a["env"] = {
            k: v
            for k, v in a["env"].items()
            if k.upper() not in token_names
            and not k.upper().startswith("SLATE_TOKEN")
            and v not in tokens
        }
    return out


def serve(agents: list[dict[str, Any]], stop: threading.Event | None = None) -> None:
    """Run every agent's stream in this one process until `stop` is set (or Ctrl-C / SIGTERM),
    then stop them all. An agent whose token is refused is retried every 5 minutes; the others
    keep going."""
    stop = stop or threading.Event()

    def logger(name: str) -> Any:
        return lambda msg: print(f"slate-runner[{name}]: {msg}", file=sys.stderr, flush=True)

    runners = [
        Runner(
            a["url"],
            a["token"],
            a["command"],
            parallel=a["parallel"],
            lease=a["lease"],
            state_path=a["state"],
            log=logger(a["name"]),
            env=a["env"],
            cwd=a["cwd"],
        )
        for a in agents
    ]

    def keep(r: Runner) -> None:
        while not r.stopping.is_set():
            try:
                r.forever()
            except Exception as e:  # noqa: BLE001 - one agent's trouble must not stop the rest
                r.log(f"stopped: {e}; trying again in 5 minutes")
                if r.stopping.wait(300):
                    return

    threads = [threading.Thread(target=keep, args=(r,), daemon=True) for r in runners]
    for r, t in zip(runners, threads, strict=True):
        r.log("serving")  # never the command: ${VAR} in it may be a secret, filled in by now
        t.start()
    try:
        while not stop.wait(1):
            pass
    except KeyboardInterrupt:
        pass
    stoppers = [threading.Thread(target=r.stop) for r in runners]
    for t in stoppers:
        t.start()
    for t in stoppers:
        t.join()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Run agents' Slate tasks with a command.")
    p.add_argument("--config", help="serve every agent in this TOML file (docs/agents/runner.md)")
    p.add_argument("--url", help="Slate's address, e.g. https://slate.example.com")
    p.add_argument("--token-env", default="SLATE_TOKEN", help="env var holding the token")
    p.add_argument("--exec", dest="command", help="command run once per task")
    p.add_argument("--parallel", type=int, default=1, help="tasks at once (default 1)")
    p.add_argument("--lease", type=int, default=900, help="lease seconds (default 900)")
    p.add_argument("--state", default="~/.slate-runner.json", help="where the cursor is kept")
    p.add_argument("--once", action="store_true", help="run one task and exit")
    p.add_argument("--item", help="with --once: this task")
    p.add_argument(
        "--retry-delivery",
        metavar="KEY",
        help="resend the saved, undelivered result for KEY (a task id, chat:... or doc:...) "
        "from --state, without running the command again; exit 0 delivered, 2 nothing saved "
        "for KEY, 3 still undelivered",
    )
    args = p.parse_args(argv)
    if args.config:
        try:
            agents = load_config(args.config)
        except (OSError, ValueError) as e:
            print(f"slate-runner: {e}", file=sys.stderr)
            return 3
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        serve(agents, stop)
        return 0
    if not args.url or not (args.command or args.retry_delivery):
        p.error("--url and --exec are required (or use --config)")
    try:
        check_command(args.command or "")
    except ValueError as e:
        print(f"slate-runner: {e}", file=sys.stderr)
        return 3
    token = os.environ.get(args.token_env)
    if not token:
        print(f"slate-runner: set {args.token_env} to the agent's token", file=sys.stderr)
        return 3
    runner = Runner(
        args.url,
        token,
        args.command or "",
        parallel=args.parallel,
        lease=args.lease,
        state_path=args.state,
    )
    try:
        if args.retry_delivery:
            try:
                outcome = runner.retry_delivery(args.retry_delivery)
            except ValueError:
                print(f"slate-runner: no undelivered result for {args.retry_delivery}")
                return 2
            return 3 if outcome == "delivery_failed" else 0
        if args.once:
            return runner.once(args.item)

        def on_signal(*_: Any) -> None:
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, on_signal)
        try:
            runner.forever()
        except KeyboardInterrupt:
            runner.log("stopping")
            runner.stop()
        return 0
    except (SlateHTTPError, httpx.HTTPError) as e:
        print(f"slate-runner: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
