# Task window, drafts, productivity, search and revert

The item detail window and what sits around it on the board: comments, checklists, files,
watchers, activity; unsent drafts; the palette, natural quick add, My Work, the inbox and undo;
one search; revert from the log.

## Task window (comments, checklists, files, watchers, activity)

The board's item detail is a large centered window (`web/src/components/task/`). The API behind
it:

- **Comments**: `GET /items/{id}/comments`; `POST /comments/{id}/reactions {emoji}` and `DELETE
  /comments/{id}/reactions/{emoji}` (one emoji per account per comment, idempotent; table
  `comment_reactions`). `DELETE /comments/{id}` (`comments.delete_comment`, 204) hard-deletes a
  comment for its author or an owner/admin (403 otherwise) with its reactions, and records one
  `comment.deleted` whose `before` is the comment's snapshot plus `reactions`: the audit log keeps
  the text, the activity line (`history.verb`) shows only whose it was. An open Ask closes with
  the row. `comments.not_about_deleted_comment()` drops every event about a deleted comment from
  the inbox and check-in news. Guests: `access._hidden_comments` also lists deleted comments that
  were by or to a workspace agent (read from the event's `before`, the row being gone), and
  `EventGate._for_guest` drops their live `comment.deleted`. `CommentOut` carries `reactions [{emoji, account_ids}]` and `mentions`
  (handles). A mention is `@handle` of a real account (`comments.MENTION_RE`). `item.commented`'s
  `after` carries `mentions`; an edit that adds a mention records `item.mentioned {comment_id,
  mentions}` for the new ones only.
- **Custom fields** (`web/src/components/task/CustomFields.svelte`): mounted directly below the
  property strip only when the task's list defines custom fields. Renders Short text, Dropdown,
  Number and Checkbox controls in field position order, saving via `PATCH /items/{id}`
  (`custom_fields`), reverting on refused writes, and reflecting live `item.custom_field_updated`
  and `list.custom_field_*` SSE events.
- **Checklists**: tables `checklists` and `checklist_items` (entries carry `item_id` too, so counts
  need no join). `POST /items/{id}/checklists {name, items[]}`, `PATCH|DELETE /checklists/{id}`,
  `POST /checklists/{id}/items`, `PATCH|DELETE /checklist-items/{id}` (`done`, `title`, `assignee`,
  `position`). Every write returns the whole checklist. Ticking records
  `checklist.entry_checked|unchecked` rather than a timestamp diff. Deleting a checklist removes its
  entries by `ON DELETE CASCADE`; the event's `before` keeps the names.
- **Attachments**: `POST /items/{id}/attachments?filename=` with the raw file as the body (no
  multipart, so no `python-multipart`), or `/attachments/base64` with JSON. Max 25 MB. `GET
  /attachments/{id}` returns it (bearer auth like every read; `?download=true` forces a download, and HTML, SVG and XML always download;
  `Content-Security-Policy: sandbox` so an uploaded HTML or SVG cannot run as Slate). **Bytes live
  in `attachment_blobs` inside the SQLite file**, not on disk: the nightly online backup then
  covers them with nothing extra in `deploy/server/`. `attachments.path` is `db:<id>`.
- **Subtasks nest four deep:** `items.MAX_DEPTH = 4` (a top task is
  depth 0). The `items_depth_insert|update` triggers hold the rule with nested scalar subqueries
  (SQLite triggers take no CTE): insert refused when the parent is four down; update refused on a
  cycle, or when depth + the subtree's height would pass four. `models.TRIGGERS` and the baseline
  migration must match verbatim (`tests/test_migrations.py`). Service: `depth_of`,
  `descendants_of`; `create_item` and `split` check depth; a bulk move carries
  `descendants_of` (every level); `trash._children` cascades through levels. `item_detail.subtasks`
  stays one level (each with `subtask_count`): the board drills down by opening a subtask.
  Board: `TaskModal` shows the crumb trail of every ancestor, the Subtask adder and block while `ancestors.length < 4`;
  `Subtasks.svelte` rows show a nested count. Test:
  `test_api_items.py::test_subtasks_nest_four_deep` (service refusal and the trigger through plain
  SQL), `test_move_subtasks.py`, `test_trash.py`.
- **MCP merged schemas:** `input_schema` merges every action's params into one `params` object by
  name. A name with several shapes folds into one enum when every shape is a string enum, else
  `anyOf` (`_merged_prop`). If the first action's shape won instead, `slate_item`'s `kind` would
  be the item kind (`task|doc`) and a client that validates against `tools/list` could never send
  `link`'s `kind: blocks`;
  `tests/test_mcp.py::test_a_param_shared_by_actions_with_different_values_accepts_all_of_them`.
- **Media viewer** (`web/src/components/task/MediaViewer.svelte`, state in `task.viewing`): clicking
  an image, video or PDF attachment opens it full-screen inside the app (PDFs in an `<iframe>` on
  the blob URL, so the browser's own PDF viewer draws it; this needs `frame-src blob:` in
  `BOARD_CSP`, as does the Docs & Files PDF view);
  `task.media()`/`task.step()` walk the task's media, Escape is handled first in `App.onKey` so it
  closes the viewer and not the task window, and the object URL is revoked on close (`task.reset()`
  closes it with the task). An image or video of any shape is scaled to fit the stage, whose one
  grid row is held to the stage's height. Why not a new tab: the blob has to be fetched with the token first,
  and a click on a `target=_blank` link after an `await` is not a user gesture, so browsers
  block the tab and nothing happens. Other files download, which is not blocked.
  **Documents:** Word (.docx), Excel (.xlsx), CSV and text attachments open in the same
  viewer, drawn by the board from the fetched blob: `lib/office.ts` (`officeKind`,
  `sanitizeDocHtml`, `renderDocx` through **mammoth**, `readWorkbook` through **exceljs**, both
  parsed in a worker, `office.worker.ts` over `lib/officeparse.ts`, which `import()`s the library it
  needs so the main bundle does not carry them; exceljs is a 930 kB chunk) and `components/files/DocumentPreview.svelte` (a Word file as a US-Letter page,
  816px with an inch of padding; a workbook as a grid with column letters, row numbers, sticky
  headers, merges as spans, bold, right-aligned numbers, a tab per sheet, `SHEET_ROWS` 2000 then a
  note; CSV and text as in FileView). The HTML mammoth produces goes through an allowlist sanitizer
  (known tags, `http(s)`/`mailto` hrefs, `data:image/` sources only, no attributes otherwise) before
  `{@html}`; the workbook is rendered from data, never HTML. `task.viewing` keeps the blob beside
  the URL; `isMedia` includes `isDocumentKind(viewerKind(...))`. `viewerKind` knows `docx | xlsx`
  (by content type, then by extension, since some uploads arrive as octet-stream), and `FileView`
  shows those through the same component (`docs.fileBlob`). Rejected: a server-side converter
  (LibreOffice, rule 8) and SheetJS (its npm build is old with open advisories; its own CDN is a
  fragile build-time dependency). Limits: `OFFICE_LIMIT` 25 MB, above which a download card.
  **A file is made by whoever uploaded it, so none may hold the reader's tab.** The page ends the
  worker after `OFFICE_TIME_MS` (30 s) or when the preview closes. Memory can run out sooner, so
  `checkOfficeBounds` first reads the zip directory (refused when it is not exactly where and what
  the end of the file says) and inflates every part, counting bytes (100 MB) and tags (12 million in
  a workbook, 4 million in a document). `parseWorkbook` takes exceljs's parsed file before exceljs
  makes objects of it, because that step writes out every merged, named and column range cell by
  cell. What goes back to the page is bounded too: 50,000 merged cells, 1,000 sheets, 10 million grid
  places and 30 million characters in a workbook, 32,767 characters in a cell; 300,000 elements and
  20 million characters in a document, and 100 MB of pictures, past which a picture is left out. Past
  any other limit the reader gets the same download card. A sheet of more than 40,000 cells goes on
  the page a part at a time as the reader scrolls. Text draws 20,000 lines and a CSV 500 rows by 200
  columns, then a note (`textPreview`, `tablePreview` in `lib/docs.ts`). The worker needs
  `worker-src 'self'` in the board's Content-Security-Policy. Not
  read: .doc/.xls, PowerPoint. E2E `web/e2e/documents.spec.ts` with fixtures under
  `web/e2e/fixtures/` (`quote.xlsx` written by exceljs, `scope.docx` a minimal hand-built package).
  npm audit on exceljs flags transitive node-only packages (archiver's minimatch, uuid, deepmerge)
  that the shipped browser bundle does not execute.
- **Paste or drop on the comment box** (`Composer` `paste` / `drop`): files on the clipboard (a
  screenshot has no text, so text pastes as before) upload as the task's attachments (`task.upload`,
  which names a clipboard `image.png` with `pastedName`) and wait above the box as thumbnails
  (`pending`; the × removes the attachment again). Send appends one `📎 <filename>` line per file
  (`activity.fileLine`), so a comment can be a file alone and the stored text still says which
  file is meant. `ActivityPanel` shows those lines as the files themselves
  (`activity.commentFiles` matches each line to the newest attachment of that name; a line whose
  file is gone stays text): images inline, other files as chips, opening in `MediaViewer`. The
  brief (`brief.files_note`) lists the task's files with where to read them; the Hermes adapter
  adds the same list to a later turn (`card_files`), which carries only the reply. E2E:
  `chat-files.spec.ts` "paste a screenshot into a card comment".
- **Pasted media** (`attachments.split_pasted` / `attach_pasted`): a base64 `data:` URI in a comment
  (add or edit) or an item body (create, update, batch update) is cut out of the text, saved as an
  attachment in the same change, and replaced by `📎 <name> (attached)`. The name comes from the
  markdown alt text (`image-<n>` without one) plus the type's extension. Why: card markdown draws no
  images, so an agent pasting an image as `![](data:...)` would leave the reader a screen of
  base64; the Slate skill says to `attach`, and this catches the agents that don't. Text that does
  not decode is left as written. Docs pages are not touched (they have their own files and render
  images).
- **Watchers**: table `item_watchers`; `GET|PUT /items/{id}/watchers`, `POST
  /items/{id}/watch|unwatch` (the caller, or body `{"account"}` for anyone; MCP `watch`/`unwatch`
  take `account` too). Events `item.watched|unwatched` (`after`/`before` = account id).
- **Watchers, ClickUp-style**: auto-watch in `watchers.auto_watch(cx, item_id, ids,
  why)`, called inside the change by `items._insert` (creator), `items._set_assignees` (added
  assignees) and `comments.add_comment` (author). Account pref `auto_watch` `{created, assigned,
  commented}`; default on for people, off for agents (an agent's check-in would otherwise fill with
  work it filed); never the system account. An auto-watch is `item.watched` with `field` "auto" and
  is not news (the assignment already is); one added by hand is inbox reason `watching` for the
  added account. Unassigning does not unwatch. A watcher's inbox gets reason `watching` for activity
  beyond comment/status/update/archived/moved: any `item.updated` field except
  `position`/`completed_at`/`due_date_only`, `inbox.WATCH_TYPES` (assignees, checklists, files,
  links, subtasks via `item.created` with a watched `parent_id`, an agent's report when its state
  changes). Description saves collapse to the newest per author and item in the inbox list; push
  sends one per author and item until a 10-minute pause (`cursors.EDIT_QUIET`). When the same actor's
  change also made the item wait on the account (an agent's ask: comment + report +
  `waiting_on`), the follow/watching entries within 2 s are dropped and only `waiting` is told
  (`inbox.waits_among`/`waiting_covers`, inbox and push). An agent's report that it started
  (`item.reported` with state `working`) is an inbox entry at level 0 and is never pushed or
  emailed (`attention.event_level`): it follows the watcher's own message by a second, and the
  report that ends the run is the one that alerts. Auto-watch events are not check-in news.
  Watched-task reasons (`status`, `update`, `watching`) release at quiet level 1 (silent push
  when enabled in `push_reasons`; `watching` is on by default); push bodies come from
  `push.notification_for()` and `push.watch_verb()`. `inbox.Follows` carries
  `watched`. UI: `task/WatchersPicker.svelte` (the eye in the Activity header) and the "Watch tasks
  automatically" block in Notifications.
- **Activity**: `GET /items/{id}/activity?include=all|comments|events&limit=` merges comments (with
  reactions) and events in time order; `item.commented` and `comment.edited|reacted|unreacted` are
  folded into the comment entries (`service/activity.py`).
- `ItemOut` carries `checklist_done`, `checklist_total`, `attachment_count` (batch-counted in
  `items.views`); `ItemDetailOut` adds `checklists`, `attachments`, `watchers`.
- `items.item_detail` imports `attachments`, `checklists`, `comments`, `watchers` inside the
  function: those modules import `items`, so a top-level import would be a cycle.

Board side:

- `TaskModal.svelte` is the shell (header, left column, `ActivityPanel`). Field editors are the
  board's `DatePicker`, `AssigneePicker`, `TagEditor` and `RecurrenceEditor`, plus `StatusPicker`
  and `PriorityPicker`. Date inputs (`DatePicker`, `DuePicker`, `QuickActions`, `CardMenu`,
  `BulkBar`, Park until) guard `onchange` with `isCompleteDate` (`lib/when.ts`, matching the
  server's `1970..9998` year bounds) so typing a year into a native `<input type="date">` never
  saves partial years (`0002-01-10`, `0202-01-10`). Composers that disable their send button while
  sending or clearing (`Composer`, `ChatComposer`, `DocDiscussion`, `TurnBanner`, `HandOff`) use
  `keepComposerFocus` (`lib/focus.ts`) to return focus to the text box on click or tap (success or
  failure) without forcing a closed on-screen keyboard open on touch devices. Opening a card via
  **Reply →** or **Answer →** in `NeedsPanel` calls `task.focusAnswer(itemId, commentId)` (preserved
  across `task.reset()` for that item); once `board.detail` renders, `TaskModal` focuses the first
  unanswered `input.wq-type` for multi-question asks or triggers `task.reveal` to scroll to the
  asking comment and focus `Composer`. Completing or moving the open task into a `done` or `cancelled` status
  (**✓ Approve and close**, **Mark complete**, `StatusPicker`, `e`, bulk status, or a `SLATE: done` comment)
  closes the task window (`BoardItems.update` / `bulk`, `task.comment`); reopening a closed task or
  completing a subtask inside the window leaves the window open. Put away and Move to trash
  close it too. The header holds the crumb trail (section, the list, which leaves the window for
  that list's page, then each ancestor), the ID (click copies), "Created … by", the ☆, Copy link,
  **Move** (top-level tasks), the ⋯ menu (Copy link, Copy ID, Copy as Markdown, Attach files, Add
  checklist, Move to…, Open parent task, Put away or Bring back, Move to trash or Restore from
  trash, and **Delete (undo create)** for its creator within 10 minutes of creating it), the dock
  button (not on a phone) and Close. The title saves on Enter or blur, Escape puts it back, and
  closing the window mid-edit still saves it. **Park until** takes a note and a date from tomorrow
  on and sends both together; **Clear** removes both. Dropping files anywhere on the window
  attaches them. A trashed task shows a banner with when it will be purged and Restore; a put-away one a
  banner with Bring back. **Done means** shows when it has text or after its adder is pressed. The window
  also lists the doc pages that embed or link the task ("In docs"). Styles are component-scoped and use the `:root` tokens only, so a theme that
  redefines the tokens restyles the window. Under 760 px it fills the screen (safe-area padding) and
  the activity column stacks under the task.
- **The live status line** (`ActivityPanel.svelte`): an unpicked Ask shows **Sent** (without
  typing dots); once the agent holds the card (`pendingAgent().picked`), it shows **Working** (or
  **Waiting for approval** when a command approval is pending) with **Stop** (`board.stopRun` ->
  `POST /items/{id}/stop`); `conversation.runNow(events, agent)` finds the run's `item.work_started`
  and whether an `item.stop_requested` followed it, and the line then reads **Stop requested** until
  confirmed termination or reconciliation hold. When a lease expires or a stop could not confirm
  remote termination (`item.agent.reconciliation_required`), the panel and badge read **Connection
  lost** and offer **Confirm stopped** (`task.clearAgentFlag`). A comment addressed to that agent
  after the run began shows "Sending to <agent>…" (`conversation.unreadMidRun`) until its `seen_at`
  arrives ("<agent> got this mid-run"). E2E: `web/e2e/mid-run.spec.ts`.
- **Steps on an agent's answer**: a comment with `run_steps` shows a small "N steps" pill in
  its foot row; it opens the run log in place (`GET /comments/{id}/run`, fetched once, drawn by
  `LiveActivity.svelte` with `tall`: whole lines, up to 220 px, scrolling itself).
- **The All view is quiet about a run** (`activity.plumbing`, applied by `timeline(entries,
  quiet)`): it leaves out an agent's working reports, `item.work_finished`, `comment.assigned`,
  `comment.resolved` and the `completed_at` stamp that follows a status change by the same
  actor, so a run reads "started working on this" … "finished this". "via API" / "via MCP" show
  only in History; "automatically" and an automation's name show everywhere. History lists
  every event, in words (`history.verb`).
- `AutoText.svelte` is the autosaving markdown box (description, "Done means"): local draft; save
  1.2 s after the last keystroke, on blur, and on destroy (closing or switching tasks never loses
  typing), and a text already on its way is not sent again; remote changes replace the draft only while it is not being edited. Every save is one
  `PATCH`, so one body version; the activity column folds a run of same-field edits by one actor
  within 10 minutes into one line (`lib/activity.ts` `timeline`).
- **Copy button on fenced Markdown blocks** (`web/src/lib/codecopy.ts`): `renderMarkdown()` keeps
  emitting semantic `<pre><code>` markup, and the CSP-safe `codeCopy` Svelte action wraps each
  `<pre>` in `.md-code` with a slim `.md-code-bar` header (optional language label + **Copy** button
  backed by `lib/clipboard.ts` `copyText`, confirming **Copied** for 1.8 s) across task comments
  (`ActivityPanel`), descriptions (`AutoText`, guarded so clicks on `.md-code-bar` never open edit
  mode), chat messages (`MessageItem`), document discussions (`DocDiscussion`) and version previews
  (`DocHistory`). E2E: `web/e2e/code-copy.spec.ts`; unit: `web/src/lib/codecopy.test.ts`.
- `lib/task.svelte.ts` holds the window's own state and writes (activity feed, reactions,
  checklists, uploads, image thumbnails (`task.pictures`), watchers, `link()`).
  Writes call `board.refreshDetail()`; the activity reloads whenever the detail's last event
  changes.
- **Thumbnails** (`lib/pictures.svelte.ts` `Pictures`, one for the task window and one for chat): an
  `<img>` cannot send the token, so each image is fetched with it and shown from an object URL.
  `load` skips a picture that is here or on its way, so each is downloaded once however often the
  task refreshes. `Attachments` loads them for the whole window and forgets one that left the task;
  a failed or cut-off one keeps its file icon and is asked for again when the task refreshes or the
  live stream comes back. `task.reset()` stops what is still downloading and frees the rest. It
  runs in an `$effect.pre` of `TaskModal` when `board.openId` changes: after the new task's parts
  have started loading, it would stop their downloads instead. Tests:
  `web/src/components/pictures.test.ts`, `web/src/lib/pictures.test.ts`.
- The hash carries `?task=<id>` while a task is open: opening a task in-app pushes a tagged
  history entry (`history.pushState` with `slateTaskModal: true`) so browser Back closes the window
  without leaving the page, while switching tasks or closing a direct deep link uses
  `history.replaceState`. `App.readHash` reconciles `?task=` on every route (opening links, closing
  a centered modal when `?task=` disappears, and keeping a docked window open across route changes).
  `parseRoute` ignores the query.
- The "via API" chip shows only for agents: the board itself writes through the API, so it would
  otherwise sit on every line of a person's own history.
- Reducer: `checklist.*` and `item.attachment_*` refetch the item (its counts);
  `item.mentioned|watched|unwatched` change nothing on cards. The event names are in
  `EVENT_TYPES`.
- **Visible field bar and agent-first layout.** `TaskModal` splits its left
  column into `.tw-head` (banners, agent badge, status, thread links, title) and `.tw-rest` (the
  `.prop-strip` field bar, description, Details drawer, subtasks...). Assignees, Priority, Start/Due
  dates, Tags, **Reminders** and **Repeats** sit directly on `.prop-strip` so they are always
  visible. Waiting on / Park until and Dependencies fold into the **Details** toggle whose summary
  is `refSummary` once any of those fields is set (`refsOpen` is decided once per opened task, never
  saved: it is not a view setting). On the phone (`max-width: 760px`) an agent card's
  `.tw-body.agent-first` is a flex column, `.main` is `display: contents`, and `order` puts head,
  then `ActivityPanel`, then rest. Run now and Hand off are not under the status: `TaskModal` passes
  them to `ActivityPanel` as the `actions` snippet, rendered above the `Composer` (whose Ask picker
  is already there), so the three ways the next turn starts sit together.
- **Size and place:** the window is resizable and dockable, and remembers
  both per device. Pure parts in `lib/taskwindow.ts` (`WindowState {dock, width, height,
  activity}`, clamps, `windowWidth`, `stacks`, `readState`/`writeState` on localStorage
  `slate.taskWindow`), live state in `lib/taskwindow.svelte.ts` (`taskWindow`, the chat panel's
  pattern). `TaskModal` sets `--tw-w`, `--tw-h`, `--tw-activity` on `.tw` and the CSS reads them.
  The **corner grip** (`.tw-corner-grip`, centered only) resizes the window about its center: the
  width grows by twice the pointer's distance from the center so the window never leaves the
  middle; clamped to 720×480 up to the screen less 48px; double-click or Home resets to
  1280×900. The **activity grip** (`.tw-activity-grip`, on the column's left edge) drags the
  column from 300px up to the window less the main column's 360px keep; a dock narrower than
  the saved width clamps it on the fly (`clampActivity(activity, shown)`), the saved number is
  untouched. The **dock button** in the top actions (a floated `Dropdown`, `menuitemradio`
  entries Centered / Right third / Right quarter, icons `dockCenter`/`dockRight`) sets
  `data-dock`; docked, `.tw.docked` sits at `right: 0`, full height, a third or a quarter of the
  viewport wide, **no scrim and `aria-modal=false`**, so the board beside it stays usable and
  clicking another card replaces the window's content. A window under 760px wide, which is any
  dock on a screen under 2280px (third) or 3040px (quarter), gets `.stacked`: the phone layout's
  body rules (activity under the task, agent-first order) live in `.tw.stacked …` selectors so
  both share them; the `@media (max-width: 760px)` block only makes the window the whole screen.
  The phone (`innerWidth <= 760`) never shows the grips or the dock button. E2E
  `web/e2e/task-window-size.spec.ts`; unit `lib/taskwindow.test.ts`.

## Drafts (unsent text)

`web/src/lib/drafts.ts` (pure storage, tested in `drafts.test.ts`) and `drafts.svelte.ts`
(reactive). Every box with a send step keeps its text in `localStorage` under `slate.draft.<key>` as
`{t, at}`; keys are built only by `draftKey.*` so the card marker (`itemHasDraft`, the **Draft** tag
on `Card.svelte`) can find a card's drafts. `persisted(() => key)` is a drop-in for `let text =
$state('')`: the setter writes through on every keystroke, '' removes the draft, and a changed key
(the task window switched cards) loads that key's draft. Edits to existing comments and chat
messages save only when the text differs from the stored body, and reopen in edit mode. Cancel
clears; leaving keeps. While the page is leaving (`beforeunload`/`pagehide`, undone by `pageshow` or
any input, keydown or pointerdown) `saveDraft` writes nothing: a send cut off by a reload would
otherwise run the composer's "failed, put the text back" path and save the message just sent as a
draft (`drafts.spec.ts` "still sending"). Drafts expire after 30 days (`DRAFT_TTL_MS`,
pruned at start) and are capped at 20k chars. Never use it for a token, password or secret field.
Boxes that already autosave to the server (description `AutoText`, doc `DocBody`) are not drafted;
the task title is saved on close instead (`TaskModal` `titleFor`). Not drafted on purpose: settings
and connection forms, search and filter boxes, small popover forms (reminder note, doc "task from
selection").

## Productivity: palette, natural quick add, My Work, inbox, undo

- **Quick add (`web/src/lib/quickadd.ts`)** reads natural language: bare dates (`tomorrow`,
  `friday`, `next fri`, `in 3 days`, `jan 5`, `11/2`, `eow`), times (`4pm`, `at 4` = 16:00, `noon`),
  `start:`, `~list`, `!1`..`!4`, and repeats (`daily`, `every monday and thursday`, `every other
  week`, `every 15th`). `due` is `YYYY-MM-DD` for date-only entries or an ISO UTC timestamp
  (`when.at.toISOString()`) when a time was given (both accepted by the date rule). Three-letter weekdays only count after
  `due`/`by`/`on`/`next`/`this` ("Wash the car sat" stays a title). A leading `\` keeps a word
  literal. A line with a repeat makes `POST /recurrences` (dtstart = first occurrence) instead of an
  item. `matchList()` resolves `~hint` (exact name/slug, then prefix, then substring; archived lists
  skipped).
- **Inbox (`service/inbox.py`, `/inbox`, MCP `slate_inbox`)** is derived from `events`, not copied:
  `reason_for()` picks mention / assigned / waiting / due (assigned items only) / comment / status /
  update / archived / moved, for items the account is assigned to or watches, plus `watching` (see
  Watchers above); own changes never count. Creating an item follows it only through auto-watch.
  30-day window. The query (`_candidates`) keeps only events that name the account (its handle
  in `mentions` or `after`, its id in `reply_to`, `thread_followers`, `notify`, `assignee_id`,
  `waiting_on`, or an item it follows), so other people's traffic never crowds an entry out; it
  reads a first page of twice the entries asked for, then pages of `PAGE` until it has them, and
  the window is also a primary-key range (`ids.event_id_floor`), so the scan stops at the window's
  start. The waits that cover a page's follow entries are one read, by that page's cards
  (`waits_among`), and so are the cards and the authors of the whole answer (`_finish`), which
  gives each entry its loudness. Read state is `inbox_state`
  (read-through and cleared-through cursors, time-ordered event ids) plus `inbox_marks` (one event read or cleared). A chat mention or reply (`CHAT_TYPES`) is
  also read when its message is: `entries` asks `chat.read_check` (the channel cursor or exact
  exposure, one `channel_reads` query per call), so a message read on any device, by exposure,
  a channel read or read-all, reads its Inbox entry with no second write. Marking writes `inbox.read` /
  `inbox.cleared` with `subject_id` = the account, so other devices refetch. `completed_at` updates
  are not news (they always ride with `item.status_changed`).
- **Board pages**: `#/home` (My Work, `components/work/HomePage.svelte`, grouping in
  `lib/mywork.ts`) and `#/inbox` (`InboxPage.svelte`, state in `lib/inbox.svelte.ts`).
  `route.pageOf()` names them; App renders them instead of `ScopePage`. The inbox listens through
  `board.onEvent()` (a listener hook in `#apply`) and refetches, debounced; opening a task marks its
  entries read.
- **One word per mechanism (`lib/words.ts`).** A person has to answer:
  `waitingOn(name)` = "Waiting on Alex" (first name; the agent badge, the card pill, Needs you, the
  inbox icon). Another task has to finish: "Depends on" (card pill with the first blocker's title,
  `blockedTitle`, the task banner, `DependenciesPanel` group and picker, My Work's card, history
  `made this depend on`, filter label). An agent stopped and named nobody: "Agent blocked"
  (`STATE_LABEL.blocked`). An agent says done: "Ready for review". `conversation.badgeLabel(flag,
  item, nameOf, labels)` names whoever the card waits on, the same words for every viewer. The
  person field keeps the label "Waiting on"; the card hides its Waiting on pill when the agent
  badge already says it. `LEAVES` is the one
  sentence each way off the board shows when pressed (toast after the label via `#remember(...,
  say)`, tooltips, the card menu's Put away confirm, the bulk bar's confirm). The task verb is **Put
  away** (`PUT_AWAY`), so it never shares a name with the Archive page; Unarchive is **Bring back**;
  the Archive page's tab is "Put away". API, MCP, events and automations keep `archive`. Bulk
  "Delete" is "Trash".
- **The number means Needs you.** `windowBadge(board.needsTotal)` sets the title
  `(n) Slate` and `setAppBadge`, the same count as the pill and the count on **My Work** in the
  sidebar (`data-needs-nav`). `needsTotal` is the cards in `board.needsMe` plus
  `board.projectNeeds`: each project section (`project` set, not archived) with no computed next
  step that the viewer can edit (`attention.projectAttention`); NeedsPanel lists those as their own
  rows. The app icon does not count unread chat: the icon must match the
  pill, the count that means stop and act; Chat keeps its own badge and the flashing title.
  Everything's sidebar badge (`board.todayCount`) is overdue plus due today only (waiting on me
  is Needs you's). My Work has no "Asked of you" or "Waiting on me" side cards (they are Needs
  you groups) and has a Needs you tile; its dependency card is "Depends on". The Inbox's empty
  state does not claim nothing needs you while Needs you lists something.
- **Needs you** (`lib/attention.ts`, client side only): the open cards that wait on the viewer, one
  reason each, most urgent first: `waiting` (`waiting_on_account_id` is me), `blocked` (agent flag
  blocked with nobody named, on my card), `asked` (an open Ask to me), `review` (agent flag review
  on my card), `finished` (that flag on a card held open for a person's OK), `stalled` (the agent
  replied and left my card open). "My card" = I filed it, I'm assigned, or a non-person filed it; another person's card
  is theirs. Deliberately left out: working flags, dependency blocks, overdue. `board.needsMe`
  caches it per `rev`. Shown by `NeedsBadge.svelte` (desktop: a pill docked bottom-right on every
  page except My Work and Inbox, opening the list; phone: a pill in the top bar linking to My Work)
  and `work/NeedsPanel.svelte` (grouped by reason at the top of My Work and the Inbox, with Approve
  and close). A row waiting on the viewer through an ask has the ask's headline as its title (the question, or
  "3 questions: <first>"), with one button per option when the ask has one question and
  **Answer →** (opens the card) when it has several; a review row's second line is the standing
  line. Each sidebar list shows a `.needs-mark` (count, colored by its most urgent reason) from
  `board.needsIn(listId)` (`attention.byList`, cached with `needsMe`). A subtask that needs the viewer
  (`board.needsIds`) is a card of its own on every board, so a marked list always holds the cards its
  mark counts, unless the view's own filters hide them. Cards on their lists keep
  their own agent badge. E2E `e2e/needs-you.spec.ts`; `components/needs-agree.test.ts` checks that
  the counts, the pill, the ring, the label and the move mark agree for each reason.
