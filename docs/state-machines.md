# State machines

Everything in Slate that moves through a fixed set of states, in one place: the states, the one
rule that reads the state, what moves it, and where it is shown. Read this before adding a
state, a transition, or a second place that works a state out for itself.

Two rules hold for all of them:

- **A state is read by one function.** Nothing else compares the columns underneath
  (`until`, `claimed_at`, `quarantined`, a `*_at` timestamp) to decide what state a row is in.
- **The words are declared once.** `tests/test_state_vocabularies.py` fails when the API accepts
  or returns a word the declaration does not have, when a queue row is given a state outside its
  vocabulary, or when this file does not name a declared state.

None of these is a board column (product rule 4): a column is a status the list's owner named.

## Agent badge (a card's flag)

Declared: `models.AgentState` (stored), `reports.STATES` (what a report may say).
Read: `reports.flag_of(item)`. Shown: the card's badge, `agent` on the item view.

| Report | Effect on the flag |
|---|---|
| `working`, `blocked`, `review` | sets it (who, when, note, progress, link) |
| `failed` | sets it: the run broke; nobody is told, and the work loop retries the card |
| `done`, `idle` | clears it; `done` also moves the card to its list's first done status |
| an agent's `done`, the workspace holding completions | sets `review` marked `finished` (`items.agent_finished`) and leaves the card open: the person's close is the OK |

`reports.holds_done(session)` reads the one setting (`agents.hold_done`, `PUT
/settings/agent-done`, off unless an admin person turns it on). A held finish is for the person a
review would be for. An agent's later `idle` (an `answered` finish) leaves it on; a person's
close, move or Clear, or the agent's next `working`, `review` or `blocked` report, takes it
off. The hold applies across every closing path (`reports.report(state="done")`, `/work/{id}/finish`
with `outcome="done"`, closing lines, direct status transitions via `PATCH /items/{id}` or
`POST /items/bulk`, and an automation the agent wrote or ran).

A `blocked` report that waits on a person carries a structured ask of one to four questions.
Reported by a run that is still going, it stays until the ask is answered or closed: heartbeats
keep the lease and leave the badge alone, and the first one after that sets `working` again.
Its note is the question headline. Waiting on an agent, or on nobody, needs no ask.

Every report is one `item.reported` event. Besides an agent's own report, the flag changes
when: a lease runs out (`working` becomes `blocked`, by `slate`); a person moves the card (a
`review` flag clears); anyone closes the card (a `review`, `blocked` or `failed` flag clears); a person
presses Clear or Keep open (an `idle` report of their own). A `review` flag someone else took off is
settled: the work loop does not offer the card to that agent again until it is asked something,
Run now is pressed, or a later start or run time arrives (`work._review_settled`). A `blocked` or `review` flag nobody refreshed for
`reports.CLAIM_FRESH` (6 hours) and that has no lease counts as abandoned: another agent may
claim the card. A `working` flag with no lease is cleared sooner (Stalled card, below).

On the board, `pickup.isWorking(flag, item, now)` decides whether a card moves: a `working` flag
refreshed within `WORK_FRESH_MS` (6 hours) on a card that is not stalled, closed or archived
(`docs/board.md`, "A card an agent is working on").

## Work lease (an agent's hold on a task)

Declared: `work.LEASE_STATES`. Read: `work.lease_state(row, now)`. Shown: `state` on a lease
from `POST /work/next`, `GET /work` and `GET /agents/plan`; the Agents page's "holding" and
"timed out" lines.

| State | Means | Leaves by |
|---|---|---|
| (no row) | nobody holds the task | `POST /work/next` takes it: `working` |
| `working` | a run holds it; `until` is ahead | heartbeat (stays `working`); the holder's finish (row deleted; a plain report never ends a run that has a run proof); `reconcile(state="unknown")` when a local stop could not verify remote termination (`expired`); `until` passes: `expired`, or the row is deleted when the holder no longer has the card (it was closed, archived, or the holder unassigned: `work._taken_away`) |
| `expired` | the lease ran out or entered reconciliation hold; the run may still be going, so the task stays held | the agent's reconcile (`stopped` or `completed`) with the run's proof (its runner sends one by itself for a cut-off run its command proves over), or a person's **Confirm stopped** / Clear on the badge (row deleted) |

A lease is `expired` from the moment `until` passes. The scheduler then marks the row
(`quarantined`) and turns a `working` badge `blocked`, within one scheduler tick. The mark
records that this happened; a person's Clear settles a lease only once it carries the mark. An
`expired` lease refuses heartbeat, finish and stop, and `/work/next` does not offer the task to
anyone. A lease that runs out on a closed card is not quarantined: the scheduler settles it
(`item.work_finished`, reconciled) and deletes the row, since a closed card is not run again.
The same happens to a lease that was quarantined while the card was open, once the card is
closed: the close took the badge off, so nobody could Clear it.

A finish names one of `work.OUTCOMES`: `done`, `review`, `later`, `ask`, `answered`,
`failed`, `blocked`, `release`.

