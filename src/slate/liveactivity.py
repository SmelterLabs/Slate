"""What an agent is doing right now on a task it holds: in memory, per process, while it runs.

A runner posts short lines while its agent works ("terminal: uv run pytest", "Reading
docs/board.md"); the task window shows them in a small box under "is typing…" so a person can
tell a long run from a stuck one. The lines are a view of a run in flight, not a change to the
task: nothing here writes an event row, a restart forgets them, and the card's history keeps
only what the agent reports (`item.reported`) and says (its comment). They reach open boards
as an id-less `item.activity` message on the live stream (`bus.publish_live`), which no
cursor, replay or check-in ever sees.

When the run ends, its finish keeps the lines with the answer it posted (`run_lines`, then
`clear`; `service/work.py` stores them as the comment's run log), so a person can open what the
agent did after the fact. A run that posts no comment, or a restart mid-run, keeps nothing.
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from slate.models import utcnow
from slate.service.bus import bus

TYPE = "item.activity"
KEEP = 60  # lines the live box shows (it scrolls back this far)
LOG_KEEP = 400  # lines remembered per run, for the run log kept with its answer
MAX_LINES = 20  # per post
MAX_CHARS = 300  # per line
APPROVAL_TEXT_MAX = 20_000  # a longer command or description cannot be approved on the board
APPROVAL_CHOICES = ("once", "session", "deny")
STALE = timedelta(hours=6)  # a run this quiet is over; its lines are dropped


def _stamp(at: datetime) -> str:
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def clean(lines: list[str]) -> list[str]:
    """One display line each: no line breaks or control characters, trimmed, capped."""
    out = []
    for raw in lines:
        text = " ".join("".join(c if c.isprintable() else " " for c in str(raw)).split())
        if text:
            out.append(text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 1] + "…")
    return out


def _clean_approval_text(value: Any, limit: int = APPROVAL_TEXT_MAX) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


class LiveActivity:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        # item id -> (run id, account id, last post, live lines, persisted run-log lines)
        self._runs: dict[
            str,
            tuple[str, str, datetime, deque[dict[str, str]], deque[dict[str, str]]],
        ] = {}
        # item id -> (run id, account id, last post, approval prompt dict)
        self._approvals: dict[str, tuple[str, str, datetime, dict[str, Any]]] = {}

    def add(
        self,
        item_id: str,
        account_id: str,
        run_id: str,
        lines: list[str],
        now: datetime | None = None,
        *,
        ephemeral: bool = False,
    ) -> list[dict[str, str]]:
        """Remember the lines and send them to open boards. A new run starts a fresh box.

        When `ephemeral` is true, lines are streamed live and kept in the in-memory live box
        while the run is active, but excluded from the run log persisted with the finish answer.
        """
        now = now or utcnow()
        added = [{"at": _stamp(now), "text": text} for text in clean(lines)]
        if not added:
            return []
        with self._lock:
            for key in [k for k, v in self._runs.items() if now - v[2] > STALE]:
                del self._runs[key]
            held = self._runs.get(item_id)
            if held and held[0] == run_id:
                live_kept, log_kept = held[3], held[4]
            else:
                live_kept = deque(maxlen=KEEP)
                log_kept = deque(maxlen=LOG_KEEP)
            live_kept.extend(added)
            if not ephemeral:
                log_kept.extend(added)
            self._runs[item_id] = (run_id, account_id, now, live_kept, log_kept)
            ap = self._approvals.get(item_id)
            if ap is not None and ap[0] != run_id:
                del self._approvals[item_id]
        bus.publish_live(
            {
                "type": TYPE,
                "item_id": item_id,
                "subject_id": item_id,
                "actor_id": account_id,
                "at": added[-1]["at"],
                "after": {"lines": added},
            }
        )
        return added

    def set_approval(
        self,
        item_id: str,
        account_id: str,
        run_id: str,
        approval: dict[str, Any] | None,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Publish or clear a pending runtime approval prompt for open boards."""
        now = now or utcnow()
        stamp = _stamp(now)
        payload: dict[str, Any] | None = None
        if approval is not None:
            request_id = _clean_approval_text(approval.get("request_id"), 128)
            if request_id:
                raw_choices = approval.get("choices") or []
                choices = [c for c in raw_choices if isinstance(c, str) and c in APPROVAL_CHOICES]
                if not choices:
                    choices = ["once", "deny"]
                truncated = bool(approval.get("truncated"))
                if truncated:  # nobody approves what they cannot read
                    choices = ["deny"]
                payload = {
                    "request_id": request_id,
                    "tool": _clean_approval_text(approval.get("tool"), 120),
                    "command": _clean_approval_text(approval.get("command")),
                    "description": _clean_approval_text(approval.get("description")),
                    "truncated": truncated,
                    "choices": list(dict.fromkeys(choices)),
                    "at": stamp,
                    "decided": None,
                }
        with self._lock:
            for key in [k for k, v in self._approvals.items() if now - v[2] > STALE]:
                del self._approvals[key]
            if payload is None:
                self._approvals.pop(item_id, None)
            else:
                held = self._approvals.get(item_id)
                if (
                    held is not None
                    and held[0] == run_id
                    and held[1] == account_id
                    and held[3].get("request_id") == payload["request_id"]
                ):
                    self._approvals[item_id] = (held[0], held[1], now, held[3])
                    return held[3]
                self._approvals[item_id] = (run_id, account_id, now, payload)
        bus.publish_live(
            {
                "type": TYPE,
                "item_id": item_id,
                "subject_id": item_id,
                "actor_id": account_id,
                "at": stamp,
                "after": {"approval": payload},
            }
        )
        return payload

    def resolve_approval(
        self,
        item_id: str,
        request_id: str,
        choice: str,
        *,
        by: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Mark the matching pending approval as decided so open boards update at once."""
        now = now or utcnow()
        stamp = _stamp(now)
        updated: dict[str, Any] | None = None
        actor_id: str | None = None
        with self._lock:
            held = self._approvals.get(item_id)
            if held is not None and held[3].get("request_id") == request_id:
                updated = {**held[3], "decided": {"choice": choice, "by": by, "at": stamp}}
                actor_id = held[1]
                self._approvals[item_id] = (held[0], held[1], now, updated)
        if updated is not None:
            bus.publish_live(
                {
                    "type": TYPE,
                    "item_id": item_id,
                    "subject_id": item_id,
                    "actor_id": actor_id,
                    "at": stamp,
                    "after": {"approval": updated},
                }
            )

    def pending_approval(
        self,
        item_id: str,
        account_id: str,
        run_id: str | None,
        request_id: str,
    ) -> dict[str, Any] | None:
        """The active pending approval prompt matching item, account, run, and request, or None."""
        with self._lock:
            ap = self._approvals.get(item_id)
            if (
                ap is None
                or ap[1] != account_id
                or (run_id is not None and ap[0] != run_id)
                or ap[3].get("request_id") != request_id
                or ap[3].get("decided") is not None
            ):
                return None
            return dict(ap[3])

    def lines(
        self,
        item_id: str,
        account_id: str | None = None,
        run_id: str | None = None,
    ) -> dict[str, Any]:
        """The current run's lines and any pending approval, oldest first; none unless
        `account_id` (who works on the task now) and `run_id` (when given) match."""
        with self._lock:
            held = self._runs.get(item_id)
            ap = self._approvals.get(item_id)
            held_ok = (
                held is not None
                and (account_id is None or held[1] == account_id)
                and (run_id is None or held[0] == run_id)
            )
            ap_ok = (
                ap is not None
                and (account_id is None or ap[1] == account_id)
                and (run_id is None or ap[0] == run_id)
            )
            lines = list(held[3])[-KEEP:] if held_ok else []
            approval = ap[3] if ap_ok else None
            by = held[1] if held_ok else (ap[1] if ap_ok else None)
            return {"by": by, "lines": lines, "approval": approval}

    def run_lines(
        self,
        item_id: str,
        account_id: str,
        run_id: str | None = None,
    ) -> list[dict[str, str]]:
        """Every non-ephemeral line remembered of the account's run on the task, oldest first."""
        with self._lock:
            held = self._runs.get(item_id)
            if held is None or held[1] != account_id:
                return []
            if run_id is not None and held[0] != run_id:
                return []
            return list(held[4])

    def clear(self, item_id: str) -> None:
        with self._lock:
            self._runs.pop(item_id, None)
            self._approvals.pop(item_id, None)

    def reset(self) -> None:
        with self._lock:
            self._runs.clear()
            self._approvals.clear()


live = LiveActivity()
