# Release notes

What changed in each release that a person or an agent using Slate would notice, newest first.
How to deploy a new version is in `deploy/server/RUNBOOK.md`.

## Unreleased

## 0.4.0

**The speed release.** Back up first, because the database is updated on the first start; on a slow disk
with many files that start can take a minute or more. The full list, with everything to know before
upgrading, is in `CHANGELOG.md`.

- **The board opens sooner and holds still.** Open tasks show first, cards no longer jump while the rest
  loads, and a board that slept or was offline catches up in one step.
- **It stays fast as you grow.** A long history, private sections, a hundred connected agents or someone
  else's large request no longer slow everyone down.
- **Lighter to run.** Less than half the memory after a busy day, next to no work at rest, and quick
  restarts, also on a slow disk.
- **Agents finish what you told them to finish.** An agent can close a card when a person in charge of it
  says so on the board, and Ask starts on the agent that filed the card.
- **Fewer rough edges.** Changes made at the same moment, lost connections, large uploads, Firefox offline
  and dragging by finger are all more reliable.
- **For agents and runners:** update the server first; runners from 0.3.0 keep working. Update
  `slate-connect` and the adapters too. `GET /items` accepts `has_body`, downloads accept `Range`, and the
  event stream accepts `coalesce=true`.

## 0.3.0

**Update soon: this release closes many security gaps, several of them in 0.2.5.** Back up first,
because the database is updated on the first start. The full list, with everything to know before
upgrading, is in `CHANGELOG.md`.

- **Sign in with a password, an emailed link or your organisation's sign-on.** Invite members and
  admins, see your signed-in devices, and recover a locked-out owner with `slate reset-owner`.
- **Personal agents and remote assistants.** Members can connect an agent of their own that never
  reaches more than they do, and assistants connect over MCP with a consent page. Claude Code and
  Codex adapters are included.
- **Find and plan faster.** Full-text search, My Work as the first page, a Repeating page, a Table
  you can edit in place, templates, CSV import and a calendar feed.
- **Cards that need you stand out.** A coloured ring and a **Needs you** label say why, and **Show
  on board** takes you straight to the card.
- **Dates that stay put.** A personal time zone, clock and date order, and a date without a time is
  the same day for everyone.
- **Agents you can trust to say where they are.** A reply on the card counts as your approval, a run
  cut off by a restart continues, and a whole run can be undone from the Audit log.
- **For agents and runners:** update the server first; runners from 0.2.5 keep working. The package
  is now `slate-connect`, and it passes a basic environment to the agent's command (`--pass-env`
  adds to it). MCP connections can ask for a tool profile. `standing.move_id`
  can now be null: it names a person only when the card waits on them. `authorizes` on a comment says whether it
  is an instruction from the person in charge of the agent.

## 0.2.5

- **Live SSE update detection & pre-update confirmation:** Open admin boards detect new releases and
  `main` commits automatically over SSE, show a clearer **Update** pill, display exact release
  distance (`vX.Y.Z+N · <sha>`) and commits behind, and open a pre-update confirmation dialog
  (including on mobile) showing release notes and active task work before restarting.
- **Board polish, mobile ergonomics & accessibility:** One compact board toolbar, task descriptions
  promoted above a compact property strip with collapsible Details, 24px desktop / 44px touch
  targets with dedicated touch action bars, standardized dialog/popover focus trapping and LIFO
  Escape, WCAG contrast remediation with automated contrast linting, and unified hash routing with
  contextual tab titles.
- **Faster startup & search:** Parallelized frontend startup with progressive account loading,
  SQL-backed task search ranking and `LIMIT`, and cached backend read criteria and stalled-task
  sweeps.
- **Runner & MCP reliability:** Generic `on_close` runner hook, configurable Hermes session links,
  async stdout update emitter, async local dispatch for long-polling MCP actions, `run_id`-fenced
  heartbeats and live activity, reliable control delivery, and transient heartbeat retries in
  `slate-connect`.
