# Reminders, the daily digest and push notifications

Reminders and before-due alerts, the daily digest, Web Push (VAPID key, the push engine, the
`chat` reason and quiet delivery) and the push delivery receipts. The inbox itself is in
`docs/task-window.md` (Productivity).

## Reminders, daily digest and push notifications

- **Reminders** (`reminders` table): one account, one item, a fixed `remind_at` **or**
  `before_minutes` before the item's due date (0 = at it). `POST /items/{id}/reminders {at |
  before_minutes, account?, note?}` records `item.reminder_set`; `DELETE /reminders/{id}` (the
  reminded account or whoever set it) `item.reminder_removed`. The scheduler hook
  `reminders.fire_reminders()` records `item.reminder` as the `slate`
  system agent (`after = {reminder_id, account_id, account, note, at, due_at}`) for open items only.
  `fired_for` stores the time it fired for, so a lead-time reminder fires again when the due date
  moves later. `GET /reminders` lists your unfired ones (`limit` 1-500, default 50; the board's
  settings page asks for 20). Limits: 20 reminders per item, `before_minutes` 0 to 86,400 (60
  days), a note of at most 280 characters. A before-due alert needs a due date; reminding
  another account needs edit on the item's list. A before-due alert fires only on a work list;
  a fixed-time reminder fires on any open item. Parking does not hold a reminder.
- **Alerts before due**: any number per item, none by default. `add_reminder`
  with a `before_minutes` the same account already has on that item returns that row (no event), so
  the board's toggles and agent retries never duplicate. A date-only due date (`due_date_only`,
  stored at the workspace default due time, initially 17:00) counts back from that stored time,
  not from the workspace agent start time or local midnight (when it turns overdue). `recurrences._spawn` copies the previous instance's before-due alerts onto
  each new instance (`reminders.copy_due_alerts`, one `item.reminder_set` each, always, not behind
  `copy_checklists`); fixed-time reminders are not copied. Reopen and roll-forward keep the same
  item, so its alerts re-arm because the due date moved.
- **Daily digest**: hook `reminders.send_digests()`. Once per day, on the first tick at or after
  the account's prefs `digest_hour` in the account's timezone (falling back to the workspace timezone; default 7; prefs `digest` defaults
  on for people, off for agents) it records `account.digest` with what is overdue and due today
  (assigned to you, or unassigned tasks you created; later, parked, reference-list, and stale >14d-overdue cards excluded) and
  waiting on you. On the account's sweep day (prefs `sweep_weekday`, 0 = Monday .. 6 = Sunday,
  default 4 Friday), stale cards appear under `decide` oldest first. Project sections the account
  manages that currently have no `next_step` appear under `projects_without_next_step`. `agents`
  (Agents today) lists what each agent runs by the end of the day (`agents.plan`). Open questions
  appear first, oldest first, with their text and age.
  Nothing is recorded when every part is empty; an account found empty is checked again at most
  once an hour that day (`QUIET_RECHECK`, process memory), not every tick. A digest whose only
  content is `decide`, `projects_without_next_step` or `agents` reaches the inbox but makes no
  device or email alert (`push.notification_for` returns nothing without counts or questions).
  Idempotent by the `date` in the last digest event. `GET /me/digest` previews it (plus `enabled`
  and `hour`).
- **A device belongs to the sign-in that registered it** (`push_subscriptions.token_id`; the board
  registers again on every start). Revoking that session or token removes the device; when it
  expires the device goes quiet until its person signs in there again. Signing out also
  unsubscribes the browser. A limited token or a connected assistant cannot register one.
- **Where they land**: inbox reasons `reminder` and `digest` (`inbox.reason_for`, checked before the
  "own events are not news" rule), check-in `why` `reminder`/`digest` (also in the check-in SQL
  prefilter) and push.
- **An agent closed your card** (inbox reason `closed`, in place of `status`): an agent moved an open
  card to a done or cancelled status, and the card is assigned to the account or was filed by it with
  nobody assigned (`inbox._agent_closes`, judged by who is assigned when it is read). The Inbox row
  offers **Reopen** while the card is closed: back to the status in the event's `before`, else the
  list's first open one. A close held for a person's OK closes nothing and is not one of these.
- A card returns from parking at the workspace agent start time with an `item.unparked` event. The attention
  policy releases it as a reminder. Projects with no next step and the Decide panel are level 0.
- **Web Push** (`slate/webpush.py`, `service/push.py`) derives its VAPID key from
  `SLATE_SECRET_KEY` (no key: `GET /push/key` says `enabled: false` and subscribe and test are
  503); changing the key makes every browser subscribe again, which `syncPush` does on the next
  board load. The VAPID contact is `SLATE_PUSH_SUBJECT`, else an https `SLATE_PUBLIC_URL`, else
  a placeholder. It uses the shared attention stream, applies `push_reasons` (default
  `push.DEFAULT_REASONS`) and checks access again on every attempt. The encrypted payload is
  the released alert: `title`, `body`, `url`, `tag`, `reason`, `loudness`, `silent`, `cursor`,
  `event_id`, `item_id`, and `question` on an open ask; the service worker uses `title`,
  `body`, `tag`, `silent` and `url`. TTL is 24 hours.
  A subscription must be https on a host matching `SLATE_PUSH_ENDPOINT_HOSTS` (globs; the
  common browser push services by default), at most 20 devices per account; the allowlist and
  outbound address checks apply again on send. A device that returns 404 or 410, or reaches ten
  consecutive failures, records `push.expired`. `POST /push/test` sends to each device at once,
  with no receipt, and its failures count toward that limit.
- **REST**: `/items/{id}/reminders`, `/reminders`, `/reminders/{id}`, `/me/digest`, `/push/key`,
  `/push/subscriptions` (GET, POST, DELETE `/{id}`), `/push/unsubscribe {endpoint}`, `/push/test`.
  **MCP**: `slate_reminder` (add, list, upcoming, remove, digest).
- **Board**: `components/task/Reminders.svelte` (chips + "Remind me" menu: "Before due" toggles
  `BEFORE_DUE` (at due, 5 min … 1 week) plus a custom amount (`customLead`), which keep the menu
  open, then the fixed-time `presets` from `lib/reminders.ts` (these and the custom time are on the board's clock, whatever the device's zone); live on `item.reminder*` events),
  `components/NotificationSettings.svelte` (Settings → Notifications, also reached from the bell's
  menu and the palette; device state is local to the component and preferences come from `board.prefs`), `lib/push.ts` (subscribe, unsubscribe, `syncPush` on start).
  `public/sw.js` shows the notification and, on tap, focuses an open window and posts `{type:
  'slate-open', url}` (App routes it) or opens one. iPhone gets push only in the installed app (iOS
  16.4+).
- **Testing push**: `tests/test_push.py` subscribes a fake browser (its own P-256 key) behind an
  `httpx.MockTransport` on `webpush.transport`, decrypts what was sent with `webpush.decrypt`, and
  checks the VAPID JWT signature. Headless Chromium cannot subscribe (no push service), so the e2e
  covers the settings and reminders, not delivery.

## Notification level

`service/attention.py` assigns the inbox entry's `loudness`.

| Reason | Person | Agent or Slate |
|---|---:|---:|
| Waiting, reminder, health | 3 | 3 |
| Mention | 3 | 2 |
| Chat (direct agent chat, participant) | 3 | 3 |
| Chat (thread reply) | 3 | 2 |
| Chat (ambient channel or non-participant agent chat) | 1 | 1 |
| Reply (task or doc), comment, assigned | 2 | 1 |
| Due, failed, stalled, closed, unblocked, nudge, access | 2 | 2 |
| Digest, watching, status, update | 1 | 1 |
| Other reasons | 0 | 0 |
| No next step and Decide | 0 | 0 |

An urgent card adds one, capped at 4. No next step, Decide, and an agent's `working` report stay
at level 0 even for urgent work. Level-0 inbox entries do not release an alert. Push levels 1 and 2
are silent, and levels 3 and 4 have sound. Email requires at least level 3 and five minutes
unseen. The optional alert bridge (`integrations/push/bridge.py`) relays levels 2 to 4 with the
level as the broker's `severity`; the broker decides how each level is presented.
Per-channel reason filters still apply at every level. Muted channels (`prefs.muted_channels`,
managed through `PUT /channels/{key}/mute` or `PATCH /me/prefs`) suppress non-mention chat
notifications (`chat` and `reply`) while direct `@mentions` still alert.

When a person receives entries from an agent's leased run, the card's alerts wait
until the lease ends. The loudest eligible entry is sent, and a question bypasses the hold.
A card's `item.stalled` (its agent stopped without finishing twice) is its own release, never
folded into that last run's alert: the finish records it after `item.work_finished`, so
`inbox.runs_behind` finds no open run for it. A stale badge Slate clears is never an
alert.
Quiet hours (`quiet_hours` with `from` and `to` in `HH:MM`) use the account's timezone, falling back to the workspace timezone. Level 4
passes through. Lower levels are held for one summary at the end, loudest entries first. The inbox still
shows each entry at its original level. Ordinary messages stay in Chat by default and can
also be read with `GET /inbox?reason=chat`.

`GET /inbox/alerts` starts at the latest release with an empty list and the `X-Slate-Cursor`
header. Pass that opaque cursor as `after` to get later releases, oldest first. Each release
has the same wording as the push, with its level, reason and source inbox entry. Quiet-hours
summaries represent multiple entries and have no item or source entry. The route rechecks access.
Push, email and the alert bridge apply their own delivery filters to these releases.

**Where releases happen.** `attention.release` collects new inbox entries into
`attention_alerts` and releases them. It runs at the start of every push engine step, every
email engine step and the scheduler's `attention.escalate` hook, so releases continue when
push and email are off; with the scheduler and both engines off, nothing is released. The walk
(`cursors.follow`, cursor row `push`) covers events at most a day old and skips a description
save by the same author on the same item within ten minutes of the last (`cursors.EDIT_QUIET`).

The step runs every five seconds and after every change, so with nothing new and nothing held it
is four indexed reads: the cursor, the newest event, the held alerts, the month-old ones. What it
does judge, it judges in batches (`attention._Judge`): who follows the items in a page of events
(`inbox.follows_among`), what those items wait on (`inbox.waits_among`) and which runs the events
belong to (`inbox.runs_behind`) are each one read for every account together, and an account's
access is worked out when it is first about to be told something. Held alerts are judged again on
every step, because the clock, a preference, a share or a lease can end a hold; nothing about them
is remembered between steps. A page, and then the releases, are judged completely before anything
is written, and saved in one commit with the cursor: SQLite's write lock is held only for that
save, and a crash before it loses and repeats nothing.

The scheduler records a recipient-only `inbox.escalated` event once per original entry.
An open task question with the card still waiting on its recipient, or an unread
explicit mention (chat, task comment or doc) written by a person, reaches level 4 after
`escalate_after_minutes` (120 by default, 0 to disable). Non-mention channel chat does not
escalate. The escalation keeps its original reason and begins "Still waiting: ".

`attention.escalate` runs every minute, so it starts from what can climb instead of from each
account's inbox: one read finds people's unseen mentions in the 30-day window for every account
(walking `ix_events_actor_id_id`; `email.seen_by` is the one rule for "seen"), one finds the
accounts with an overdue open question. Only an account named by either is looked at, through its
own access. What was found is checked again under the change lock, from the database rather than
from loaded rows, so an answer or a read that lands while the tick runs still counts.

`item.due` and `item.overdue` on a card with no person assignee name its person creator, else
the workspace owner, in `after.notify`, so someone still hears.

## Push delivery receipts

`push_deliveries` holds one receipt per subscription/event/kind:
five attempts maximum in a 24-hour window, 30-second
exponential backoff (×4) capped at one hour, and Retry-After seconds/HTTP dates capped at six
hours. Each drain attempts at most 100 receipts and expires at most 100. New subscriptions
never receive earlier events. The attention stream starts at the newest event on first activation,
and events older than a day are skipped. Retries survive restart, recheck account, access, preferences and subscription ownership,
and render task-reference titles with the recipient's read filter. Receipts are bookkeeping
(`core.BOOKKEEPING_MODELS`): no event, no payload, no keys. Attention releases precede receipt
creation. Each attempt commits once right after its send, and
expiry is one commit per drain. Successful receipts are not
retried; a process death *after provider acceptance but before its SQLite outcome commits* can
still duplicate that one device (Web Push has no transactional acknowledgement). No claim of
exactly-once delivery or actual OS toast display. See `tests/test_collaboration_attention.py`
and `tests/test_push_retry.py`.

- **Wording of an agent's ask and a failed run** (`push.notification_for`): a `waiting`
  entry on a card with an open ask (`comments.asks_of`) has its question headline as the
  title and as `question` on the released alert and the Web Push payload. The headline is the question, or the count
  and first question. The body says "<Agent> asks on: <title>"; any other `waiting` entry reads "<Agent> is waiting on
  you". A `failed` entry (`item.run_failed`, sent once when a run has failed three
  times in a row) reads "<Agent> could not run: <title>" with the last failure's first line.
  A failed run before that, and the take that retries it, push nothing. A `stalled` entry
  (`item.stalled`) reads "<Agent> stopped without finishing: <title>". A badge Slate clears as
  stale pushes nothing.

## Email notifications and delivery choices

- **Unread chats and `@mentions`** show on **Chat** in the sidebar (`chat.unread`, `chat.mentions`);
  everything else is in the **Inbox**.
- **Tell me when** (`NotificationSettings.svelte`): ten rows (`lib/push.ts NOTIFY_GROUPS`)
  against Toast / push and Email, rather than one checkbox per reason: mentioned or asked
  (`mention`); replies, comments and chat (`reply`, `comment`, `chat`); assigned (`assigned`,
  `nudge`); waiting on me (`waiting`, `unblocked`); could not run (`failed`); stopped without
  finishing (`stalled`); an agent closed my task (`closed`); due dates, reminders and my day (`due`, `reminder`, `digest`); tasks I
  watch (`status`, `update`, `watching`); Slate alerts and project access (`health`, `access`).
  A row's box is checked when all its reasons are chosen, indeterminate when some are, and
  ticking it sets them all. The Email column never offers `chat` and is disabled until an
  address is saved. The server stores the reasons themselves (`push_reasons` and
  `email_reasons` are the stored truth, validated against `accounts.PUSH_REASONS`); `archived`
  and `moved` have no row and are set only through `PATCH /me/prefs`. Both `togglePush` and `toggleMail` preserve stored reasons outside the toggled group.
- **The rest of Settings → Notifications** (all account prefs through `PATCH /me/prefs`, so
  every device shows the same; only "this device" is per browser): this device's push state with
  Turn on / Send a test / Turn off here, the device list with a remove button, quiet hours
  (`quiet_hours`, default 22:00 to 07:00 when switched on), the escalation minutes
  (`escalate_after_minutes`), Watch tasks automatically (`auto_watch`), the daily digest switch
  and hour with today's preview, Planning (`lead_days`, `sweep_weekday`) and the next 20
  reminders.
- **Email** (`service/email.py` and `slate/mailer.py`): mail goes only to an address its owner
  confirmed. `POST /email/confirmation` mails a six-digit code to `email_to` (15 minutes, five
  tries, no text of the sender's), `POST /email/confirm` takes it back and the server sets
  `email_to_confirmed`; the account's own proven sign-in address needs no code, and changing
  `email_to` starts over. Codes and test mails share a limit of five an hour per account and per
  address. A message whose link signs its reader in is not sent unencrypted beyond the local
  network. Prefs `email_to` (one
  address) and `email_reasons` (same reason words as push, default mention and waiting),
  validated in `accounts._validate_prefs`. `email.process()` queues `email_deliveries` (account,
  event) for released alerts whose reason matches and whose level is at least 3. Delivery is due
  once the alert is released and the event is at least five minutes old. The
  account still has not seen it (`email.seen`: inbox `read_through`/mark, `item_reads.read_at`
  after the event, or the chat message read or exposed); every due row for one account goes as
  ONE email (subject is the single title, or "N things in Slate need you"; at most 20 listed,
  then "…and N more"). Access and prefs are rechecked at send time and text is
  `push.notification_for` under the recipient's read filter.
  Failed sends retry every 5 min up to 4 times within a day. Receipts are bookkeeping (no
  events). `scheduler.start_engines` runs it as the `email` engine (woken by the bus, polling
  every 30 s) when `SLATE_SMTP_HOST` and `SLATE_SMTP_FROM` are set (`SLATE_PUSH_ENABLED` is Web
  Push only); port 465 uses implicit TLS, other ports STARTTLS when offered, and a login is
  never sent unencrypted (the send fails instead). The Health page
  tracks it as "Email notifications".
  `GET /me` says `email: true` so the board shows the column; `POST /email/test` sends a test.
  `SLATE_PUBLIC_URL` makes the links absolute. Agents (kind `agent`) are never emailed.