| Outcome | Badge | Who the card waits on | Also |
|---|---|---|---|
| `done` | cleared | clears with completion | completes the card unless the agent took it only to answer a question without an authorizing Ask (`may_close_asked`); where the workspace holds completions, the card stays open under a `review` flag marked `finished` (Agent badge, above) |
| `review` | `review` | unchanged | `status` says what to check (when omitted, the card stays open in `review` requesting a clarification summary); the person it is for is whose move it is |
| `later` | cleared | unchanged | needs a run time still to come |
| `ask` | `blocked`, note = the question headline | the person asked | the questions are one Ask to them, each with its own `id` and `open` / `answered` / `skipped` status |
| `answered` | cleared | unchanged | the turn's Asks resolve (`answered`); not offered again until a new Ask or Run now |
| `failed` | `failed`, note = what broke | unchanged | retried at 5 and 30 minutes, then hourly unless paused (`POST /items/{id}/retries`); the third failure is `item.run_failed`, told once |
| `blocked` | `blocked` | sets an agent if named; otherwise preserves the existing field | use `ask` to wait on a person |
| `release` | cleared | unchanged | un-assigns the agent |

A failed run is offered again after the scheduler requests a retry (`work.RETRY_AFTER`, then
`work.SLOW_RETRY`;
`item.run_requested` with `reason: "retry"`), a new Ask wakes it, or someone presses Run now,
which also starts the count over (`work._failures`).

Every agent finish except `failed` and `release` resolves the questions the turn took or
read within its settlement boundary. A failed finish leaves those Asks pending for the next
take, including messages marked seen during the run. Only agent reports other than `working`
set the card's standing line (`after.status`).

## Stalled card

Declared: `items.stalled_at`. Read: the item view's `stalled` (set and open). Shown: a
"Stalled" mark with Run now.

| State | Means | Leaves by |
|---|---|---|
| not stalled | normal | the agent's newest finish is `answered`, 4 hours pass with nothing else: Slate pokes it once (`item.run_requested`, `reason: "stalled"`); that run ends `answered` again: stalled (`item.stalled`) |
| stalled | an eligible card received a retry and the retry ended `answered` while the card still had no future schedule | Run now, a new question for an agent, parking, a future start or due date, closing the card (reopening it does not bring the mark back), or a finish other than `answered` |

A `working` badge with no lease and no report for 30 minutes is cleared by the scheduler
(an `idle` report, `reason: "stale"`), so an open card never shows a run that is not there.

## Chat and doc turns (an agent mentioned in a channel or on a page)

Declared: `turns.STATES`. Read: `turns.state(row, now)` for both tables (`chat_wakes`,
`doc_wakes`). Shown: `agent_turns[].state` on a channel and on a page, which the agent line there follows
(`web/src/lib/chat.ts` keeps it current from the turn events).

| State | Means | Leaves by |
|---|---|---|
| (no row) | nothing owed | a person @mentions the agent: `waiting` |
| `waiting` | mentioned, no runner has taken it | a take: `working`; the agent can no longer answer there: dropped (row deleted) |
| `working` | taken, lease live | heartbeat; finish (row deleted, or `waiting` again when a mention arrived meanwhile); lease runs out: `expired` |
| `expired` | taken, lease ran out | the agent's reconcile, a person's clear, or a new mention there (settles the dead run, then `waiting`) |

Each move is one `message.agent_turn` or `doc.agent_turn` event whose `after.state` says what
happened: `started`, `done`, `released`, `expired`, `dropped`. Those are transitions, not
states of the row. A turn's finish names one of `turns.OUTCOMES`: `done`, `release`.

## Webhook delivery and event quarantine

Webhook actions write a durable `webhook_outbox` row (`pending` → `sent`, `failed`, or `uncertain`)
and record an `automation_action_receipts` row so retries never duplicate a completed delivery.
`drain_webhook_outbox` resumes `pending` deliveries across restarts without automatically replaying
`uncertain` ones (an operator checks whether the remote side received it before acting).

When an event-log engine (`automations`, `push`, `email`) hits a non-SQL handler exception,
`service/cursors.py` writes a `poison_events` row and advances the cursor so later events keep
moving. Owners and admins inspect quarantined events on Health and replay them with
`POST /api/v1/health/quarantine/replay` once the cause is fixed (`tests/test_durability_concurrency.py`).

## Push and email notifications

Declared: `models.SendState`, shared by `push_deliveries` and `email_deliveries`; the columns
refuse any other word. One row per event and device (push) or event and account (email).

| State | Means | Next |
|---|---|---|
| `pending` | waiting for its time (a retry keeps the row `pending` with a later time) | `sent`, `failed`, `dropped` |
| `sent` | delivered to the push service or the mail server | final |
| `failed` | out of attempts or past its window, or it could not be built | final |
| `dropped` | no longer wanted: already seen, access or preferences changed, the device is gone | final |

## Agent connection

Read: `connections.view(session, row)["state"]`, worked out from the pairing code, the
credential and when the runner was last seen: `waiting` (code not used yet), `connected`,
`ready` (its test passed), `offline` (not seen for two minutes), `problem` (the detail says
which), `revoked`. Nothing stores this word; it is always computed.