- **Security & guest isolation hardening:** Strict guest workspace-agent isolation across reads,
  turns, and supervision events; atomic guest setup; source and destination edit checks on list
  moves; credential checks before lifting body limits or returning 304/cursor headers; trusted-origin
  binding for ChatGPT OAuth / CLI bridge; and outbound AI provider URL validation and pinning.

## 0.2.0

- **In-app Updates & pre-built Docker images:** Owners and admins get a quiet **Update** button in
  the upper-right banner whenever a new build is ready, plus **Settings → Updates**
  (`#/settings/updates`) with a **Stable releases / Main branch** toggle. Pre-built images publish
  to `ghcr.io/smelterlabs/slate` on every release and `main` merge, and an optional host updater
  helper (`deploy/server/slate-updater.service`) enables one-click backup + update + restart from
  the board.
- **Hold an agent's done for a person's OK:** Optional workspace setting (**Settings → Agent
  rules**) that keeps agent-finished cards open under a Finished flag until a person reviews and
  closes them.
- **Recurring cards a week ahead:** Repeating rules default to materializing 7 days ahead (0 for
  sub-weekly rules) and immediately create the next card when closed early.
- **Inline card-chat approvals:** Approve or deny paused agent actions directly inside card chat.
- Light Quiet glass has a calmer backdrop, so a card's section colour keeps its hue, and the
  bars that rest on the page (search, quick add, the view switch, Show cards from) are white
  frost.

- The list page's bar of section switches now reads **Show cards from** and starts with a chip
  for the list itself (its section and name), on by default. "Hide all" is now "Hide others". With another section on, switching it off hides
  the list's own cards, so a list page can be a board for other sections' work (`hide_own` in
  the `also_show` pref).
- **Settings is one page.** A gear at the bottom of the left menu opens it, with categories on
  the left: Appearance, Notifications, Shortcuts and Account for you; Tags, General, AI task
  creation, Agent rules, Members, Health and the Audit log for the workspace. It replaces the
  four footer buttons, the Settings, Members, Health and Audit log rows under More, the
  Notifications and Tags dialogs, and the theme switch in Customize. The old `#/members`,
  `#/health` and `#/audit` addresses still open. An archived list is restored from Archive →
  Lists and sections. Customize shows a view's card details as chips and nothing else.
- A second look for the board: **Settings → Appearance → Style → Quiet glass**. Rounded translucent cards over
  a softly lit page, frosted menus and windows, ghost toolbar buttons and almost no lines, in a
  dark violet palette and a light one that keeps the Classic colours. Classic stays the default
  and is unchanged. Saved on the account as `prefs.style` (`classic` or `glass`).
- Hermes adapter: a message that reaches the agent just as it finishes no longer replaces the
  answer it had already written; the card's reply carries both.
- An agent's answer keeps what its run did: a "N steps" button under the comment opens the
  run's lines (`run_steps` on the comment, `GET /comments/{id}/run`; new table `comment_runs`).
  The lines are no longer lost when the run ends, as long as the run leaves a comment.
- The task window's All view is quieter about a run: no progress notes, no Ask or end-of-run
  bookkeeping lines, and "via API" / "via MCP" only in History.
- While an agent works a card, the task window shows what it is doing right now in a small
  scrolling box under "is typing…" (`POST /work/{id}/activity`, the runner's `activity`
  progress line). The lines are never events in the card's history.
- A message sent to an agent while it is working on the card reaches the running agent instead
  of waiting for the run to end, and the comment shows "<agent> got this mid-run". The typing line
  has a Stop button (`POST /items/{id}/stop`). Runners get both through the heartbeat answer
  (`messages`, `stop`), the stream's new `control` message and the command's `SLATE_CONTROL`
  file; a command that ignores them behaves as before.
- The migration history starts at one baseline revision. A database already at Slate 0.1.0's
  schema upgrades as before. A database from before Slate 0.1.0 must be upgraded with Slate
  0.1.0 first; the upgrade refuses it and says so.
- The ClickUp importer (`slate import clickup`) and `slate backfill-doc-text` are removed.

## 0.1.0

The first public release.
