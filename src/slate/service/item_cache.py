"""Item views kept as ready JSON, so the board's `GET /items` does not rebuild 20,000 of them.

`items.views()` costs ten batch queries and a dict per item, and the board's first load asks
for every item (about 2 s for 20,000 on one core). Each item's `ItemOut` JSON is cached here
by id; `render()` asks SQLite only for the matching ids, builds the views it is missing and
joins the bytes.

Correct only because every change is an event (rule 3): `core.apply_change` calls
`invalidate()` with the committed events, inside its write lock, before publishing them.

- An event about an item drops that item, the items its view names (parent, links) and the
  cached items whose views name it: subtask counts and blocked flags read the item's row.
- Events that cannot touch an item view (views, favorites, tokens...) drop nothing.
- Anything else (a list's statuses, a tag rename, an account's name, links, an event
  type this module does not know) drops everything. New event types are safe by default.

Races: every invalidation takes a sequence number. `render()` takes the current number
before it reads, and stores a view only when neither its item nor the whole cache was
invalidated after that, so a view read before a commit is never stored after it. A change
made by another process (the `slate` CLI, a restored backup) has no in-process event;
`begin()` compares the newest event id in the database with the newest it was told about and
drops everything when they differ.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.orm import Session

from slate.models import Account, Item, List, utcnow

# Events that never change any item view.
NO_EFFECT = (
    "view.",
    "favorite.",
    "token.",
    "automation.",
    "inbox.",
    "push.",
    "health.",  # Health page alerts: no item
    "message.",  # chat; a task made from a message has its own item events
    "channel.",
    "doc.",  # docs and notes; a task made from a doc records item.created
    "account.prefs_changed",
    "account.digest",
    "account.created",
    "item.watched",
    "item.unwatched",
    "item.read",  # an account opened the item: its comment dots, not the view
    "item.reminder",
    "item.due_soon",
    "item.due",
    "item.overdue",
    "comment.reacted",
    "comment.unreacted",
)
# Events about one item (event.item_id) whose effect stays on it and its neighbours.
ITEM_SCOPED = ("item.", "comment.", "checklist.")
# Item events whose effect reaches items the cache cannot name from the event alone.
EVERYTHING = frozenset({"item.linked", "item.unlinked"})
# Item events that change the parent's subtask count but carry no parent_id.
PARENT_COUNTS = frozenset({"item.archived", "item.unarchived", "item.trashed", "item.restored"})
MAX_ITEMS = 250_000  # past this many cached (or remembered as invalidated), start over
MAX_PROJECTIONS = 4  # cached `fields=` variants per entry
CHUNK = 2000  # ids per views() call (each batch query takes them as one IN list)
SINGLE_FLIGHT = 200  # a render missing more than this waits for any other big build first
_building = threading.Lock()
# Tests set this: every render also builds each cached view afresh and fails on a difference,
# so the whole suite checks the invalidation rules above.
VERIFY = False


class _Entry:
    __slots__ = (
        "raw",
        "raw_later",
        "list_id",
        "is_open",
        "start_at",
        "due_at",
        "seq",
        "projections",
    )

    def __init__(
        self,
        raw: bytes,
        raw_later: bytes | None,
        *,
        list_id: str,
        is_open: bool,
        start_at: datetime | None,
        due_at: datetime | None,
        seq: int = 0,
    ) -> None:
        self.raw = raw
        self.raw_later = raw_later
        self.list_id = list_id
        self.is_open = is_open
        self.start_at = start_at
        self.due_at = due_at
        self.seq = seq
        self.projections: dict[tuple[frozenset[str], bool], bytes] = {}


class ItemCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        self._near: dict[str, tuple[str, ...]] = {}  # item -> the items its view names
        self._rev: dict[str, set[str]] = {}  # item -> cached items whose views name it
        self._touched: dict[str, int] = {}  # item -> sequence of its last invalidation
        self._seq = 0
        self._cleared = 0  # sequence of the last drop-everything
        self._newest = ""  # newest event id seen by invalidate()
        self.hits = 0
        self.misses = 0

    # --- invalidation (called by core.apply_change under the write lock) ------------------

    def invalidate(self, session: Session, events: Sequence[Any]) -> None:
        """Drop what `events` (just committed) may have changed. `session` reads the parent of
        an archived, trashed or restored item: its subtask count changes."""
        hidden = {
            ev.item_id
            for ev in events
            if ev.type in PARENT_COUNTS and ev.item_id and ev.item_id not in self._entries
        }
        parents: dict[str, str | None] = {}
        if hidden:
            parents = dict(
                session.execute(select(Item.id, Item.parent_id).where(Item.id.in_(hidden))).all()
            )
        with self._lock:
            self._seq += 1
            for ev in events:
                if ev.id > self._newest:
                    self._newest = ev.id
                kind = ev.type
                if kind.startswith(NO_EFFECT):
                    continue
                if ev.item_id and kind.startswith(ITEM_SCOPED) and kind not in EVERYTHING:
                    self._drop(ev.item_id)
                    if parents.get(ev.item_id):
                        self._drop(parents[ev.item_id])
                    for snap in (ev.before_json, ev.after_json):
                        if isinstance(snap, dict) and isinstance(snap.get("parent_id"), str):
                            self._drop(snap["parent_id"])
                    if ev.field == "parent_id":
                        for value in (ev.before_json, ev.after_json):
                            if isinstance(value, str):
                                self._drop(value)
                    continue
                self._clear()
            if len(self._touched) > MAX_ITEMS:
                self._clear()  # the tokens of reads in flight now refuse to store: safe

    def _drop(self, item_id: str) -> None:
        """Drop an item, the items its view names (parent, links) and the items whose views
        name it (its subtasks, the items it blocks or is blocked by)."""
        for other in {item_id, *self._near.get(item_id, ()), *self._rev.pop(item_id, ())}:
            self._touched[other] = self._seq
            self._entries.pop(other, None)
            for n in self._near.pop(other, ()):
                self._rev.get(n, set()).discard(other)

    def _clear(self) -> None:
        self._cleared = self._seq
        self._entries.clear()
        self._near.clear()
        self._rev.clear()
        self._touched.clear()

    def clear(self) -> None:
        with self._lock:
            self._seq += 1
            self._clear()

    # --- reads ------------------------------------------------------------------------------

    def begin(self, session: Session) -> int:
        """The token to store views read from now on. Drops everything if the database holds
        events this process never saw."""
        if _uncommitted(session):
            return self._seq
        # Asked of the driver, not the ORM: `access.read_criteria` would answer with the newest
        # event this caller may see, and the cache is everyone's. The id stays in this object.
        newest = session.connection().exec_driver_sql("SELECT max(id) FROM events").scalar() or ""
        with self._lock:
            if newest != self._newest:
                self._seq += 1
                self._clear()
                self._newest = newest
            return self._seq

    def get_many(
        self, ids: Sequence[str], max_seq: int | None = None
    ) -> tuple[list[_Entry | None], list[str]]:
        with self._lock:
            found = [
                e if (e is None or max_seq is None or e.seq <= max_seq) else None
                for i in ids
                for e in (self._entries.get(i),)
            ]
        missing = [i for i, e in zip(ids, found, strict=True) if e is None]
        self.hits += len(ids) - len(missing)
        self.misses += len(missing)
        return found, missing

    def put(self, token: int, built: Sequence[tuple[str, _Entry, tuple[str, ...]]]) -> None:
        with self._lock:
            if self._cleared > token:
                return
            if len(self._entries) + len(built) > MAX_ITEMS:
                self._clear()
                return
            for item_id, entry, near in built:
                if self._touched.get(item_id, 0) > token:
                    continue
                entry.seq = token
                self._entries[item_id] = entry
                self._near[item_id] = near
                for n in near:
                    self._rev.setdefault(n, set()).add(item_id)

    def remember_projection(
        self, entry: _Entry, key: tuple[frozenset[str], bool], data: bytes
    ) -> None:
        with self._lock:
            if key in entry.projections:
                return
            if len(entry.projections) >= MAX_PROJECTIONS:
                entry.projections.pop(next(iter(entry.projections)))
            entry.projections[key] = data

    def stats(self) -> dict[str, int]:
        return {"items": len(self._entries), "hits": self.hits, "misses": self.misses}


cache = ItemCache()


def _uncommitted(session: Session) -> bool:
    """Is a change open on `session` (a read inside an atomic batch)? What it sees may yet be
    rolled back, so it goes to the batch alone and never into the shared cache."""
    from slate.service import core  # core imports this module

    return core.in_change(session)


def render(
    session: Session,
    ids: Sequence[str],
    views: Callable[[Session, Sequence[Item]], list[dict[str, Any]]],
    adapter: TypeAdapter,
    token: int,
    wanted: set[str] | None = None,
) -> list[bytes]:
    """The `ItemOut` JSON of each id, in order: cached ones as they are, the rest built with
    `views` (one batch per `CHUNK`) and stored under `token` (from `cache.begin()`, taken
    before `ids` was read). `wanted` projects each item to that field set (None keeps it whole);
    `has_body` in it adds whether the item's description has any text."""
    if _restricted(session) or _uncommitted(session):
        # The cache is shared by every caller, but a restricted caller's view is not the
        # same view (links to items it cannot see are absent): neither serve nor store it.
        entries = _build(session, ids, [None] * len(ids), list(ids), views, adapter, None)
        return _finalize(session, entries, wanted, cacheable=False)
    found, missing = cache.get_many(ids, max_seq=token)
    if VERIFY:
        _verify(session, ids, found, views, adapter)
    if len(missing) > SINGLE_FLIGHT:
        # Four boards opening at once build the views once, not four times over.
        with _building:
            again, still = cache.get_many(missing, max_seq=token)
            filled = dict(zip(missing, again, strict=True))
            found = [e if e is not None else filled[i] for i, e in zip(ids, found, strict=True)]
            entries = _build(session, ids, found, still, views, adapter, token)
            return _finalize(session, entries, wanted)
    entries = _build(session, ids, found, missing, views, adapter, token)
    return _finalize(session, entries, wanted)