- **Show on board** (`data-show-on-board`, a button on each task row of `NeedsPanel`; a project row
  has none) points at the card where it sits and never opens the task. `board.showOnBoard(id)` stays
  on the page when its view holds the card (`board.order` while `board.orderShown`), else goes to the
  card's own list, and sets `board.locating`. `ScopePage` answers it once its groups hold the card:
  it opens a folded column or group and renders far enough (each layout's `reveal(key, count)`),
  scrolls the card into view both ways, focuses it and adds `.located` for a moment (`board.css`: a
  tint and a pulsing outline; reduced motion gets a jump and a still highlight). A column opened this
  way is not saved: the account's folds and the view stay as they are. When the card's own list does
  not show it, a toast says the current filters hide it, or that the view hides subtasks. The
  pop-up closes first, so its focus trap has let go before the card takes focus.
  E2E `e2e/show-on-board.spec.ts`.
- **Needs you on the card itself** (`Card.svelte`, `ItemRow.svelte`, `TableRow.svelte`): each card,
  List row and Table row asks `board.needFor(item)`, which is `needOf` with the pill's own scope (a
  card in a reference or archived list needs nobody). With a reason it gets `.needs-me` +
  `data-need`, a ring in that reason's tone (red waiting/blocked, accent asked, orange review, green
  finished, gray stalled), and one **Needs you** label beside or under the title (`NeedsYou.svelte`,
  `data-needs-you`), whatever the card's field settings. The label's tooltip is the reason in
  `needLabel`'s words, and with more than one question open for the viewer it counts them ("Needs
  you · 3 questions"): the unanswered questions of a structured Ask they are waited on for, plus any
  other open Asks addressed to them. A card that needs nothing from the viewer has neither, and
  cards keep their order. When the standing line is a structured Ask's headline, the card shows the
  first question there and leaves the count to the label.
  The ring is not the border, because the left edge is the priority stripe. It is `--need-ring`
  (`design.css`, nothing by default; `board.css` sets it on `.needs-me`, wider when selected), and
  every rule that sets a `box-shadow` on a card or row, in Classic and in `glass.css`, lists it
  first and its own shadow after it; a rule that leaves it out erases the ring. A Table row has no
  box, so its cells draw the line. Tests: `e2e/needs-ring.spec.ts` reads the painted shadow in every
  style, `themes/glass.test.ts` checks each glass rule keeps the ring.
