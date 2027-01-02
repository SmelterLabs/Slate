# Fast lane, batch and performance at scale

The internals behind the agent-facing latency numbers in `docs/agents/latency.md` and the
measured story in `docs/PERFORMANCE.md`: ETags from the event cursor, projections, batch with
views after commit, the serial cursor, the item cache and the regression budgets.

## Fast lane and batch (agent speed)

The agent-facing guide (which calls to make, measured latencies) is **`docs/agents/`** (start at its
README). The internals:

- **`src/slate/fastlane.py`**, inside the request body and runner-protocol middleware: `Timing` (pure ASGI;
  `Server-Timing: app;dur=` on `/api/v1` and `/mcp`, last 1,000 samples per route template in
  memory, read by `GET /api/v1/stats` in `api/stats.py`), `GZip` (Starlette's, at level 1, min 1 KB; SSE
  and 206 are excluded by Starlette, and a stored file that is not text by
  `request.state.send_as_is`), and `Conditional`: every authenticated successful API response (except
  SSE streams) gets `X-Slate-Cursor` bound directly to the route's SQLite WAL read transaction
  (`db.SNAPSHOT_STATE_KEY` in `Session` `after_begin`, or the committed event id on mutations), and
  the `GET` reads matched by `CACHEABLE` get a weak `ETag` = hash(cursor, path, query,
  Authorization) from that same snapshot cursor. A matching `If-None-Match` with a verified active
  bearer token is a `304` before the route runs; expired, revoked or disabled tokens fall through
  to `api.auth.require` for `401`. This is only
  correct because every visible change is an event (rule 3): **a new GET route whose answer depends
  on the clock or on bookkeeping rows (token `last_used_at`, notification receipts) must stay out of
  `CACHEABLE`**; a new event-backed read can join it. Item lists, item detail and check-in
  derive `later` from the clock and the caller's lead days. Sections derive the next step
  from the same rule. These reads always run the route.
- **`GET /items` extras** (`api/items.py`, `service/items.query_items`): `fields` (projection,
  validated against `ItemOut`, plus `has_body`, which `item_cache` works out from the cached view; `parse_fields()` is shared with MCP), `limit`/`offset`,
  `changed_since` (items with any event id > cursor: `Item.id IN (SELECT item_id FROM events WHERE
  id > ?)`). The route returns a `Response` serialised in one `TypeAdapter(list[ItemOut]).dump_json`
  call instead of FastAPI's per-route path; `response_model` stays for OpenAPI.
  `tests/test_fastlane.py` checks the full shape still equals `ItemOut`.
- **`src/slate/batch.py`** + `api/batch.py` + MCP `slate_batch`: an op is an MCP call run through
  the tool table's `local` binding (`mcp_tools.TOOLS`), so batch has no action table of its own: a batch admits up to 100 operations with local bindings and checks each scope. Atomic mode wraps every op in one outer `apply_change()`
  (inner service blocks join it; one commit; publishes only on success); `BatchFailed(index, cause)`
  maps to the cause's HTTP status plus `failed_op` (`api.status_of()`). Non-atomic rolls back the
  failed op only. `EXCLUDED` refuses nesting and explicit automation runs. Send a revert alone or non-atomically.
  Batch rejects waiting actions, and `longpoll.wait_*` refuses to wait inside a change. A
  rollback or commit under an open `apply_change()` fails the change (`ChangeRolledBack`), so
  a batch never answers `ok` for writes that were thrown away. `$ref.path` substitution only replaces strings that are exactly a
  ref expression *and* name an earlier ref; anything else stays literal. **Views after commit**
  (`views`, default `"final"`): `_run_one` gives write actions a `Local` whose `later` list is set,
  so `mcp_tools.item_views()` returns `batch.Later(id)` marks instead of building `ItemOut` dicts;
  `batch._finish()` builds every marked task with one `items.views()` call after the commit (outside
  the write lock) and swaps the marks in. A `$ref` path into a mark builds that one view on the spot
  (`.id` needs none), so refs keep their at-that-op meaning. Read actions and helpers that
  post-process a view (`_links_view`, `query` with `fields`) pass `now=True`. `"each"` turns the
  marks off (per-op snapshots). A new action that answers with `_item_view(s)` is deferred
  for free; one that reads keys out of the view must pass `now=True`.
- **Fewer thread hops:** `db.get_session` and `auth.require()` are `async` (a sync dependency costs
  a worker-thread round trip each, ~0.3 ms). Token lookup is two primary-key reads on the loop;
  `accounts.authenticate(..., touch=False)` + `needs_touch()`/`touch_token()` keep the once-a-minute
  `last_used_at` write in the threadpool, off the loop; it never waits for a busy writer
  (`core.stamp_used`, [`core.md`](core.md)). Many routes are synchronous; async routes offload blocking work. `GET /me` went from ~4.2 to ~2.3 ms.
- **Measured hot spots fixed:** `UTCDateTime` parses with `datetime.fromisoformat` (strptime was
  ~40% of a 2,000-item list read); `links.links_of` builds its `aliased()` constructs once at import
  and skips the blocker query when no item has blockers (aliasing copied every column, ~2 ms per
  item view).
- **Benchmark:** `uv run python scripts/bench_agent.py [--items N]` starts a real server on a
  temp database and prints p50/p95/p99 for the agent loop and the owner's common calls. The load test is `scripts/load_test.py` (see
  "Performance at scale").

## Performance at scale

