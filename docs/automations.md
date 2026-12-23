# Automations

ClickUp-style rules, the engine that runs them over the event log, and the run log. Rules are
set up through the REST API and the MCP tool; the board has no builder page. The feature is
frozen: the engine keeps running rules but gains no features.

## Automations

ClickUp-style "when this happens, if these hold, do that" rules.

- **Rule** (`automations` table): name, scope (`list_id`, else `section_id`, else every list),
  `trigger_json` `{type, ...}`, `conditions_json` `[{field, op, value}]` (0-10, all must hold,
  judged on the item as it is when the rule runs), `actions_json` `[{type, ...}]` (1-10),
  `enabled`. A workspace keeps at most 200 rules (`MAX_RULES`). The
  vocabulary is `service/automations.py` `TRIGGERS`/`CONDITION_FIELDS`/`ACTIONS`, served as `GET
  /automations/catalog` so agents and scripts build rules from one list. Validation names handles,
  tags, priorities and lists in plain English (handles and tag names are normalised on save).
- **Engine**: `automations.process(session, send=)` reads every event after the `engine_cursors` row
  `automations` (first start = newest event, so history is never replayed), drains any pending
  `webhook_outbox` rows, runs the rules each event fires, and moves the cursor past every event,
  committing right after each run and once per page otherwise. Each local action commits its side
  effects and its `(automation_id, event_id, action_index)` receipt in `automation_action_receipts`
  atomically, so a crash mid-rule never replays an already-committed action. External webhooks are
  enqueued in `webhook_outbox` with a stable `X-Slate-Idempotency-Key` before delivery; ambiguous
  transport failures (such as a read timeout or protocol error) are marked `uncertain` and surfaced
  in Health rather than blindly replayed. An event whose handler raises a non-SQL exception is
  quarantined in `poison_events` (visible in Health and replayable via
  `POST /api/v1/health/quarantine/replay`) so the engine keeps advancing. While no rule is enabled
  the cursor jumps to the newest event, so enabling a rule never replays what happened while it was
  off.
  The scheduler registers the step with `engine.run`. The shared loop runs it in a worker
  thread, wakes it on bus events, and polls every 5 s as a backstop. The engine runs when
  `SLATE_AUTOMATIONS_ENABLED` (default on; off in pytest; on in the board e2e, which keeps the
  scheduler off).