def _build(session, ids, found, missing, views, adapter, token) -> list[_Entry]:  # noqa: ANN001
    if missing:
        built: dict[str, _Entry] = {}
        for k in range(0, len(missing), CHUNK):
            chunk = missing[k : k + CHUNK]
            rows = list(session.scalars(select(Item).where(Item.id.in_(chunk))))
            fresh = []
            for view in views(session, rows):
                # `later` depends on the clock and the caller's `lead_days`: keep the canonical
                # `"later":false` bytes in `raw` and pre-build `"later":true` for open dated items.
                canonical = {**view, "later": False} if view.get("later") else view
                raw = adapter.dump_json(canonical, warnings=False)
                st = view.get("status")
                is_open = not isinstance(st, dict) or st.get("kind") not in ("done", "cancelled")
                start_at = view.get("start_at")
                if isinstance(start_at, str):
                    start_at = datetime.fromisoformat(start_at)
                due_at = view.get("due_at")
                if isinstance(due_at, str):
                    due_at = datetime.fromisoformat(due_at)
                raw_later = (
                    adapter.dump_json({**canonical, "later": True}, warnings=False)
                    if is_open and (start_at is not None or due_at is not None)
                    else None
                )
                entry = _Entry(
                    raw,
                    raw_later,
                    list_id=view["list_id"],
                    is_open=is_open,
                    start_at=start_at,
                    due_at=due_at,
                )
                built[view["id"]] = entry
                near = (view["parent_id"],) if view["parent_id"] else ()
                near += tuple(view["blocked_by"]) + tuple(view["blocking"]) + tuple(view["related"])
                fresh.append((view["id"], entry, near))
            if token is not None:
                cache.put(token, fresh)
        found = [e if e is not None else built.get(i) for i, e in zip(ids, found, strict=True)]
    return [e for e in found if e is not None]  # an id deleted since it was read is left out


