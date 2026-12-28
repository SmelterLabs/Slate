# Live event stream and polling

The SSE stream and its polling fallback: the write-lock argument that makes
`id > cursor` a complete answer, the replay/subscribe seam, slow consumers and how the stream is
tested. The board's side is `docs/board.md`; the agent-facing page is `docs/agents/events.md`.

## Live event stream and polling

Module: `src/slate/api/events.py`, mounted from `app.py` by `events.install(app)` (router under
`/api/v1`, plus the access-log filter below).

- **`GET /api/v1/events/stream`** (SSE, `sse-starlette`). One message per event: `id` = event id,
  `event` = event type, `data` = `core.event_payload()` as JSON. Query: `since` (event id; `0` =
  everything), `controls` (`true` opts into client-visible `ready` and `heartbeat` control events),
  `generation` (expected genesis event id from a previous `ready` or `heartbeat` frame; also
  enables `controls`), `type` (comma list, exact match), `item_id`, `actor` (handle or ID). The
  `Last-Event-ID` header, sent by EventSource on reconnect, beats `since` (the reconnect URL still
  carries the old `since`). With `controls=true` (or `generation`), once subscribed and after any
  replay the server sends a client-visible `event: ready` frame (`retry: 2000`, no `id`, `data` =
  `{"cursor", "generation", "reset"}`) and while idle sends a client-visible `event: heartbeat`
  frame every 15 s (`data` = `{"cursor", "generation"}`, no `id`); without `controls` or
  `generation`, those frames are sent as `: ready` and `: heartbeat` SSE comments so older
  event-only clients never receive control payloads as events. Every heartbeat tick checks the
  SQLite `events` table for out-of-band commits or database restores, at a cost that does not grow
  with the log (`_db_state` seeks its oldest id, its newest id and the cursor). When a supplied `since`
  cursor is missing from `events` or `generation` does not match, `ready` carries `reset: true` at
  the current database cursor instead of replaying from a stale timeline. The replay and live reads
  enforce the caller's own access, bound for every caller (unrestricted ones too), so they show
  exactly what `GET /events` shows: no other account's personal events, webhook addresses masked.
  `send_timeout=30` drops a client whose socket stops draining.
- **`GET /api/v1/events`** (polling fallback): `since`, `type`, `item_id`, `actor`, `actor_kind` (`person` or `agent`), `limit` (default 100,
  1–1000). Returns `{events, next_since, has_more}`; pass `next_since` back as `since`. Use bearer or browser-session authentication, not a query token. `tail=true` returns the newest page in chronological order with `has_more=false`; use ordinary forward paging for catch-up.

**Why "id > cursor" is a complete answer.** `apply_change()` holds a process-wide `threading.RLock`
(`core.write_lock`) from the start of the outermost block to the end of its publishes. Event ids
are chosen at flush, so with the lock they are assigned, committed and published in one order.
Without it, an event-only transaction (no earlier write to take SQLite's write lock first) could
pick an id, lose the race to SQLite's lock, and commit after a later id: a cursor client would then
skip it. `tests/test_write_order.py` reproduces that race (it fails without the lock). SQLite
already serialises writers, so the lock costs nothing in throughput; it does mean **never `await` or
block on I/O inside an `apply_change()` block**.
Ids also never go backwards across a restart: a burst gives each id the next logical millisecond,
so the id clock can run ahead of the wall clock, and the engine's first connection seeds it from
the newest stored event and message id (`db._seed_event_clock`, `ids.seed_event_clock`).

**Replay/subscribe race and durable wake-up.** The stream (`payloads`) does, in order: (1)
subscribe to the bus; (2) validate `since` and `generation` against SQLite (`_db_state`), replaying
`id > since` from `events` in pages of 1000 (or taking the newest id as cursor when `since` is
omitted, or emitting `ready` with `reset: true` when the cursor is stale); (3) live: treat the bus
as a wake-up doorbell (`_read_live_batch` reads durable `id > cursor` rows directly from SQLite in
pages of 1000 and advances `cursor`, while periodic `heartbeat` ticks also recheck SQLite). A
change committed before the replay query is in the table; one published after `subscribe` wakes the
live SQLite read and is skipped if `id <= cursor`.
`test_catch_up_has_no_gap_or_duplicate_across_the_subscribe_replay_seam` injects writes on both
sides of the query.

**Messages that are not events.** `bus.publish_live(message)` hands an id-less message to the
subscribers that asked for them (`bus.subscribe(live=True)`, which only `/events/stream` does).
`payloads(..., live=True)` sends one through the same gate and filters as an event but never
compares or advances the cursor, and `_sse` leaves its `id:` off, so the client's
`Last-Event-ID` stays on the last real event and a reconnect replays nothing for it. Because
`item.activity` is never replayed, the board's SSE `onopen` handler reloads `liveActivity` on
every reconnect (and clears it on sign-out) with per-item generation counters so a late snapshot
never overwrites newer live updates. The only
such message is `item.activity` (`docs/agents-work-loop.md`, "Live activity"). A guest's gate
drops it with the rest of a workspace agent's talk (`EventGate._AGENT_TALK`). `publish_live`
does not bump `bus.seq`, so no engine or long-poll wakes for it.

**Slow consumers.** Bus queues are bounded (1000). A full queue drops its *oldest* wake message,
logs one warning per burst and counts `Subscription.dropped`; `publish()` never waits. Because live
delivery always reads durable events `id > cursor` from the SQLite `events` table on wake-up (and
on every 15 s `heartbeat`), a slow client costs a database read, never a gap, and never stalls a
writer.

**Disconnect.** sse-starlette cancels the generator on client disconnect; the `async with
bus.subscribe()` exits and unsubscribes.

**Rechecks and limits.** The token and the account are reread before anything live is sent, so a
revoked or expired token or a disabled account is cut off at the next event: `_read_live_batch`
does it once per batch, after its last event is read and before the first is sent (a lapse at any
point while the batch is read sends none of it), and `_gate_check` before each id-less message. The
caller's whole reach (`access.compute`) is recomputed only when something that may change it has
been published since the last computation (any event outside `events.CONTENT_FAMILIES`, such as a
share, account, token, section or list event, on any stream or none; the bus keeps the newest id
per family in `bus.last_id_by_family`), or `GATE_TTL_SECONDS` (10) after it, not for every message
on every stream. An account holds at most 30 open streams (`events.open_streams`:
`/events/stream` and `/checkin/stream` together, a person's and their personal agents' together),
and the process 500; one more is a 429 before the stream starts. Their database reads run in
threads of their own (`events.stream_read`), so they never keep an ordinary request waiting.

**Token in the query string.** `?token=` exists only because browsers' EventSource cannot set
headers; the polling endpoint does not accept it. It goes through the same
`accounts.authenticate()` path as the header. The bearer header wins, then a query token, then the browser session cookie. Auth runs as a dependency in its own
short-lived session before the response starts, so failures are ordinary 401/403 JSON, never an
opened stream. `RedactTokens` (installed on the `uvicorn.access` logger) replaces the value with
`REDACTED` in access-log lines. Anything else that logs URLs (a reverse proxy, Tailscale Serve) is
outside Slate; keep their access logs off or redacted too.

**Testing SSE.** httpx's `ASGITransport` and Starlette's `TestClient` wait for the full body, so an
endless stream hangs them. `tests/test_api_events.py` runs a real uvicorn server in a thread (port
0) against a temp-file database (`slate.db.SessionLocal` monkeypatched); the shared in-memory
database would put the server's and the test's sessions on one connection. The events module
therefore reads `db.SessionLocal` at call time, not at import.