## A task's place

Read: an item is `trashed` when `trashed_at` is set, else `archived` when `archived_at` is
set, else `closed` when its status kind is `done` or `cancelled` (`lists.CLOSED_KINDS`), else
`open`. This is the order `existing_state` uses on a taken `external_ref`. Trashing also sets
`archived_at`, so every "hide archived" path hides trash; restore undoes only what the trash
set.

## Due stages

`items.last_due_event` holds the last stage emitted for the current due date, in time order:
`soon:24` (`due.DUE_SOON_HOURS`; `_threshold` still reads any `soon:<hours>` key), `run` (when
the task has an agent assignee), `due`, `overdue`. `due.pending_stages()` is the one rule: it
returns the stages whose time has come and that come after the stored one, and starts over when
the due date moves later.

## Asks and review threads

- An Ask (`comments.assignee_id` set) is open until `resolved_at` is set, and can be reopened.
  Structured questions inside an agent's ask (`ask_json.questions[]`) each carry a stable `id`
  (`q1`..`q4`) and per-question `status` (`open`, `answered`, or `skipped`) plus `answer`. Partial
  submissions (`POST /comments/{id}/answer {answers: {q2: "..."}}`) record the supplied answers on
  their question ids, clear `waiting_on_account_id` so the agent wakes with those answers, and
  keep unanswered questions `open` (`resolved_at` remains null) instead of filling `(no answer)`.
  When the Ask is resolved or the card closes, any remaining `open` questions move to `skipped`.
  A resolved agent ask's view says how it ended (`ask.answered`: false when it was closed
  without an answer), which the task window shows as Answered or Closed.
  A card moved to a done or cancelled status resolves every open agent ask on it, unanswered
  (`comments.close_open_asks`, called from `lists.move_item_to_status`).
  Resolving or deleting an agent's ask (`ask_json`) that nobody answered withdraws it: when it
  was the last open one the card waited on that person for, `waiting_on_account_id` clears
  and the asking agent's `blocked` badge clears with it (`comments._withdrawn`), so the card
  is offered to the agent again at once; its brief says the question was closed unanswered
  (`work.unanswered_ask`, `brief.WITHDRAWN_RULE`).
  "Seen" is not a state of the Ask: it is a `comment.seen` event from a run that read it.
- A doc review thread is open until resolved; `accepted_at` records that its suggested
  replacement was applied, which also resolves it.

## The board's own

- **Live stream** (`web/src/lib/board/stream.svelte.ts`): `connecting`, `live`, `reconnecting`.
- **A self-saving text box** (the task description, `AutoText.svelte`; a page,
  `docs.svelte.ts`): `idle`, `pending` (typed, not sent), `saving`, `saved`, `error`, and for a
  page `conflict`. Text in `pending`, `saving` or `error` is never replaced by the server's.
- **A chat turn** follows the server's three states (`web/src/lib/chat.ts`).

## Attention alerts (what makes a phone buzz)

Declared: the `attention_alerts` table, one row per account and event. A row has no state
column: `cursor IS NULL` is "held", a cursor is "released". Written only by
`attention.release`, which runs at the start of each push and email engine step and in the
scheduler's `attention.escalate` hook; read by `attention.released` (`GET /inbox/alerts`), push,
email and the alert bridge. With the scheduler and both engines off, rows are neither
collected nor released.

| State | Means | Leaves by |
|---|---|---|
| (no row) | the event is not an alert for this account, or it is level 0 | the tick collects it: held |
| held (`cursor` null) | waiting for its moment | released when nothing holds it; deleted when it stops being an alert, the account can no longer see the event, or it is a day old (`ALERT_WINDOW`) |
| released (`cursor` set) | readable after that cursor, with its reason and loudness | deleted 30 days after its event (`inbox.WINDOW`) |

What holds a row: the card's agent run is still going (the row waits for the run's last
event, and the rows of one run release as one alert, the loudest winning and the rest
deleted), or the account's quiet hours (rows release together at the end as one summary that
lists them; level 4 is never held). A row held for a whole day is deleted unreleased: for a
run that long, the finish is its own fresh alert, so the person still hears once.

## Inbox reasons

Not a state, but a vocabulary kept the same way: `inbox.REASONS` is every reason
`inbox.reason_for()` can give, and the API's `Reason` repeats it, so an entry is never one the
route cannot serve. Three more lists name inbox reasons and are pinned to it by
`tests/test_state_vocabularies.py`: `accounts.PUSH_REASONS`, `push.DEFAULT_REASONS` and the
loudness table `attention.BASE` (a reason with no entry there is level 0: the inbox only).

## Recurrence rules, invitations and tokens

- A rule is active, paused (`paused_at`) or ended (`ended_at`); ended is final.
- An invitation is pending until it is accepted, revoked or expired (seven days for project/member invitations; 60 minutes, capped by the source session's end, for self-service second-device links); each is final.
- A token works until it is revoked or expires; a disabled account's tokens do not work.

These three are read where they are used; each has one writer (`recurrences`, `collaboration`,
`accounts`).