def _finalize(
    session: Session,
    entries: list[_Entry],
    wanted: set[str] | None,
    *,
    cacheable: bool = True,
) -> list[bytes]:
    """Resolve `later` from each entry's typed metadata and project to `wanted` fields."""
    if not entries:
        return []
    need_later = wanted is None or "later" in wanted
    has_dated_open = need_later and any(
        e.is_open and (e.start_at is not None or e.due_at is not None) for e in entries
    )
    if has_dated_open:
        from slate.service import access, accounts, today

        caller = access.caller(session)
        acct = session.get(Account, caller.account_id) if caller is not None else None
        lead_days = today.lead_days_for(acct)
        tz = accounts.timezone_of(acct)
        now = utcnow()
        references = set(session.scalars(select(List.id).where(List.reference.is_(True))))
    else:
        today = None
        lead_days = 0
        tz = None
        now = None
        references = set()

    if wanted is None:
        if not has_dated_open:
            return [e.raw for e in entries]
        out: list[bytes] = []
        for entry in entries:
            if (
                entry.raw_later is not None
                and entry.list_id not in references
                and today.is_later(entry, now=now, lead_days=lead_days, is_open=True, tz=tz)
            ):
                out.append(entry.raw_later)
            else:
                out.append(entry.raw)
        return out

    wanted_key = frozenset(wanted)
    out = []
    for entry in entries:
        later = (
            has_dated_open
            and entry.raw_later is not None
            and entry.list_id not in references
            and today.is_later(entry, now=now, lead_days=lead_days, is_open=True, tz=tz)
        )
        key = (wanted_key, later)
        proj = entry.projections.get(key)
        if proj is None:
            source = entry.raw_later if later else entry.raw
            whole = json.loads(source)
            view = {k: v for k, v in whole.items() if k in wanted}
            if "has_body" in wanted:
                view["has_body"] = bool(whole["body_md"].strip())
            proj = json.dumps(view, ensure_ascii=False, separators=(",", ":")).encode()
            if cacheable:
                cache.remember_projection(entry, key, proj)
        out.append(proj)
    return out


