# Recurrence engine and scheduler

Recurring rules, the occurrence engine, the materializer, the ClickUp-style options and the
in-process scheduler every background hook runs on.

## Recurrence engine and scheduler

Modules: `src/slate/service/recurrences.py` (rules, occurrence engine, `materialize`),
`src/slate/scheduler.py` (the asyncio loop), `src/slate/api/recurrences.py` (REST, with its own
request/response models; mounted by `recurrences_api.install(app)` in `app.py`).

**A rule** is `rrule` (one RFC 5545 RRULE line, stored uppercase without the `RRULE:` prefix) +
`dtstart` + `timezone` (IANA, default the workspace timezone). Validation:
`dateutil.rrule.rrulestr` must parse it, it must have a `FREQ`, and FREQ must be DAILY, WEEKLY,
MONTHLY or YEARLY (sub-daily is refused: a task board does not need 300 hourly items). No
`DTSTART`/`EXDATE` lines inside `rrule`;
`dtstart` is its own field. `dtstart` takes `YYYY-MM-DD` (midnight in the rule's zone; default
today), naive ISO (rule's zone) or aware ISO. `UNTIL` may be `...Z` (UTC) or a bare date (through
the end of that local day). `tags_json` holds tag names (created on first spawn);
`assignee_ids_json` holds account ids (the API accepts handles). `lead_days` is how long before it is due a card appears, between 0 and `MAX_LEAD_DAYS` (366). A
rule created without one gets `default_lead_days(rule)`: `WEEK_AHEAD` (7), so a board showing the
coming week has the card, or 0 when any two of the rule's first six occurrences are less than
seven days apart (a daily rule a week ahead would keep eight cards open). `preview()` returns the
same number as `default_lead_days`; the board's editor shows it until the person types another.

**Occurrences and DST.** `occurrences(rule, start)` runs dateutil on *naive local wall time* from
`dtstart` in the rule's zone, then attaches the zone (`ZoneInfo`, `fold=0`) and converts to UTC. So
"every day" stays at the same local hour across DST; the UTC instant moves by an hour. A wall time
that does not exist (02:30 on spring-forward day) resolves to the pre-transition offset (03:30 CDT
in `America/Chicago`, say).
Each occurrence has `at` (the instant, stored as the item's `occurrence_at`) and `due_at`: the
occurrence's date as a date with no time (`dates.date_only_at`: the workspace default due time, initially 17:00, in the workspace's zone, so it
is the same calendar day as any other date-only due date even when the rule's zone differs), unless the rule carries a time (`BYHOUR` in the rrule, or a
`dtstart` that is not local midnight), in which case `due_at = at`. Templates: `{date}` -> `Wed Nov
11`, `{iso_date}` -> `2026-11-11`, both the occurrence's local date; any other text, braces
included, is literal.

**The cursor.** `recurrences.next_run_at` is the first occurrence not yet dealt with. It is set at
create, resume and re-shape (PATCH of `rrule`/`dtstart`/`timezone`) to the first occurrence that is
on or after today in the rule's zone, on or after `dtstart`, and after the latest instance already
spawned. So a rule never back-fills the past, and a pause skips what fell inside it.

