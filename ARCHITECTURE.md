# Slate: how it works

Start with the [feature map](FEATURE-MAP.md) to locate a workflow, then use the
[topic index](#topic-docs-the-rest-of-the-internals) for its contracts. For a first install
see the [README](README.md), for every other way to run Slate the
[installation guide](docs/install.md); for controls see the [user guide](USER-GUIDE.md).

## What Slate is

A single-process task service (FastAPI + SQLite) with three doors onto the same service layer: a
REST API at `/api/v1`, an MCP server at `/mcp` (and a separate stdio client over REST), and a Svelte board at `/` fed live by
Server-Sent Events. Primary users are agents; the board is for the people who own the work.

## Architecture

```
            ┌──────────── one process (uvicorn) ────────────┐
 board ──SSE┤  api/ routers ─┐                               │
 agents REST┤                ├─► service/ (apply_change) ─► SQLite (WAL)
 agents MCP ┤  mcp_server ───┘        │                      │
            │  scheduler (asyncio tick): recurrence, due     │
            │  events, reminders, ...                        │
            │  engines (automations, push, email)            │
            │    ◄── events table                            │
            └───────────────────────────────────────────────┘
```

- `service/` is the only module allowed to write to the database. Every product change goes through
  `apply_change()`, which records the `events` row and publishes a wake notice to the in-process
  event bus. The bus wakes the SSE streams, long-poll waits, and the automations, push and email
  engines (which each read durable rows from the `events` table after their own cursor), and
  delivers id-less transient notices (`item.activity`, `updates.available`).
- Routers and the MCP server are thin: validate input, call a service function, shape output.
- Background asyncio tasks start in `lifespan` and are registered with `monitor.track`: the
  scheduler (twelve hooks on one tick: recurrences, due events with failed-run retries,
  stale badges, stalled cards and returning Parked cards, reminders, escalation, digest, trash purge, lease expiry,
  chat-turn expiry, doc-turn expiry, session-expiry notices, the sweep of unsent chat files, update checks),
  plus the automations, push and email engines. A thread warms the item cache, and a task that is not tracked takes the server's own objects out of garbage collection ([`docs/fast-lane.md`](docs/fast-lane.md), "Frozen heap"). The tick and the three engines have separate enablement; disabling the scheduler alone does not stop the engines.

### Modules

`ls src/slate src/slate/service src/slate/api` is the list of record; this table says what each
one is for. Routers in `api/` are thin (validate, call a service function, shape output) and are
mounted in the order of `api.MODULES`; `api/events.py` and `api/recurrences.py` are mounted by
`app.py` through their own `install(app)`.

| Path | What it is |
|---|---|
| `app.py` | `create_app()`: the REST routers, the MCP app at `/mcp`, the middleware (fast lane, runner protocol check, and outermost the request body cap), `BoardFiles` (the built board, security headers), `/healthz`, `GET /health` (cached 10 s), `/docs` (Swagger UI pinned by version and SRI, under its own CSP; no ReDoc), the lifespan (MCP session manager, scheduler, automations, push, email, cache warm-up, heap freeze). |
| `settings.py` | `Settings` (pydantic-settings, `SLATE_*` env vars; every one is listed in `deploy/server/env.example`, and the root `env.example` is the short starter for a first run). |
| `db.py` | Engine, `SessionLocal`, `get_session`, `read_blob` (a piece of a stored file), the write-guard hooks on every `Session`, `SerialCursor` ([`docs/fast-lane.md`](docs/fast-lane.md)), `SharedConnection` (the tests' one in-memory connection, used by one thread at a time: [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md)). |
| `models.py` | Domain and bookkeeping tables (agent connections are in `connection_models.py`), SQLAlchemy 2 `Mapped` style, `UTCDateTime`, enums, the SQLite triggers (`TRIGGERS`) and FTS5 virtual tables (`FTS_INDEXES`). |
| `ids.py` | `new_id()` 12-char base62 keys; `new_event_id()` time-ordered ids for events and messages. |
| `dates.py` | `parse_when()` (the date rule), `local_day_bounds()`, `run_at()`, `overdue_at()`, `is_date_only_input()`. |
| `crypto.py` | AES-GCM for automation signing secrets and saved AI credentials under `SLATE_SECRET_KEY`. |
| `rrule_text.py` | One RRULE in plain English (`describe`). |
| `scheduler.py` | The asyncio tick loop, its hooks, and registration of the automations, push and email engines ([`docs/recurrence.md`](docs/recurrence.md)). |
| `outbound.py` | The one outbound POST (automation webhook actions and Web Push): resolve once and connect to the checked address, one wall-clock deadline, capped drain; the signature headers. |
| `engine.py` | The one bus-woken loop those three engines run; reports each step to Health. |
| `webpush.py` | Web Push protocol: VAPID, ES256 JWT, aes128gcm. |
| `mailer.py` | SMTP delivery for the email notification engine (`service/email.py`). |
| `fastlane.py` | `Timing`, `GZip` (not for stored files that are compressed already), `Conditional` (ETags from the event cursor, `CACHEABLE`). |
| `wire.py` | The HTTP connection below the app: a client that sends no request is cut off, how many connections are open at once, and a stopping server ends its long-polls and gives other requests 10 s. On Windows, the event loop that keeps listening when a client is gone before it is accepted. |
| `extract.py` | Reading an uploaded file's text and tables, run as a process of its own with limits on time and memory ([`docs/collaboration-security.md`](docs/collaboration-security.md#extraction-cap)). |
| `batch.py` | `/batch` and `slate_batch`: many MCP actions in one request, atomic by default. |
| `ratelimit.py`, `presence.py`, `monitor.py` | In-memory per-token buckets and `Slots` (how much one account, and everyone, has going on at once), who is around, what the Health page counts. |
| `liveactivity.py` | In-memory lines a run posts about what it is doing now; sent to boards as id-less `item.activity`, and kept with the run's answer when it finishes (`comment_runs`). |
| `mcp_tools.py`, `mcp_server.py`, `mcp_stdio.py` | The MCP tool table, the server, and the `slate-mcp` command, which imports the standard library only ([`docs/mcp-server.md`](docs/mcp-server.md)). |
| `docgen.py` | Generates [`docs/agents/reference/`](docs/agents/reference/) (`uv run slate docs`); `EVENT_DOCS`. |
| `build.py` | The build revision (`rev`, `commit`, `commits_ahead`) on `/healthz`. |
| `cli.py` | `slate serve`, `migrate`, `backup`, `restore`, `docs`, `check-targets`, `reset-owner`. |
| `connection_models.py`, `runner_compat.py` | Agent connection rows; the runner protocol floor (426 for old runners). |
| `service/core.py` | `apply_change()`, `one_change` (a whole function under the write lock, for one that looks before it writes), `Actor`, the write guard, `BOOKKEEPING`, `event_payload()`. |
| `service/bus.py` | In-process pub/sub the stream and engines wake on. |
| `service/fanout.py` | Whom an event may concern: the newest events, read once for every connected agent ([`docs/live-stream.md`](docs/live-stream.md#one-read-for-every-agent)). |
| `service/catchup.py` | The cards a board that was away must fetch again, as its reader may see them ([`docs/live-stream.md`](docs/live-stream.md#catching-a-board-up)). |
| `service/errors.py` | `NotFound`/`Conflict`/`Invalid`/`Forbidden`/`Gone`/`Busy`/`Unavailable` → 404/409/422/403/410/429/503. |
| `service/accounts.py`, `sessions.py`, `collaboration.py`, `connections.py`, `human_auth.py`, `oauth.py`, `oauth_server.py` | Accounts, expiring tokens, human browser sessions (including API-token session exchange bound to `source_token_id`), bootstrap guard and owner recovery; guest-session expiry notices; unified member/guest invitations and cookie sign-in; agent pairing; Argon2id passwords, magic links and OIDC sign-in; OAuth 2.1 PKCE client registration, HttpOnly `slate_oauth_consent` cookie and code exchange for remote MCP and OAuth server primitives. |
| `service/access.py`, `permissions.py`, `audit.py` | Roles, shares (including private-section Partner level), token limits and the two enforcing hooks; the writes behind them; the audit log ([`docs/permissions.md`](docs/permissions.md)). |
| `service/agent_rules.py` | The agent deny-list: a fixed vocabulary of actions agent accounts may never do, whatever their token or role (`check`, `check_read`); people are never affected. Served at `GET`/`PUT /settings/agents`. |
| `service/guests.py` | What a project's guests may do with the workspace's agents: guests reach only their project's agent, never a workspace agent, and do not see members-only chat. |
| `service/ai_settings.py` | Workspace AI provider settings (`GET`/`PUT /settings/ai`, `/models`, `/test`, `/oauth/*`): encrypted API keys and ChatGPT OAuth tokens under `SLATE_SECRET_KEY`, live model discovery, and `.env` fallback. |
| `service/aiadd.py` | [AI add](docs/core.md#ai-task-creation): access-scoped context, per-account rate/daily caps, 1,024-token output cap, default guest block on paid cloud providers, provider dispatch, local fallback, task creation and adoption into a repeat rule. |
| `service/sections.py`, `lists.py`, `custom_fields.py`, `tags.py`, `views.py`, `favorites.py`, `colors.py` | Structure, project sections and their computed `next_step` (`GET /projects`), statuses (`move_item_to_status` decides `completed_at`), list-scoped custom fields and item custom field values (`text`, `dropdown`, `number`, `checkbox`), tags, saved views (including toggleable, reorderable and resizable Table/List `columns` and `column_widths`), favorites; the colour check for sections, statuses and tags. |
| `service/items.py`, `item_cache.py`, `links.py`, `trash.py`, `export.py`, `search.py`, `revert.py` | Items and their views; the cached view JSON; dependencies and the derived blocked state; trash and purge; JSON/CSV export and the owner's whole-database backup copy; one search; revert from the log. |
| `service/templates.py`, `importer.py`, `feeds.py` | Reusable task and list templates (`POST /templates/from-item/{id}`, `POST /templates/from-list/{id}`, `POST /templates/{id}/apply`); bounded CSV task import with preview/validation (`POST /lists/{id}/import/csv`); per-account revocable read-only RFC 5545 ICS calendar feeds (`/me/calendar-feed`, `/feeds/ics/{token}`). |
| `service/comments.py`, `checklists.py`, `attachments.py`, `watchers.py`, `activity.py` | The task window's parts ([`docs/task-window.md`](docs/task-window.md)). |
| `service/item_reads.py` | Comment dots: when each account last opened each item ([`docs/board.md`](docs/board.md)). |
| `service/attention.py` | Notification loudness, quiet periods and question escalation ([`docs/notifications.md`](docs/notifications.md)). |
| `service/today.py`, `inbox.py`, `checkin.py`, `brief.py` | Today, Later and Parked cards, and the weekly sweep (`GET /today/sweep`); the inbox derived from events; the agent check-in; the paste-ready brief. |
| `service/reports.py`, `work.py`, `agents.py`, `chatwake.py`, `turns.py` | Agent badges, the card's standing line and asking a person (the one rule: waiting on a person needs a question), the work loop, its run endings and leases, the roster and plan, chat- and doc-mention wakes and their shared turn lease ([`docs/agents-work-loop.md`](docs/agents-work-loop.md)). |
| `service/recurrences.py`, `due.py`, `reminders.py` | Rules and the materializer; due events, the run stage, the retries of failed runs, stale badges and stalled cards, and unparking at the workspace agent start time; reminders and the digest. |
| `service/automations.py`, `push.py` | The automation engine step and vocabulary; push subscriptions and the push engine step. |
| `service/cursors.py` | Engine cursors and the event walk shared by automations, push and email. |
| `service/chat.py` | Channels, messages, threads, reactions, exact read exposure ([`docs/chat.md`](docs/chat.md)). |
| `service/chat_files.py` | Files on chat messages: upload to a channel, send with a message, read where the message is read ([`docs/chat.md`](docs/chat.md), "Files on messages"). |
| `service/doc_pages.py`, `doc_files.py`, `doc_threads.py` | Page and drawer trees, versions, links and views; uploads, file revisions and text extraction; discussion, review and file comparison ([`docs/docs-and-files.md`](docs/docs-and-files.md)). |
| `service/health.py` | The health report. |
| `service/updates.py` | Self-update checks (`stable` GitHub Releases or `main` branch, cached 20 min), periodic scheduler polling with live admin-only `updates.available` SSE broadcasts, and optional one-click updates through the host updater helper (`scripts/slate_updater.py`). |
| `service/workspace_settings.py` | Workspace schedule settings (`GET`/`PUT /settings/schedule`): workspace timezone (saved by first-run setup when `SLATE_TIMEZONE` is unset), default date-only due time (`17:00`), and date-only agent start time (`06:00`), synced into `dates.py` at startup and on change. A change of zone or default due time re-anchors every stored date-only due date to its same day (`item.due_realigned`). |
| `api/auth.py`, `api/schemas.py`, `api/uploads.py`, `api/longpoll.py` | `require(scope)` and the `Auth` aliases; the core request/response models and the text-field limits; the app-wide request body cap (`BodyLimit`), counted raw upload bodies, and `file_response`, the safe response every stored file is served with, a piece at a time; the long-poll helpers. |
| `api/*.py` (the rest) | One router per resource: accounts, auth_human, oauth, connections, collaboration, permissions, sections, lists, items, comments, checklists, attachments, tags, today, views, favorites, inbox, chat, links, stats, batch, agents, checkin, work, automations, reminders, docs, doc_comments, templates, importer, feeds, data (export, backup, empty trash), health, search, settings (workspace inbox, AI settings, agent rules, finish review and updates); plus `events` and `recurrences`. |

## Schema notes

SQLite holds the work, file bytes, settings, version history, delivery records and cursors.
The app uses WAL, foreign keys, a five-second busy timeout and UTC timestamps. Keep a single
server process per database: write ordering, live subscriptions, cache invalidation, presence,
rate limits and worker coordination rely on process-local state. More HTTP workers are not a
scaling switch. For reusable work and subscriptions see [templates, CSV and calendar feeds](docs/core.md#templates-csv-and-calendar-feeds). See [storage and migration rules](docs/core.md#schema-notes) and
[large-board reads](docs/fast-lane.md#performance-at-scale).

## Service layer and the event log

For example, completing a blocker starts at `api/items.py`, enters `service/items.py`,
then `service/lists.py` handles status, dates, open questions and recurrence. The outermost
`apply_change` flushes and settles dependency changes, commits once, invalidates affected
item views and publishes events in order. The blocked card may change even when the caller
can only see the blocker. **Filter delivery for each reader**, not just for the writer.

See [write guards, exemptions and event coverage](docs/core.md#service-layer-and-the-event-log),
[replay and catch-up](docs/live-stream.md) and [state transitions](docs/state-machines.md).
The durable event ID is the resume point; transient activity lines have no ID. A disconnected
client may miss those lines without losing the recorded task changes.

## Core REST and the item rules

[Task contracts](docs/core.md#core-rest-and-the-item-rules) cover filing defaults, moves,
query filters, date-only deadlines, Today, external references and adding endpoints. For
[AI task creation](docs/core.md#ai-task-creation), distinguish parsing from running an agent.
For the exact wire surface see the [REST](docs/agents/reference/rest.md),
[MCP](docs/agents/reference/mcp.md) and [event](docs/agents/reference/events.md) references.

## Auth

[Authentication](docs/core.md#auth) establishes account, token scope, actor and source.
Browser sessions use `HttpOnly` `SameSite=Strict` `slate_session` cookies (including exchanged
API tokens bound to `source_token_id`); `Source.ui` requires an unrestricted human cookie plus
both board headers, and SSE streams accept Bearer or cookie auth only (no `?token=` query
parameter). [Permissions](docs/permissions.md) narrow the rows and fields the caller sees and the
changes they may make. A valid credential is not a workspace-wide grant. Test a new read
with a guest and a restricted token, including streamed, search and export representations.

## Run / test / build

Use Python 3.12, uv and the locked dependencies. For the board use Node 22 as in CI or a
compatible newer version. Run from the checkout root on an isolated development database:

```sh
uv sync --frozen
uv run slate migrate
uv run slate serve
```

The default database is `data/slate.db` relative to the working directory. Set
`SLATE_DATABASE_PATH` before migration and keep it the same when serving. For encrypted credentials, signing and Web Push, supply a persistent
`SLATE_SECRET_KEY` or preserve the generated `.secret_key` beside the database, and back it up separately. [All server settings](deploy/server/env.example)
use environment variables or `.env`; the [portable Docker setup](docs/install.md#settings) passes on what
you add to its `.env`, except the database location and private outbound targets, which its Compose file
sets. [Claim a new database](docs/install.md#claim-the-server) with the setup secret. Check
`http://127.0.0.1:8000/healthz` and `/docs` (`/openapi.json` works without the Swagger CDN).
`uv run uvicorn slate.app:app --reload` is an alternative after migration, not a second server.

In another shell, run `cd web`, `npm ci`, then `npm run dev`. Open the URL Vite prints.
It proxies `/api` and `/mcp`, not the root health probes. For the production-style board,
run `npm run build` in `web/` and set `SLATE_STATIC_DIR` to the absolute path of `web/dist`
when starting the API. Without a static directory the API works but `/` is not the board.

### Verification

```sh
uv run ruff check .
uv run ruff format --check .
uv run slate docs --check
uv run pytest -q
uv run pytest -q integrations
uv run pytest -q clients/python/tests
cd web
npm ci
npm run check
npm run build
npx playwright install chromium
npm test
```

`npm test` runs Vitest then Playwright, **not** a build. `npm run test:unit` and `npm run e2e`
run each separately. Browser tests recreate `web/.e2e`, use the built board and start a
real, isolated server on loopback (default 8765; override `SLATE_E2E_PORT`). Never use that
directory for real data. CI also checks the main Python suite without optional integrations,
[load budgets](docs/PERFORMANCE.md) and [repository safeguards](docs/repository-checks.md).

For a new behavior trace a [feature](FEATURE-MAP.md) from control to route to service and back
through the event reducer. Cover the service change, scope and guest behavior, REST/MCP parity
and the board path. Update the corresponding guide and feature links. Regenerate the reference
with `uv run slate docs` after changing an interface or event, not by editing its output.

## Deploy

Choose the [portable Compose or wheel path](docs/install.md#choose-an-installation) or the
[Linux host runbook](deploy/server/RUNBOOK.md). Both Docker paths migrate before serving.
Portable Compose can pull a published image; the host service builds its own checkout and
provides backups and optional [in-app updates](deploy/server/RUNBOOK.md#updates-from-the-board).
Never use a portable Compose command to update the host service.

Check `/healthz` for database connectivity, version, commit, revision, `commits_ahead`,
board asset, scheduler tick age and minimum runner protocol. A null tick age can mean disabled
or not yet run. For stalled work use [Health](docs/health.md): `/health` is a cached summary
(503 on failure), not the build probe. Use the authenticated report and `/api/v1/stats` for details.

## Gotchas

- Inside `apply_change()`, any query autoflushes. Change an object only *after* the queries you
  need, or pass it through `cx.*` first, or the flush sees an uncovered write (`WriteWithoutEvent`).
  Example: build a body version before assigning the new body.
- `lists.default_status_id` <-> `statuses.list_id` is circular: tests drop the schema with `PRAGMA
  foreign_keys=OFF` (see `tests/conftest.py`).
- `tzdata` is an explicit dependency so `zoneinfo` works on Windows and slim images.
- Docker builds need no host Node installation. The server wheel omits the compiled board.
- For `web/` use Node 22 or later (CI uses 22); on a machine with several Node runtimes, pick the system one explicitly.
- The `client` test fixture and the `db` fixture share one in-memory SQLite (`StaticPool`);
  `fresh_schema` recreates it per test. Seed data through service functions; raw `engine.begin()`
  SQL is only for tests that probe database constraints.
- A test that writes through a bare `Session` will hit `WriteOutsideChange`. That is the guard
  working; use a service function or `apply_change()`.
- `Dropdown float` moves its panel under `<body>` (the `portal` action) and positions it with window
  coordinates. Inside its owner it would be trapped: a sticky table cell (`td.t-title`, z-index 2)
  is a stacking context, so later rows would paint over the ⋯ menu, and `.tw`'s `translate` makes
  it the containing block for fixed children, so the task window's Move picker would draw off the
  window. Locate a floating panel from `page`, not from the card or row. E2E visibility checks miss covered or
  clipped panels; `web/e2e/move.spec.ts` hit-tests with `elementFromPoint` at 1920×1080.
- Board select boxes (`Card`, `ItemRow`, `TableRow`): never `preventDefault()` a checkbox click. The
  browser then restores the old tick after the handler, Svelte thinks `checked` is already current,
  and the box stays blank. Let the click tick it and set `checked` from `board.selected` after
  `toggleSelect`. `.shell.selecting` (anything selected) shows every box, phones included. On a card
  the box is `.card-select`, a chip half outside the top-left corner (clear of the title, the
  "Subtask of" line and the subtask link at 16px down); `.cu-board .cards` has top padding so the
  column's scroll does not clip it on the first card, and the column head gives up the same. A
  card's ⋯ mounts on first focus, so an empty `.card-more-slot` holds its place; without it the
  first tap on a phone moves Complete under the finger.
- SQLite + many concurrent agents: WAL mode, one process write lock, and a connection pool that
  never makes a caller wait (`db.POOL_SIZE` kept open, more opened on demand). `require()` hands
  the request's connection back once the token is checked, and long-polls end their read before
  they wait, so a request holds a connection only while it queries. Never hold a session's
  transaction open across an `await` on anything but the database. Long transactions are the
  enemy; keep service functions short.
- The board's `EventSource` listens to an explicit list of event types
  (`web/src/lib/board/events.ts` `EVENT_TYPES`). A new event type is silently never heard until it is added there; the symptom is
  "the write succeeds, nothing live-updates". `tests/test_board_event_types.py` fails when the list
  is incomplete; add the type there in the same change as `docgen.EVENT_DOCS`.
- A check made before `apply_change()` can be out of date when the write happens. A function that looks
  before it writes takes `@one_change` ([`docs/core.md`](docs/core.md#service-layer-and-the-event-log)).
- `apply_change()` holds the process write lock from the outermost entry to the last publish, so never
  `await` or block on I/O inside it ([`docs/live-stream.md`](docs/live-stream.md) says why the lock exists).

## The front page

`README.md` is the repository's front page and the server package's readme. Its sections, in order:

1. **Pitch:** what Slate is, who it is for, why it is different, and a screenshot. It changes only when
   the maintainers agree on the new words.
2. **How it works,** in plain words.
3. **Highlights,** grouped by what a person can do. Add and improve; a highlight is never silently removed.
4. **What's new:** the latest published release in a few lines, replaced each release. Older news lives in
   `CHANGELOG.md` and the release notes, and what still matters later is also a highlight.
5. **Install and first steps:** one recommended path, from nothing to a claimed board with a first agent.
6. **Guides and licence.** Long reference detail belongs in a guide, linked from the page; installation
   detail is in [`docs/install.md`](docs/install.md).

Write it proud and concrete, for someone who has never seen Slate, without hype. Every claim is true of
the published release; merged work that is not in a release waits for it. Before merging a change to it:

- Compare it with the page at the last release tag. Every highlight there is still on the page, reworded
  or merged, or the pull request names it and says why it went:

  ```sh
  git show "$(git describe --tags --abbrev=0 --match 'v*'):README.md"
  ```

- Run each command it shows, on a throwaway copy with its own Compose project name, port and volume.
- Keep the headings other files link to (`git grep "README.md#"`).
- Retake `docs/assets/slate-board-dark.png` and `slate-board-light.png` when the board looks different: the
  published release, both themes, and an invented workspace that shows an agent at work, a card that needs
  someone and a finished one. Compress them, and check that the status colours survive.

At a release, replace What's new, move what lasts into Highlights, and check the description and topics on
GitHub against the pitch.

## Topic docs (the rest of the internals)

Each feature's internals live in one file under `docs/`. Paths are relative to the repository root.

| Topic | File |
|---|---|
| Storage, service layer, event guard, CLI-independent task rules, date handling, queries, authentication and AI add | [`docs/core.md`](docs/core.md) |
| Agents: reports, presence, the work loop and agent stream, run endings (ask, answered, failed and its retries), Run now and the due gate, the runner, Asks, wake modes and Copy brief, the card conversation, chat and doc mentions that wake an agent, the agent plan, pickup evidence ("Agent reports", "Agent work loop and agent stream", "Run now, the due gate and the runner") | [`docs/agents-work-loop.md`](docs/agents-work-loop.md) |
| Agent kit: onboarding, Add my agent, the generated reference, Python/TypeScript clients, the Slate skill installer, chat apps, agent connections and the portable install, the optional adapters | [`docs/agent-kit.md`](docs/agent-kit.md) |
| Live event stream and polling: the write lock, the replay/subscribe seam, slow consumers ("Live event stream and polling"; "Event types" is in the write guard guide; the board's side is [`docs/board.md`](docs/board.md), "Live stream and catch-up") | [`docs/live-stream.md`](docs/live-stream.md) |
| MCP server: the tool table, the two bindings, auth over HTTP, stdio, how to add an action ("MCP server") | [`docs/mcp-server.md`](docs/mcp-server.md) |
| Recurrence engine and scheduler: rules, DST, the cursor, `materialize`, copy and scheduling options, preview and adopt, the hook list and due events | [`docs/recurrence.md`](docs/recurrence.md) |
| Fast lane, batch and performance at scale: ETags, projections, `views: "final"`, `SerialCursor`, the item cache ("Item cache"; "Querying items" is in the task contracts) | [`docs/fast-lane.md`](docs/fast-lane.md) |
| The board's views and layouts: structure editors, the views engine, Board/List/Table, favorites and dependencies | [`docs/views.md`](docs/views.md) |
| Task window, drafts, palette and quick add, My Work, inbox, undo, one search, revert ("Task window") | [`docs/task-window.md`](docs/task-window.md) |
| Design system, polish, phone and installed app: tokens, motion, icons, the Settings page, the Quiet glass style, the build revision, PWA, touch drag, share target ("Scoped class names"; "The date rule" is in the task contracts) | [`docs/design-system.md`](docs/design-system.md) |
| Automations | [`docs/automations.md`](docs/automations.md) |
| Notification loudness, quiet hours, escalation, reminders, the digest, push receipts, email and delivery choices | [`docs/notifications.md`](docs/notifications.md) |
| Docs & Files: pages, file docs, drawers, threads, compare, facts, collaboration correctness, extraction caps | [`docs/docs-and-files.md`](docs/docs-and-files.md) |
| Trash, Archive page, export, backup, duplicates | [`docs/trash-and-export.md`](docs/trash-and-export.md) |
| Chat, files on messages and agent chats | [`docs/chat.md`](docs/chat.md) |
| Permissions: roles, shares, private lists, limited tokens, the audit log, the agent action deny-list | [`docs/permissions.md`](docs/permissions.md) |
| Private shared projects and guest sessions | [`docs/collaboration.md`](docs/collaboration.md), with [`docs/shared-project-collaboration.md`](docs/shared-project-collaboration.md) and [`docs/collaboration-security.md`](docs/collaboration-security.md) |
| Health and observability | [`docs/health.md`](docs/health.md) |
| The board's module map, views, store and reducer, live stream catch-up, writes, comment dots, quick-add grammar and test recipe | [`docs/board.md`](docs/board.md) |
| State machines: every set of states (agent badge, work lease, chat and doc turns, the delivery queues, connections, a task's place, due stages), the one rule that reads each, and what moves it | [`docs/state-machines.md`](docs/state-machines.md) |
| Repository checks: the private-terms check, the hooks, CI rules, how a check measures speed, how rule 5 is tested | [`docs/repository-checks.md`](docs/repository-checks.md) |
| Measured performance story | [`docs/PERFORMANCE.md`](docs/PERFORMANCE.md) |
| Release notes | [`docs/RELEASE-NOTES.md`](docs/RELEASE-NOTES.md) |
| Installing and running Slate: Docker Compose settings, claiming, data, backups, volume ownership, updates and HTTPS; the Python wheels; the runner and adapters from a wheel | [`docs/install.md`](docs/install.md) |
| Connect your own agent (user flow) | [`docs/connect-your-agent.md`](docs/connect-your-agent.md) |
| Agent-facing docs (hand-written pages and the generated reference) | [`docs/agents/`](docs/agents/) |