- **Standing**: the item view's `standing` (`{line, by_id, at, move_id}`, service/reports.py
  and `items._move_id`) is the agent's one line on where the card stands and whose move it is;
  the row, the card and the top of the window show it. The move mark reads "Your move" only
  when the card needs the viewer (`attention.isMyMove`: `board.needFor` gives a reason and `move_id`
  names nobody else), so it agrees with the pill and the sidebar; a parked card, or one not
  started yet, has none. Another account in `move_id` shows by name. The agent's long reply stays
  in the conversation.
  `stalled` shows a neutral "Stalled" mark with Run now. On a `review` flag the standing line is
  what the person is to check. It stands in for the flag's note in the full task-window badge
  and on a Needs you review row. Compact badge tooltips show the agent's note. The task window
  shows the reviewer’s name beside the full badge and shows the standing text once.
- **Questions on a comment** (`task/AskQuestions.svelte`): a comment that carries an agent's ask
  (`comment.ask`) opens with one tinted block, above its author line and body: "Question for
  you" / "Questions for Alex", the Open or Answered state, and the questions, numbered when
  there are several, each with its options under it. It is the only place a comment shows its
  ask (an ask comment has no "Asked … · Open" pill), and it stays in full when the exchange is
  folded. An option is a live answer (`POST /comments/{id}/answer`) only on an open ask with one
  question addressed to the viewer; otherwise options are plain chips. Both the item and
  comment carry `ask.questions`. When a report posts a new Ask, `item.reported` supplies the
  comment ID, recipient, and questions so the open task window can show them live. The reducer
  refetches for the full item view. When the thread opens or
  grows while pinned to the bottom and the viewer's newest open Ask would sit above the fold (a
  long report under it), the feed brings that Ask to the top once.