Measured numbers and the story are in `docs/PERFORMANCE.md`. What a fresh agent must know:

- **`db.SerialCursor`.** Python's `sqlite3` releases the GIL per stepped row, so concurrent readers
  convoy (10 threads made a 13 ms read take 12 s). Every engine connection is a `SerialConnection`
  whose cursor runs the statement's first step freely, then fetches all rows into a buffer in turns
  of `db.TURN` (3 ms): the first under `db.STATEMENT_LOCK`, any later ones among the other
  `db.LONG_READS`, so a small read never waits for a long one to finish. Results are therefore fully
  buffered; do not rely on streaming a huge result row by row. `fastlane.current_cursor()` uses its
  own plain `sqlite3` connection per thread (outside the turns) so the event loop never waits for
  one, closed when the thread ends; `:memory:` databases fall back to the engine.
- **No kept statements.** Engine connections open with `cached_statements=0`: sqlite3 would keep the
  last 128 statements of each pooled connection with their bound values, a stored file included.
- **Frozen heap.** A full garbage collection stops every request and stream while it walks each
  object it knows, and about 470,000 of the server's own (routes, models, compiled statements) are
  there for good. `app.lifespan` calls `gc.freeze()` before the first request, and `_freeze_again`
  collects and freezes what was built since, at the gaps in `FREEZE_AGAIN`, when no request is on a
  worker thread (it waits at most `QUIET_WITHIN`). Frozen objects are still freed when their last
  reference goes; only a reference cycle that becomes garbage later stays, so the number of freezes
  is fixed. A server on an in-memory database (the tests) never freezes: an app is built per test
  and must be freed.
- **Item cache** (`service/item_cache.py`, the module-level `cache`). Holds each item's `ItemOut`
  JSON bytes, one whole view for everyone; `_finalize` works out the time-dependent `later` flag for
  the reader (selecting `raw` or `raw_later`). Link edits invalidate the whole cache. `core.apply_change` calls `cache.invalidate(session, events)` after commit, under the
  write lock, before publishing. Rules: event types in `NO_EFFECT` change nothing an item view
  shows; item-scoped events (`item.*`, `comment.*`, `checklist.*` with an `item_id`) drop the item,
  its parent, any parent named in the snapshots or a `parent_id` change, and every item whose view
  names it (linked items, `_near`/`_rev` index); `message.deleted` drops the items made from that
  message; **any other event type clears the whole cache**, so a
  new event type is safe by default and only needs classifying if it is hot. `begin()` returns a
  sequence token and clears the cache when the newest event id moved without passing through
  `invalidate` (another process wrote, e.g. the CLI). It asks the driver for that id, past the
  caller's visibility filter: the cache is shared, so what one reader may see must not decide
  whether it is dropped, and the id never leaves the cache. `put()` tags stored entries with `token` and
  refuses views built from a snapshot older than an invalidation of the item or of anything its view
  names, and `get_many(..., max_seq=token)` skips entries built at a newer sequence than the caller's
  own WAL snapshot. A caller whose snapshot is older than the newest invalidation stores nothing. Misses build in 2,000-item chunks, single-flight above 200 misses.
  `app.lifespan` warms it in a background thread. `fields=` reads (`GET /items?fields=`,
  `/checkin?fields=`) use it too: `remember_projection` caches up to four projections (`MAX_PROJECTIONS`)
  per entry, built via `trim()` on a miss, about 20x cheaper than rebuilding the view. Tests run with `item_cache.VERIFY = True`
  (every hit is compared with a fresh build and raises `StaleView`), and `tests/test_item_cache.py`
  checks each kind of change.
- **Who the cached view is for.** Everyone who sees the item, guests excepted. A view follows from
  the item's own list, apart from the fields in `item_cache.NAMES` (links and `source_chat`), which
  name other items and a chat message. When the caller does not see everything (`access.current`),
  `_as_seen()` asks in two reads which of the named ids it sees, and builds for that caller alone,
  unstored, only the items that name one it does not; an item outside the caller's lists is left
  out. Missing views are built without the caller's filter, so what one caller stores serves all.
  Guests (`guests.viewer_is_guest`) and reads inside an atomic batch neither read nor fill the cache.
  **A new item field** has to be listed in `tests/test_item_cache.py`
  (`test_every_field_of_a_card_says_who_may_read_it`): when it can name something outside the item's
  list, add it to `NAMES` and have `_names()` give the id. `VERIFY` compares what every caller is
  given, restricted ones included, with a view built under that caller's own filter.
- **`GET /items?ids=a,b,…`** (up to 1,000) is the board's refetch; ids missing from the answer are
  gone or not visible. `GET /today?fields=id` returns ids only.
- **`/stats`** adds `write_lock` (wait/held p50/p95/max over the last 2,000 changes) and
  `item_cache` (size, hits, misses).
- **Check-in queue** ranks and limits in SQL from the agent's assignments and
  `waiting_on_account_id` (indexed). Keep it that way; a Python sort over every assigned item was
  the 1.8 s check-in.
- **Regression check:** CI's `bench` job runs `scripts/load_test.py --ci`, which
  compares the change with the baseline commit in `bench/budgets.json`, both measured on the same
  machine (`docs/PERFORMANCE.md`). `--browser` (after `npm run build`) also
  runs `web/scripts/board-perf.mjs`. `web/src/lib/views.perf.test.ts` checks the board's view
  engine at 20,000 items.
