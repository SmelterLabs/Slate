"""A one-file Python client for Slate. Copy it next to your agent; it needs only `httpx`.

    from slate_client import Slate, Conflict

    slate = Slate("https://slate.example.com", token, session_ref="nightly-42")
    task = slate.next(wait=30, kinds=["task"])
    while task["item"]:
        item = task["item"]
        # do the work; call slate.heartbeat(item["id"], run_id=task["lease"]["run_id"]) if long
        ...
        slate.finish(item["id"], "done", note="Shipped: https://...",
                     run_id=task["lease"]["run_id"])
        task = slate.next(wait=30, kinds=["task"])

Or let it run the loop: `slate.work_forever(handle)` (see its docstring). React instead of
polling with `slate.agent_stream()`: news that concerns you and hints that work is free.

What it does for you:

- One keep-alive HTTP/1.1 connection, gzip, a 30 s timeout.
- `X-Slate-Session-Ref` on every request when `session_ref` is set.
- ETags: every GET remembers its `ETag` and sends `If-None-Match`; a `304` returns the
  remembered body, so polling an unchanged board costs one tiny round trip and no rate limit.
- The check-in cursor: `checkin()` keeps `next_since` and sends it next time, and follows
  `has_more` so one call returns all pending news.
- `429`: waits `Retry-After` seconds and retries (up to `max_retries`), then raises.
- Errors as exceptions: `NotFound`, `Conflict`, `Forbidden`, `Unauthorized`, `Invalid`,
  `RateLimited`, all `SlateError` with `.status` and `.detail`.

Docs: docs/agents/quickstart.md in the Slate repo. Tested in tests/test_clients.py.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal, TypedDict

import httpx

__all__ = [
    "ChatLease",
    "ChatTurn",
    "ChatWork",
    "Checkin",
    "Conflict",
    "DocMention",
    "DocTurn",
    "DocWork",
    "EmptyWork",
    "Forbidden",
    "Invalid",
    "Lease",
    "NotFound",
    "RateLimited",
    "Slate",
    "SlateError",
    "TaskWork",
    "Unauthorized",
    "WorkKind",
    "WorkPayload",
]

WorkKind = Literal["task", "chat", "doc"]
NextWhy = Literal["assigned", "waiting_on_you", "asked", "pool", "mentioned"]


class Lease(TypedDict, total=False):
    run_id: str | None
    item_id: str
    account_id: str
    claimed_at: str
    until: str
    state: Literal["working", "expired"]


class ChatLease(TypedDict):
    run_id: str | None
    account_id: str
    claimed_at: str | None
    until: str | None


class ChatTurn(TypedDict):
    channel: str
    channel_name: str
    thread_id: str | None
    message_id: str
    since_id: str
    message: dict[str, Any]
    messages: list[dict[str, Any]]
    lease: ChatLease


class DocMention(TypedDict):
    excerpt: str
    by_id: str
    by_handle: str | None
    by_kind: str | None
    comment: dict[str, Any] | None


class DocTurn(TypedDict):
    doc_id: str
    title: str
    kind: str
    path: list[dict[str, Any]]
    thread_id: str | None
    comment_id: str | None
    mention: DocMention
    section_md: str
    body_chars: int
    comments: list[dict[str, Any]]
    may: dict[str, bool]
    lease: ChatLease


class _WorkBase(TypedDict, total=False):
    resumed: bool
    why: NextWhy | None
    context: list[dict[str, Any]]
    asks: list[dict[str, Any]]
    reply: dict[str, Any] | None
    thread: dict[str, Any] | None
    remaining: int


class TaskWork(_WorkBase):
    kind: Literal["task"]
    item: dict[str, Any]
    lease: Lease
    brief: str | None
    chat: None
    doc: None


class ChatWork(_WorkBase):
    kind: Literal["chat"]
    item: None
    lease: None
    brief: None
    chat: ChatTurn
    doc: None


class DocWork(_WorkBase):
    kind: Literal["doc"]
    item: None
    lease: None
    brief: None
    chat: None
    doc: DocTurn


class EmptyWork(_WorkBase):
    kind: None
    item: None
    lease: None
    brief: None
    chat: None
    doc: None


WorkPayload = TaskWork | ChatWork | DocWork | EmptyWork


# The server pings every live stream every 15 s. A stream that hears nothing (not even a ping)
# for this long is a dead connection that never closed (a sleeping host, a dropped tunnel), so it
# is abandoned and reconnected instead of waiting forever.
STREAM_READ_TIMEOUT = 60.0
_STREAM_TIMEOUT = httpx.Timeout(30.0, read=STREAM_READ_TIMEOUT)


class SlateError(Exception):
    def __init__(self, status: int, detail: Any, failed_op: int | None = None) -> None:
        self.status = status
        self.detail = detail
        self.failed_op = failed_op
        super().__init__(f"{status}: {detail}")


class Unauthorized(SlateError):
    """401: no token, or it is invalid or revoked."""


class Forbidden(SlateError):
    """403: the token's scope is too low."""