- **Your move, in the window** (`task/TurnBanner.svelte`, one component for the waiting and
  review banners; `TaskModal` decides which and passes the flag whose parts it carries). A card
  that waits on the viewer through an ask with one question opens with the question as the red
  banner's heading, "My Agent asks", one button per option, **Answer** and **Not waiting on me**.
  With several questions the heading is "My Agent needs 3 answers from you"; each question is
  numbered with its options as single-select chips and a line to type an answer (typing wins
  over a chip); **Send answers**, enabled once one question has an answer, calls
  `POST /comments/{id}/answer` with `{answers: {question_id: text}}` (`task.answerQuestions`),
  recording answers per question ID so unanswered questions remain `open` (and become `skipped`
  only when the Ask is later resolved or the card closes) rather than fabricating "(no answer)".
  A review that is the viewer's move (`attention.isMyMove`) opens with an amber banner
  (`data-banner="review"`): the standing line (what to check) as its heading, "My Agent finished and asks you to check", the
  flag's age and **Open ↗**, and **✓ Approve and close**, **Send back** (`task.reveal(null, handle)`:
  the comment box takes focus with the agent picked in Ask) and **Keep open** (clears the flag; not
  offered on a held card, which stays open anyway); the badge is left out and
  the reply's first line is not shown. Any other viewer, and anyone
  on a parked card, keeps the review badge.
