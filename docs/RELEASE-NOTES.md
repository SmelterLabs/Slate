# Release notes

What changed in each release that a person or an agent using Slate would notice, newest first.
How to deploy a new version is in `deploy/server/RUNBOOK.md`.

## Unreleased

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
