# Changelog

All notable changes to Slate are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Upgrading
- **Database migrations required (`alembic upgrade head`):** adds list-scoped custom fields, shared-project comment sharing and Partner share levels, and `tokens.source_token_id` (updating open browser sessions for promoted guests and owners/admins). Back up before upgrading.
- **SSE clients:** `?token=` query-parameter authentication is removed from `/api/v1/events/stream` and `/api/v1/checkin/stream`. Send `Authorization: Bearer <token>` (browsers use the `slate_session` cookie).
- **Unclaimed servers:** `SLATE_BOOTSTRAP_SECRET` must now be at least 24 characters while the server is unclaimed.

### Added
- **List-scoped custom fields and toggleable Table/List columns.** Lists can define Short text, Dropdown, Number and Checkbox custom fields in **List settings**, editable in the task window, Table cells, REST (`/lists/{id}/custom-fields*`), MCP (`slate_list`, `slate_item`) and agent briefs. Table and List views support per-view column toggles in **Customize** (including opt-in **Description** and **Latest comment** plus that list's custom fields).
- **Reorder and resize columns in Table and List views.** Drag field or custom-field headers to reorder (Name/Title stays first), and drag right edges to resize (60–800 px; double-click or press Delete/Backspace to reset), saved in view drafts and views (`config.column_widths`). Toggling a column on appends it at the end instead of resetting order; Table date pickers and tag suggestions open above the page so narrow columns never clip them.
- **One-click Copy on fenced Markdown blocks.** Fenced code and text blocks in task descriptions, *Done means*, task comments, chat messages, document discussions/reviews and document history previews show a header bar with an optional language label and a **Copy** button.
- **Partner level for one private project.** Owners and admins can invite someone directly as a **Partner** on a private project or switch any guest there between **Partner** and **Can edit** / **Can comment** / **Can view** in **Share** (or via REST/MCP `PUT /api/v1/shares` and `POST /api/v1/invitations` with `level: "partner"`). Partner belongs to the private section share, not the account's workspace role: everywhere else the person stays a guest and sees nothing outside the project, and workspace agents remain hidden unless an answer is explicitly shared. A Partner's sign-in has no end date (renews automatically while used), and they can open **Share & invite** on that project to see who has access and invite, adjust or remove guests there only—without changing the owner, admins or other Partners, making anyone a Partner, turning **Private** off, sharing agents elsewhere, or reaching workspace settings or other sections. Owners see who invited whom on every row; removing a Partner ends every session immediately across all devices and keeps guests that Partner invited by default, with an opt-in checkbox (`remove_invited_guests=true`) to remove them in the same change.

### Changed
- **Compact sidebar list menu.** Replaced flat `Move to <Section>` rows with an expandable **Move to** submenu listing only sections you can edit, and removed redundant `Move up` / `Move down` entries from list menus (lists reorder by dragging; section menus keep `Move up` / `Move down`).
- **Replying to a person's question marks it answered by default, with a visible "Keep it open" choice.** On the board, replying through a person-to-person question's **Reply** button—or posting a plain comment when it is the only open question addressed to you on the card—marks it **Answered** (`answers_comment_id` in one change) and says so above the composer with a one-click **Keep it open** toggle. The asker sees **Answered** and can click **Reopen** in one click; **Resolve** stays for closing without an answer; with several open questions, a plain comment answers none of them. Typing `@name` of one person with a `?` offers **Ask \<Name\>** without ever sending a question on its own. Questions to and from agents keep their existing rules, and REST/MCP comment calls without `answers_comment_id` keep their existing default (`keep_open` remains compatibility-only).
- **My Work adds "Waiting on others".** Open person-to-person questions you asked and open cards waiting on other people appear grouped by person, oldest first, folded when empty (`GET /api/v1/today/waiting`), with no extra notifications or badges.
- **Inbox rows show the first words of comments, questions and chat.** Each comment, question, doc-comment and chat Inbox entry carries a scrubbed `excerpt` (omitting hidden workspace-agent authors and handles for guests), and the sidebar Inbox badge and Inbox page's **Unread** tab now count the same unread notifications.
- **Owners see when a workspace agent's answer is hidden from guests, and can share one answer in a click.** On a card in a project that has guests, each workspace agent's answer shows its team `"Guests can't see this"` with a **Share with \<name\>** (or **Share with guests**) button, and the comment box warns before sending if you write to or ask a guest while the latest answer above is hidden. Sharing makes that one answer's text and pasted files readable to the project's guests under the sharer's name (with no sign an agent wrote it or that anything was hidden) in one reversible change (`POST`/`DELETE /api/v1/comments/{id}/share`), while keeping other answers, run logs, status and questions hidden. Only accounts allowed to share the section can do this; agents are refused unless allowed in **Settings → Agent rules**.
- **Guests land on a clear first page that puts what is needed first.** A guest shared into one project opens straight into it (a guest with several projects opens on **My Work**). At the top of a shared project, a guest sees a short welcome naming the project and who invited them, followed by **Needs you here** (questions asked of them and tasks assigned to them, with the same action rows as **Needs you** and a count matching the rendered rows, or one plain sentence when nothing is needed), followed by the project's tasks and pages.
- **Project home puts tasks first and can be folded.** For everyone on a private project, tasks now appear at the top above a compact **Project home** panel (lists, pages & drawers, participants) that folds and remembers its state per person.
- **Guest menus keep only what a guest can use.** Guests no longer see **Repeating**, **Agents**, **Templates**, **Import CSV**, **External whiteboard settings**, **Save as template**, or **Revert** on other people's changes in task history. Server permissions are unchanged.
- **Cards worked on by a workspace agent read "With the team" for guests.** When a card is assigned to an account hidden from a guest, the guest's item JSON sets `assigned_hidden: true` and the card shows **With the team** with no name, kind, count or activity revealed.
- **Invitations speak in plain words and make a second device easy.** Opening a valid unused invitation link now names who invited you, which project you are joining, what you can do there, and your sign-in name (no jargon), and explains why setting an optional password helps you get in on your phone or another computer (invalid, used or expired links reveal nothing). A used link now leads with **Already joined? Sign in** and instructions to add a device without a password; signed-in guests can create a one-time link for another device in **Settings → Account** (`POST /api/v1/me/device-link`) with the same access and end date—never more—and it dies immediately if the guest is removed or signs out. Opening a new link after a failed one clears the old error.
- **Share dialog invitation form is tighter.** The guest handle auto-fills from the guest's name while staying editable, and the surrounding text is condensed to one line stating what a guest can see and when access ends.
- **Removing someone from a shared project is one step.** **Remove** next to a person's name in Share ends their access to that section, cancels unused links for it, and signs out a guest on every device when they have no other shared projects (including guests who set a password). Guests shared into other projects keep those, named in the confirmation. A removed guest who signs in again sees plainly that nothing is shared with them any more. Pending links can still be cancelled on their own, and accepted links clearly label per-device **Sign out this device**.
- **Turning on Private asks before cutting off active work.** When workspace members or workspace agents are assigned, asked or watching in a section or list, Slate lists them ticked to keep by default and shares with the ticked accounts as Private turns on in one change. Turning Private on with nobody affected stays one click.
- **A review now ends somewhere.** **Mark reviewed** is replaced by **Approve and close**, **Send back** (write to the agent what to change) and **Keep open**. A finished card held for your OK has the same buttons.
- **Dealing with a review never starts the agent again.** Before, keeping the card open, moving it, or undoing a close could hand the same job back to the agent. Now only a message, Run now, or a start or due time still to come does. This also applies to agents that fetch their own work through the API or MCP.
- **An agent closing your own task is told to you clearly**: an Inbox entry "<Agent> closed your task" with **Reopen**, and a notification you can switch on or off as "An agent closed my task". If you have already chosen your notifications, tick it there to get it on your devices. Before, it was a quiet status line.
- **A comment on a task no agent is part of is a plain note.** On a task a person filed, the Ask picker now starts on "No one (comment)" until an agent is assigned, asked or writes there. Before, it started on the agent you asked last, which then went to work on the note.

### Fixed
- **Emailed invitation links open on the board.** Invitation emails now use `#/invite?secret=<secret>` (matching copied links), and the board also accepts previously emailed `#/invite/<secret>` links and scrubs the secret from the address bar before rendering.
- **A subtask that needs you is on its list.** The sidebar marked the list, but the board hid the subtask, so a list could say something needed you and look empty. Such a subtask now shows as its own card, and counts in the list's number, until you have dealt with it.
- **A card waiting on a busy agent says so.** When an agent is already running as many tasks as it can, a question, due card or mention waiting on it reads **My Agent is at its limit of 4 tasks at once. This is waiting its turn** instead of "hasn't picked this up. Check agent status." Update the runner to 0.3.2 to get this; older runners keep the old words.
- Opening **Chat** as a guest (in the desktop chat panel, on a phone, or via `#/chat/general`) now waits for the channel list and opens a readable channel instead of requesting `#general` and showing `"channel general not found"`.
- Reminders and other system events from Slate now read **Slate** instead of **Someone** for guests and members.
- Fixed the missing space between a page title and `page` in Project home's document list and removed the stale `"Docs & files below"` wording.
- Clicking **Send** in a task comment, chat message, page discussion or reply now returns focus to the text box on both success and failure so typing next never fires board shortcuts; on a phone, a closed on-screen keyboard is not forced back open.
- In **Needs you** (My Work, Inbox and the floating **N need you** list), **Reply →**, **Answer →**, **Open →** and **Unblock →** are now buttons that open the card, with **Reply →** and **Answer →** placing the cursor in the answer box for that question.
- Hovering a section's chat icon in the sidebar no longer shifts it out from under the pointer into the options menu; on a phone, tapping a section's `@1` badge opens that chat without hiding the section's name.
- Typing a year into a task's date picker now saves only a complete date instead of sending half-typed years that fail as out of range.
- In the Share window, **Who has access** now stays visible above the invitation form on both laptop and phone screens instead of collapsing to zero height, and every invitation row shows the guest's name with its device or date rather than an account ID.
- After you answer an agent or send its work back, the card no longer looks stuck: its badge turns calm, drops the old question and leaves Needs you until the agent picks it up.
- Answering some of an agent's questions keeps the rest at the top of the card.
- Owners and members no longer see "Access ends" under their name. That line is for guests.

### Security
- **Browser session and `Source.ui` hardening.** Pasting an API token on the sign-in screen exchanges it via `POST /api/v1/session/exchange` for an `HttpOnly; SameSite=Strict` `slate_session` cookie bound to `source_token_id` (inheriting exact scopes, limits and expiry, revoking with its source token, and keeping password step-up on updates). `Source.ui` and board authorization now require an unrestricted human `slate_session` cookie plus both board headers (`X-Slate-Client: browser`, `X-Slate-Source: ui`), and `?token=` SSE query authentication is removed.
- **AI-add rate limits and guest protection.** Added per-account sliding-window limits (`SLATE_AI_RATE_LIMIT_PER_MINUTE=20`, `SLATE_AI_DAILY_LIMIT_PER_ACCOUNT=200`), a 1,024-token output cap across HTTP providers, and default blocking of guests and Partners from paid cloud AI providers (`SLATE_AI_ALLOW_GUESTS=false`).
- **OAuth consent, password revocation, origin and lockout hardening.** Moved OAuth consent binding to an `HttpOnly` `slate_oauth_consent` cookie (no hidden bearer token in HTML), added opt-in **Also sign out API and assistant tokens** (`revoke_api_tokens`) on password change, anchored OIDC, OAuth, MCP and ICS URLs to `SLATE_PUBLIC_URL`, added per-`(name, address)` login throttling plus rate limits on `/bootstrap` and invalid `/feeds/ics/` probes, and added a Share warning before adding a Partner-invited guest to another project.

## [0.4.0] - 2026-12-29

### Upgrading
- **Back up first.** The database is updated on the first start. Going back to 0.3.0 means restoring that backup.
- **The first start can take longer than usual.** It adds indexes and reads every stored file once. That is normally a matter of seconds; on a slow disk with many files or a very large history it can take a minute or more, and Slate is down meanwhile.
- **Update the server before its runners.** Runners from 0.3.0 keep working. Update `slate-connect` and your agent adapter as well, to get the runner fixes below and the new rule for closing a card.
- **Coming from 0.2.5?** Read the upgrade notes of 0.3.0 too.
- **If you watch a runner's status file:** while the runner is idle, the time in it can now be about 30 seconds old.
- **Python wheels on Linux:** set `MALLOC_ARENA_MAX=2` to get the lower memory use. The Docker image already does.

### Faster
Times are from test workspaces with 3,650 tasks ("ordinary") and 36,500 tasks ("very large").

- **Opening the board**: cards show without waiting for the agents list, open tasks come first, and nothing jumps while the rest loads. The first card appears about 2.5 times sooner on a fast connection in an ordinary workspace.
- **Coming back**: a board that slept or lost its connection catches up in one step. After a week away on a slow link that takes about 10 seconds instead of 90.
- **Big reads no longer hold up small ones**: in a very large workspace, a small request beside someone's heavy one takes a few milliseconds instead of a tenth of a second or more.
- **Private sections cost nothing extra**: with one in the workspace, a member's or agent's board loads about 3 times faster and a card opens about 3 times faster; in a very large workspace, 11 and 27 times.
- **Many agents**: with 100 connected, a change costs the server about 20 times fewer database queries and the agent it concerns hears of it about 14 times sooner. An open Agents page costs about 15 times less.
- **Agents**: finding the next task, the plan and the daily digest no longer slow down as history grows, and `slate-mcp` starts in a fraction of a second.
- **Inbox**: it no longer reads the whole history. Mostly 2 to 3 times faster, and far more on a machine with little memory.
- **Restarts**: the server stops at once while agents are waiting, and a start on a slow disk no longer checks the whole database when there is nothing to update.
- **Large lists**: regrouping a board, list or table is 4 to 8 times faster, and the Archive page stays responsive with thousands of tasks.
- **Files and pictures**: a picture is downloaded once, large downloads use far less memory and can be resumed, and saving a page no longer downloads it again.
- **At rest**: the server does next to nothing when nothing happens, holds less than half the memory after a busy day, and pulsing dots no longer make the browser redraw the whole page.

### Changed
- **An agent can close a card you told it to finish**, also when the card is not assigned to it. Your word has to be typed on the board by a person in charge of that agent; from anyone else the card stays open, as before.
- **Ask starts on the agent that filed the card**, so your answer goes to the one that asked. A disabled agent's failed card is no longer retried.
- **The browser's own find (Ctrl F) and printing see only the cards near the screen.** Slate's search (Ctrl K) finds every task.
- The Archive page shows 100 tasks at a time, with a button for more.
- Today lists tasks with the same priority and due date oldest first.
- For API users: `GET /items` accepts `has_body` in `fields`, file downloads accept a `Range` header, `GET /agents/plan` can be limited with `agents` and `items`, and the event stream accepts `coalesce=true` to catch up in one message.
- For API users: a long-poll can end early with its usual empty answer when the server stops, and an upload that pauses for more than 5 seconds can be refused when others need the room.
- The README is a new front page, and the installation detail moved to `docs/install.md`.

### Fixed
- An owner without a password can update Slate from the board.
- **Changes made at the same moment** no longer cause server errors or duplicates, and two cards can no longer end up blocking each other.
- **Keep mine** on a page works after a lost connection, and a title keeps a space typed just before a pause.
- Firefox keeps the board and an open page on screen while offline.
- A card held by a finger no longer freezes when it is redrawn.
- Opening the API or a page during a long change, such as a large import, no longer fails.
- Exporting a very large workspace works, and a search index that no longer matches its table is rebuilt at start.
- Several large files can be uploaded at the same time.
- Upright videos and tall images fit the viewer.
- **First unread** works while the chat is still loading, `j` and `k` keep their place under a resting mouse, and the sidebar keeps **More** open on a page that lives there.
- A card no longer names a deleted chat message as its source.
- The runner's state file no longer grows with every finished card, and a resent result can no longer stop a new run of the same card.
- On Windows, the server keeps listening when many clients disconnect at once.

## [0.3.0] - 2026-12-26

### Upgrading
- **Update soon.** This release closes many security gaps, several of them in 0.2.5, and matters most when guests, members or outside agents use your server.
- **Back up first.** The database is updated on the first start. Going back to 0.2.5 means restoring that backup.
- **Take the new `compose.yaml` too** if you run the root Compose file; your `.env`, data and secret key stay as they are.
- **Update the server before its runners.** Runners from 0.2.5 keep working. The package `slate-runner` is now `slate-connect`: run `uv tool uninstall slate-runner` before installing it.
- **Agent commands started by `slate-connect`** get a basic environment instead of your whole shell. Name anything else they need with `--pass-env`.
- **The Hermes command-line adapter** needs a Hermes that has `--query-file`.
- **Helper units on a Linux server:** restart the AI bridge, and move the push helper's state file as the runbook says.

### Added
- **Sign in like any other app**: people use an email or handle and a password, an emailed link, or your organisation's own single sign-on (OIDC or GitHub). Members and admins can be invited by link or email, see their signed-in devices, sign out the others and close their account. `slate reset-owner` recovers a locked-out owner.
- **Bring your own agent**: with an admin's permission, members connect a personal agent that never reaches more than they do and takes work only from them. Owners manage it from the Agents page, and an **Effective access** preview shows what any agent can see and do.
- **Connect an assistant from anywhere**: remote MCP over OAuth 2.1, with a consent page that shows exactly what is being shared, and tool profiles from a small core set to everything.
- **Claude Code and Codex, ready to run**: headless adapters beside Hermes and your own command, and `slate-connect install-service` keeps an agent running across restarts on Linux, macOS and Windows.
- **Search that finds it**: full-text search over tasks, comments, pages and chat, in any word order, with Chinese, Japanese and Korean support.
- **Your day first**: Slate opens on My Work, the Agenda shows your own work, and `c` adds a task from any page.
- **Repeating page**: view, pause, edit and end every repeating rule in one place.
- **A real Table layout**: edit cells in place, sort by a column, fold groups and move by keyboard.
- **Tasks, Docs and Chat side by side** in every project section, with links back to the message or page a task came from.
- **Templates, CSV import and a calendar feed**, a starter workspace, and optional automatic HTTPS (`docker compose --profile https`).
- **Dates and times your way**: 12- or 24-hour clock, day or month first, a time zone for each person, and workspace settings for the default due time and when agents start.
- **Undo a whole agent run** from the Audit log, with a preview of what can be reversed, and pause or resume retries on a card.
- **Cards that need you stand out**: a coloured ring and a **Needs you** label say why, and **Show on board** takes you from the Needs you list straight to the card.
- **See who is working**: cards an agent is really working on show moving light, and good news no longer looks like an error.

### Changed
- **Your word on the card counts as approval.** A reply typed on the board by the person in charge of an agent reaches it as an instruction, not as a quote. Comments posted with an API token do not count.
- **Agents pick themselves up**: a run cut off by a restart is settled and continued once its runtime proves it ended. A stopped run says whether it really stopped.
- **Questions reach the agent** on cards that are parked, blocked or reference only, and answering part of a multi-question Ask keeps the rest open.
- **Quieter notifications**: ordinary channel chat is silent, and any channel can be muted except for mentions.
- **Safer data**: upgrades run in a checked transaction, `slate backup` and `slate restore` verify what they write, and a step that keeps failing is set aside instead of stopping the rest.
- **First-run setup asks for a one-time secret** from the server log, unless the request comes from the same machine without a proxy. `SLATE_SECRET_KEY` is generated when left blank.
- **Limits on what one account or request can use**, listed in `docs/collaboration-security.md`.
- For API users: JSON requests are capped at 8 MB where no file is sent, a batch is charged for each read, `GET /mcp` answers 405, dates before 1970 are refused, and a session reference may not start with `automation:`, `recurrence:` or `revert:`.
- For API users: `standing.move_id` names a person only when the card waits on them, so it can now be null.
- For admins: only the owner can issue a new link to a member or admin who has already joined.

### Fixed
- A date without a time is the same day for everyone, wherever they are, and changing the workspace time zone no longer moves it.
- A card says "Your move" only when it needs you, not because it is assigned to you.
- Archived lists and sections leave My Work, Needs you, counts and pickers at once.
- The live board notices a stalled connection, reconnects, and no longer lets an old answer overwrite a newer edit.
- A crafted or very large file, message or saved view no longer freezes the board or the server.
- An agent that had been quiet for weeks goes live again when it reconnects.
- Claude Code and Codex installed through npm start on Windows.
- The root Compose file starts without a domain name set, and the guides no longer name a package that is on no index: `slate-connect` is installed from this repository.

### Security
- **Sign-in and invitations**: links, invitations and single sign-on prove whose they are, passwords are stored with Argon2id, guessing is limited, and changing a password signs out other browsers.
- **Tokens**: a limited, expiring or assistant token cannot change the account behind it, outlive itself or write automations.
- **Guests** cannot see, wake or steer a workspace agent, directly or through rules, automations, titles, files or history.
- **Agents** cannot get around a person's OK, and cannot leave a card waiting on a person without asking a question.
- **On your own computer**: a connected agent starts in its own folder with a basic environment, runs no program planted in a project, and keeps its tokens in private files.
- **Server**: uploaded files are read in a separate process with time and memory limits, outgoing requests reach only public addresses unless you allow more, and errors no longer repeat stored values.

## [0.2.5] - 2026-12-15

### Added
- **Live SSE update detection & pre-update confirmation**: Open admin boards now detect new releases and `main` commits automatically over SSE, surface a clearer **Update** pill in the banner, show exact release distance (`vX.Y.Z+N · <sha>`) and commits behind, and present a pre-update confirmation dialog (also supported on mobile) listing release notes and active task work before restarting.
- **Generic `on_close` runner hook & configurable session links**: Runners can now trigger a clean `on_close` hook when a task closes, and the Hermes adapter supports configurable session link URLs.
- **Atomic guest setup & single-section project selector**: Streamlined guest onboarding and single-card sign-in with safe guest controls.
- **Standardized keyboard navigation & contrast checks**: Shared focus trapping, arrow-key navigation, and LIFO Escape handling across dialogs and popovers, paired with automated stylesheet and Vitest contrast-token guards.

### Changed
- **Compact board toolbar & promoted task description**: Streamlined board chrome into one compact toolbar, promoted task descriptions above a compact property strip with collapsible Details, cleaned up agent cards with Chat readiness indicators, and added inline copy feedback on the task ID button.
- **Desktop & mobile touch ergonomics**: Explicit 24px desktop / 44px touch target sizing, dedicated touch action bars, and improved mobile table column widths, row heights, and wrapping composers.
- **Faster startup & backend queries**: Parallelized frontend startup with progressive account loading, pushed task search ranking and `LIMIT` into SQL, cached `ItemCache` projections and `read_criteria` options, and optimized stalled-task checks.
- **Runner & MCP reliability**: Decoupled runner stdout reading into an async update emitter, added async local dispatch for long-polling MCP actions, fenced runner heartbeats and live activity by `run_id`, and improved control delivery and `slate-connect` transient heartbeat retries.
- **Unified hash routing**: Reconciled deep-linked task state across navigation with contextual browser tab titles.

### Fixed
- **Optimistic UI & reconnect stability**: Failed optimistic writes and agent-flag clears now roll back cleanly, search shows status feedback, live activity resyncs cleanly on SSE reconnect without load races, and inline approval cards isolate submitting state per card.
- **Runner edge cases**: Runner now reads the current due time before downgrading `later`, latches disable flags only on missing routes, clears stale reconcile cursors, and returns expired state for unexchanged pairings.
- **Board & workflow polish**: Fixed update channel command formatting, undo targeting, destructive MCP hints, recurrence error handling, and stale keyboard focus.

### Security
- **Strict guest & workspace isolation**: Enforced guest workspace-agent isolation across reads, turns, and supervision events; required edit access on both source and destination sections for list moves; enforced token limits in effective permissions, agent export deny-lists in audit CSV exports, and caller/scope checks on manual automation runs.
- **Hardened auth & outbound boundaries**: Required admin person accounts for `set_hold_done`, verified credentials before lifting the 64 KiB body limit or returning 304/cursor headers, bound ChatGPT OAuth and CLI bridge credentials to trusted origins, and validated/pinned outbound AI provider URLs.

## [0.2.0] - 2026-12-09

### Added
- **In-app Update button & Settings → Updates (`#/settings/updates`)**: Owners and admins get a quiet **Update** button in the upper-right banner whenever a newer build is ready, plus a **Stable releases / Main branch** channel toggle (defaulting to Stable), release notes preview, and copyable manual update command.
- **Pre-built Docker images on GHCR (`ghcr.io/smelterlabs/slate`)**: Published automatically on every release (`:vX.Y.Z`, `:latest`, `:stable`) and `main` push (`:main`) so updating takes seconds with `docker compose pull && docker compose up -d`.
- **Optional one-click host updater helper (`scripts/slate_updater.py`, `deploy/server/slate-updater.service`)**: Loopback/docker-bridge service authenticated by `SLATE_UPDATER_TOKEN` that backs up SQLite, updates, restarts, and verifies `/healthz` without mounting the Docker socket into the Slate container.
- **Quiet glass theme (light and dark)**: Translucent cards, frosted menus and dialogs, and restrained chrome under **Settings → Appearance → Style → Quiet glass**, alongside the Classic look.
- **Unified Settings page**: One Settings page (`#/settings`) organized into **You** and **Workspace** categories, replacing scattered dialogs and footer buttons.
- **Live agent run visibility & mid-run steering**: Watch what an agent is doing right now under "is typing…", send messages that reach the agent mid-run, stop a run from the task window, and inspect saved run steps under each agent answer (`N steps`).
- **Inline approval controls & session links**: Approve or deny paused agent actions directly inside card chat.
- **Hold an agent's done for a person's OK**: Optional workspace setting (**Settings → Agent rules**) that keeps agent-finished cards open until a person reviews and closes them.
- **Recurring tasks materialized a week ahead**: Repeating rules default to creating the next occurrence 7 days in advance (0 for sub-weekly rules) and immediately spawn the next card when closed early.

### Changed
- **Show cards from bar**: Starts with a toggleable chip for the list itself (`hide_own` in `also_show`) so any list page can act as a cross-section board.
- **Quieter task window**: Keeps routine run bookkeeping out of the main All view while preserving full auditability in History.
- **Horizontal scrolling on wide boards**: Keeps the horizontal scrollbar pinned inside the viewport when columns overflow.
- **Migration baseline**: Consolidated schema history into a single `0.1.0` baseline migration.

### Fixed
- Scheduled due runs now skip held or waiting cards so they do not re-trigger prematurely.
- Board pickup and standing-report status stay accurate when an agent is actively handling an Ask.
- Hermes adapter preserves both an agent's final answer and a message arriving right as the run finishes.

## [0.1.0] - 2026-11-09

### Added
- Initial public release: single-process FastAPI + SQLite task board with REST API, MCP server, live SSE board, sections, lists, documents/drawers, chat, automations, Web Push and email notifications, guest project boundaries, and agent runner protocol.