- **Part of an ask answered**: the card's wait has gone to the agent, and the banner keeps asking the
  viewer for the open questions (`wait.rest`, from the unresolved ask comment), without **Not waiting
  on me**.
- **Waiting on you with no ask**: a manual wait shows who is waiting, **Reply** and
  **Not waiting on me**. `conversation.waitingContext` uses the wait event and its author's
  comment to locate the thread context. The comment stays in Activity. **Reply** and the
  structured Ask's **Answer** both call `task.reveal(commentId)`. Activity opens that comment
  when folded, scrolls it into view, outlines it (`.comment.lit`) and focuses the reply box.
  If the waiting agent still has a blocked flag, the banner includes its age, **Open ↗**, and
  **✕ Clear badge** (`data-clear-blocked`, clears the flag and leaves the wait).
- **A reply after the flag is cleared** (`comments.reply_target`): a comment by the person the card
  waits on is the agent's next turn while the agent's blocked flag names them, and also when there
  is no agent flag at all and the last `waiting_on_account_id` change to that person was made by an
  enabled agent. Otherwise clearing the flag would leave the wait in place and the answer would
  reach nobody.
- **Command palette** (`components/work/CommandPalette.svelte`, engine `lib/palette.ts`): fuzzy rank
  over commands, sections, lists, views, chat channels, tags and every loaded task (every board page
  has a "Go to" command; a new page adds one); `>` commands only, `#` tags only; a pinned "Create"
  row at the top (`.palette-create-pin`, `Shift+Enter`) parses the text as quick add. Recents are account prefs (`recent_tasks`), so every device offers
  the same ones; the theme command uses `board.setTheme`. With a task open it also offers that
  task's Complete, Put away, Move to trash and Copy link; **Open monitor mode** opens the current
  address with `?kiosk=1` in a new window. Ctrl/Cmd+N and Ctrl/Cmd+P move like the arrow keys.