class NotFound(SlateError):
    """404."""


class Conflict(SlateError):
    """409: e.g. a claim another account holds."""


class Invalid(SlateError):
    """422: the request is invalid; `detail` says why."""


class RateLimited(SlateError):
    """429 after `max_retries` waits."""


_ERRORS = {401: Unauthorized, 403: Forbidden, 404: NotFound, 409: Conflict, 422: Invalid}


@dataclass
class Checkin:
    queue: list[dict[str, Any]] = field(default_factory=list)
    news: list[dict[str, Any]] = field(default_factory=list)
    next_since: str | None = None


class Slate:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        session_ref: str | None = None,
        client: httpx.Client | None = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        since: str | None = None,
    ) -> None:
        """`base_url` is the board's address (`https://host:port`), without `/api/v1`.
        `client` lets you pass your own httpx-compatible client (tests pass a TestClient).
        `since` resumes the check-in cursor from a previous run (`slate.since`)."""
        self.api = base_url.rstrip("/") + "/api/v1"
        self.headers = {"Authorization": f"Bearer {token}", "Accept-Encoding": "gzip"}
        if session_ref:
            self.headers["X-Slate-Session-Ref"] = session_ref
        self.http = client or httpx.Client(timeout=timeout)
        self.max_retries = max_retries
        self.since = since
        self.me_id: str | None = None
        self._etags: dict[str, tuple[str, Any]] = {}
        self.last_response: Any = None

    # --- transport ----------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        cache: bool = True,
    ) -> Any:
        """One call. Returns the decoded JSON (None for 204). GETs use the ETag cache."""
        url = self.api + path
        query = {k: _param(v) for k, v in (params or {}).items() if v is not None}
        key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted(query.items()))
        headers = dict(self.headers)
        cached = self._etags.get(key) if method == "GET" and cache else None
        if cached:
            headers["If-None-Match"] = cached[0]
        for attempt in range(self.max_retries + 1):
            r = self.http.request(method, url, params=query, json=json_body, headers=headers)
            self.last_response = r
            if r.status_code != 429:
                break
            if attempt == self.max_retries:
                raise RateLimited(429, _detail(r))
            time.sleep(float(r.headers.get("retry-after", "1")))
        if r.status_code == 304 and cached:
            return cached[1]
        if r.status_code >= 400:
            body = _json(r)
            detail = body.get("detail") if isinstance(body, dict) else r.text
            failed = body.get("failed_op") if isinstance(body, dict) else None
            raise _ERRORS.get(r.status_code, SlateError)(r.status_code, detail, failed)
        if r.status_code == 204 or not r.content:
            return None
        data = r.json()
        etag = r.headers.get("etag")
        if method == "GET" and cache and etag:
            self._etags[key] = (etag, data)
        return data

    def get(self, path: str, **params: Any) -> Any:
        return self.request("GET", path, params=params)

    def post(self, path: str, body: Any = None, **params: Any) -> Any:
        return self.request("POST", path, params=params, json_body=body)

    def patch(self, path: str, body: Any) -> Any:
        return self.request("PATCH", path, json_body=body)

    def delete(self, path: str) -> Any:
        return self.request("DELETE", path)

    # --- who and what -------------------------------------------------------------------

    def me(self) -> dict[str, Any]:
        me = self.get("/me")
        self.me_id = me["account"]["id"]
        return me

    def checkin(self, *, limit: int = 50) -> Checkin:
        """Your queue and all news since the last check-in; advances `self.since`."""
        out = Checkin()
        while True:
            page = self.get("/checkin", since=self.since, limit=limit)
            out.queue = page["queue"]
            out.news.extend(page["news"])
            if page.get("next_since"):
                self.since = page["next_since"]
            out.next_since = self.since
            if not page.get("has_more"):
                return out

    def agents(self) -> list[dict[str, Any]]:
        return self.get("/agents")

    # --- items --------------------------------------------------------------------------

    def items(self, **filters: Any) -> list[dict[str, Any]]:
        """`GET /items` with any filters: list_id, assignee, tag, status, q, fields=[...]..."""
        return self.get("/items", **filters)

    def item(self, item_id: str) -> dict[str, Any]:
        return self.get(f"/items/{item_id}")

    def create(self, list_id: str, title: str, **fields: Any) -> dict[str, Any]:
        """File ONE item (never children; pass parent_id for one subtask)."""
        return self.post("/items", {"list_id": list_id, "title": title, **fields})

    def update(self, item_id: str, **changes: Any) -> dict[str, Any]:
        """Change only these fields; None clears one."""
        return self.patch(f"/items/{item_id}", changes)

    def comment(self, item_id: str, body_md: str) -> dict[str, Any]:
        return self.post(f"/items/{item_id}/comments", {"body_md": body_md})

    # --- reports: the agent loop --------------------------------------------------------

    def report(
        self,
        item_id: str,
        state: str,
        note: str | None = None,
        status: str | None = None,
        **kw: Any,
    ) -> dict:
        """working | blocked | review | failed | done | idle. `status` is one line of where
        the card stands (1 to 140 characters). A working report does not change it. kw:
        progress, comment, complete, waiting_on, questions (or question and options),
        assign_me, claim."""
        body = {"state": state, **kw}
        if note is not None:
            body["note"] = note
        if status is not None:
            body["status"] = status
        return self.post(f"/items/{item_id}/report", body)

    def claim(self, item_id: str, note: str | None = None, **kw: Any) -> dict[str, Any]:
        """Take the item (and its assignment) unless another account holds it: `Conflict`."""
        return self.report(item_id, "working", note, claim=True, **kw)

    def progress(self, item_id: str, note: str, percent: int | None = None) -> dict:
        return self.report(item_id, "working", note, progress=percent)

    def block(self, item_id: str, note: str, waiting_on: str | None = None) -> dict:
        """Blocked on an agent (`waiting_on`, its handle) or on nobody. A person is asked,
        not waited on: use `ask`."""
        return self.report(item_id, "blocked", note, waiting_on=waiting_on)

    def ask(
        self,
        item_id: str,
        question: str,
        options: list[str] | None = None,
        *,
        waiting_on: str | None = None,
        note: str | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        """Ask a person one question (one line, with 2 to 4 `options` to pick from if you
        like): the card waits on them. `waiting_on` is their handle; left out, it is whoever
        asked you, else the owner. Several questions: `report(id, "blocked", questions=[...])`."""
        kw["question"] = question
        if options:
            kw["options"] = options
        if waiting_on:
            kw["waiting_on"] = waiting_on
        return self.report(item_id, "blocked", note, **kw)

    def review(
        self, item_id: str, note: str, status: str | None = None, **kw: Any
    ) -> dict[str, Any]:
        """Ready for review. `status` is the one line the reviewer reads: what to check, 1 to
        140 characters. Left out, the note's first line is used."""
        if status is None:
            status = (note.strip().splitlines() or [""])[0][:140]
        return self.report(item_id, "review", note, status or None, **kw)

    def done(self, item_id: str, note: str | None = None, **kw: Any) -> dict[str, Any]:
        """Clear your badge and move the item to its list's done status."""
        return self.report(item_id, "done", note, **kw)

    # --- the work loop: next, heartbeat, finish -----------------------------------------

    def next(self, *, wait: int = 0, **opts: Any) -> WorkPayload:
        """Take your next task, chat turn, or doc turn (`POST /work/next`):
        `{kind, item, lease, chat, doc, why, context, remaining}`; `kind` is
        `'task' | 'chat' | 'doc' | None`.
        opts: kinds, lease_seconds, pool, list_id, section_id, tag, item_id, channel,
        doc_id, thread_id, resume, note, context."""
        return self.post("/work/next", {"wait": wait, **opts})

    def chat_heartbeat(self, channel: str, *, thread_id: str | None = None, **kw: Any) -> ChatLease:
        """Renew a chat turn lease with its `run_id` proof."""
        body: dict[str, Any] = {"channel": channel, **kw}
        if thread_id is not None:
            body["thread_id"] = thread_id
        return self.post("/work/chat/heartbeat", body)

    def chat_finish(
        self,
        channel: str,
        outcome: str = "done",
        reply: str | None = None,
        *,
        thread_id: str | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        """Finish a chat turn (`done` with `reply`, or `release`)."""
        body: dict[str, Any] = {"channel": channel, "outcome": outcome, **kw}
        if reply is not None:
            body["reply"] = reply
        if thread_id is not None:
            body["thread_id"] = thread_id
        return self.post("/work/chat/finish", body)

    def doc_heartbeat(self, doc_id: str, *, thread_id: str | None = None, **kw: Any) -> ChatLease:
        """Renew a doc turn lease with its `run_id` proof."""
        body: dict[str, Any] = {"doc_id": doc_id, **kw}
        if thread_id is not None:
            body["thread_id"] = thread_id
        return self.post("/work/doc/heartbeat", body)

    def doc_finish(
        self,
        doc_id: str,
        outcome: str = "done",
        reply: str | None = None,
        *,
        thread_id: str | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        """Finish a doc turn (`done` with `reply`, or `release`)."""
        body: dict[str, Any] = {"doc_id": doc_id, "outcome": outcome, **kw}
        if reply is not None:
            body["reply"] = reply
        if thread_id is not None:
            body["thread_id"] = thread_id
        return self.post("/work/doc/finish", body)

    def heartbeat(self, item_id: str, **kw: Any) -> dict[str, Any]:
        """Keep holding the task; kw: lease_seconds, note, progress. `Conflict` = you lost it."""
        return self.post(f"/work/{item_id}/heartbeat", kw)

    def finish(
        self,
        item_id: str,
        outcome: str = "done",
        note: str | None = None,
        status: str | None = None,
        **kw: Any,
    ) -> dict[str, Any]:
        """Report back in one call: outcome done | review | later | ask | answered | failed |
        blocked | release. `status` is one line of where the card stands (1 to 140 characters).
        Review requires it and never takes questions. An ask takes one to four `questions`,
        or `question` and optional `options` for one, and uses their headline as its standing.
        Other options include hand_to, waiting_on, progress and reply.
        Returns `{item}`. Take more work with a separate `next()` call."""
        if "next" in kw:
            raise TypeError("finish does not take next; call next separately")
        body = {"outcome": outcome, **kw}
        if note is not None:
            body["note"] = note
        if status is not None:
            body["status"] = status
        return self.post(f"/work/{item_id}/finish", body)

    def held(self) -> list[dict[str, Any]]:
        """The tasks you hold now, with their leases."""
        return self.request("GET", "/work", cache=False)

    def attempts(self) -> list[dict[str, Any]]:
        """Every active or quarantined attempt you hold across tasks, chat turns and doc turns."""
        return self.request("GET", "/work/attempts", cache=False)

    # --- batch and events ---------------------------------------------------------------

    def batch(
        self, ops: list[dict[str, Any]], *, atomic: bool = True, views: str = "final"
    ) -> dict[str, Any]:
        """Up to 100 MCP-shaped ops in one round trip; `$ref.id` reuses an earlier result.
        Tasks in the results show the end of the batch (`views="each"`: as each op left them)."""
        return self.post("/batch", {"ops": ops, "atomic": atomic, "views": views})

    def events(self, since: str | None = None, **filters: Any) -> dict[str, Any]:
        return self.get("/events", since=since, **filters)

    def stream(self, since: str | None = None, **filters: Any) -> Iterator[dict[str, Any]]:
        """Live events from the SSE stream, replaying everything after `since` first.
        Reconnect by calling again with the last event's `id`. Requests `controls=true` and
        filters out `ready`/`heartbeat` control frames so callers receive only event payloads."""
        query = {
            k: _param(v)
            for k, v in {"controls": True, "since": since, **filters}.items()
            if v is not None
        }
        headers = {**self.headers, "Accept": "text/event-stream"}
        with self.http.stream(
            "GET",
            self.api + "/events/stream",
            params=query,
            headers=headers,
            timeout=_STREAM_TIMEOUT,
        ) as r:
            if r.status_code >= 400:
                r.read()
                raise _ERRORS.get(r.status_code, SlateError)(r.status_code, _detail(r))
            event_name: str | None = None
            data: list[str] = []
            for line in r.iter_lines():
                if line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data.append(line[5:].strip())
                elif not line:
                    if data and event_name not in ("ready", "heartbeat"):
                        yield json.loads("\n".join(data))
                    event_name = None
                    data = []

    def agent_stream(
        self, since: str | None = None, *, pool: bool = False
    ) -> Iterator[dict[str, Any]]:
        """Your check-in, live (`GET /checkin/stream`): yields
        `{"event": "news" | "work" | "control", "id": cursor, "data": {...}}`. `news` concerns
        you (with `why`); `work` means a task you could take with `next()` just became free;
        `control` carries live mid-run controls (steers, approvals, stop). Replays what you
        missed after `since`; reconnect by calling again with the last `id`."""
        query = {
            k: _param(v)
            for k, v in {"controls": True, "since": since, "pool": pool}.items()
            if v is not None
        }
        headers = {**self.headers, "Accept": "text/event-stream"}
        with self.http.stream(
            "GET",
            self.api + "/checkin/stream",
            params=query,
            headers=headers,
            timeout=_STREAM_TIMEOUT,
        ) as r:
            if r.status_code >= 400:
                r.read()
                raise _ERRORS.get(r.status_code, SlateError)(r.status_code, _detail(r))
            fields: dict[str, str] = {}
            for line in r.iter_lines():
                if line and not line.startswith(":"):
                    key, _, value = line.partition(":")
                    fields[key] = fields.get(key, "") + value.removeprefix(" ")
                elif not line and "data" in fields:
                    ev_name = fields.get("event", "message")
                    if ev_name not in ("ready", "heartbeat"):
                        yield {
                            "event": ev_name,
                            "id": fields.get("id"),
                            "data": json.loads(fields["data"]),
                        }
                    fields = {}

    # --- the whole loop -----------------------------------------------------------------

    def work_forever(
        self,
        handle: Callable[[dict[str, Any]], str | None],
        *,
        wait: int = 30,
        lease_seconds: int = 900,
        once: bool = False,
        on_message: Callable[[dict[str, Any]], None] | None = None,
        heartbeat_interval: float | None = None,
        **scope: Any,
    ) -> None:
        """The work loop: take a task, call `handle(task)`, report back, take the next one.

        `task` is what `next()` returns (`task["item"]`, `task["context"]`), augmented with
        `task["cancelled"]` (`threading.Event`), `task["stop"]` (set when someone presses Stop),
        `task["messages"]` (mid-run steering Asks delivered on heartbeats), and
        `task["mark_seen"](comment_id)`. `on_message`, when provided, is called for each newly
        delivered steering message and automatically marks it seen once the callback returns.
        When `stop` is requested and `handle` exits cleanly, the turn finishes `answered` (not
        `done`).
        """
        import secrets as _secrets

        opts = {"lease_seconds": lease_seconds, "kinds": ["task"], **scope}
        beat_every = heartbeat_interval if heartbeat_interval is not None else (lease_seconds / 3)

        def claim() -> dict[str, Any]:
            cid = _secrets.token_urlsafe(16)
            try:
                return self.next(wait=wait, claim_id=cid, **opts)
            except httpx.TransportError:
                return self.next(wait=wait, claim_id=cid, **opts)

        task = claim()
        while True:
            item = task.get("item")
            if not item:
                if once:
                    return
                task = claim()
                continue
            self._work_one(
                task,
                handle,
                lease_seconds=lease_seconds,
                beat_every=beat_every,
                on_message=on_message,
            )
            task = claim()

    def _work_one(
        self,
        task: dict[str, Any],
        handle: Callable[[dict[str, Any]], str | None],
        *,
        lease_seconds: int,
        beat_every: float,
        on_message: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        item = task["item"]
        proof = (task.get("lease") or {}).get("run_id")
        if not proof:
            raise SlateError(426, "server lacks execution fencing proof")
        stop, cancelled = threading.Event(), threading.Event()
        lost: list[Exception] = []
        messages: list[dict[str, Any]] = []
        delivered_ids: set[str] = set()
        seen_ids: list[str] = []
        unconfirmed_seen: list[str] = []
        state_lock = threading.Lock()
        stop_info: dict[str, Any] = {}

        def mark_seen(comment_id: str) -> None:
            if not comment_id:
                return
            with state_lock:
                if comment_id not in seen_ids:
                    seen_ids.append(comment_id)
                    unconfirmed_seen.append(comment_id)

        # Cooperative cancellation: a Python callback cannot be forcibly stopped safely.
        # Handlers must observe this event before external side effects.
        task["cancelled"] = cancelled
        task["messages"] = messages
        task["stop"] = None
        task["mark_seen"] = mark_seen

        def apply_control(hb: Any) -> None:
            if not isinstance(hb, dict):
                return
            new_msgs: list[dict[str, Any]] = []
            with state_lock:
                for msg in hb.get("messages") or []:
                    mid = msg.get("id") if isinstance(msg, dict) else None
                    if mid and mid not in delivered_ids:
                        delivered_ids.add(mid)
                        messages.append(msg)
                        new_msgs.append(msg)
                st = hb.get("stop")
                if isinstance(st, dict) and not stop_info:
                    stop_info.update(st)
                    task["stop"] = dict(st)
                    cancelled.set()
            if on_message is not None:
                for msg in new_msgs:
                    on_message(msg)
                    mark_seen(str(msg.get("id") or ""))

        def beat_once() -> None:
            with state_lock:
                to_ack = list(unconfirmed_seen)
            hb = self.heartbeat(
                item["id"],
                run_id=proof,
                lease_seconds=lease_seconds,
                **({"seen": to_ack} if to_ack else {}),
            )
            if to_ack:
                with state_lock:
                    ack_set = set(to_ack)
                    unconfirmed_seen[:] = [x for x in unconfirmed_seen if x not in ack_set]
            apply_control(hb)

        def beat_loop() -> None:
            while not stop.wait(beat_every):
                try:
                    beat_once()
                except (SlateError, httpx.HTTPError) as exc:
                    lost.append(exc)
                    cancelled.set()
                    return

        beat = threading.Thread(target=beat_loop, daemon=True)
        beat.start()
        outcome, result = "done", None
        raised_exc: Exception | None = None
        try:
            result = handle(task)
        except Exception as exc:  # noqa: BLE001 - report only with current execution proof
            raised_exc = exc
            outcome, result = "failed", f"Failed: {exc}"[:4000]
        finally:
            stop.set()
            beat.join()
        if lost:
            raise lost[0]
        beat_once()
        with state_lock:
            stopped_by = dict(stop_info) if stop_info else None
            final_seen = list(seen_ids)
        if stopped_by is not None and (
            raised_exc is None or isinstance(raised_exc, InterruptedError)
        ):
            who = stopped_by.get("by")
            reply = (result or "").strip() or (
                (f"Stopped at @{who}'s request" if who else "Stopped on request")
                + " before it finished."
            )
            self.finish(
                item["id"],
                "answered",
                run_id=proof,
                reply=reply[:4000],
                **({"seen": final_seen} if final_seen else {}),
            )
        else:
            self.finish(
                item["id"],
                outcome,
                result,
                run_id=proof,
                **({"seen": final_seen} if final_seen and outcome != "failed" else {}),
            )

    def run_forever(
        self,
        handle: Callable[[dict[str, Any]], str | None],
        *,
        interval: float = 30.0,
        on_news: Callable[[dict[str, Any]], None] | None = None,
        on_message: Callable[[dict[str, Any]], None] | None = None,
        heartbeat_interval: float | None = None,
        once: bool = False,
    ) -> None:
        """Check in every `interval` seconds; claim each queue item and call `handle(item)`."""

        def handler(task: dict[str, Any]) -> str | None:
            if on_news:
                for entry in self.checkin().news:
                    on_news(entry)
            return handle(
                {
                    **task["item"],
                    "cancelled": task["cancelled"],
                    "stop": task["stop"],
                    "messages": task["messages"],
                    "mark_seen": task["mark_seen"],
                }
            )

        self.work_forever(
            handler,
            wait=0 if once else min(60, max(0, int(interval))),
            once=once,
            on_message=on_message,
            heartbeat_interval=heartbeat_interval,
        )


def _param(value: Any) -> Any:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list | tuple | set):
        return ",".join(str(v) for v in value)
    return value


def _json(r: Any) -> Any:
    try:
        return r.json()
    except ValueError:
        return None


def _detail(r: Any) -> Any:
    body = _json(r)
    return body.get("detail") if isinstance(body, dict) else r.text
