# The board's views and layouts

The board as a whole, structure editing, the views engine, the three layouts (Board, List, Table),
the favorites bar, and the ClickUp
parity pieces (dependencies and tags). The board's module map and test recipe are in
`docs/board.md`; the task window is `docs/task-window.md`; look and phone rules are
`docs/design-system.md`.

## Board

Security headers: `app.BOARD_HEADERS` (a `Content-Security-Policy` with `script-src 'self'`, inline
styles allowed, images and media from anywhere, `frame-src blob:` so the attachment and file-doc PDF
viewers can frame a fetched blob, no framing of the board itself; `X-Frame-Options`, `nosniff`,
`Referrer-Policy`) go on everything `BoardFiles` serves except the hashed bundles. A new external
resource the board loads (a font host, say) must be added to `app.BOARD_CSP`; file downloads have
their own stricter policy.

Svelte 5 + Vite + TypeScript SPA in `web/`, served at `/` from `SLATE_STATIC_DIR`. One store
(`web/src/lib/store.svelte.ts`) holds every non-archived item; a pure reducer
(`web/src/lib/reducer.ts`) applies SSE events in place and asks for a single-item refetch only when
the payload is not enough. The stream opens *and is open* before the first REST load (`start()`
awaits `onopen`, buffering what arrives, so an event committed between the REST read and the
subscription cannot be lost) and reconnects with `since=<last event id>`. A start that fails (any
error but a 401, or the stream dropping before the board is ready) drops its stream and buffer and
retries with the reconnect backoff (1, 2, 4… 30 s; `#retryStart` → `#reconnect`, which checks `/me`
first so a revoked token signs out; cancelled by `signOut`); each `start()` takes a generation so an
overtaken one gives up at its next await. Full reloads asked for by events (`fx.reload`:
`list.statuses_changed`, `*.unarchived`) are debounced 100 ms and `#loadAll` carries a generation,
so an older answer never overwrites a newer one. The reducer is idempotent (the catch-up replay
repeats events): counts the payload does not carry (`comment_count`, a deleted subtask's parent) are
refetched, never incremented. `store.test.ts` covers the lifecycle with a fake `fetch` and
`EventSource`. Every modal dialog (the task window, the file viewer, the
palette, settings and pickers) uses one action, `use:trapFocus` (`lib/focustrap.ts`): it takes
focus on open, keeps Tab (and lost focus) inside, closes the top dialog only on Escape, and hands focus back to its
opener on close. The docked task window turns the Tab trap off. `e2e/dialogs.spec.ts` checks each. Full design, the catch-up sequence, the quick-add
grammar, the named-event gotcha (new event types must be added to `EVENT_TYPES`) and how to run the
unit and Playwright tests: **`docs/board.md`**. CI job `web`: `npm ci`, `npm run check`, `npm run
build`, `npm test` (Vitest, then Playwright against a real `slate serve`).

## Structure and editors on the board

The board editors are in `web/`. They use the section, list, item and recurrence APIs.
Details in `docs/board.md`.

- **Nav** (`Nav.svelte`): + Section, per-section + and ⋯, per-list ⋯ (`Menu.svelte`), inline
  rename/add inputs, inline archive confirm, an Archived panel with Restore. Section and list writes
  are `POST /sections` or `POST /lists` and `PATCH` (name, position, `archived`, and for lists `section_id`);
  reorder renumbers positions 0..n-1 with one PATCH per moved row (`lib/structure.ts
  place()`/`placeSection()`). Lists reorder by dragging in the nav (drop on a list = before it, on
  a section heading = last) and have an expandable **Move to** submenu in their ⋯ menu showing
  other sections the caller can edit (omitted when the caller cannot move the list out or has no
  editable destination); right-click opens a row's ⋯ menu. New lists
  get the API default statuses, To do (open) / In progress (active) / Done (done).
  Section create and PATCH accept `color` as a hex colour or a plain colour name (up to 16
  characters). On PATCH, omit it to keep the current colour, or send null or an empty string for
  No colour. Setting the colour requires the same permission as renaming the section. A colour
  change records `section.updated` with `field: "color"`.
- **List settings** (`ListSettings.svelte`, opened by `board.openListSettings(listId)`; mounted by
  Nav, outside the `.nav` element because the phone nav is CSS-transformed and would trap a fixed
  panel): one `PUT /lists/{id}/statuses` with `fallback` when removed statuses still hold items
  (counted client-side by `strandedCount()`), then `PATCH default_status` if it moved. The same
  panel patches `note_md`, `default_assignee_id`, `default_tags` and `reference` on the list, and
  manages list-scoped **Custom fields** (`POST`/`PATCH`/`DELETE /lists/{id}/custom-fields`,
  `PUT /lists/{id}/custom-fields/order`: Short text, Dropdown with option add/edit/reorder/remove,
  Number, and Checkbox, with inline delete confirmation).
- **Field editors** (in the task window, `docs/task-window.md`): `DatePicker` (quick picks and
  optional time; `lib/when.ts`), `TagEditor` (autocomplete from `GET /tags`), `AssigneePicker`, move
  to list (`POST /items/bulk {list_id}`), one-click complete (`board.toggleComplete`), unarchive,
  and `RecurrenceEditor`.
- **Recurrence editor**: presets <-> RRULE in `lib/rrule.ts` (`toRrule`, `fromRrule`, `presetFor`;
  Vitest round trips). `fromRrule` returns null for anything a preset cannot say exactly (BYHOUR,
  mixed weekdays with ordinals, several months...), which the editor shows as Custom. The live
  preview calls `/recurrences/preview` 250 ms after the last change, keeping only the latest answer.
  "Make recurring" posts the rule with the item's title, body, priority, tags, assignees and
  `adopt_item_id`.
- **Reducer**: `section.unarchived`/`list.unarchived` reload everything (the default item load
  leaves out items of archived lists). Archiving reloads only the sections and lists: their cards drop
  out of `liveItems`/`workItems` with the list (`docs/board.md`). `item.moved` is in `EVENT_TYPES`. Recurrence events refresh
  a rule the store already holds; the task window loads rules with `GET /recurrences/{id}`.
- **Layout**: the store methods are in the `// --- structure & editors` block of the `Board`
  class; the CSS is the "structure from the nav, list settings, drawer editors, recurrence editor"
  block in `app.css`. ScopePage's ⚙ on list pages calls `board.openListSettings`. One-click
  complete is the store's `toggleComplete` (with Undo), shared by cards and the task window.

### Planning and filing

- All three layouts (Board, List and Table) gather open cards with `later: true` into one
  **Later** group at the end, folded to start with (`docs/board.md`, "Later"). The server
  calculates the flag from the start date or due date and the viewer's `lead_days`; changing
  `lead_days` refetches every held item. Quick add displays the first line of the list's filing
  note. Reference cards never go to Later and stay in the list and search.
- The task window sets `parked_until` and `parked_note` together. The card and row show what
  it waits for and the return date. `item.unparked` clears that display. The scheduler sends
  the return reminder at the workspace agent start time (default 06:00) on the return date.
- **This is a project** sets `project` on a section. `GET /projects` lists active projects,
  with projects lacking a next step first. It selects by due time, priority, then position among
  open, assigned, dated, unblocked cards on work lists, excluding Later and Parked cards. If
  the selected next step is hidden from the caller, it returns no next step for that caller.
- **Decide** reads `GET /today/sweep` for the caller's assigned open work more than 14 days
  overdue, oldest first. Later, Parked and reference cards are excluded. It uses ordinary item
  edits to change the due date or list column. The preferred `sweep_weekday` is counted from
  Monday (0) to Sunday (6), with Friday (4) as the default.

## Views board

**Filter completeness:** `isActiveRule`/`isActiveFilter` in `views.ts` drive matching, badge counts
and chip summaries together. Empty selections, blank text/numbers and partial date ranges are
drafts; false/zero and valueless comparators such as `empty` remain real predicates. Recursive
matching uses an absent (`null`) result for inactive branches, not `true`: otherwise an empty branch
widens an OR. Only an inactive root matches everything. Keep drafts in config so new and previously
saved rules remain editable; explicitly clearing the last checkbox removes its rule. Toolbar chips
retain original config indices for removal. Account choices use `board.pickable`, with labeled
selected historical accounts appended; `me` remains viewer-relative, handles/IDs fixed. This is
client-side normalization: stored view configs and accounts are not rewritten. Regression coverage:
`views.test.ts`, `filterfields.test.ts`, `e2e/filter-cleanup.spec.ts`.

The board's grouping, filtering and sorting live in one pure module, `web/src/lib/views.ts`
(`runView(items, scope, config, ctx) -> Group[]`), evaluated client-side over the store for every
scope (`everything`, `section:<id>`, `list:<id>`), with the saved-view config
(`GET/POST/PATCH /views`). Saved views carry an explicit `shared` flag (private views are visible
only to their owner, admins included; landing views stay shared) and expose `can_edit` for the
current caller (owner or admin on a write-capable token; admin only for landing views). Due buckets
are calendar days on the board's clock (`whenDay()`, cached per date).

**Zones on the board (`lib/timezone.ts`).** The board shows and reads times in the person's own zone
when they set one, else the workspace's (`workspaceTimezone()`, from `GET /me` `timezone`). A time
picked, typed, dragged or snoozed is sent as its instant (`joinWhen`, `onDay`, `parseQuickAdd`,
`fromLocalInput`, the reminder `presets`, the audit log's day filters), never as a time with no zone,
which the server reads as workspace time. `workspaceInstant()` turns a day and clock time into that
instant: a time a clock change repeats is the first one, and one it skips moves on by what was
skipped, as in `docs/recurrence.md`. A date with no time is sent bare and is a day on the workspace's
calendar (`scheduleTimezone()`, `GET /me` `workspace_timezone`): read a due, start or parked date
through `shownWhen()`/`whenDay()` with the item's `due_date_only`, not through `workspaceDay()`, or it
names the wrong day to someone in a zone far from the workspace's. A start date has no flag, so one
exactly at the workspace's default due time reads as no time; `asStart()` keeps a picked time off it.

Toolbar edits are drafts per view in the store until Save. Each
group carries a `Drop` (what dropping a card there writes), so drag-and-drop is one
`board.applyDrop()`. Routing: `#/everything[/v/<id>]`, `#/section/<id>[/v/<id>]`,
`#/list/<id>[/v/<id>]`, `#/today` → the seeded Agenda view (scoped by default to tasks assigned to
the viewer, unassigned tasks created by the viewer via `created_by`, or tasks waiting on the
viewer; `GET /today` defaults to `scope=mine` and accepts `scope=all` for a workspace-wide view);
`?kiosk=1` is monitor mode.

**Performance gotcha:** reading 3,000 items through Svelte `$state` proxies costs ~10× a plain
object (runView 60–130 ms vs 8 ms). The store therefore keeps a plain mirror of every item,
`board.plainItems` (reactive through `board.rev`), refreshed by `#sync(id)` at every write to
`board.items`. Any new code that mutates `board.items` must call `#sync`, or the views will not see
the change. The engine also gets snapshots of the config and lists, columns show 25 cards before
"Show more", only the cards near the screen are built, and hover actions mount on first hover.
Measured with 3,000 items in Chromium: regroup 60–100 ms including two paint frames, an API PATCH
visible on the board in ~50 ms. Details, the event and drop tables: `docs/board.md`.

**Cards near the screen** (`lib/near.svelte.ts`): a board grouped by list or tag has a hundred
columns and shows five, so Board, List and Table build only what is near. Every group renders its
head, count and drop target. The columns that fit the window start with 8 cards, and the first group
of List and Table with 25 rows; a group further on starts with none. An empty `data-rest` element
holds the place of the cards not built, so scrollbars are about right: at an estimated height on the
board, and in List and Table at the average of the first rows built (`RowGroups.rowHeight`), measured
once each time the board starts over, because a phone's rows are two or three times a desktop's. When
it comes within half a screen of view its group builds more, doubling each time, up to the group's
limit (25 cards or 100 rows, more after **Show more**). A card once built stays until the view,
grouping or scope changes. What follows from that:

- Code must not take the cards in the DOM for the cards of a group. Read `groups`, or ask first:
  `near.build(key, count)` (**Show on board**, a drag in manual order) or `neighbour()` (`j`, `k`,
  the Table's arrow keys).
- Rows built above the reader are not exactly as tall as their place was. A browser with scroll
  anchoring (`overflow-anchor`) keeps the page still by itself; for one without (Safari 26 and older),
  and at the very end of the page where Safari's own anchoring fails, `holdStill()` scrolls by what the
  first row on screen moved, with anchoring off for that moment so nothing is corrected twice.
- **Show on board** jumps instead of scrolling smoothly to a row more than two screens away, or with
  rows not built yet on the way: building them would stop the scroll or move the row.
- A table column is as wide as its widest cell, so `TableView` puts the widest value of each column
  in a row of no height under the heads (`.t-size`). Without it columns move while you scroll.
- The browser's find-in-page, printing and a screen reader's list of the page see built cards only.
  The board's own search (**Ctrl K**, the search row) sees every task.

**Bulk status kind:** `POST /items/bulk` takes `changes.status_kind`; the service resolves it per
item to the first status of that kind in the item's own list (after any `list_id` move), so a
cross-list status change is one transaction. A list with no status of that kind refuses the whole
batch (422 naming the lists). The bulk bar leaves those items out client-side first and flashes
which lists were skipped. The bar (`BulkBar.svelte`) keeps the selection after a field change and
clears it after **Put away** or **Trash**, the two actions that ask first. **Assign** replaces
every selected card's assignees with one account (or **Nobody**); **Tags** adds one or removes one
already on the selection; **Move** leaves a subtask whose parent is not selected with its parent
and says how many stayed. Selecting: a card's box, `x` over it, Shift+click for a range in screen
order (`board.order`, set by `ScopePage`), the column ⋯ **Select all**, or **Select** in the card
menu; while anything is selected a plain click on a card selects instead of opening it. `changes` is checked by `schemas.BulkChanges` (the PATCH fields and
types plus `add_tags`, `remove_tags`, `archive`, `trash`, `list_id`, `status_kind`; unknown fields
and wrong types are a 422 before anything runs); it stays a plain object in the schema so the MCP
tool's input schema has no `$ref`. For a mixed selection on an **Also show** list page, the bulk
bar sends the page's exact status for local cards and a separate status-kind change for the
brought-in cards.

## View polish

Details across the layouts; all board-side, nothing on the server.

- **Board**: `.card.cu` has a 3px left edge coloured by priority (`.card.cu.prio-stripe-*` in
  `board.css`, after the shorthand `border`, which would otherwise reset the app.css stripe
  colours) and red when `cardDue` says overdue (`.card.cu.overdue`). The copy-ID square is
  `opacity: 0` until hover, focus-within or focus.
- **List**: dynamic columns resolved in `config.columns` order (`resolveColumns()` in `lib/views.ts`)
  driving aligned CSS grid tracks (`--list-cols`, `--list-min-w`) across `.row.head` and every
  `ItemRow`. Custom widths from `config.column_widths` (and live drag widths, including Title)
  replace default tracks with fixed pixel tracks and update `--list-min-w` for horizontal scrolling;
  resize handles hide at `<= 1024px` where the compact responsive grid overrides `--list-cols`.
  When grouped by `status`, the redundant **Status** column is hidden while remaining preserved in
  `config.columns`. Clicking sortable headers (**Title**, **Due date**, **Start date**, **Priority**)
  puts that key first in the view's sort (a second click flips it), which is a view draft like any
  toolbar change. A group header folds its rows (kept only until the page is left) and is the drop
  target for its group; rows between take a manual-order drop. A row swipes (phone): right completes
  or reopens, left snoozes to tomorrow (open rows only).
- **Table**: first-class spreadsheet layout with toggleable, reorderable, and resizable columns
  resolved from `config.columns` and `config.column_widths`, click-to-open rows (and Shift-click /
  selection parity), inline renaming via the pencil, inline cell editing (status, dates, priority,
  assignees, tags, click-to-edit **Description**, read-only **Latest comment** snippet that opens
  the card on click, and list-scoped custom field editors for Short text, Dropdown, Number and
  Checkbox) mounted on hover, focus or pointerdown (checkboxes mounted directly), sortable column
  headers with `aria-sort`, collapsible groups including **Later** (folded by default) with
  drag-to-group-header support, Arrow/Enter keyboard navigation, and full Light, Dark and Quiet glass
  theming. Resized columns apply `--col-w` across `<colgroup>`, headers, and cells (omitting `.t-size`
  widest-value fillers on resized columns and adding a trailing `.t-fill` column so cells narrow and
  truncate cleanly and widen past default caps while the table spans its container). `DatePicker` and
  `TagEditor` pass `float` in `TableRow` so their popovers portal under `<body>` and are never clipped
  by narrowed cells. After a resize the other columns stay at their measured widths, unsaved, until
  another view opens (`viewKey`) or the last custom width is cleared.
- **Table/List columns: ordering, widths & on-demand loading**: `ViewConfig.columns` stores enabled
  built-in column keys (`list` on multi-list scopes, `status`, `assignees`, `due`, `start`,
  `priority`, `tags`, `description`, `latest_comment`) and list-scoped custom field keys
  (`cf:<field_id>`) in display order, validated by `service/views.validate_config`.
  `ViewConfig.column_widths` optionally maps `'title'`, any built-in column key, or `'cf:<field_id>'`
  to an integer pixel width in `60..800` (omitted when empty; normalized and canonically sorted by
  `normalizeColumnWidths()` in `lib/views.ts`; diffed through `draftDiff`/`applyDiff` in
  `lib/lastview.ts` using `{}` tombstones when clearing saved widths in `view_drafts`). Toggling a
  column in **Customize** (`toggleColumnInList()`) appends newly enabled columns at the end and
  removes only the hidden column without re-sorting existing custom order. `ColumnController`
  (`lib/columns.svelte.ts`) and `ColumnResizeHandle.svelte` provide pointer-based header
  drag-to-reorder (`reorderColumns()`, 5 px threshold, keeping Title/Name pinned first, with zero
  overlap with HTML5 task row drags and click suppression so sorting never fires on release) and
  pointer-captured right-edge resizing (live preview with a single `board.setConfig` commit on
  release, double-click reset, and `ArrowLeft`/`ArrowRight`/`Delete`/`Backspace` keyboard support).
  `description` and `latest_comment` default off; when enabled on a view, `TableView` and
  `ListLayout` call `board.ensureColumnData()` to batch-load only missing `body_md` and
  `latest_comment` via `GET /items?ids=...&fields=id,...` without changing the fast initial board
  load. Comment SSE events (`item.commented`, `comment.edited`, `comment.deleted`) invalidate
  `latest_comment` so enabled views stay live. Custom field columns resolve strictly against the
  active list's `custom_fields` and never appear on other lists or multi-list views.

## ClickUp-style board

The main screen for many people is the due board, so it copies ClickUp's board closely. All board
view code is in `web/`; the server's part is `comment_count` on `ItemOut` (batched in
`service/items.views()`, bumped live by the reducer on `item.commented`) and two view-config keys.

- **Files**: `BoardView.svelte` (columns, fold, column ⋯ menu), `Card.svelte` (title, a counts row,
  then a wrap of pills), `ColumnAdd.svelte` (+ Add Task), `CardMenu.svelte` (⋯ and right-click;
  **Move to…** swaps the menu for `MovePicker.svelte`, the searchable section-grouped list picker
  also used by the task window header and List field and the selection bar; filtering is
  `lib/move.ts`), `DuePicker.svelte` / `PriorityPicker.svelte` (pills you click), `Icon.svelte`
  (inline SVG paths, no icon font), `lib/cards.ts` (due label wording, tag colours, column-fold
  memory), `lib/theme.ts`. Styles: `web/src/board.css`, imported after `app.css` by `main.ts`, so it
  refines the base rules without editing them.
- **View config**: `card_fields` can be `description, subtasks, comments, checklist,
  attachments, due, start, priority, tags, status, assignees, list, waiting, recurrence,
  blocked` (`ALL_CARD_FIELDS` is the order a card shows them; server `CARD_FIELDS` must match).
  The keys `title_lines` (0 = whole title, 1-3) and `collapse_empty` (default true for Everything
  and sections, false for lists; `normalizeConfig` fills it per scope). `normalizeConfig` also takes
  out a stored rule value that is not plain text, a number, true or false, or a list of those, which
  leaves an unfinished rule, and a relative day stays within the years 1 to 9999 (`when.addDays`), so
  no shared view can break the page. Checklist and attachment
  pills read `checklist_done/checklist_total/attachment_count` on items (`docs/task-window.md`).
- **Done column**: every grouping except status and status kind ends with a `done` group; closed
  items go there whatever their date (`dueBucket` returns `done`).
  Its `Drop` is `{kind: 'done'}`, so dropping a card on it completes it. Items closed before today
  still need `show_closed`. The default Everything/section view does not filter to open items and
  sorts by due date, then priority (the seeded "This week" view matches).
- **Counts while loading**: with `ctx.partial` (only the open tasks have loaded, `docs/board.md`
  "Open tasks first") `runView` marks each group whose tasks may still be missing `pending`; a
  layout shows "…" for its count.
- **Folding**: a column is a strip when the viewer folded it, else when it is **Later**, else
  when it is empty and `collapse_empty` is on (`cards.isCollapsed`). The viewer's folds are per
  view key in the account pref `collapsed` (`board.collapsedFor`/`setCollapsed`), not in the saved
  view, so folding never makes a view dirty and a second device follows. Folds a browser still
  holds under the old `slate.collapsed.<viewKey>` keys are handed to the account once
  (`adoptLocalPrefs`). A folded column still takes drops.
- **Column ⋯** (`BoardView`): **Collapse column**, **Select all N** (adds the column's cards to the
  selection) and **Add task**; the **+** beside it opens the same box. A column shows 25 cards,
  then **Show N more** adds 200 at a time; a List group shows 100, then 300 at a time.
- **+ Add Task** files through `board.quickAdd(listId, parsed, board.columnDefaults(drop, listId))`:
  the column's drop says what the new task gets (that due day as a date-only date, status, status
  of that kind in the target list, priority, assignee, tag, list); quick-add syntax in the text
  wins over it. Enter files and keeps the box open; Esc closes. No box on Done, Overdue, Later,
  section columns or any other group without a drop (except when grouping is None). In plain entry,
  `~list` routes across editable lists (and refuses an unknown list); otherwise the list is the
  column's (List grouping) or the page's, else a picker like quick add's. Repeats can use the
  column's due day (`due` → `start` → column `due_at` → today), not its status.
- **Menus over columns**: columns scroll on their own (`.cards` has `overflow-y: auto`), which clips
  absolutely placed popovers. `Dropdown` has a `float` prop that pins the panel to the window
  (fixed, flipped up near the bottom); card menus and pickers use it.
- **Cheap cards**: the pickers and the ⋯ menu mount on first hover (`armed`); until then the pills
  are plain spans.
- **Theme and style**: `:root[data-theme=light|dark]` overrides the system preference;
  Settings → Appearance sets it and picks the style, Classic or Quiet glass, both on the account
  so every device shows the same (`docs/design-system.md`, Settings and Quiet glass). Customize
  holds only this view's options.

## Layouts

A view's `layout` is `board`, `list` or `table` (`service/views.LAYOUTS`, `lib/views.LAYOUTS`).
The Timeline, Calendar and Box layouts are no longer part of Slate. A saved view (or an unsaved
draft in prefs `view_drafts`) that still names one reads as `list`, without the `calendar_span` and
`timeline_zoom` settings only they used: the server does it in `views.view_out`, the board in
`lib/views.withKnownLayout` (through `normalizeConfig` and `lastview.applyDiff`). Writing one of
those layouts is refused (422); the two old settings are accepted on write and dropped, so a board
page opened before an upgrade can still save.

## Favorites bar

Per-account pins: a `favorites` row (account_id, kind `list|section|view|item|doc`,
target_id, position; unique per account+target; no FK to the target since it can be any of five
tables). Service `src/slate/service/favorites.py` always acts for the caller (the actor's account):
`add_favorite` is idempotent and can insert at a `position` (renumbering the rest,
`favorite.moved`), `remove_favorite` hard-deletes (`favorite.removed` keeps the history),
`reorder_favorites` takes every id once. `favorite_out()` adds the target's `name`, the scope a chip
opens (`scope_kind`/`scope_id`: the list/section itself, a view's scope, an item's list, or the document itself) and
`available` (false while the target is archived or gone; the favorite survives so a restore brings
the chip back). REST `GET/POST /favorites`, `PUT /favorites/order`, `DELETE /favorites/{id}`; MCP
`slate_favorite` (list, add, remove, reorder), cap 50 per account.

Board: `FavoritesBar.svelte` sits in App's shell in grid row 2 over the main column
(`docs/design-system.md`; rows are topbar [phone only] / favorites bar / nav+main; not shown in
kiosk mode). Chip
resolution and drag order are pure in `web/src/lib/favorites.ts` (`chipFor`, `moveBefore`; Vitest).
The store keeps `board.favorites` (loaded in `loadAll`), reloads it only for `favorite.*` events
whose actor is this board's account (favorites are per account but the stream carries everyone's),
and exposes `favoriteOf`, `addFavorite`, `removeFavorite`, `toggleFavorite`, `moveFavorite`
(optimistic; `PUT /favorites/order`, reverts on error). Pin points: ☆ in the nav row actions and ⋯
menus (lists, sections), the view tab ⋯ menu (★ marks pinned views), dragging a nav list onto the
bar, and `s` for the open task or the card under the pointer. The task window can call
`board.toggleFavorite('item', id)` for a star of its own. CSS: the `/* --- favorites bar ... */`
block after the shell in `app.css`; phone rows are 40 px tall and the bar hides when empty.

## ClickUp parity: dependencies, tags, Table

**Schema**: `item_links` (from blocks to, or relates; unique, not self).
Status templates are not part of Slate; lightweight list-scoped custom fields live in
`service/custom_fields.py` (`docs/core.md`).

Item output carries `blocked_by`, `blocking`, `related` and `blocked` (waits on
an open item).

**Links.** `POST /items/{id}/links {kind: blocks|blocked_by|relates|duplicate_of|duplicated_by,
other}` (`duplicates` is stored from the copy to the original); DELETE
takes `?kind=&other=`. Both items get `item.linked`/`item.unlinked`. A blocks-cycle is refused
(422). `GET /items?blocked=true` and the view filter `blocked` use `blocked_item_ids()`.

**Blocked / unblocked** (`items.blocked_since`). Blocked is derived (an
open blocker: not done/cancelled, not archived; trash archives) and never set by hand.
`core.apply_change` calls `links.settle(change)` after the block's writes and before commit, under
`access.unrestricted` (a list-limited agent finishing a blocker must still clear a task in another
list it cannot see). `settle` looks only at the change's `SETTLE_TYPES` events (status,
archive/unarchive, trash/restore, link/unlink, delete/purge) and `list.statuses_changed` (a status
kind moving into done), recomputes those items and the items they block, and records `item.blocked`
(`after.blocked_by`) or `item.unblocked` (`before.blocked_since`, `after = {cleared_by, open}`) with
`Change.derive` (sets the column and records the event, no access check). Same actor and session_ref
as the change, so an automation's change that unblocks does not trigger automations (the usual
no-chains rule). `blocked_since` exists only to tell a transition from no change; read `blocked`
from the view. Costs nothing for changes without those event types and one indexed query when they
block nothing. Inbox reason `unblocked` (assignees only, only when `after.open`; push default on),
automation triggers `task_unblocked` (skips closed tasks) and `task_blocked`. The next-task call
(agent work loop) skips with `Item.id.not_in(links.blocked_item_ids())`. Board: the reducer flips
`item.blocked` from these events (a status change does not refetch what it blocks),
`lib/format.ts` `openBlockers`/`blockedTitle` name the open blockers, card field `blocked` is
default-on (server and `views.ts`), the task window shows `[data-banner=blocked]`, My Work has a
Depends on card (`mywork.ts` `blocked`), and `lib/activity.ts` hides the `item.blocked` that just
repeats an `item.linked`. E2E `e2e/blocked.spec.ts` (desktop and phone).

