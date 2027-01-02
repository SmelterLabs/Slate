# Slate feature map

Use the [user guide](USER-GUIDE.md) for instructions and the [architecture guide](ARCHITECTURE.md) for implementation. Each workflow links to its contracts or code. “API” marks operations available programmatically even when the board has no matching control.

[Start and navigate](#start-and-navigate) · [Organize work](#organize-work) · [Create and manage tasks](#create-and-manage-tasks) · [Plan and follow up](#plan-and-follow-up) · [Discuss and share files](#discuss-and-share-files) · [Control access](#control-access) · [Work with agents](#work-with-agents) · [Integrate and operate](#integrate-and-operate)

## Start and navigate

### First use and workspace defaults

[Setup](README.md#local-server-with-docker) · [Authentication](docs/core.md#auth) · [Task rules](docs/core.md#core-rest-and-the-item-rules) · [Permissions](docs/permissions.md)

- Claim an empty workspace once with the setup secret (`SLATE_BOOTSTRAP_SECRET` ≥ 24 chars or first-run log secret), optional starter workspace (`Create starter workspace`) and a dismissible first-run checklist on My Work; recover access with `slate reset-owner`.
- Sign in with email/handle and password, an emailed sign-in link, OIDC/GitHub SSO, an invitation link, or an API token (exchanged via `POST /api/v1/session/exchange` for a bound `HttpOnly` `slate_session` cookie).
- Manage email and password (with opt-in **Also sign out API and assistant tokens**), active browser sessions (**Revoke** / **Sign out other devices**), JSON data export and non-owner account deletion in Settings → Account.
- Set the workspace timezone (from first-run setup when `SLATE_TIMEZONE` is unset, or in Settings → General) plus the workspace default due time (default 17:00) and agent start time (default 06:00).
- Set or clear the default filing list in General; ordinary filing without a list needs a usable default.
- Supply a filing note, default owner and additive tags on a list; guest restrictions still apply.
- Mark a list as reference material to keep it searchable but outside normal work queues.
- Mark a section as a project to surface its earliest eligible assigned deadline or a missing next step.

### Navigation and reconnecting

[Board](docs/board.md#layout) · [Design system](docs/design-system.md#design-system-and-polish)

- Bookmark boards, sections, lists, views, work pages and settings; navigate with Back.
- Open Everything's Agenda at `#/today`; switch **Mine / All** in the header (the sidebar count follows the same scope).
- Switch between Tasks, Docs and Chat inside a section; **More** in the sidebar stays open while viewing Archive.
- Show open tasks first while closed tasks and descriptions load behind them, and catch a sleeping or offline board up in one coalesced step.
- Deep-link to an open card without losing the surrounding page.
- A list or section that is gone says so, with a link to Everything.
- A board that has not loaded after 8 s says "Can't reach Slate" and keeps trying; a refused read names what failed.
- Retry a page that failed to load without restarting the board.
- See Needs you in the tab title and app badge; unread chat flashes a background tab’s title.
- Offline shows "You're offline"; a dropped stream shows "Reconnecting…" and catches up without a reload.
- Open monitor mode (`?kiosk=1`) for a live board with a clock and no navigation or shortcuts.
- Detect a new board build on reconnect or tab return; defer a reload while typing.

### Appearance

[Design system](docs/design-system.md#quiet-glass) · [Design](DESIGN.md)

- Light, dark or follow the system; Classic or Quiet glass; both saved on the account and followed live by other devices.
- Searchable personal timezone picker (all browser-supported IANA zones), 12/24-hour clock format and day/month date order in Settings → Account, following the browser's language by default.
- Use the same appearance preferences across devices; customise section and tag colours.

### Phone and installed app

[Design system](docs/design-system.md#phone-and-installed-app-pwa) · [Offline shell](web/public/sw.js)

- Installs as an app; the cached shell can open offline, but work needs a server connection.
- Phone layout: top bar with search, Needs you, agent chat and Inbox; bottom-sheet menus; full-screen task window.
- Pull down to refresh; composers stay above the on-screen keyboard.
- Share a web page from Android to prefill a task and link.

### Keyboard shortcuts

[Task details](docs/task-window.md#productivity-palette-natural-quick-add-my-work-inbox-undo) · [Key handlers](web/src/App.svelte)

- `j`/`k` cursor, Enter open, `e` complete the open or keyboard-focused task, `x` select, `s` star, `/` view filter, `c` quick add, `b` layout, `f` filter, `?` sheet.
- `g` then `h`/`i`/`e`/`p`/`m` jumps to My Work, Inbox, Everything, Docs, Chat.
- With a task open, step with `j`/`k` and use `d`/`a`/`p`/`m` for Due, Assignees, Priority and Move (plus `e`, `s`, `g` and `?`).
- Escape closes one layer per press; dialogs keep Tab inside and return focus to their opener.

## Organize work

### Sidebar, sections and lists

[Views](docs/views.md#structure-and-editors-on-the-board) · [Favourites](docs/views.md#favorites-bar) · [Combined boards](web/src/components/AlsoShow.svelte)

- Create, rename, reorder or archive sections and lists; restore them from Archive.
- Drag a list onto another list (before it) or a section heading (last) to reorder or move it; or ⋯ → Move to and pick a destination section.
- List settings: statuses (add, rename, recolour, reorder, kind, default) with a fallback when a removed status still holds cards, plus list-scoped custom fields (Short text, Dropdown with option editing, Number, Checkbox; rename, reorder, delete with confirmation).
- Use Show cards from to bring in other sections, hide local cards or include everyone.
- Sidebar counts: open per list, Everything's overdue-plus-due-today, a Needs-you mark per list, and stationary section/list chat links (with phone `@N` badges keeping the section name visible); reference lists and Later cards never count.
- Star tasks, sections, lists, documents and saved views; reorder up to 50 favourites.
- Manage tags across tasks, documents and repeat rules; merge or rename without retagging each card.

### Views, layouts and the toolbar

[Board](docs/board.md#views) · [Views](docs/views.md#views-board) · [Layouts](docs/views.md#layouts)

- Board, List and Table layouts; `b` flips Board and List.
- Default view: a list groups by its statuses with every column kept open; Everything and sections show the due board.
- Group by workflow, date, priority, owner, tag or location; multi-value cards can appear in several groups.
- Multi-key sort with empty values last; List column headers sort and flip.
- Build nested AND/OR rules with viewer-relative criteria; incomplete filters do not apply.
- The view text filter (`/`) matches title, description or card ID and is not saved.
- Keep toolbar changes as per-account drafts across reloads and devices until Save, Save as new or Revert; Me, Closed and layout switches stay local.
- Return to the last view per scope; save a shared or private view (a lock marks private tabs); rename, duplicate, pin or remove tabs.
- Restore an archived view through the API without reconstructing its filters.
- Customize: on Board, card details as chips, title lines, density, fold or hide empty columns, named due days; on Table and List, toggle any built-in column (Status, Assignees, Due date, Start date, Priority, Tags, Description, Latest comment, and List on multi-list views) plus that list's custom fields per view (Description and Latest comment are opt-in and load on demand) while preserving custom column order.
- Open the folded Later group at the end of Board, List and Table; a start time later today does not move a card to Later.
- Subtasks as their own cards, with a "Subtask of" label and a line to the parent; a subtask that needs you always shows as one.
- Table: move between rows with Up/Down, open with Enter, hover or click to edit built-in fields, click-to-edit Description, read-only Latest comment snippets (click to open the card), inline-editable custom fields, select the title to open the task or the pencil to rename; drag field or custom-field headers to reorder columns (Name stays pinned first), drag any column's right edge to resize (double-click or keyboard to reset), persisted in view drafts and saved views ([E2E](web/e2e/column-reorder-resize.spec.ts)).
- List: dynamic column headers and rows respecting the view's Customize toggles, custom column order (drag field headers to reorder with Title pinned first), and custom column widths (drag right edges to resize, double-click to reset), persisted in view drafts and saved views.
- Switch on Me or Closed and combine with a local search without changing the saved view.

### Cards and columns

[Views](docs/views.md#clickup-style-board) · [Unread comments](docs/board.md#comment-dots)

- A card shows title, counts row and pills chosen by the view; priority edge, red when overdue.
- Spot cards that need you by their coloured ring and **Needs you** label on Board, List and Table; see active agent work from moving light and striped working pills.
- See open questions addressed to you and distinguish agent activity from work that needs your attention.
- Comment dot: gray (agents), blue (a person), pulsing (mention or question); clears when you open the card or read or clear its Inbox entry.
- Draft tag when you left unsent text on the card; Duplicate pill on a marked copy.
- Hover: select box, complete circle, Run now (when an agent can take it), ⋯; the due and priority pills become pickers.
- Open the card menu to reschedule, change priority, move, select, copy, put away or trash.
- The copy-ID chip copies without opening or dragging the card.
- Column ⋯: collapse, select all, add task; folds are per view on the account; Later starts folded.
- Columns show 25 cards then "Show more", and build only the cards near the screen; empty columns fold to strips (lists excepted).

### Drag and drop

[Board](docs/board.md#views) · [Design system](docs/design-system.md#phone-and-installed-app-pwa)

- Drop to set status, day, priority, owner, list or tag; a section needs a single destination list.
- Dropping on Done completes; Overdue, No status, Later and None refuse with a note.
- Empty space under a short column and folded strips take drops.
- With Manual sort a line shows where a card lands between two others.
- On a list page, a brought-in card drops by status kind into its own list and never renumbers across lists.
- Long-press drags by finger; hold and release opens the card menu.

### Bulk changes

[Views](docs/views.md#views-board) · [Bulk controls](web/src/components/BulkBar.svelte)

- Select by box, `x`, Shift-click range, column Select all, or the card menu; while selecting, a click selects.
- Bulk status (exact on a list page, by kind elsewhere), due, priority, add/remove tag, assign (replaces), move.
- Put away and Trash ask once, then clear the selection; Trash has Undo.
- A moved selection leaves subtasks whose parent is not selected.

### Search and the command palette

[Task details](docs/task-window.md#one-search)

- Ctrl/Cmd+K or the search pill: fuzzy over commands, places, views, channels, tags and loaded tasks, then server hits from descriptions, docs and chat.
- `>` commands only, `#` tags only; the pinned Create row at the top files a task from the text with Shift+Enter.
- With a task open the palette offers its complete, put away, trash and copy link.
- Open monitor mode in a new window from the palette.

## Create and manage tasks

### Quick add

[Board](docs/board.md#writes) · [Quick-add grammar](docs/board.md#quick-add-grammar)

- Quick add files one item with `#tag`, `@who`, `!priority`, `~list`, dates, times and `start:`, with a live preview.
- Create a repeat rule from a phrase such as “every Monday” instead of a one-off task.
- In Everything or a section a list picker sits beside the box; the last pick is remembered per view on this device.
- The placeholder is the target list's filing note.
- Plain quick add can reveal the destination list’s own cards when hidden.
- Use + Add Task to inherit column defaults (or override with `~list` in plain entry; an unknown list stops filing); Enter keeps the box open.

### Reuse work and import tasks

[Templates, CSV and calendar feeds](docs/core.md#templates-csv-and-calendar-feeds)

- Save a task as a template (**⋯ → Save as template**) and create new tasks from templates on any editable list (**Templates → New from template**).
- Save a list's statuses and optional top-level tasks as a private or workspace-shared list template to start a new list.
- Preview a CSV (file or pasted text) with row validation and import tasks into an editable list, optionally skipping invalid rows.

### AI-assisted filing

[AI filing](docs/core.md#ai-task-creation) · [Providers](deploy/server/RUNBOOK.md#ai-add-optional)

- Switch between plain and AI entry on the current device when AI is configured.
- Describe details, dates, assignees, priority, status, tags and repeats in one request.
- Let Auto use editable list notes and statuses, or lock the destination before filing.
- Inspect the filing receipt, open the card or move it to another list.
- Choose API providers, a local model, a compatible server, a signed-in CLI or ChatGPT sign-in.
- Discover models, enter a custom model and test the primary and optional backup separately.
- Connect or disconnect ChatGPT; use an authenticated host bridge for an external CLI.
- Try a backup provider on failure; fall back to local parsing on failure or overload.
- Keep the created task if attaching its recurrence fails; check for the repeat before refiling.
- Per-account per-minute and daily limits (`SLATE_AI_RATE_LIMIT_PER_MINUTE`, `SLATE_AI_DAILY_LIMIT_PER_ACCOUNT`) and a 1,024-token output cap bound AI calls; guests and Partners are blocked from paid cloud providers by default (`SLATE_AI_ALLOW_GUESTS=false`) and fall back to local parsing.

### Task window

[Task details](docs/task-window.md#task-window-comments-checklists-files-watchers-activity) · [Custom fields](src/slate/service/custom_fields.py) · [Task links](src/slate/service/links.py) · [Drafts](docs/task-window.md#drafts-unsent-text)

- Header: crumbs to the list and each ancestor, copy ID, star, copy link, Move, ⋯, dock, close.
- Copy Markdown, navigate to a parent or manage attachments and checklists from the task menu.
- Title saves on Enter/blur and on close; Escape reverts it.
- Set owners, priority, dates, tags, Done means, reminders, waits, repeat rules and list-scoped custom fields (Short text, Dropdown, Number, Checkbox).
- Autosave a description; create nested subtasks up to four levels deep.
- Completing or closing the task closes the window; reopening keeps it open.
- Agent cards put the conversation first and fold fields into Details.
- Resize from the corner, widen the activity column, dock right third or quarter with the board usable beside it; remembered per device.
- Recover unsent comment drafts on this device for up to 30 days; see the Draft marker.
- Create, reorder and tick checklist entries, independently of subtasks.
- Relate cards, mark duplicates and add blocking dependencies; completion can unblock other work.
- Write, edit and delete task comments; mention accounts to bring them into the conversation. Typing `@name` of one person with `?` offers a one-click **Ask \<Name\>** toggle without sending a question on its own.
- Reply to a person-to-person question (via its **Reply** button, or a plain comment when it is the only open question to you on the card) to mark it **Answered** by default with a one-click **Keep it open** toggle; askers see **Answered** with one-click **Reopen**, while **Resolve** closes without an answer. REST and MCP keep comments non-closing unless `answers_comment_id` is passed.
- Copy fenced code or text blocks in one click from task descriptions, *Done means*, comments, chat, document discussions/reviews and document history previews.
- Jump back to the source chat message or document from a task's **Origin** links.
- Reply to the author or add and remove a reaction on a task comment.
- Attach or drop files; inspect earlier edits, agent activity and outcomes.
- Follow a task without taking ownership; change who watches it.

### Undo

[Task details](docs/task-window.md#productivity-palette-natural-quick-add-my-work-inbox-undo)

- Ctrl/Cmd+Z undoes the last of up to 50 board changes.
- Undo supported moves, bulk edits and removals from the confirmation message.
- Reverse the last quick addition while the ten-minute creation undo is available.
- Undo a plain quick-add repeat from its confirmation (ends the rule and removes loaded cards; check for remaining occurrences).
- Undo an AI addition from its own receipt even after intervening changes.

### Needs you, My Work and Inbox

[Task details](docs/task-window.md#productivity-palette-natural-quick-add-my-work-inbox-undo) · [Task rules](docs/core.md#core-rest-and-the-item-rules)

- Needs you groups waits, blockers, questions, reviews, stalled work and missing project next steps.
- The desktop pill (bottom right) opens the list; the phone pill goes to My Work; answer one-question asks from the row, or press **Reply →**, **Answer →**, **Open →** or **Unblock →** to open the card (**Reply →** and **Answer →** focus the answer box for that question).
- Use **Show on board** from Needs you to locate and highlight a task without changing saved column folds; give a project a next step or choose **Not a project** on its missing-step row.
- My Work: tiles, Needs you, your work by due bucket (Later and No due date folded), Waiting on others (`GET /today/waiting`, grouped by person, oldest first, folded when empty, no badge), depends-on, handed off, newest notifications, done this week.
- Decide: your work more than 14 days overdue, above Needs you on your sweep weekday.
- Inbox: mentions, questions, chat, assignments, agent-closed tasks (with one-click **Reopen**), and changes on followed tasks with scrubbed first-word excerpts; opening the task reads them, and the sidebar count agrees with the **Unread** tab.
- Filter notifications, mark one or all read, or clear entries without removing tasks (**Clear all** offers **Undo**).
- See level-0 entries and routine level-1 watching, status, update, archive and move entries in **Activity**; the Inbox badge and **Unread** tab count unread entries at level 2 or higher.
- Swipe a My Work or List row right to complete, left to snooze to tomorrow.
- Park a task with a note and return date, or name a person or agent in Waiting on.

### History, removal and data recovery

[Task details](docs/task-window.md) · [Trash and export](docs/trash-and-export.md) · [Revert](src/slate/service/revert.py)

- Read comments, activity, field history and numbered description versions.
- Revert supported edits from the activity log only if the field still matches.
- Undo creation of your own childless task for ten minutes, distinct from trash.
- Find closed tasks under Done; put away or bring back a task with its descendants.
- Restore archived lists and sections without recreating their contents.
- Trash a subtree and restore the tasks removed together, preserving older archive state.
- Purge a trashed tree, empty trash as admin or configure automatic expiry; events survive.
- Export scoped JSON with task context, documents and chat, or spreadsheet-safe CSV rows.
- Download a consistent database backup as the workspace owner, separate from an export.

## Plan and follow up

### Calendar subscription

[Templates, CSV and calendar feeds](docs/core.md#templates-csv-and-calendar-feeds)

- Create, rotate or revoke a private read-only RFC 5545 `.ics` calendar feed URL in Settings → Account (scoped to dated tasks you can read; anchored to `SLATE_PUBLIC_URL` when set).

### Recurring tasks

[Recurrence](docs/recurrence.md#recurrence-engine-and-scheduler)

- Make the current task the first occurrence without duplicating it.
- Choose daily, weekly, monthly, yearly or custom rules; stop by date or count.
- Preview upcoming dates, lead time and a plain-language description.
- On a schedule or When done; When done can reopen the same item.
- Skip weekends; carry checklists over; before-due alerts always carry over.
- Title template with `{date}` (`{iso_date}` also works; the editor names only `{date}`).
- Choose assignees for future occurrences separately from the current task.
- Choose a missed-date policy: create, move forward or skip while open.
- Set creation lead time; frequent schedules default to same-day creation.
- Complete the newest scheduled card to bring forward creation of the next eligible one.
- Manage readable rules on the Repeating page (`#/rules`) with Active, Paused, Ended and All tabs and search.
- Edit (future instances), Pause / Resume (no catch-up), End (final).
- Card label shows the repeat (`↻ Weekly`).
- API: run a rule’s scheduling check now; it may have no eligible occurrence.
- API: list upcoming dates not yet filled by cards.
- API: adopt a task into an existing rule.
- API: choose a rule timezone and start date or include ended rules.

### Due alerts and return dates

[Recurrence](docs/recurrence.md#due-events) · [State transitions](docs/state-machines.md#due-stages) · [Due logic](src/slate/service/due.py)

- Due soon (24 h), due and overdue alerts on open work-list cards.
- If no person is assigned, route due alerts to the human creator or workspace owner.
- A `working` badge with no lease for 30 minutes is cleared.
- A parked card returns at the workspace agent start time (default 06:00) on its date with a "Back today" reminder.
- Recover due stages on the next scheduler tick without repeating a recorded alert.

### Reminders and the daily digest

[Notifications](docs/notifications.md#reminders-daily-digest-and-push-notifications)

- Set multiple before-due reminders with preset or custom leads; they follow the due date.
- One-off reminders at a time, with an optional note.
- Remind someone else (needs edit on the list).
- Remove a reminder (the reminded account or whoever set it).
- Upcoming reminders list (Settings → Notifications shows 20; `GET /reminders` up to 500).
- Daily digest on/off and hour, with today's preview (`GET /me/digest`).
- Weekly sweep day puts stale cards under Decide in the digest.
- API: Reminders over MCP (`slate_reminder`: add, list, upcoming, remove, digest).

### Notifications: channels and preferences

[Notifications](docs/notifications.md) · [Email and delivery choices](docs/notifications.md#email-notifications-and-delivery-choices)

- Turn push on or off for this device; Send a test; see and remove devices.
- Install hint on iPhone; OS-permission hint after a test.
- Set separate device and email preferences for ten notification groups (including "An agent closed my task").
- API: opt into separate move and archive push alerts.
- Email address and Send a test email (shown only when the server has SMTP).
- Quiet hours (the person's own time zone, or workspace time when none is set); only level 4 passes.
- Escalation after N minutes (default 120, 0 off).
- Watch tasks automatically (created, assigned, commented).
- Planning prefs on the same page: Later window (`lead_days`) and sweep day.
- Tap a notification to open its task, chat thread or doc.
- Unread chats and `@mentions` count on **Chat** in the sidebar.
- Track delivery attempts, failures and dropped alerts separately from read status.

### Alert timing and escalation

[Notifications](docs/notifications.md#notification-level) · [State transitions](docs/state-machines.md#attention-alerts-what-makes-a-phone-buzz) · [Push bridge](integrations/push/README.md)

- One loudness level (0-4) per alert, shared by push, email and the bridge.
- An agent run's alerts wait for the run to end and release as one; a question skips the wait.
- Quiet-hours alerts release as one summary at the end.
- Unanswered waits and unread mentions from people can escalate once to level 4; ordinary chat does not.
- API: Released-alert feed with an opaque cursor (`GET /inbox/alerts`; no MCP action).
- Forward released alerts to a push broker with the optional bridge.

## Discuss and share files

### Pages, drawers and file revisions

[Documents](docs/docs-and-files.md) · [Document tests](tests/test_docs.py)

- Start a blank page or use a meeting, plan, decision, runbook or agent log template.
- Edit auto-saving Markdown pages nested up to eight levels deep.
- Move pages between locations, reorder siblings and pin a document for quick access.
- Embed files and pasted images within a page, separately from versioned file documents.
- API: append Markdown or replace a heading’s section with a revision check.
- Page history: one version per sitting, named versions, side-by-side diff, restore.
- Concurrent edit: a conflict banner with Take theirs, Keep mine or Download my draft.
- Embed live task cards, page links and backlinks; create a task from a selection.
- Facts block shown as a table and searchable.
- Upload a file document and record a change note with each new revision.
- Make an older revision current, pin the revision in use.
- Compare revisions: text, sheet cells, PDF/DOCX approximate, image swipe.
- Search page text and the current revision's extracted text.
- Retain an accepted upload even if extraction fails or exceeds the indexing budget.
- Drawers: a list of documents with folders, file table, filtering, sorting and pinning.
- Read a created date from a filename when present, following the uploader's date-order preference and skipping ambiguous numeric dates when unset.
- Tags, kind and file-group filters, tree sort.
- Project documents hub with drawers, pages and Needs you.
- Move a task attachment to Docs & Files.
- Archive, restore and delete pages; duplicate a page.
- Phone: tree first, page over it, every action in a ⋯ menu.

### Discussion and document review

[Documents](docs/docs-and-files.md) · [Page mentions](docs/agents-work-loop.md#doc-mentions-wake-an-agent-doc-asks)

- Discussion comments with @mentions and Ask.
- Review threads anchored to text, an image spot or a PDF page; resolve and reopen.
- Suggested replacement accepted only on unchanged, unique text.
- Outdated threads folded by revision.
- Unsent comment and review drafts kept per account and document.
- @mention or Ask an agent on a page: it replies in the thread, no task run.
- Track document replies on the page or in Discussion; use Retry or Clear when offered.
- API: ask again with `slate_doc ask_again` or clear a stopped turn with `POST /work/doc/clear`.

### Attachments and previews

[Task details](docs/task-window.md) · [Collaboration security](docs/collaboration-security.md)

- Attach files to a task; open images, videos (including upright videos and tall images fitted to the viewer), PDFs and text inline, others download.
- Word and Excel previews drawn in the browser.
- Pasted images in comments and bodies stored as attachments.
- Upload bodies counted, request body capped, per-account storage cap.
- Served files never run as HTML, SVG or XML from Slate's address.

### Chat

[Chat](docs/chat.md)

- A chat per list and section, plus General.
- One-level threads, reactions, edit (author) and delete (author or admin).
- Mentions, task links and page/list links.
- Track what was actually seen, jump to the first unread message or mark all read.
- Unread counts and the Inbox agree across devices.
- Send screenshots and files with a message.
- Turn a message into a task (files copied).
- Chat panel beside the page, resizable, fullscreen, open as a page.
- Section chat link in the sidebar.
- Mute or unmute a channel's messages and replies without muting direct `@mentions`.

### Agents in chat

[Chat](docs/chat.md) · [Agent workflow](docs/agents-work-loop.md#chat-mentions-wake-an-agent)

- Each agent's own chat; a workspace agent answers without `@`.
- A project agent answers only an explicit `@handle`.
- A project agent's chat belongs to its project, readable by guests from the share on.
- Mention a push agent in chat; track pickup, waiting and work or clear a stopped turn.

## Control access

### Members, roles and sharing

[Permissions](docs/permissions.md) · [Collaboration security](docs/collaboration-security.md)

- Manage owners, admins, members and guests; only the owner promotes admins or hands over ownership.
- Invite members with single-use expiring sign-in links (optionally emailed); only the owner can invite admins or reissue links for already-joined members and admins.
- Manage account details, disable access, issue personal tokens and revoke individual credentials.
- Inspect daily activity by source, frequent event types and token use.
- Admin powers require an unrestricted owner/admin browser session or an unlimited admin-scope API token.
- Private sections and lists; share at view, comment, edit or (on a private section for a person) Partner. Turning on Private previews workspace members and agents with active work there (assigned, asked or watching), ticked to keep by default, and shares with them as Private turns on in one change; stays one click when nobody is affected. Turning Private off downgrades any Partner shares on that section to edit.
- Access panel: what an account reaches and why.
- Tokens limited to some lists or sections at a capped level.
- Unsharing reaches open boards at once.
- Restrict full webhook addresses to the author and administrators.

### Private projects and guests

[Collaboration](docs/collaboration.md) · [Shared project collaboration](docs/shared-project-collaboration.md)

- Invite a guest or Partner to a private section with a single-use, seven-day link (handle auto-fills from name, editable); a valid unused link names the inviter, project, access (guest or Partner) and sign-in name in plain words and encourages an optional password for other devices, while invalid, used or expired links reveal nothing.
- Partner level on a private section: access renews automatically while used (no 30-day end date or expiry notice), and the Partner can see who has access and invite, adjust or remove non-partner guests in that project only; cannot change or remove the owner, admins or other Partners, grant Partner, toggle Private, share agents elsewhere, or see workspace settings, other sections or workspace agents.
- Thirty-day browser session, "Access ends" date and a three-day notice for non-partner guests.
- Extend 30 days; owners (and Partners for guests in their project) can copy a fresh link for another device, and signed-in guests or Partners can create a one-time second-device link in Settings → Account (same account, access and end date—or renewing for Partners—dying on sign-out or removal).
- Paste an invitation link into the installed app.
- Used or unavailable links lead with **Already joined? Sign in** and device-link guidance; opening a new link clears any previous error.
- **Remove** on a person in Share ends their section share, section invitations (plus unused links they issued there) and (when no other shares remain) every browser session across all devices in one change; guests in other sections keep those. Owners see who invited whom on every row; when sharing another project with a Partner-invited guest, Share warns that the Partner saw that guest's invite link and asks to confirm before granting access. When removing a Partner, guests that Partner invited keep access by default, with an opt-in checkbox (`remove_invited_guests=true`) to remove them in the same change. A removed guest signing in sees plainly that nothing is shared any more.
- Cancel a pending invitation on its own, or sign out one device from an accepted invitation row; every row shows the guest's name and its device or date.
- Project home puts tasks first above a compact foldable panel (lists, pages & drawers, participants, and whiteboard settings for non-guests) that remembers its folded state per person.
- Guest first page: a guest in one project opens there (several projects open My Work) with a short welcome naming the project and inviter, Needs you here (questions asked of them and assigned tasks, with a matching count or one plain sentence when empty), then tasks and pages.
- Guest menu offers only what a guest may use (hiding Repeating, Agents, Templates, Import CSV, whiteboard settings and task history Revert; server permissions stay as enforced) and opens Chat directly to a readable channel instead of General.
- Reminders and other system events from Slate display as Slate (never Someone) for every role.
- Digests and notifications show a guest only what it can reach now.

### Guest boundaries

[Collaboration](docs/collaboration.md)

- Keep workspace agent identities and their activity out of guest responses; cards assigned to a hidden workspace agent show "With the team" (`assigned_hidden: true`) with no name, kind, count or activity.
- On cards in projects with guests, show the team "Guests can't see this" on workspace-agent answers (and warn in the composer before writing to or asking a guest when the newest answer is hidden), with one-click **Share** / **Undo** (`POST`/`DELETE /comments/{id}/share`) that reveals only that answer's text and files under the sharer's name with no agent or hidden-state trace to guests.
- Members-only chat marked "hidden from guests".
- A guest cannot ask, assign, run, wake or steer a workspace agent's card.
- Error messages and event replay name no hidden account.
- Guest uploads work inside the share only; chat files follow their message.

### Agent rules

[Permissions](docs/permissions.md) · [Authority](docs/agents-work-loop.md#who-decides-what)

- Owners and admins tick what no agent may do; refused with a workspace-rule message.
- Defaults deny delete for good, archiving structure, sharing and token/account management.
- Hold agent-completed tasks for human sign-off independently of tool permissions.

### Audit log

[Permissions](docs/permissions.md) · [Audit filters](src/slate/service/audit.py)

- Filter accessible changes by actor, source, date or subject; compare values and export CSV.
- Non-admins see their lists' history and their own actions; personal events stay private.
- Group changes by agent run or session, distinguish reversible edits from irreversible external deliveries, and preview before reverting a run atomically.

## Work with agents

### Connecting agents

[Connect your agent](docs/connect-your-agent.md) · [Connection kit](docs/agent-kit.md#agent-connections-and-portable-installation) · [Chat apps](docs/agents/chat-apps.md)

- Choose runner pairing, Remote MCP / API access or manual hand-off.
- Add a member-owned personal agent (when permitted): only its owner directs or manages it, capped at the owner's own access.
- Exchange a short-lived single-use pairing code for scoped credentials on a computer.
- Distinguish code expiry, connected but untested, ready, offline, setup failure and disconnect.
- Diagnose with `slate-connect doctor`; `--test` requests an agent turn.
- Disconnect. Revokes that connection's credential only; it does not claim a remote job stopped.
- Accounts and tokens for agents. One account per agent or chat app, scoped tokens shown once, usage, rotate, revoke, disable.
- Inspect an agent's **Effective access** preview and surface plain reasons when a mention cannot be picked up (offline, unsupported surface, or no list coverage).
- Connect a manual agent from a chat app without a task runner.
- Export example configuration and adapters with `slate-runner-assets`.

### Taking and finishing work

[Agent workflow](docs/agents-work-loop.md#agent-work-loop-and-agent-stream) · [Quickstart](docs/agents/quickstart.md) · [State transitions](docs/state-machines.md)

- Take the highest-ranked eligible task with a time-limited lease and private run proof.
- Heartbeat and lease. A held card stays the agent's while it heartbeats with its proof; a bare heartbeat writes no history.
- Finish as done, review, later, ask, answered, failed, blocked or release; retry an identical finish safely.
- Standing line. Every card carries one line saying where it stands and whose move it is.
- Claim atomically or report progress, a block, review, failure, completion or idle directly.
- Reconcile an expired run with proof, or clear it after checking the work has stopped.
- Card closed during a run. Someone else's close stops the run; the agent's own close still posts its answer.
- Asked-only turns: `answered` keeps the card open; when authorized on the board by a person in charge of the agent, `done` can close an open card (subject to workspace sign-off).
- Copy a task brief with dates, completion criteria, checklist, recent comments and filing context.

### Questions, review and failed runs

[Authority](docs/agents-work-loop.md#who-decides-what) · [Assigned comments](docs/agents-work-loop.md#assigned-comments-ask)

- Ask one to four questions, optionally with answer buttons, and wait on a named person.
- Answer by button or reply (including partial answers on multi-question asks, keeping unanswered questions open); after replying, the badge turns calm (**Answered** / **Reply sent**) and leaves Needs you until pickup.
- Assign a comment without assigning the task; resolve the request independently. The Ask picker defaults to **No one (comment)** on person-filed cards with no agent involvement, or to the card's or filing agent; asking works on parked, blocked, future-start and reference cards.
- Ready for review (and Finished held for OK): choose **Approve and close**, **Send back** (reply to restart the agent) or **Keep open**; once settled, the agent does not redo the card on move, reopen or undo without a message, Run now or future schedule.
- Retry failed runs after 5 and 30 minutes, then hourly; alert once on the third failure, and pause or resume retries separately from **Run now**.
- Nudge an agent after four hours without a next step, then surface stalled work.
- Surface refused actions on the card through participating clients.

### Run now and scheduled pickup

[Agent workflow](docs/agents-work-loop.md#run-now-the-due-gate-and-the-runner) · [Pickup](docs/agents-work-loop.md#due-task-concurrency-and-pickup-evidence)

- Run now can bypass a future start or wait, not a blocking dependency or a live lease.
- Start eligible work at the due time, or at the workspace agent start time (default 06:00) for date-only deadlines.
- Later. The agent finishes `later` and the due time runs it again; the runner reads the current due time first.
- Wake modes. Push (Run now), pull (Nudge the owner) or manual (Copy brief).
- Pickup evidence: Waiting for pickup, waiting its turn when a runner is at its slot limit (`GET /checkin/stream?slots=N`), Not picked up yet, No live connection seen.
- Next up. What each agent will run in the next 24 hours, by the work loop's own rule; also in the digest.

### Conversations during a run

[Agent workflow](docs/agents-work-loop.md#the-card-is-the-conversation) · [Approvals](docs/agents-work-loop.md#inline-command-approvals)

- Keep replies on the card and resume the same conversation on supported runners.
- Session link. Open ↗ to where the agent works, kept after the run; extra link schemes only when the server allows them.
- Steer a run on supported adapters; confirm receipt or continue with unread messages next turn.
- Request Stop; if remote termination is unconfirmed, the card shows **Connection lost** until verified with **Confirm stopped** (supported adapters auto-settle after restarts via the `settle` hook).
- Human board comments from an unrestricted browser session count as authorized instructions for the agent; guest, agent, API-token and OAuth comments stay quoted information (live command approvals still require clicking the button).
- With a supported runner, approve once, allow a session when offered, or deny a live command.
- Live activity box. What the agent is doing now, not history.
- Run log. The steps behind an answer, kept with its comment.

### Agent oversight

[Agent workflow](docs/agents-work-loop.md#agent-reports-presence-roster-and-rate-limits) · [Permissions](docs/permissions.md) · [Roster](docs/board.md#agents-page)

- Inspect presence, active cards, parallel slot capacity and running counts (`slots`, `running`), open counts, daily activity and the agent feed.
- Rate limits. Per-token read and write limits with Retry-After.
- Inspect upcoming runs, expired holds and unclaimed requests without taking work.

## Integrate and operate

### Runners and adapters

[Runner](docs/agents/runner.md) · [Gateway and CLI](integrations/hermes/README.md) · [HTTP example](integrations/runner-example/README.md) · [Section adapter](docs/agent-kit.md#optional-section-chat-exec-adapter)

- Configure multiple agents per runner, each with its own token, environment and cursor.
- A command per task. Card JSON on stdin, progress lines, one explicit result line; exit 0 alone is not success.
- Set parallel slots per agent; default to one and isolate work by card.
- Retry an undelivered result with the original body rather than rerunning the task.
- Drain for upgrades. A `.drain` file closes admission and reports when idle.
- Protocol check. An old runner gets 426 with how to update.
- Hermes gateway adapter. Task, chat and doc turns, one session per card, mid-run messages, Stop and inline approvals.
- Hermes CLI adapter: start a fresh process per task turn without a gateway.
- Pair [Claude Code](integrations/claude-code/README.md) or [Codex](integrations/codex/README.md) with `slate-connect`, and install a user-level background service on Linux, macOS or Windows with `slate-connect install-service`.
- Handle task closure via `on_close` and auto-settle cut-off runs via `settle` when supported; recover claims with `claim_id` and submit late results without rerunning.
- Worked example for an HTTP agent service.
- Keep chat sessions separate by channel and thread without creating task runs.

### MCP, clients and change feeds

[MCP server](docs/mcp-server.md) · [Clients](docs/agents/clients.md) · [Agent events](docs/agents/events.md) · [MCP](docs/agents/reference/mcp.md)

- Use MCP over HTTP or stdio; opt into more than the five default tools.
- Authorize remote MCP assistants with OAuth 2.1 PKCE, select a tool profile on the consent page, and revoke access.
- Use Python or TypeScript clients for work, run proof, check-in, conditional reads and retry.
- Check-in: queue plus news since a cursor with long-poll (check-in is not ETag/304 cached).
- Agent stream (`/checkin/stream`) and event stream (`/events/stream`): live news, work hints and control messages over Bearer or cookie auth (`?token=` query auth is not accepted).
- Generated agent reference. Every route, MCP action and event type, rebuilt by `uv run slate docs`.
- Claude Code kit and Slate skill. MCP config plus one skill for any agent app; Windows installer.

### Programmatic work and synchronization

[Task rules](docs/core.md#core-rest-and-the-item-rules) · [Fast lane](docs/fast-lane.md) · [Live stream](docs/live-stream.md) · [REST](docs/agents/reference/rest.md) · [Event types](docs/agents/reference/events.md)

- Explore the live OpenAPI schema or use the generated agent reference.
- Deduplicate imports with a unique external reference, including closed or archived cards.
- Filter and order items; page results, request selected fields or fetch a set of IDs.
- Request a change delta from an event cursor; check events for removals.
- Query Today’s groups or the assigned overdue sweep, separately from the inactivity filter.
- Apply a common bulk change to up to 500 IDs, including relative tag edits or cross-list status kinds.
- Chain up to 100 eligible operations with references; choose atomic or independent outcomes.
- Request final task views or intermediate snapshots from a batch.
- Associate changes with an actor, source and optional session reference.
- Read the event log by item, actor, kind or type; select recent history or resume forward.
- Stream live changes with cursor replay and overflow recovery; transient activity does not replay.
- Revalidate eligible reads with ETags and inspect timing headers.
- Split an existing task into explicit children; ordinary filing never invents subtasks.
- Send binary uploads directly or as Base64 for clients limited to JSON.

### Automations (API only)

[Automations](docs/automations.md#automations) · [Rule engine](src/slate/service/automations.py)

- Create, edit, disable and delete rules through REST or MCP, without a board builder.
- Match task events and conditions; change fields, move tasks, notify by comment or call a webhook.
- Run a rule immediately on one task.
- Inspect runs for one rule or the whole workspace.
- Send a signed webhook and rotate its secret.
- The task's activity names the rule behind a change.
- Health lists the last day's failed and partly failed runs.
- Check uncertain webhook deliveries before repeating an external action.
- Agent rules setting can bar agents from changing automations.

### Health and observability

[Health](docs/health.md#health-and-observability) · [State transitions](docs/state-machines.md)

- Inspect failures first in Settings → Health or request the report over REST or MCP.
- Background jobs: twelve scheduler pollers with last run, last success, errors.
- API: replay quarantined engine events after correcting the cause and checking for prior effects.
- Engines: scheduler, automations, push, email (running, off with reason, failing).
- Calls, errors and slow calls per token over the last hour.
- Response-time percentiles and slowest routes.
- Queues and engine lag; database, blobs and free disk.
- Backups line when the deploy pack records one.
- Your own push failures, removed devices and questions open over a day.
- Notify owners and admins after repeated job or engine failures and again on recovery.
- Check public service health (`/health`) separately from build and deployment identity (`/healthz`).

### Installation, updates and recovery

[Installation guide](docs/install.md) · [Build and test](ARCHITECTURE.md#run--test--build) · [Host setup](deploy/server/RUNBOOK.md) · [Updater](deploy/server/RUNBOOK.md#updates-from-the-board) · [Repository checks](docs/repository-checks.md)

- Run portable Compose from a prebuilt image or a local source build with persistent storage.
- Opt into automatic HTTPS with Caddy (`docker compose --profile https`) on a configured domain; back up `SLATE_SECRET_KEY` or `.secret_key` separately from SQLite.
- Install a Python API/MCP server separately; optionally serve a compiled board.
- Run the managed Linux service behind HTTPS with a supervised container and backup timer.
- Apply database migrations at container start or explicitly with the CLI.
- Check enabled private webhook targets before changing outbound policy.
- Inspect version, commit distance and board bundle identity independently of runner compatibility.
- Select Stable or Main; open admin boards detect new builds automatically via periodic checks and live SSE pushes, surface a compact Update pill when behind, and show notes and active task work before updating.
- Apply through the optional host helper, follow its log and reload (normal browser sessions and passwordless owners skip password step-up; exchanged token sessions on passworded accounts confirm password once), or update manually by installation type.
- Take scheduled and pre-change backups, check their integrity and monitor the last outcome.
- Roll back a compatible build or restore a matching backup when the older code lacks a migration.