- **Actor**: actions run as the `slate` system agent, `source=system`, `session_ref=automation:<rule
  id>`. The board's activity column says "by automation “<name>”" from the session_ref. **`system`
  events whose session_ref starts with `automation:` never fire rules** (ClickUp's rule too): no
  loops, no chains. No caller can send such a ref (`core.check_session_ref`). When an agent wrote the
  rule or pressed Run now, `Actor.agent_id` names it, and a card the rule finishes is held for a
  person's OK as that agent's own done would be.
- **The author's rights at run time.** `run_rule` reads and acts as the rule's author is now
  (`access.reading_as(author)`), not as when the rule was saved: a disabled author, or one who
  cannot see the task (a removed share, a private list inside the rule's section), gets no
  payload and no change, only a `failed` run naming why; each action is checked by
  `apply_change` against the author's access (and a guest author's rule cannot steer a
  workspace agent), while the events still carry the system actor. Changing what a rule does
  (trigger, conditions, actions, scope) therefore lends its author's access: only the author, an
  admin, or a member who edits every list it covers may (`_require_reach`); anyone who edits the
  scope may rename it or switch it.
- **Guests** (`guests.py`). A rule a guest wrote, or one a guest's change set off, gives a workspace
  agent no work and mentions none; the refusal is in the run log. A guest's rule fires only on
  events its author's own live board shows (`_guest_author_sees`), so never on a workspace agent's
  comment or report. `{actor}` reads "someone" when a workspace agent set the rule off on a list a
  guest reads. A mention is only what the rule's author typed: an `@name` in a `{title}` notifies
  nobody.
- **Each action is its own change** (`_do()` calls the ordinary service functions: `update_item`,
  `bulk_update` for moves, `add_comment`, `archive_item`), so one failing action (a status the
  item's list lacks) is logged and the rest still run. An unexpected error's text goes to the
  server log only; the run names its kind. A run is `ok`, `partial` or `failed`.
- **Run log** (`automation_runs`): one row per run with per-action `{action, ok, detail}`,
  `event_id`, `triggered_by` (whose change fired it, or who pressed Run now). `GET
  /automation-runs` and `/automations/{id}/runs` list only runs of rules the caller can see on
  tasks it can see; for a guest, a workspace agent who triggered a run is null and a result
  naming one reads as just its action. Bookkeeping (`core.BOOKKEEPING_MODELS`), pruned after 30 days row by row (the write guard refuses
  bulk DELETE outside a change). `GET /automations` adds `run_count`, `last_run_at`, `last_status`,
  so it is **not** in fastlane's `CACHEABLE`.
- **`webhook` action**: a JSON POST `{automation, event, item}`, built through the rule author's
  read filter (`access.reading_as`: no link to a list the author cannot see) whoever set the rule
  off, Run now included, because the author chose where it goes; a disabled author, or one who
  cannot see the task, sends nothing. It carries
  `X-Slate-Automation` and
  signature headers (`X-Slate-Timestamp`, `X-Slate-Signature-V2` over
  `<timestamp>.<body>`, the body-only `X-Slate-Signature`; `outbound.signed_headers`), keyed by
  the rule's own secret. It goes through `outbound.post`: the address checked is
  the address connected to, and one deadline covers the whole exchange. The secret (`whsec_…`) is made when a rule first
  gets a webhook action (create or update), stored encrypted in `automations.secret_enc` (in
  `core.SECRET_COLUMNS`' `secret_enc`, so never in an event), returned once as `webhook_secret`, and
  replaced by `POST /automations/{id}/secret` (`automation.secret_rotated`, no secret material).
  Needs `SLATE_SECRET_KEY` (else 503). One attempt, 5 s timeout, outside any write transaction; the
  result goes in the run. URLs pass `outbound.validate_url`. Public addresses
  require HTTPS. Private targets require `SLATE_OUTBOUND_PRIVATE_TARGETS`.
- **Who reads a webhook address.** An address often carries a secret, so only the rule's author
  and admins (`access.is_admin`) read it in full. Everyone else gets each `webhook` action with
  its `url` cut to `scheme://host[:port]` (`access.masked_hook_urls`), in `GET /automations`, MCP
  and the `automation.*` events (stored history through `access.event_snapshots`, live payloads
  through `EventGate.project`). A member who edits the rule's actions
  and sends a webhook action back with that host-only `url` keeps the hidden address (the
  webhook at the same position first, else the first on the same host); any other `url`
  replaces it.
- **Run now** (`POST /automations/{id}/run {item_id}`, MCP `run`): the actions on one item, skipping
  trigger and conditions. Requires edit access on both the rule's scope and the item's list,
  verifies the item is within the rule's scope, and executes actions under the caller's active
  access rather than the rule author's. A webhook still reads as the author.
- **Triggers on items in archived lists or sections, and archived items, do nothing.** `moved_in`
  fires only when the item comes from a list outside the rule's scope.
- **`agent_reported {state?}`** fires on `item.reported` only when the agent's badge state changes
  (`before.state` differs from `after.state`; `state` is one of `reports.STATES`: `working`,
  `blocked`, `review`, `failed`, `done`, `idle`); a new note or progress in the same state does
  not fire it, and with no `state`
  it fires on any change. A list can use it to move a card to its own active column when an agent
  starts working, while the badge itself stays a flag.
- **Board**: no automations page (`#/automations` opens Everything). The task window's activity
  names the rule behind a change ("by automation “…”") from the event's `automation:<id>`
  `session_ref`; `lib/automationref.svelte.ts` reads the rule names once (`GET /automations`) when
  an activity first needs one. The Health page lists the last day's failed and partly failed
  runs by rule name.
- **REST** (`api/automations.py`): `GET /automations/catalog`, `GET|POST /automations`,
  `GET|PATCH|DELETE /automations/{id}`, `POST /automations/{id}/run`,
  `POST /automations/{id}/secret`, `GET /automations/{id}/runs`, `GET /automation-runs`.
  **MCP**: `slate_automation` (catalog, list, get, create, update, delete, run, rotate_secret,
  runs). Every one of these is API-only; agent accounts may be barred from changing automations
  by the workspace's agent rules.
- **Adding a trigger or action**: add it to `TRIGGERS` (event type, label, params) or `ACTIONS` and
  handle it in `trigger_fires()` or `_do()`; the catalog, validation and MCP schema pick it up.
  Param kinds in the catalog: status, status_kind, account, tag, priority, list, number, text,
  url, agent_state.
- **Tests**: `tests/test_automations.py`, `tests/test_automation_authority.py`,
  `tests/test_automation_webhook_urls.py`, `tests/test_outbound.py`; the board side is
  `web/e2e/automations.spec.ts` (a rule made through the API fires and the task window names
  it).