**Tags.** `POST /tags/{tag}/merge {into}` retags every item and doc (an `item.updated` or `doc.updated`, field `tags`, for each) and deletes the
source; `DELETE /tags/{tag}` untags items and docs the same way, then deletes (`tag.deleted`).

**Views.** `layout` includes `table`. The `blocked` filter matches items waiting on an open item.

**Board.** `TableView`/`TableRow` (editors mount on hover, with an item count per group), `DependenciesPanel`
(the task window passes it `item`), and `TagManager` (Settings → Tags). Store methods are in the
"ClickUp parity" block; CSS is the "ClickUp parity" block in `app.css`. The reducer sets
`fx.tags` for `tag.*` events and refetches on link changes; an item a status change unblocks
hears its own `item.unblocked`.

## How the pieces fit together

- The task window mounts `DependenciesPanel` at its `<!-- dependencies -->` marker,
  above the description, and has a ☆ in its header (`board.toggleFavorite('item', id)`).
- Board cards show a `blocked` pill. `ALL_CARD_FIELDS` lists the card fields; server
  `CARD_FIELDS` must match.
- The activity column names dependencies through `HistoryContext.title`
  (`lib/history.ts`).
- Gotcha: `app.css` scopes the shell's grid rules to `.shell > .main` because the task window has
  its own `.main` column; a bare `.main` rule pushes the window's content into an implicit grid row.
