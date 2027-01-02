# Health and observability

The Health page, `GET /api/v1/health`, the in-memory counters, poller alerts and what the
report reads from the database.

## Health and observability

The Health page (`#/health`, Settings → Workspace → Health, `components/health/HealthPage.svelte`,
owners and admins) and `GET
/api/v1/health` / MCP `slate_health` read `service/health.py report()`; `GET /health` (slate.app, no
auth) is `summary()`: the verdict alone (`status`, `at`), HTTP 503 when the status is `fail`; which
checks exist and which fail is read with a token;
its answer is kept for 10 s (`app.HEALTH_CACHE_SECONDS`), so callers without a token cannot turn
the report's table scans into load.
`/healthz` is the separate deploy check (no auth): `ok`, `version`, `rev`, `commit`,
`commits_ahead`, `db`, `scheduler_last_tick_age_s` (null with the scheduler off or before the
first tick), `board` and `min_runner_protocol`. The report has no table of its own.

- **Counters live in memory** (`slate/monitor.py`) and start over on restart. `calls`: per token,
  one-minute buckets over the last 60 minutes (calls, 4xx, 5xx, slow, time), plus the last 50 errors
  and slow calls. REST calls are recorded by `fastlane.Timing` from `request.state.caller`, which
  `api.auth` sets once the token resolves (so a 403 for a missing scope and a 429 count; a bad token
  does not). In-process MCP tool calls are recorded by `mcp_server.LocalBackend` (a
  ServiceError/ToolError is 400, any other exception 500, a refused rate limit 429); stdio MCP goes
  through REST and is counted there. Slow = `SLATE_HEALTH_SLOW_MS` (default 1000).
- **Pollers.** `scheduler.tick` reports every hook to `monitor.pollers` under the key in
  `scheduler.POLLERS` (labels and expected cadence in `health.POLLERS`): a raise, or a result with
  non-empty `errors` or a truthy `error`, is a failure; a None result means the hook did not run
  this tick. A run in progress longer than 5 minutes is "stuck"; no run for 3 cadences (5 min at
  least) is overdue. Everything shows "off" with the scheduler off (tests, e2e). The twelve
  pollers, each a check `poller:<key>`: `reminders`, `digest`, `escalation`, `due` (due events,
  failed-run retries, stale badges, stalled pokes, unparking), `recurring`, `trash`, `leases`,
  `chat_turns`, `doc_turns`, `sessions` (guest session expiry notices), `chat_uploads` and
  `updates` (update checks). A hook that catches a per-row failure still reports errors to `monitor.outcome()` when it returns them (for example `MaterializeResult.errors` in `recurrences.materialize` or an `{"error": ...}` result in `updates.poll`); only a hook that swallows failures silently would still count as a good run.
- **Alerts.** When a poller's failures in a row reach `SLATE_HEALTH_ALERT_AFTER` (default 3) the
  tick records one `health.alert` (actor `slate`, source `system`, `after` = check, label, failures,
  error, last_ok_at); the first success after that records `health.recovered`. Inbox reason `health`
  goes to owners and admins only (`inbox._sees_health`), push reason `health` is on by default (a
  saved `push_reasons` list without it stays as saved). The events have no item and no subject, so
  the stream gate hides them from guests and limited tokens; `item_cache` treats `health.` as not
  touching items.
- **Engines.** `app.lifespan` registers each asyncio task with `monitor.track` (scheduler,
  automations, push, email), with the reason when one is off (`SLATE_*_ENABLED=false`, no
  `SLATE_SECRET_KEY`, no SMTP); each is a check `engine:<name>` except the scheduler, whose
  check is its last tick (fail when older than three intervals, at least 5 minutes). A done task
  shows as stopped with its exception. The three event-log engines run one
  loop (`slate/engine.py`), which reports every step to `monitor.engines`: a running engine whose
  last step failed is a warning, and one that failed `SLATE_HEALTH_ALERT_AFTER` steps in a row is
  failing and records `health.alert` with check `engine:<name>` (then `health.recovered`), like a
  poller. One event or one delivery that cannot be handled is skipped or marked failed inside the
  step and logged, so it never stops the engine.
- **From the database:** failed/partial `automation_runs` in the last day (any is a warning), push
  and email deliveries pending (`push_pending`, `email_pending`; 200 or more is a warning), engine
  lag (events after each `engine_cursors` row, counted up to 10,000; 1,000 or more is a warning),
  database + WAL size, blob bytes (attachments, doc files, chat files), event and item counts
  (`access.count_events`, also `/stats`: what the reader may see, so events about other people's
  unshared views and templates are left out; an admin's number comes from an index and opens only
  the events about views and templates), free disk (warn under 1 GB, fail under 200 MB). The `push`
  cursor is the shared attention walk (`attention.release`, `docs/notifications.md`), so its lag is
  how far alert collection is behind for every channel; the `email` cursor is moved to the newest
  event on each step and stays near 0. The page's tiles show engine lag; pending counts appear only
  in the Queues check's detail once they warn.
- **Agent errors and latency checks:** 5xx answers in the last hour to more than one account fail
  `agents:errors`, and to one account warn (one caller can send something that breaks; the public
  verdict does not turn on it). A 503 is not counted: a feature that is off, or busy. A token
  with at least 10 calls and an error rate of 20 % or more warns; p95 at or over
  `SLATE_HEALTH_SLOW_MS` warns `latency`.
- **Backups.** `backup.sh` and `slate backup` record every run in `backup-status.json` next to
  the database (`ok`, `at`, `detail`, `last_ok_at`). For file-based databases, the report includes
  a `backups` section and a Backups check: warn when `backup-status.json` is missing or unreadable,
  and fail when the last run failed or the last good backup is older than 36 hours.
- **Quarantined events.** When an event-log engine (`automations`, `push`, `email`) hits a non-SQL
  handler exception, `service/cursors.py` writes a durable `poison_events` record and advances the
  cursor. The report includes `quarantined_events` and warns on the `quarantine` check while any
  unreplayed poison event remains; owners and admins can replay them via
  `POST /api/v1/health/quarantine/replay`. Before replaying, check any `uncertain` webhook deliveries
  (`state-machines.md#webhook-delivery-and-event-quarantine`) so an external action is not repeated blindly.
- **Latency**: `fastlane.stats.overall()` merges the kept samples of every route (the same
  1,000-per-route samples `/stats` uses).
- **The board** reloads the report on a `health.*` event at once and after any other event at most
  every 15 s (no polling, rule 6), plus a Refresh button. Cmd+K "Go to Health" and the Health
  entry in Settings are hidden from non-admins (`board.canManage`); the server refuses them
  with 403. The report is reachable as `GET /api/v1/health`, MCP `slate_health` and the page;
  `GET /health` is the verdict alone.

The authenticated report adds three checks for its viewer: `push_failed_24h`,
`push_removed_7d` and `questions_open_24h` (each warns when not 0, so they move the viewer's
verdict, not the unauthenticated `/health` one). Push failure counts use the terminal
receipt timestamp. Device removals use `push.expired` events, and question counts include
only currently open questions the viewer can read.

Tests: `tests/test_health.py`, `tests/test_event_counts.py`, `tests/test_healthz.py`,
`tests/test_engines.py`, `tests/test_scheduler.py`, `tests/test_backup_status.py`; the page is
`web/e2e/health.spec.ts` and `web/src/components/health/HealthPage.test.ts`.