- **Undo** lives in the store: `update`, `bulk`, `archive`, `moveItem` and `quickAdd` push a revert
  (`lib/undo.ts` builds the PATCH from the pre-image). Optimistic paths stash the pre-image
  (`#stash`) before editing locally, so the revert sees old values. Reverts go through `/items/bulk`
  and are not themselves recorded. Ctrl/Cmd+Z pops; complete, put away, trash, moves and multi-item
  bulk also show a toast with Undo, and the ways off the board add their `LEAVES` sentence to it.
  The stack keeps the newest 50. Complete, snooze and AI receipt toasts call `#undoEntry(entry)`
  to undo their own stack entry even after intervening changes. Quick add's undo is the 10-minute
  delete (no toast); a quick-add repeat's undo ends the rule and deletes loaded occurrences
  individually. Signing out drops the history (`#undo`): it belongs to the account
  that made the changes.
- **Pickers** (assignees, mentions, hand-off, bulk assign, waiting on) take `board.pickable`:
  enabled accounts minus `slate`, the account the scheduler acts as. `slate` is Slate's own account,
  not an agent: `update_account` refuses to rename, disable or re-wake it (422), and
  `due.system_actor` puts back its name `Slate` and re-enables it should either have been changed
  (every scheduled event carries that name). The Agents page leaves `slate` out of its cards too
  (its events still show in the feed).