def _restricted(session: Session) -> bool:
    from slate.service import access  # access imports models only; keep the import local

    found = access.current(session)
    return found is not None and found.lists is not None


def trim(parts: Sequence[bytes], wanted: set[str] | None) -> list[bytes]:
    """Each view cut to the `wanted` fields (`fields=id,title`); None keeps them whole. Cheaper
    than building the views afresh: an agent's `fields=` read still hits the cache."""
    if wanted is None:
        return list(parts)
    out = []
    for data in parts:
        view = {k: v for k, v in json.loads(data).items() if k in wanted}
        out.append(json.dumps(view, ensure_ascii=False, separators=(",", ":")).encode())
    return out


def warm(session: Session, query: Callable[..., Sequence[str]], views, adapter) -> int:  # noqa: ANN001
    """Build the board's first load (`query` returns its ids) into the cache; for startup."""
    token = cache.begin(session)
    return len(render(session, query(session), views, adapter, token))


class StaleView(AssertionError):
    pass


def _verify(session, ids, found, views, adapter) -> None:  # noqa: ANN001
    cached = {i: e.raw for i, e in zip(ids, found, strict=True) if e is not None}
    if not cached:
        return
    rows = list(session.scalars(select(Item).where(Item.id.in_(list(cached)))))
    for view in views(session, rows):
        canonical = {**view, "later": False} if view.get("later") else view
        fresh = adapter.dump_json(canonical, warnings=False)
        if fresh != cached[view["id"]]:
            raise StaleView(f"cached view of {view['id']} is stale:\n{cached[view['id']]}\n{fresh}")