**`materialize(session, now)`** reads the active rules (not paused, not ended, cursor set) once,
without the write lock, and passes over each one that is only waiting for its day: its cursor is
later than `now + lead_days` (local days in the rule's zone, `_horizon`) and its creator may still
file there. So an idle tick costs one read of the rules and one of each creator's rights, however
many rules there are. A rule edited after that read is judged again on the next tick. Tests:
`tests/test_recurrence_ticks.py`.

Every other rule gets its own `apply_change()` block, re-read under the write lock: walk
occurrences from the cursor while `at <= now + lead_days`. First the rule's creator must still be
enabled and able to edit its list (a removed share, a disabled account); otherwise the rule is
paused (`recurrence.paused`) until a person resumes it, and nothing is spawned. Then:

1. If an item with `(recurrence_id, occurrence_at)` already exists, step over it.
2. `spawn_always`: spawn. Otherwise look for the open instance (latest by `occurrence_at`; not
   archived, status kind not done/cancelled). None open: spawn.
   (`missed_policy` is `spawn_always`, the default, `skip_if_open` or `roll_forward`.)
3. Open and `skip_if_open`: if this occurrence's `due_at` has passed, record `recurrence.skipped`
   and step on; else stop here (decided on a later tick).
4. Open and `roll_forward`: if the open instance is overdue, move its `due_at` and `occurrence_at`
   to this occurrence (`item.updated` per field, plus `recurrence.rolled_forward` with
   before/after); else stop here.

Then the cursor moves to the first occurrence not dealt with (or `None` when COUNT/UNTIL is
exhausted). Waiting rather than skipping is deliberate: with a lead longer than the interval (say 14 days on a weekly rule) the rule always has
the next occurrence in the window while this week's is open; deciding at window entry would skip or
roll every week even when the person is on time. 

**Closing the newest instance makes the next one.** `lists.move_item_to_status` calls
`recurrences.on_item_done(cx, item)` in the change that marks an item done. For an active
`schedule` rule whose latest instance (highest `occurrence_at`) this is, it spawns the first
occurrence at or after the cursor that is later than this one, whatever the lead, with the done
item as checklist source, and moves the cursor past it; the scheduler steps over it when its day
comes. So a repeating task always has its next card on the board, and a card closed by mistake
does not leave the rule empty until its lead comes round. Closing an older instance, or one of a
paused, ended or exhausted rule, makes nothing; reopening and closing again makes nothing new,
because the item is no longer the latest.

**Spawning** reuses `items._new_item()`/`items._insert()` (so position, default status, tags,
assignees and the first body version behave exactly like `POST /items`) and sets
`recurrence_id`/`occurrence_at` before insert. Events: `item.created` (+ `item.assigned`,
`item.updated` on tags, `tag.created` as needed) and `recurrence.spawned` (`item_id` = the new item,
`subject_id` = the rule, after = occurrence and due). The scheduler acts as the rule's `created_by`
with source `system` and `session_ref` `recurrence:<rule id>`. Closing the current card or pressing
Run now files the next one the same way (`_filer`), so the words of a rule are always its writer's;
only the `recurrence.spawned` event names who closed or pressed. Rule
event types:
`recurrence.created|updated|paused|resumed|ended|spawned|skipped|rolled_forward|advanced`
(`advanced` only when the cursor moves with no other event, e.g. stepping over an existing
instance).

**Exactly one instance per occurrence:** the `items (recurrence_id, occurrence_at)` unique
constraint, the lookup in step 1, and the monotone cursor. A restart or double run finds
the cursor already moved; a stale read loses at the database. Tests:
`test_materialize_twice_is_idempotent`, `test_database_refuses_a_second_instance_of_one_occurrence`.

**Failure isolation:** a rule that raises is logged, recorded on the returned `MaterializeResult.errors`
so `monitor.outcome()` reports the failure to Health, and skipped so the others still run; it is
retried next tick.

**Bounds:** `_clean_rrule` refuses `INTERVAL < 1` (dateutil yields the same instant
for ever, which would loop the tick inside the write lock), `BYMINUTE`/`BYSECOND`, and more than one
`BYHOUR` (sub-daily through the back door: 1,440 items a day in one transaction). `occurrences()`
stops when a rule stops advancing. `_dtstart` refuses years before `MIN_DTSTART_YEAR` (1970;
dateutil walks from `dtstart`, so an ancient start costs seconds per view) and turns `OverflowError`
into a 422. A rule spawns at most `MAX_SPAWN_PER_TICK` (100) per tick; the cursor stays on the next
occurrence and the rest follow next tick. A rule whose pattern matches no day at all (February
30, the tenth Monday of a month, every 7 days from a Thursday but only on Mondays) is refused
with "never occurs" on create, update and preview: dateutil would walk it to year 9999 on every
view. `_occurs` checks the pattern from a start moved by whole 400-year calendar cycles to just
before that end, so the check itself costs a fraction of a second, and its answer is cached;
`occurrences()` yields nothing for such a rule saved earlier. `update_recurrence` walks the new
shape before it takes the write lock.

**Scheduler** (`slate/scheduler.py`): `start()` creates one asyncio task (first tick immediately,
then every `settings.scheduler_interval_seconds`, default 60, env
`SLATE_SCHEDULER_INTERVAL_SECONDS`); `stop()` cancels it. `lifespan` starts it only when
`settings.scheduler_enabled` (tests set `SLATE_SCHEDULER_ENABLED=false`). Each tick runs in a worker
thread (`asyncio.to_thread`) and calls every function in `scheduler.hooks` with `(session, now)`,
each with its own fresh `db.SessionLocal()` closed afterwards, so no transaction spans ticks. A
raising hook is logged; the rest run. `scheduler.last_tick_at` is the `now` of the last finished
tick (for `/healthz`).

**Hooks** (`scheduler.hooks`, in order): `recurrences.materialize`, `due.run_due_checks`,
`reminders.fire_reminders`, `attention.escalate`, `reminders.send_digests`, `trash.purge_expired`,
`work.expire_leases`, `turns.expire` for chat and then doc, `sessions.notify_expiring`,
`chat_files.sweep_unsent`, and `updates.poll`. `due.run_due_checks` is five steps in one hook: `emit_due_events`,
`retry_failed_runs` (offers a failed agent run again at its retry time:
`docs/agents-work-loop.md`, "Failed runs"), `clear_stale_badges` (a `working` badge with no
lease and no report for 30 minutes), `poke_stalled` (`docs/state-machines.md`, Stalled card) and
`unpark_due` (below). `scheduler.POLLERS` names each hook on the Health page.
`materialize` surfaces per-rule failures via `MaterializeResult.errors` so `monitor.outcome()`
records them on the `recurring` Health poller while keeping other rules running.
**Adding one:** write `fn(session, now)` (idempotent, writes through `apply_change()`) and add it to
the `hooks` list in `scheduler.py`. Do not edit `_loop` or `tick`. Work that needs a faster cadence
than the tick runs as its own task in `lifespan`.

**Engines.** `scheduler.start_engines()` (called from `lifespan`, whatever
`scheduler_enabled` says) starts the three event-log engines on `slate/engine.py`'s shared
loop: `automations` (5 s, `SLATE_AUTOMATIONS_ENABLED`), `push` (5 s, `SLATE_PUSH_ENABLED` and a
`SLATE_SECRET_KEY`) and `email` (30 s, `SLATE_SMTP_HOST` and `SLATE_SMTP_FROM`). Each step
runs in a worker thread, is woken early by any bus event, and is tracked by `monitor.track`
with the reason when it is off (`docs/health.md`).

**Preview and adopt.** `GET /recurrences/preview?rrule=&dtstart=&timezone=&count=` (read
scope; `count` 1-50, default 5) runs `recurrences.preview()`: the same
`_clean_rrule`/`_zone`/`_dtstart` validation as create (a bad rule is a 422 with a plain-English
`detail`), a transient unsaved `Recurrence`, `next_occurrences()`, and `rrule_text.describe()`. It
returns `{rrule, description, timezone, dtstart, default_lead_days, occurrences}` (also
`trigger` and `skip_weekends` as query options); rule views carry `description` too.
`adopt_instance(rule, item)` (REST `POST /recurrences/{id}/adopt {item_id}`, MCP `adopt`, and
`adopt_item_id` on create, all in one change) makes an existing item the rule's current occurrence:
it sets `recurrence_id` and `occurrence_at` (the rule's occurrence on the item's due day, else the
due instant itself; an undated item takes the next occurrence and its due date), then re-anchors the
cursor past it (`recurrence.advanced`). With `adopt_item_id` and no `dtstart`, the rule anchors on
the item's due day. This is how the board's "Make recurring" keeps the open item as this occurrence.

**ClickUp-style options.** Four columns on `recurrences`:
`trigger` (`schedule` | `on_done`), `skip_weekends`, `reopen` (only with `on_done`, else 422),
`copy_checklists` (default true). `skip_weekends` lives inside `occurrences()`: a Sat/Sun wall time
moves to the Monday after and a day already emitted is dropped, so the uniqueness rules and the
cursor see shifted instants (iteration starts three days early). `on_done`: `materialize` only
spawns the first instance (then `next_run_at = None`; `_anchor` returns None once any instance
exists); `lists.move_item_to_status` calls `recurrences.on_item_done(cx, item)` in the same change
when an item enters a `done` status. It acts only for the rule's newest instance, re-anchors the
rule on the local day it was done (COUNT dropped, UNTIL kept; `next_after_done`) and never dates the
next one on or before the finished one's occurrence. With `reopen` the same item gets the next dates
(start keeps its distance), the list's default open status, unticked checklist entries and
`recurrence.reopened`; otherwise `_spawn` runs with the done item as checklist source. A rule with
no date left ends (`recurrence.ended`). `copy_checklists` copies the previous instance's checklists
into each spawned item. A card moved to a list the rule's creator cannot see is no checklist source,
and one moved where they cannot edit is not rolled forward (`_reaches`). `on_done` views have empty `next_occurrences`; `preview(trigger=on_done)`
shows the chain "if each is done on its due day, from today". `GET
/recurrences/upcoming?start&end&list_id` (≤ 400 days, ≤ 1000 rows; MCP `upcoming`) lists dates
active `schedule` rules will fill from their cursor on, for an agent or client that draws future
repeats on a calendar; the board does not call it. The board loads every rule at start
(`board.loadRules`, with `include_ended=true`) for the card label (`lib/rrule.ts` `shortRule`) and the
Repeating page, whose Ended tab lists the ended ones. An item keeps its `recurrence_id` after its rule
ends, so the board asks `repeats` (`lib/views.ts`) both to mark a card as repeating and for the
**Recurring** filter.

**REST** (`/api/v1/recurrences`): `GET` (filters `list_id`, `include_ended`), `POST` (201),
`PATCH /recurrences/{id}` (any field on an active rule; `ended: true` ends the rule for good,
`false` or editing fields on an ended rule is 422), `POST /recurrences/{id}/pause`,
`POST /recurrences/{id}/resume` and `POST /recurrences/{id}/run-now` (the REST path is `run-now`
only; the MCP action is named `run_now`). Writes require `write` scope and `edit` access on the
rule's list (enforced upfront, including on idempotent no-op calls); every response carries
`can_edit` for the current caller, `date_only` (the rule carries no time; its clock times alone
cannot say, since midnight and the default due time can both be chosen) and `next_occurrences`: the next 5 whose due time is still ahead,
each `{local, utc, due_at}` (empty once ended). Live `recurrence.*` events are filtered by list
access in `access.EventGate`. `run_now` returns `{recurrence, spawned: [items]}` and is 422 on a
paused or ended rule. It materializes the rule
exactly as a scheduler tick would, as the caller: it spawns only occurrences that fall inside
`now + lead_days` and applies the same `missed_policy`, so it can return an empty `spawned` list.
`GET /recurrences/{id}` exists because the MCP `get` action's stdio binding calls it. `GET
/preview` and `POST /recurrences/{id}/adopt` are described above; `/preview` is declared before `/{rule_id}` so
the path is not read as an id.

**MCP**: `slate_recurrence` (preview, upcoming, list, get, create, update, pause, resume, adopt,
run_now); ending is `update` with `ended: true`. There is no delete.

**On the board** (`components/RecurrenceEditor.svelte` in the task window, actions in
`lib/board/editors.svelte.ts`): **↻ Make recurring** on a top-level item creates a rule from the
item (`POST /recurrences` with its list, title, description, priority, tags, assignees and
`adopt_item_id`), with a live preview (`GET /recurrences/preview`). The editor sets the trigger
(On a schedule / When done), the pattern (presets or a raw RRULE), the end (never, COUNT,
UNTIL), skip weekends, reopen (When done only), carry checklists, the title template, the
assignees, and for a schedule rule `missed_policy` and `lead_days` (When done hides both). A
rule's line has Edit, Pause/Resume and End (`PATCH ended: true`, after a confirm). An editor open
when its rule ends elsewhere closes, here and on the Repeating page. API and MCP
only: a rule's own run now, `upcoming`, a standalone `adopt`, `GET /recurrences/{id}`, and a
rule's timezone or `dtstart` other than what the editor derives. A rule made on the board, there or
by quick add, gets the zone the board shows that person (`workspaceTimezone()`); it keeps that zone
when edited.

**Testing recurrence:** service functions take `now=` so tests never sleep or freeze the clock.
`tests/test_recurrence_properties.py` gives each hypothesis example its own in-memory engine
(`fresh_db()`), because hypothesis cannot reuse function-scoped fixtures. The rest:
`tests/test_recurrences.py`, `test_recurrence_options.py` (on_done, reopen, skip weekends,
closing the newest card, lead days), `test_recurrence_never.py`, `test_api_recurrences.py`,
`test_rrule_text.py`, `test_scheduler.py`, `test_due_events.py`; the board's editor is
`web/e2e/recurring.spec.ts`.

## Due events

The scheduler runs `due.run_due_checks` after recurrence materialization. `service/due.py`
emits `item.due_soon` 24 hours before the due time, `item.due` at that time and `item.overdue`
at midnight at the end of the due day for a date-only due date, or one hour after the due time
otherwise. For cards assigned to agents, `item.run_requested` comes at the scheduled run
time (the workspace agent start time, default 06:00, for a date-only due date), unless the card is already in a state the
work loop skips on a scheduled wake (`working`, `review`, `failed`, waiting on someone else,
blocked by another card, not started yet, or in its blocked pause) or an agent already reported on
it at or after the run time. The actor is Slate's system account.

The item records its last emitted stage so repeating a tick or restarting does not duplicate
events. A tick after the due time skips the due-soon stage. Moving the due date later starts
the stages over when the recorded stage lies in the future. The tick skips closed, archived, parked and reference-list items, and items in archived
lists or sections. Stale cards assigned to a person skip the automatic due-alert stages.
This suppression leaves any scheduled agent run eligible.

On the same tick, `due.unpark_due()` clears `parked_until` and `parked_note` at the workspace agent start time
on `parked_until` and records `item.unparked` (`after: {note, notify}`), notifying the
card's person assignees and watchers (else the workspace owner) as inbox and push reason
`reminder` worded `"Back today: <title> (was waiting on <note>)"`.