- **Keys** (`App.svelte` `onKey`; the list people see is `components/Shortcuts.svelte`, shown by
  `?` and Settings → Shortcuts): Ctrl/Cmd+K opens or closes the palette; Ctrl/Cmd+Z undoes (not
  while typing). Single keys act only outside text fields and without modifiers: `j`/`k` move a
  cursor over the visible `main [data-item]` elements in DOM order (`.kb-focus`), from the card the
  mouse last moved onto or else the highlighted one (cards that scroll under a resting mouse do not
  count), or step to the next/previous task while `TaskModal` is open; Enter opens the cursor's card when focus is on the
  page body; `e` toggles complete on the open task or a keyboard-focused card (never a resting
  pointer hover); `x` toggles selection; `s` stars; `/` focuses the view's text filter (opening the
  Filter menu first); `c` opens the global Quick Add modal (`QuickAddModal.svelte`) from any page;
  `b` flips Board and List as a local lens (from Table it goes to Board); `f` opens the Filter menu;
  `?` opens the shortcut sheet; and `g` then `h`/`i`/`e`/`p`/`m` within 1.2 s goes to My Work,
  Inbox, Everything, Docs or Chat. Inside an open `TaskModal`, `j`/`k` step next/prev and
  `d`/`a`/`p`/`m` open Due, Assignees, Priority and Move. Escape closes one thing per press: the
  media viewer, else quick add, else the palette, else the shortcut sheet, else the task window,
  else the selection, else the phone nav; `Dropdown` and `Menu` catch it first in the capture phase.
  In monitor mode (`?kiosk=1`) the palette, undo and every single key are off. The styles are in
  `web/src/work.css` (tokens only).

## One search

`GET /search?q=&limit=&kind=&assignee=&list_id=&section_id=&include_closed=&include_archived=`
(read scope; `api/search.py`, `service/search.py`; MCP `slate_search`, one `search` action,
read-only) answers with typed hits: `kind` task | doc | message, `id`, `title` (task title, doc
title, channel name), `snippet` (plain text around the first match, `docs.snippet`), `where` (the
task's list; the doc's list, drawer, section or `Workspace`; the message's channel as `chat.place`
names it, `#Todo`), `section` (section name when in one), `at`, `list_id` on task and doc hits,
`channel`/`thread_id` on message hits, and on task hits `status_name`, `status_kind`,
`status_color`, `archived`, `assignees` and `matched_in` (`id`, `title`, `body` or `comment`).

