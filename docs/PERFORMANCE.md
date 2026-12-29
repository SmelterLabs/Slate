# Performance at scale

How Slate holds up with a big board, many agents and several boards open, what was slow, and the regression check in CI. Run it yourself with `uv run python scripts/load_test.py` (add `--browser` after `cd web && npm run build` to time the board in Chromium too).

## The load

`scripts/load_test.py` seeds a throwaway database directly: **20,000 tasks in 50 lists** (5 sections, 30 tags, 70% with due dates, half assigned across the agents, one `item.created` event each), starts a real `uvicorn` on it, then for 30 s:

- **4 boards** each do the board's first load, hold the SSE stream open and refetch what the board's reducer refetches;
- **10 agents** each loop: `GET /checkin` from their cursor, then a `POST /batch` of five changes on their own tasks (status, priority, title, a comment, a progress report), then pause 0.125–0.375 s;
- with `--browser`, a real Chromium opens the board during the storm and times first load, regrouping and a live change (`web/scripts/board-perf.mjs`).

Host for the numbers below: a 4-CPU Linux cloud container, Python 3.12 (one Slate process, as in production). Your server will differ; the shape will not.

## Results

| | Before | After |
|---|---:|---:|
| Agent check-in, under load (p50 / p95) | 1,849 / 2,023 ms | 55 / 172 ms |
| Agent check-in, cold start under load (p50) | 3,562 ms | 858 ms |
| `POST /batch` of 5 changes (p50 / p95) | 137 / 285 ms at 79 batches | 137 / 322 ms at 625 batches |
| Changes written per second (the agents' throughput) | 17.6 | 47.9 |
| Commit → open board over SSE (p50 / p95 / max) | 49 / 115 / 192 ms | 18 / 79 / 265 ms |
| Events a board missed | (not measured correctly, see below) | 0 of 5,752 deliveries |
| `GET /items`, every task (p50) | 2,253 ms | 162 ms |
| Board's first load, 4 at once, server side | 27 s | 2.8 s right after start, 0.2 s warm |
| `/today` the sidebar fetched on every change | 3.7 MB, 500 ms | not fetched (counted on the board) |
| Server memory, peak | 749 MB | 305 MB |
| Chromium: first load to cards, unloaded server | 5.6 s | 1.5 s |
| Chromium: first load to cards, during the load | — | 1.8 s |
| Chromium: an API change on screen, during the load | — | 334 ms |
| Chromium: regroup 20,000 tasks (priority / status / due / list) | — | 530 / 522 / 853 / 1,760 ms |

"Before" and "After" are the same harness run before and after the fixes below (for "Before", the board's `GET /items/{id}` refetches and `/today` are replayed with `LOAD_BOARD=old`). The "events missed" count for before (148) came from a harness bug (boards stopped reading before the last batches landed) and is left out. The "list" regroup paints 50 columns of 25 cards; the others paint fewer columns.

## What was slow, and the fix

1. **A GIL convoy in SQLite reads.** Python's `sqlite3` releases the GIL around every row it steps. With ten threads reading at once, each row waited for the GIL behind another thread: a 13 ms read of 20,000 rows took **12 s** with ten readers, and a check-in that took 28 ms alone took 1.8 s with ten agents. `db.SerialCursor` makes readers take turns instead (the same 20,000-row read: about 0.1 s with ten readers). The statement's first step runs outside the turns, so a long aggregate or sort holds up nobody.

   **Two lanes.** SQLite finds each row inside the same call that copies it, so a turn is also spent searching, and a turn measured in rows would last as long as the search does. A turn is therefore a time (`db.TURN`, 3 ms). Every read gets its first turn under `STATEMENT_LOCK`, and nearly every read is over in it. One that is not goes on in the lane of the long reads (`db.LONG_READS`), which take turns among themselves, so a small read waits for other first turns only. At most two threads step rows at once, which keeps the convoy away. `LONG_READS` is a `FairLock`: with a plain lock the thread that lets go asks again before the one it woke is running, and a long read keeps every turn to its end. A row that takes SQLite long to find cannot be interrupted, so a first turn starts with two rows and looks at the clock after each small piece; long reads look every 100 rows, because handing a turn over means waiting for the GIL again, which is slow while other threads run Python. `tests/test_read_turns.py` holds a search still and reads past it.

   **One connection per holder.** A file database's pool hands each connection to one session at a time, and a session is used by one thread at a time (a request's sync route in the threadpool, the token check before it on the event loop, each `run_in_threadpool` step awaited in turn; every background engine, the scheduler, the MCP token check and each stream step open their own session). So in production no two threads ever use one SQLite connection at once. The in-memory database the tests use is different: `StaticPool` gives every session and thread the same connection, and sqlite3 is not safe for two threads on one connection (a read can get another's rows, raise `InterfaceError: bad parameter or other API misuse`, or crash the process). `db.SharedConnection`, the in-memory database's connection class, gives that connection one re-entrant lock (`turn`) held across each statement and its buffered fetch, each cursor close, commit, rollback and close. Transactions still share it, so one thread's rollback also undoes another thread's uncommitted write; a test that needs two threads writing independently uses a file database (`tests/test_api_events.py`'s `live`). `tests/test_shared_connection.py` hammers one in-memory engine from twelve threads.
2. **The check-in queue read every assigned task.** It loaded and sorted all of an agent's open items in Python (1,000 rows at this size) to return the top 50. It now starts from the agent's assignments, ranks in SQL (`ORDER BY` priority rank, due, created) and `LIMIT`s, with a `COUNT` for `queue_total`, helped by the index `ix_items_waiting_on_account_id`. The news half loads the agent's assignments and watches only for the items in the events it reads.
3. **Every board load rebuilt every task.** `items.views()` costs ten batch queries and a dict per task: 1.4 s for 20,000, then 0.5 s more to serialise, per board. `service/item_cache.py` keeps each task's JSON, dropped by the events that change it (see "Item cache" in `docs/fast-lane.md`); `GET /items` and `/today` read only the matching ids and join the cached bytes. The cache warms in the background at startup, and a big miss is built once even when four boards ask at the same moment.
4. **The sidebar's Today count downloaded every overdue task** (3.7 MB at this size) 300 ms after every live change. The board now counts Overdue, Today and Waiting from the tasks it already holds, in one pass that also does the per-list open counts (those were 50 passes over every task per render).
5. **The board's refetches were one `GET /items/{id}` (the full detail with history) per task.** They are one `GET /items?ids=…` per 200 now, answered from the item cache.
6. **The board loaded 20,000 tasks into its plain mirror one `$state.snapshot` at a time** (1.9 s). It now keeps the loaded objects as the mirror and gives the reactive store a copy.
7. **Each live event re-ran the views over every task** (about 100 ms at 20,000), so 40 changes a second would have pinned the page. Events are applied in batches: a lone event at once, and while they keep coming the board spends at most half its time catching up. The view engine's sort also takes each task's keys once into an array (no map lookup per comparison) and compares ISO dates as text.
8. **Smaller things:** `/stats` reports write-lock wait and hold times and item-cache hits; the per-request `X-Slate-Cursor` read has its own plain connection so the event loop never queues for a turn.

## Agent batches and check-ins

A second round on the same harness: two runs each before and after the three fixes below, medians of the two:

| | Before | After |
|---|---:|---:|
| `POST /batch` of 5 changes (p50 / p95) | 210 / 389 ms | 82 / 195 ms |
| Agent check-in with a cursor (p50 / p95) | 84 / 228 ms | 44 / 160 ms |
| Changes written per second (the agents' throughput) | 47.9 | 66.8 |
| Commit → open board over SSE (p50 / p95 / max) | 22 / 97 / 267 ms | 15 / 47 / 119 ms |
| Write lock wait (p50 / p95) | 107 / 269 ms | 1 / 68 ms |
| Write lock held (p50 / p95) | 37 / 134 ms | 21 / 43 ms |
| CI size: batch p50, check-in p50 | 64 ms, 56 ms | 41 ms, 27 ms |

What changed:

1. **Batch tasks are built after the commit.** 80% of the time a batch held the write lock went to building the task views each op returns, inside the change. Write ops now leave a mark (`batch.Later`) and the batch builds every marked task once, in one `items.views()` call, after the commit and outside the lock. The cost: when two ops in one batch touch the same task, both answer with the task's final state (`views: "each"` keeps per-op snapshots; see `docs/agents/rest.md`).
2. **Engine cursors limit write contention.** Push and email queue deliveries and advance the cursor in one transaction per page, before network I/O. Inactive consumers can skip to the latest event. Automations can checkpoint after a successful run. A local transaction cannot guarantee exactly-once delivery to an external receiver; make receivers idempotent. See [the shared cursor walk](../src/slate/service/cursors.py).
3. **Check-in and `fields=` reads use the item cache.** The check-in queue and `GET /items?fields=` rebuilt their task views every call; they now render from the item cache and cut the cached JSON to the asked fields (`item_cache.trim`). The queue query reads ids only.

## Memory over a busy day

A server that had handled a busy day (12 to 40 connections, uploads, picture downloads, three exports; a seeded workspace of 3,650 tasks and 500 MB of files) stayed at 778 to 861 MB. Two settings bring that to 348 to 406 MB (four runs of each, Linux with glibc):

- **`MALLOC_ARENA_MAX=2`**, set in the image. glibc gives each thread a heap of its own and rarely returns what is freed inside it, and Slate runs dozens of threads. A server run without the image needs the variable in its own environment before it starts.
- **`cached_statements=0`** on every engine connection (`db.make_engine`). Python's `sqlite3` keeps 128 prepared statements per connection with the values last bound to them, so each idle pooled connection could hold the last file it stored.

They cost CPU, most of it from compiling statements again: about 4% more for calls one at a time, 7 to 12% with 16 requests at once. With the arena limit alone the same day ends at 469 to 488 MB.

## Full garbage collections

A full collection stops every request and stream while Python walks each object it knows. A warm server has about 475,000 for good, so one took about 230 ms, and load brings them more often. The server freezes that heap (`app._freeze_again`; see "Frozen heap" in `docs/fast-lane.md`), so a collection walks only what is newer. Linux, 12 clients flat out for 14 s beside one client reading `/me`, two paired runs:

| | Without the freeze | With it |
|---|---:|---:|
| Longest full collection, 3,650 tasks | 227, 231 ms | 12, 11 ms |
| Longest full collection, 36,500 tasks | 257, 295 ms | 19, 18 ms |
| `/me` p99, 3,650 tasks | 335, 339 ms | 140, 147 ms |
| `/me` p99, 36,500 tasks | 404, 490 ms | 258, 214 ms |

Memory after the busy day above is the same. Python's collection thresholds stay at their defaults: once the heap is frozen, raising them saves 1 to 2% of CPU, which is within the noise.

## What is left

- **An agent's first check-in** (no cursor) scans back up to 5,000 events; under load that is about 0.9 s. It happens once per agent start.

## The regression check

CI's `bench` job runs `scripts/load_test.py --ci`: 5,000 tasks, 20 lists, 5 agents, 2 boards, 15 s. It runs the load on the baseline commit that `bench/budgets.json` names and on the change, both at the same time on the same machine, and compares them:

- **Speed** is a multiple of the baseline's own time (`times_baseline`): twice for a median, three times for a p95, per call and for the way to an open board. A slow or crowded machine slows both alike. When a measure is over its multiple the pair is run again, up to three times; the job fails only when the same measure is over in every round.
- **Missed events, failed calls and peak memory** have fixed limits and fail at once: a slow machine does not cause them. A call that gets no answer for two minutes counts as failed.

Every round's numbers are uploaded as the `bench-result` artifact. The baseline commit comes with the job's checkout (a shallow clone fetches it), and runs its own copy of the script, so a call the baseline does not measure is reported and not compared. It is checked out as a temporary Git worktree, which goes when the run ends. A run that is killed outright leaves its worktree behind: the next run is not affected, and `git worktree remove --force` clears it.

When a change makes Slate faster or legitimately slower, or changes what the load does, point `baseline` at a commit on `main` that has the change, and say why in the pull request. A pull request that is itself slower raises the multiple for the measure it slows until then.

The board's engine is checked in `web/src/lib/views.perf.test.ts`, which runs with the unit tests: each grouping of 20,000 tasks is compared with one plain pass over the same tasks and with an eighth of them. The rules every speed check follows are in `docs/repository-checks.md` ("Speed checks").