- **Three queries backed by SQLite FTS5.** External-content FTS5 virtual tables (`items_fts`,
  `comments_fts`, `docs_fts`, `messages_fts`, `tokenize='unicode61'`) stay in sync via SQLite
  `AFTER INSERT/UPDATE/DELETE` triggers (`models.FTS_INDEXES`), with zero external services.
  `alembic/env.py` runs `models.ensure_fts_sync` after online migrations so any future SQLite
  `render_as_batch` table rebuild restores dropped triggers and rebuilds the FTS index when
  `rowid`s shift. Every start checks the triggers, that each index holds exactly its table's
  rowids, and that it is sound; after a migration it also compares the text (FTS5
  `integrity-check` with `rank` 1). Tasks match exact card IDs (with or without `#`, including closed and archived
  cards), titles, descriptions and comments (hiding workspace-agent comments from guests); docs
  match exact doc IDs, titles, page text and extracted file text (`docs.list_docs(q=)` +
  `summaries`); chat matches `messages.body_md` (deleted messages skipped). All three go through
  the session's read criteria (`access.read_criteria`) and `access.scrub`, so a guest only finds
  what its shares reach; `tests/test_search.py` checks it.
- **Multi-word matching with literal punctuation and substring fallback** (`db.fts_match`,
  `db.fts_query`, `db.contains`, `db.contains_all`): every Unicode word token is quoted with a
  prefix wildcard (`"word"*`) and ANDed in FTS5, so `northstar invoice` matches `Invoice for
  Northstar` in any word order without exposing FTS5 operator syntax. Terms containing punctuation
  (`%`, `_`, `-`) are additionally verified with `db.contains` (`ulower(column) LIKE pattern` with
  backslash escape). Punctuation-only and CJK queries bypass `unicode61` and use `db.contains_all`
  directly, and when FTS5 prefix matching returns no hits, callers fall back to `db.contains_all`
  so mid-word substrings (such as `board` matching `Dashboard`) still match.
- **Order and cap.** Tasks first (exact ID, then open, then closed, then archived; within each
  tier title matches rank ahead of body matches ahead of comment-only matches, then newest
  updated first), then docs (title matches ahead of body matches), then messages (newest first).
  `limit` (default 30, max 200) is shared across the requested groups: each group gets
  `limit // len(groups)`, and what a short group leaves goes to the next groups in order
  (`search._share`).
- **Board.** A prominent Universal Search pill (`SearchBar.svelte`, `#palette-open`, `Ctrl/Cmd+K`)
  sits centered in `App.svelte`'s `.page-search-row` at the top of `<main>` on every page once the
  board is ready (not in monitor mode; the phone top bar has a search icon instead), with the
  owner's Update button at its right; the per-view text filter (`#view-search`, `/`) lives inside
  the list toolbar's Filter menu and matches title, description or card ID. `lib/search.ts` (`shouldSearch`: two or more plain
  characters or a `#`-prefixed 12-char ID; `buildSearchQuery`; `searchAll`; `groupHits`;
  `hitHref`). The Universal Search dialog (`CommandPalette.svelte`) offers inline filter chips
  (`All`/`Tasks`/`Docs`/`Chat`, `Mine`, `Agent`, `Board / List`, `Closed`, `Archived`) and renders
  distinct closed (check) and archived (box) pills, list/section breadcrumbs, assignees, updated
  dates and match snippets.

## Revert from the log

`POST /events/{id}/revert` (write; `api/events.py`, `service/revert.py`; MCP `slate_item revert
{event_id}`) undoes one recorded item change by issuing its inverse as the caller. Nothing in the
log is edited (rule 3 stays append-only): the inverse goes through `items.update_item`, or
`items.bulk_update` for a move, as the caller with the usual access checks, and writes its own
event whose `session_ref` is `revert:<event id>`. That event is the record; there is no
`item.reverted` type (it would be a second copy of the same fact). It returns the item view, like
a PATCH.

- **What reverts.** `item.updated` on a plain field (`revert.FIELDS`: title, priority, start/due
  dates, `due_date_only`, waiting on, acceptance, kind, external ref, position, the
  description, the tags), `item.status_changed` (`before` is a status id; "no status before" is
  refused), `item.assigned` (`before` is handles) and `item.moved` (`before` is the list id; a
  subtask that cannot move alone fails as the move would). Anything else is 422 "cannot be
  reverted".
- **Changed since.** The field's current value must still equal the event's `after` (compared
  through `core.jsonable`, so dates and enums match the stored JSON); otherwise 409 with "<field>
  has changed since: it is now X, not Y" and nothing is written. Reverting a revert is the original
  change again, and reverting the same row twice is a changed-since.
  The check and the inverse run in one `apply_change()`, so under the write lock: a change that
  lands meanwhile waits and is never overwritten. That is also why a revert is refused (422)
  inside an atomic batch, whose change belongs to another actor; `atomic: false` runs it.
- **Date-only due dates.** A `due_at` change records its `due_date_only` sibling right after it in
  the same change; `_sibling_flag` finds that event (same item and actor, next id, within 5 s) and
  passes its `before` so a date-only date comes back date-only. A lone `due_date_only` revert
  re-sends the current `due_at` with the old flag, since `update_item` only reads the flag with a
  date.
- **Access.** The event is read through the caller's filter (unseen → 404), then `update_item`
  enforces edit on the list (a view-only guest gets 403). `tests/test_revert.py`; the walk test
  lists `revert_event` as a mutation whose scenario is `None` because its event carries
  `revert:<id>` instead of the walk's `session_ref`.
- **Board.** `lib/revert.ts` (`canRevert`: supported type or field, not the viewer's own change, not
  itself a revert; `revertQuestion`; `revertEvent`; `previewRunRevert`; `revertRun`).
  `ActivityPanel` (History tab) and `AuditPage` show **Revert** on individual rows, ask with
  `window.confirm`, call the route, toast the outcome, and after a 409 leave the row disabled as
  "Changed since" with the server's sentence as its title. `AuditPage` also groups entries by
  agent run/session (`run_key`, from `session_ref` or `item.work_started`..`item.work_finished`
  windows), labels each entry's reversibility (`Reversible` vs `External · irreversible` when a
  webhook, email or push notification was queued/sent), and offers **Preview revert**
  (`POST /audit/revert-preview`) and atomic run-level revert (`POST /audit/revert-run`, MCP
  `slate_audit revert_preview` and `slate_item revert_run`).
