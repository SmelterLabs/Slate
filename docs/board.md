# The board

The Svelte 5 single-page app under `web/`, served by FastAPI at `/` from `SLATE_STATIC_DIR` (the Dockerfile's `web` stage builds `web/dist` and copies it to `src/slate/static`). Vite + Svelte 5 (runes) + TypeScript; no SvelteKit, no UI framework, no router. The runtime packages are `exceljs` and `mammoth`, which the Office preview's worker (`lib/officeparse.ts`) imports on first use, and `@fontsource-variable/inter`, the font the Quiet glass style bundles (`docs/design-system.md`); everything else in `package.json` is a dev dependency, drag and drop is native HTML5, and markdown goes through the board's own renderer. The one `overrides` entry raises `uuid` under exceljs to a patched major; the browser loads exceljs's prebuilt bundle, so the override changes only the Node-side install that unit tests and `npm audit` see. Plain CSS with custom properties: the tokens are in `src/design.css`, the shell and features in `src/app.css`, the board in `src/board.css`. The theme is the account's (`prefs.theme`); with none picked it follows `prefers-color-scheme`, dark otherwise.

## Layout

| Path | What it is |
|---|---|
| `src/main.ts`, `src/App.svelte` | `mount()`, the global sheets in a fixed order, the theme and style for first paint, touch drag, the keyboard inset and (production only) the service worker; the shell: token screen or topbar + favorites bar + nav + main + task window; hash routing via `lib/route.ts`; keyboard shortcuts (`docs/task-window.md`, "Keys"); monitor (kiosk) mode; the offline and reconnecting banners; toast with an optional action (Undo; 8 s with an action, 5 s without); tab title and app badge "(n) Slate" from the Needs you total, flashing "New in #channel" while chat is unread and the window is not in front. |
| `src/lib/lazy.svelte.ts`, `src/components/PageLoad.svelte` | On-demand pages. Agents, Docs, Archive, Chat and Settings (and, inside Settings, Members, Audit, Health, Tags and Notifications), and the shortcut sheet, are dynamic imports (`pages.*`, a `LazyPage` each), so the first load carries the board and the task window only. App renders `pages.x.component` once loaded and `PageLoad` meanwhile: blank for 300 ms, then "Loading…"; a failed fetch (offline, or a deploy replaced the chunk) shows Try again and Reload. Once the board is ready (not in kiosk mode) `prefetchPages()` fetches every chunk when the browser is idle, so a later open is instant and the installed app has them offline. A page's own stylesheet is imported by the page (`health.css` in `HealthPage`), so Vite ships it with that chunk. A new large page belongs in `pages`, not in App's static imports. |
| `src/lib/types.ts` | The REST shapes from `api/schemas.py`, including `SavedView`. |
| `src/lib/api.ts`, `src/lib/cursor.ts` | `fetch` wrapper: bearer header, JSON, `ApiError(status, detail)`, response `X-Slate-Cursor` association (`cursorOf`); any 401 calls `onUnauthorized` (the store signs out). |
| `src/lib/store.svelte.ts`, `src/lib/board/` | `board`: the one store, a class with `$state` fields built in layers, one module each, every layer extending the one before: `state` (the fields, the plain item mirror, derived reads, the toast) → `prefs` → `views` (saved views and drafts) → `load` (the REST load, the caches, the open task's detail) → `stream` (sign-in, start and retry, the live stream) → `items` (writes with optimistic rollback, undo, drops, bulk) → `run` (the run control) → `editors` (sections, lists, statuses, rules, tags, favorites) → `selection`. Members a later layer needs are `protected`; everything else stays `#private` to its layer. `board/events.ts` lists the event types the stream listens for. |
| `src/lib/focustrap.ts` | `use:trapFocus={{ onescape, enabled }}` on every modal dialog: focus in on open, Tab held inside (off for the docked task window), Escape for the top dialog only (yielding when a popover is open), focus back to the opener (the newest earlier focus still on the page, so a dialog opened from a menu returns to the menu's button). `registerPortal(panel, owner)` registers portaled panels (floating dropdowns under `<body>`) with their owning modal dialog so Tab cycling stays inside the active modal context and focus never falls back to `<body>`. Focus never rests on the page behind an open modal: if the focused control is removed or focus otherwise falls to `<body>`, the dialog takes it and the next Tab carries on from where that control was (a check during a focus move waits for the move to finish, since blur handlers run while the page holds focus). Each Tab reads the dialog's live controls; only `tabindex >= 0` ones are Tab stops. Suggestion lists picked with the arrow keys (tags, mentions) are not Tab stops: they close a moment after their box loses focus. Unit-tested; `e2e/dialogs.spec.ts` checks every dialog. |
| `src/lib/popover.ts` | `use:popover={{ close, trigger, root, portal, outside, nav }}` and `pushDismissLayer()` shared by `Dropdown`, `Menu`, `StatusPicker`, `PriorityPicker`, `DatePicker`, `CardMenu`, and the comment reaction popover: moves focus into the panel on open (skipping text inputs on coarse pointers and preserving child-claimed focus), supports `ArrowDown`/`ArrowUp`/`Home`/`End` across enabled menu and listbox items, handles outside dismissal (`mousedown` or bubble `click`), manages a LIFO `Escape` stack that lets inner handlers (`TimePicker`) run first while stopping before dialog/window `Escape`, registers portaled panels with `focustrap.ts`, and restores focus to `trigger` on Escape or item activation unless the action moved focus elsewhere. |
| `src/lib/rowgroups.svelte.ts` | `RowGroups`: which groups of the List and Table layouts are folded (Later until opened) and how many rows each may render, with a `Near` for those near the screen. Kept while the layout is on screen, never saved; `reveal(key, count)` opens a group far enough to hold one row ("Show on board"). |
| `src/lib/near.svelte.ts` | `Near`: how many cards of each column or group are built. Only those near the screen are; see [views](views.md), "Cards near the screen". `neighbour(rows, isCurrent, dir)`: the next or previous card for `j`, `k` and the arrow keys, built first if it is not yet. |
| `src/lib/itemrow.ts` | `rowHandlers(id, {arm, menu, drag})`: what a card (`Card`) and a list row (`ItemRow`) share: drag carries the id, click opens (Shift or an active selection selects), Enter opens, right-click opens the ⋯ menu, first hover or focus arms the menus. Also which card the shortcuts act on (`board.focusId`): `stepTo` for j/k, `hoverRow`/`leaveRow` for the mouse, which `TableRow` and `WorkRow` use too. After a j/k step, mouse-enter and mouse-leave are ignored until `pointerMoved` (a window `pointermove`), because scrolling slides cards under a resting mouse. Spread as event attributes, not a `use:` action, so a button inside that stops its click still keeps the row from opening. |
| `src/lib/reducer.ts` | `applyEvent(data, event) -> Effects`: pure, unit-tested. |
| `src/lib/views.ts` | The views engine: filter, sort, group, due buckets, drop targets, `dayOf`. Pure, unit-tested. |
| `src/lib/timezone.ts` | The board's zones and clock preferences: `workspaceTimezone()` (what times are shown and read in: the person's own zone, else the workspace's), `scheduleTimezone()` (always the workspace's), `workspaceInstant()`, and how a due or start date reads (`shownWhen`, `whenDay`). See [views](views.md). |
| `src/lib/filterfields.ts` | What the filter builder offers per field (mirrors the server's `FILTER_FIELDS`) and the plain-English chip for a rule. |
| `src/lib/route.ts` | `parseRoute(hash)` (scope, view, and `/chat` for a list's or section's Chat tab; `#/today` is the seeded Agenda view of Everything), `pageOf` (the pages outside a scope), `settingsCategoryOf`, `docOf`, `taskOf`, `withTaskHash`, `routeTitle`, `PAGE_LABELS`, `SETTINGS_CATEGORY_LABELS`, `isKiosk()` (`kiosk=1` before the hash or in its query). A scope change clears the selection and the view search; `?task=<id>` in the hash reconciles on every route (scopes, My Work, Inbox, Docs, Chat, Settings, Agents, Archive, Members, Audit and Health); `?chat=<key>` opens the chat panel, or the Chat page when the panel does not fit. |
| `src/lib/quickadd.ts` | `parseQuickAdd(text, now)`: the quick-add tokens. `workspaceDay()`. |
| `src/lib/format.ts` | Date labels on the board's clock (`dueLabel`, `ago`, `shortDate`, and `whenDate` for a due, start or parked date), `isOverdue`, `hiddenAsFinished`, `describeRrule`. |
| `src/lib/history.ts` | One event -> "My Agent moved this to Ready · 2 min ago via MCP". |
| `src/lib/markdown.ts` | A small, escape-first markdown renderer (headings, lists, code, bold/italic, http(s), mailto and `obsidian:` links). Output is safe for `{@html}`. |
| `src/lib/rrule.ts` | Recurrence presets <-> one RRULE line (`toRrule`, `fromRrule`, `presetFor`, `nthOf`). |
| `src/lib/savedset.svelte.ts` | A set saved whole (tags, assignees) and edited faster than it is saved: the next edit starts from the set last sent, and the saves run one at a time |
| `src/lib/when.ts` | Date and time pickers: `splitWhen`/`joinWhen` (a date and optional time on the board's clock <-> what is stored and sent: an instant, or a bare date), `quickPicks`, `TIME_PRESETS`, `TIME_SLOTS`, `parseTimeInput` and `filterTimeSlots`. |
| `src/lib/structure.ts` | `reorder()` (move up/down) and `place()` (drag or move a list into a section before another list) for the nav, the statuses editor's `strandedCount`/`draftProblem`/`draftWarning`. |
| `src/components/` | `TokenScreen`, `Nav`, `ScopePage` (one scope through its view), `ViewTabs`, `Toolbar`, `FilterBuilder` (recursive), `MultiPick`, `Dropdown`, `BoardView` (columns), `ColumnAdd` (+ Add Task), `ListLayout` (grouped table), `TableView`/`TableRow`, `Card`, `CardMenu` (a card's or row's ⋯, also opened by right-click or a still long-press), `MovePicker`, `ItemRow`, `QuickActions` (hover reschedule/priority), `QuickAddBar` (with a list picker in wide scopes), `AlsoShow`, `BulkBar`, `SearchBar`, `NeedsBadge`, `FavoritesBar`, `PullToRefresh`, `ShortcutSheet` (its list is `Shortcuts`), `Avatars`; the task window in `components/task/` (`TaskModal`, `TurnBanner`, `ActivityPanel`, `AskQuestions`, `Composer`, `AutoText`, `StatusPicker`, `PriorityPicker`, `Subtasks`, `Checklists`, `Attachments`, `Icon`; see `docs/task-window.md`); structure and editors: `Menu` (the generic ⋯ the nav, the task window and docs use), `ListSettings`, `DatePicker`, `TimePicker`, `DuePicker`, `TagEditor`, `AssigneePicker`, `RecurrenceEditor`, and structure management in `Nav`. |

## Views

`ScopePage` computes `runView(board.plainItems, scope, config, board.ctx)` once in a `$derived`; columns and rows only render the groups it returns. Pipeline: drop archived → drop subtasks unless `show_subtasks` → scope (plus **Also show**) → hide items closed before today unless `show_closed` (items closed today stay, in the Done column at the end of every grouping except status ones) → toolbar search (title, description, or the card ID with or without `#`) → filter tree → one stable multi-key sort (nulls last both ways; tie-break position, created, id) → group. Assignee and tag groups put an item in each of its groups; assignee groups put the viewer first and Unassigned last, tag groups sort by name with No tag last. The housekeeping group "No status" appears only when non-empty; `hide_empty_groups` hides the rest.

**Later.** In Board, List and Table layouts, an open card the server marks `later` (`ItemOut.later`, from its start date or the viewer's `lead_days`) leaves its group for one **Later** group at the end, unless its list is a reference list. The group takes no drops (`refuse` text) and starts folded: on the board `cards.isCollapsed` folds `later` unless the viewer opened it, and `ListLayout` and `TableView` fold it until clicked (not saved).

**Defaults.** A scope with no saved view uses `defaultConfig(scope)`: a list groups by status with every status column kept open (`collapse_empty` false) and hides the `list` and `status` card fields; Everything and a section show the due board sorted by due date, then priority descending. `start` is off in every default. `normalizeConfig` turns a stored `status` grouping outside a list into `status_kind`. The Group menu offers Status only on a list, List everywhere but a list, and Section only on Everything.

Due columns: Overdue (open, due before today) · Today · `due_window_days` named days · Future · No due date · Done (items closed before today only with `show_closed`). Rules with no value picked (`is []`, `before ''`) are ignored, so a half-built filter never blanks the board.

| Grouped by | Dropping a card | Write |
|---|---|---|
| status (list scope) | that status for cards from this list. Cards from **Also show** use the first status of the column's kind in their own list, keep an existing status of that kind, and show a note if the list has no match | `PATCH status` when changed |
| status kind | the item's list's first status of that kind; refused with a note if it has none | `PATCH status` |
| due | that day: a date-only card stays date-only, a timed one keeps its time of day on the board's clock; No due date clears; Future = day after the window; Overdue refuses drops | `PATCH due_at` |
| priority | that priority, or none | `PATCH priority` |
| assignee | replaces the assignees with that one (Unassigned clears) | `PATCH assignees` |
| list | moves it (the server maps the status by kind) | `POST /items/bulk {list_id}` |
| tag | swaps the tag of the column the card came from for this one (No tag removes it); the source column comes from the board's own drag state or the `application/x-slate-group` drag data | `PATCH tags` |
| section | moves it into the section's only list; a section with none or several lists refuses with a note | `POST /items/bulk {list_id}` |
| any (Done column) | completes it (`toggleComplete`) unless it is already done or cancelled | `PATCH status` |
| none, No status, Overdue, Later | not a drop target: the drop flashes the group's `refuse` text unless it is the column the card came from | |

All drops are optimistic through `#optimistic()`, which isolates pending client edits per field over the committed server item so a refused drag or out-of-order response never overwrites another tab's committed edit. Multi-batch manual reorders (`reposition`) refetch server truth and report partial progress if a later batch fails. Bulk edits use `POST /items/bulk` in chunks of 500. On a list page the status picker applies the exact status to local cards and the matching kind to cards from **Also show**. Saved views: `GET /views` at load; `view.*` events reload them (debounced 50 ms). Tags likewise: any `tag.*` event reloads `GET /tags` (debounced 50 ms) whether or not the tag manager is open, because a pill whose tag the board has not loaded falls back to the name-hash palette colour (`tagColor`); `tagColor` also uses a tag's own colour only when it is a six-digit hex, so a colour name or short hex stored through the API shows the palette colour. Unsaved changes are the account pref `view_drafts[viewKey]` (`board/views.svelte.ts` `setConfig`, a diff against the saved view, sent 400 ms after the last change and flushed on `pagehide`); a scope with no saved view shows `default:<scope>` (`defaultConfig()`), and saving it creates a view. With no `/v/` in the address a scope opens the tab last opened there (prefs `last_view`), else its first view. **Delete view** archives the view (`POST /views/{id}/archive`).

A checkbox or select that saves as it changes is bound one way to the saved value and saves through `saveControl` (`lib/control.ts`), which puts it back when the save is refused: Svelte rewrites a one-way value only when that value changes. `setPrefs` puts a refused preference back too, except `view_drafts`, which are sent again. A first load that nothing has arrived for in eight seconds shows "Can't reach Slate" while it keeps trying (`board.stalled`, `board/stream.svelte.ts`): `lib/api.ts` reports every piece of a good answer as it comes down, so a slow download keeps its outline; after a failed start only the tasks themselves count, so a server that answers `/me` and refuses the rest is still not reached, and a list or section that does not exist says it is gone.

### Also show

`board/prefs.svelte.ts` saves `also_show` through `PATCH /me/prefs` as a map from list IDs to
`{ sections, everyone, hide_own }`. Turning off the last section removes the list's entry.
The bar's first chip is the list's own section (`alsoShowOwn`: the section, the list's name and how many
of the list's own cards the board shows). It is on unless `hide_own` is true, which hides the list's
own cards and leaves the ones brought in; `hide_own` counts only while a section is on
(`alsoShowFor` drops it otherwise, and `runView` ignores it when nothing is brought in), so the
board is never emptied by it. `quickAdd` on a list with `hide_own` clears it, so a card filed on
the page is seen on the page. An empty map
is sent as `null`. A switch's count is what switching it on brings to the board: top-level cards that are open
or were finished today, assigned to the viewer or waiting on the viewer under **Mine**, all of
them under **Everyone**. Counts precede view filters. `board.reposition` writes nothing when a
batch names a card of another list, so a manual reorder never renumbers across two lists.

`board.ctx` passes the current list's setting to `runView` in `views.ts`. Scope includes eligible
cards from the selected sections before ordinary filtering and grouping. In status grouping, a
card from another list maps to the first column of its status kind, with statusless cards treated
as open. A missing kind goes to **No status**. Status drops use the card's source list as shown
above. Reordering from a list page only writes positions in that page's list. Kiosk mode reads
the saved setting and hides the controls.

**Plain mirror.** `board.items` is the `$state` map components read; `board.plainItems` is a plain copy (the protected `sync(id)` in `board/state.svelte.ts` after every write; `syncAll()` after a load keeps the loaded objects themselves as the mirror and hands `board.items` a `structuredClone`, since snapshotting 20,000 proxies takes 1.9 s) that the engine, nav counts and the overdue count read. Reading a proxied property costs ~1.6 µs, which at 3,000 items × a dozen fields is 60–130 ms per regroup. **Every new write to `board.items` must call `sync(id)`** (`storeItem` does it for a whole item from the server).

## Store and reducer

List settings expose a Markdown note (up to 2,000 characters), a default owner,
up to five default tags and a Reference list toggle. Quick add uses the first line
of the note as placeholder help. Reference lists carry a Reference label in the
sidebar and omit open and overdue badges. The board reads these fields from
`ListOut` and receives changes through `list.updated`.

The store holds **every non-archived item** (`GET /items` with no filter; the open ones first, see "Open tasks first") keyed by id, plus sections, lists (with statuses) and accounts. Boards, the list view, nav counts, the overdue count and the sidebar's Today count (`#tally()`: open per list, overdue, due by end of today, computed once per change) are all derived from that one map, so a single event updates every view. `lists` holds only live lists (neither archived nor in an archived section), and an archived list's cards stay in the item map without saying so themselves. So anything that crosses lists reads a derived set, never the map: `liveItems` (cards in a live list: the pickers and searches) or `workItems` (those in a list that is not a reference list: My Work, Needs you, a project's home and every count). Archiving therefore needs only the structure reload, and restoring reloads everything. The tally skips Later cards entirely; a Parked card counts as open on its list but never as overdue or due today; the open count is top-level cards only. Done items stay in the map; `hiddenAsFinished()` hides done/cancelled items finished before today's midnight in the workspace timezone, client-side only. At 20,000 items the first load is about 1.5 s (`docs/PERFORMANCE.md`); the server answers it from its item cache.

Accounts: `GET /accounts` needs `admin`; with a lower-scoped token the store knows `/me`, the agents roster, every assignee it has seen and the participants of each private section it can read (`GET /sections/{id}/project`, which also fills `sectionAgents` for the Ask picker); unknown actors show as "Someone".

**Open tasks first.** A board with nothing up yet (`ready` false: a first visit, a reload, a sign-in, a new database generation) asks for `GET /items?closed=false&fields=…`, every field but `body_md` (`FIRST_FIELDS` in `load.svelte.ts`; `tests/test_board_first_load.py` holds it to the server's fields), and is `ready` with that. `loadRest()` then reads the whole `GET /items` and puts it on the board as any full reload does. A board that is up always reloads whole. Between the two answers `board.partial` is true, and nothing that needs the rest may read as final:

- `Item.body_md` is absent, which is not the same as empty. A card keeps an empty space where the description mark goes, so it does not grow later. A description edited meanwhile is undone to the one the open task window holds, or not at all; a task opened by link and changed before any list has loaded is undone from that window too; a repeat rule made from such a card reads the description first.
- `runView` marks a `Group` `pending` when finished tasks belong in it (the Done column, a done or cancelled status), and every group while a search or a text filter is on, since those read descriptions. The layouts show "…" for its count, offer no "Select all", and keep it where empty groups are hidden. The page's own count, the Also show counts and My Work's "Done this week" are "…" too; that tile's card is there from the start and says its tasks are loading.
- ScopePage says "Still loading finished tasks and descriptions…" in place of "No tasks match" or "Nothing here yet". A picker, the palette, a task embedded in a page and a dependency say they are loading, not that nothing is there. Counts of open work (the sidebar, Needs you, My Work's buckets) are exact from the first answer.
- If the second read fails, the open tasks stay up. The failure is said once, `board.restLate` turns the line into "have not loaded yet. Trying again…", and it is asked again after 2 s, doubling to 30 s. A full reload that lands first takes its place; signing out or starting over cancels it.

A new reader of finished tasks or descriptions checks `board.partial` before it shows a number or says there is nothing.

**Before the agents list.** `ready`, and so the first card, waits for `/me`, sections, lists, items, views and favorites, never for `GET /agents`, which is the slowest of them. Assignees are named from the items. Accounts are seeded again when the roster lands (`seedAccounts`). While `agents.rosterPending` (no roster has answered or failed since sign-in) the board does not guess at what only the roster can tell: a card whose filer has no known account is not "Needs you" on that ground, a card shows no pickup state unless its Run now was pressed while the page was open, and a view that filters on a person or agent nobody has named yet (`namesUnknown` in `lib/views.ts`) shows the outline. A roster that a later request overtakes still counts, or a busy board would never get its first one.

`applyEvent()` mutates the store in place (it works the same on a plain object in tests and on the `$state` proxy) and returns `Effects`:

| Event | From the payload | Otherwise |
|---|---|---|
| `item.updated` with a column `field` | set that field (`after`) | unknown item -> refetch it |
| `item.updated` field `tags` | replace tags | |
| `item.status_changed` | status from the list's statuses by id | unknown status -> refetch |
| `item.created` | build the item from the column snapshot (tags/assignees empty; their own events follow); bump the parent's `subtask_count` | unknown list or status -> refetch |
| `item.archived/unarchived` | `archived_at` | |
| `item.deleted` | remove; un-bump the parent | |
| `item.assigned`, `item.split` | | refetch (handles only / subtask count) |
| `item.reported` | set `agent` from `after` (`done`/`idle` clear it) | |
| `item.commented` | bump `comment_count` (only this type; mentions and watches do not) | |
| `tag.updated` with `field: name` | | refetch the held cards that carry the old name |
| `section.*`, `list.*` | | reload nav; `list.statuses_changed` reloads everything |

A refetch is `board.refetchItems(ids)`: `GET /items?ids=…&include_archived=true` in chunks of 200, batched 50 ms, one request in flight at a time (changes that arrive meanwhile share the next); an id missing from the answer is removed locally. A refetch that gets no answer, a 5xx or a 429 is asked again after 2 s, doubling to 30 s, until it answers (the event that called for it is gone, so nothing else would correct the card); a request the server refuses (4xx) is not. Every 30 s the board also refetches each Later card whose start, or due time less the viewer's lead days, has come (`format.laterTimeCame`; a card the server still calls later is asked about again five minutes on), and every Later card at the workspace day's rollover. Any item event also refreshes the open task window if it is about that item or one of its subtasks, one fetch at a time (`#refreshOpen`). An answer that is cut off half way is a failed request like any other (`lib/api.ts`), never an empty one. So is one that never comes ("A read that goes silent" below).

**Batched drain.** Stream events go into a queue. A lone event is applied at once; while they keep coming, the board applies the queue in one batch (`flushSync` so the cost is measured), then waits as long as that batch took, so at most half the page's time goes to catching up (each re-run of the views costs ~100 ms at 20,000 items).

## Agents page

`#/agents` renders `AgentsPage.svelte` instead of a scope page. Its data is `lib/agents.svelte.ts`: the roster (`GET /agents?kind=all`) and a feed seeded by `GET /events?tail=true&limit=100&actor_kind=agent`, loaded the first time the page opens. After that the board store passes every stream event to `agents.onEvent()`, which prepends agent events to the feed (max 200; due-time events and the comment a report posts are left out) and re-reads the roster, debounced 300 ms, after a report, an account change, or a list or section archived, restored or made reference material (`changesWorkLists`). Nothing polls. The header's "API median" is a weighted p50 from `GET /stats`, read once on open.

Above the feed, "Next up" is `GET /agents/plan` (`lib/plan.ts` for the types and the time words): per agent, the tasks the work loop will hand it in the next 24 hours with when and why (`due`, `Run now`, `asked`) and the tasks it holds now with their age. The page re-reads it 400 ms after any `item.*`, `items.changed`, `comment.*` or `account.*` stream event (`board.onEvent`, like the audit log), so a Run now pressed anywhere moves the block at once.

## Live stream and catch-up

One `EventSource` on `/api/v1/events/stream?token=…[&since=<cursor>]` (EventSource cannot send headers; the server redacts `token=` from the access log).

1. **Start:** open the stream *first*, with no `since` (the server starts at its newest event), and wait for the client-visible `ready` event (`{cursor, generation, reset}`), which confirms the server's bus subscription is active. Buffer everything it sends. Then load sections, lists and items over REST (on a board with nothing up, the open items; the rest follows once it is ready), then apply the buffer. An event committed before the REST reads is in the data; one after is in the buffer; one in both is applied twice, which is harmless (every reducer case is idempotent: set-to-value, `created` skips a held item, and what the payload cannot say idempotently (`item.commented`'s count, a deleted subtask's parent count when the item is already gone) is refetched instead of counted).
   **A failed or stalled start retries.** A connect watchdog (`15 s` waiting for `ready`) tears down half-open sockets that never complete the handshake. If `/me` or the load throws anything but a 401, or the stream drops or stalls before the board is ready, the stream and buffer are dropped and, after a jittered reconnect backoff (base `1 s, 2 s, 4 s…` capped at `30 s`, ±20% jitter), the retry goes through the reconnect path: `/me` first (a 401 signs out; a stream the server refuses never opens, so nothing else would see it), then `start()` again. `signOut` cancels it. Each `start()` takes a generation (`#startGen`, bumped by `#stop()` and a retry), so a start overtaken by a refresh, a retry or a sign-out gives up at its next await instead of applying stale data. **One stream at a time:** `#connect` closes the stream it replaces, so two reconnects that overlap (the backoff timer and the browser's `online` event) leave one open.
2. **Cursor and DB generation:** `lastEventId` is the id of the last event received (seeded from `ready.cursor` when starting empty); ids are time-ordered strings, so `<=` drops a duplicate. `dbGeneration` tracks the workspace's genesis event id from `ready` and `heartbeat`.
3. **Drop and stall watchdog:** the server emits a client-visible `heartbeat` event every `15 s`. A `45 s` stall watchdog (reset on every `ready`, `heartbeat` or domain event), `onerror`, or the browser's `offline` event closes the EventSource itself (no native auto-retry), shows "Reconnecting…", and retries with jittered exponential backoff (`1 s, 2 s, 4 s…` capped at `30 s`, ±20% jitter). Each retry first calls `/me`: a 401 signs out instead of retrying forever. `/me` is always asked with `cache: 'no-store'`: an offline Firefox answers other reads from its cache, and an old `/me` carries an old cursor, which step 4 would take for a restored server and wipe the board. `online` retries at once.
4. **Reconnect and timeline resets:** reconnect opens a new EventSource with `since=lastEventId`, `coalesce=1` (and `generation=dbGeneration`); the server names the cards that changed in one `items.changed` message, replays every other event, then emits `ready`, whose cursor the board adopts ([live-stream.md](live-stream.md), "Catching a board up"; a server without that message replays everything). If no cursor is held, if `/me`'s `X-Slate-Cursor` regressed behind `lastEventId`, or if `ready` / `heartbeat` signals `reset: true` or a changed `generation` (a stale cursor or restored database backup), the store clears `lastEventId` and convergence caches and runs a full `start()` reload from scratch.
5. **Snapshot-bound reloads and refetches:** full reloads (`Effects.reload`: `list.statuses_changed` and every `*.unarchived`) are debounced 100 ms (`#scheduleReload`), and `loadAll`, `loadStructure`, `refetchItems` and `refetchItem` read `X-Slate-Cursor`, ignore out-of-order older item snapshots, replay any newer SSE events (`id > cursor`) over the loaded snapshot, put any item read since that snapshot on top of it, and preserve active per-field optimistic edits.
6. **Catching up (`#catchUp`, `#settle`):** the named cards join the refetch queue; `ids: null` runs `/me` and a full load instead. Once `ready` has arrived and the named cards are in (they go first, so a slow link is not shared with the rest), the board reads the nav, the comment dots and the Agents feed once, and hands `items.changed` to the `onEvent` listeners (inbox, archive, agents plan, a page's missing tasks), which re-read what they show.
7. **A link that keeps dropping:** a request cut off by a drop is asked for again on the next connection: the cards of the refetch under way or waiting to be retried (`#linkIsBack`), the open card, and what `#settle` read, until the link has held for a heartbeat; a full load until one finishes. The finished tasks and descriptions that a first load is still waiting for (`loadRest()`) are dropped when the link comes back and asked for again after the named cards: that answer predates the catch-up, and no replayed event would correct it. After a cut it asks for half as many cards at a time, down to 25, until the link has held for a heartbeat, so an answer always fits between two drops. Each event received resets the backoff to 1 s, so a long replay moves on at every connection.

**A read that goes silent.** A connection can die while the stream's lives, so one request may never be answered. A read that something waits behind is made with `get(path, { giveUpAfter })` (`lib/api.ts`): when not one byte has come for that long it is aborted, which frees its connection and means no late answer can land on newer data. It then counts as a call that got no answer (`noAnswer`, status 0), and its caller asks again after 2 s, doubling to 30 s. What counts is silence, not the length of the request: every piece that arrives starts the wait again, so a large answer on a slow link may take minutes. The wait is `SILENCE_MS` (20 s) for the reads that hold live updates back (the card refetch, the open task and its activity, the nav, `/me` on a reconnect) and `LOAD_SILENCE_MS` (60 s) for the reads of the whole board, which a server that has just started takes a while to begin. After a read is given up the next one of the same path may be silent for twice as long, up to 2 minutes, until one is answered: a server that is slow every time is still heard. **Use it only where the caller asks again**, and never for a write, which may have been made all the same. An older answer for the open task that arrives after a newer one is dropped.

Unit tests: `src/lib/store.test.ts` (happy-dom; `fetch` and `EventSource` faked, api layer and reducer real) covers the open-before-load order, the failed start and its backoff, the buffer applied once, the reload debounce and the generation guard. `src/lib/store.hung.test.ts` and `e2e/silent-request.spec.ts` cover a read that never answers.

**Named events gotcha:** the server sends `event: <type>`, and EventSource only delivers a named event to a listener registered for that exact name (`onmessage` sees only unnamed ones). `EVENT_TYPES` in `lib/board/events.ts` lists every type Slate emits. **A new event type must be added there**, or the board will ignore it.

**Field ≠ column gotcha:** the reducer writes `after` into the item only for `item.updated`, `item.archived`, `item.unarchived` and `item.moved` (`COLUMN_CHANGES`); any other `item.*` type that falls through refetches. Notices such as `item.due` / `item.overdue` name `field: due_at` but carry `{due_at}` as `after`; writing that object into `due_at` makes the views engine throw, and a throw there freezes the whole board until a reload (the store keeps working, so toasts still show). A new notice-style event gets its own `case` in `reducer.ts`. E2E: `e2e/complete-leaves.spec.ts`, which runs the real scheduler due step on the e2e database (`e2e/due_tick.py`) and replays it by reconnecting.

## Writes

- Drag to a column: `moveToStatus()` sets the status locally, `PATCH /items/{id} {status: <id>}`, and on error restores the old status and shows the server's `detail` in a toast. The stream's `item.status_changed` then confirms it.
- Quick add: one `POST /items` (`title`, `tags`, `assignees`, `priority`, `due_at` as `YYYY-MM-DD` or, with a time, its instant on the board's clock, `start_at`; a bare date is date-only). The store does not insert the response: the card arrives via `item.created`. Its undo is the creator's 10-minute delete, on Ctrl/Cmd+Z only (no toast). A line with a repeat posts `POST /recurrences` instead, with only the title, tags, assignees and priority: a column's defaults and a shared note are not carried, and it has no undo. In a wide scope the list comes from a `~list` word, else the picker, else the list remembered for that view on this device (`slate.quickadd.<viewKey>`), else the workspace inbox list if it is in scope, else the first non-reference editable list. A column's **+ Add Task** (`ColumnAdd`) files into the column's list or the page's list, else the same choice; it reads the other quick-add words but drops a `~list` word without routing on it.
- AI add (`AiToggle.svelte`, `AiReceipt.svelte`, `board.aiAdd`, server `service/aiadd.py`): when `GET /me` says `ai_add` and this device has not switched it off (`localStorage slate.aiAdd = 0`), quick add, `ColumnAdd` and `CommandPalette` send one `POST /items/ai {list_id?, text, defaults, route?, timezone}` (the zone the board shows); while any is unanswered (`board.aiWorking` > 0) every `AiToggle` turns its sparkle, pulses and reads **Working…** (`aria-busy`; still, under reduced motion). In `QuickAddBar` and `CommandPalette`, AI add defaults to **Auto** (`list_id` omitted, `route: true`), routing across the caller's editable lists using their names and `note_md` descriptions and defaulting to the workspace's `inbox_list_id` (exposed on `GET /me` and configurable by admins via `members/InboxSetting.svelte`, shown under Settings → General); picking a list in the dropdown pins `route: false`, and so does `ColumnAdd` when its column or page names a list (a List-grouped column, or any column on a list page); a `ColumnAdd` on Everything or a section board routes like quick add and sends the column's meaning as `defaults`. The server reads the access-scoped context, releases the DB connection, parses on a bounded worker thread (`aiadd.parse_async`, limiter of one, cap `MAX_QUEUED = 16`, 1 MB answer limit) using Anthropic Claude (`SLATE_AI_API_KEY`) or Ollama (`SLATE_AI_URL`), and creates the single item (plus an adopted recurrence rule when repeating) with `session_ref` `ai-add`. If the model fails or times out, a local deterministic parser handles dates, repeats, tags, assignees, priorities and `~list` hints (`X-Slate-AI-Fallback: 1`). On return, `AiReceipt.svelte` floats a translucent confirmation bubble showing the routed list (with an inline switcher to move the card immediately), due/recurrence summary, Open and Undo. Rule 1 holds: one item, no children. Guests see only their project's lists and people.
- Task window edits `PATCH` and store the response; subtasks are `POST /items {parent_id}`; ticking one sets the list's first `done`-kind status (unticking: the list's default status).
- Every board write is recorded with `source=ui`: `lib/api.ts` sends `X-Slate-Client: browser` and `X-Slate-Source: ui` on every request, and `api/auth.request_source` accepts `ui` only with both; every other REST caller is `api`.
- Recurrence line: the task window loads the rule with `GET /recurrences/{id}` and shows its server-made `description`.
- Structure: sections and lists are created, renamed, reordered and archived/restored from the nav with the ordinary REST calls; a list moves to another section by drag (drop on a list = before it, on a section heading = last) or its ⋯ / right-click menu, as `PATCH /lists/{id} {section_id, position}` plus position PATCHes for its new neighbours; each write reloads the nav at once and the stream tells the other boards. Restoring reloads everything, because items of archived lists are not in the default load.
- List settings: one `PUT /lists/{id}/statuses` (with `fallback` when removed statuses hold items), then `PATCH /lists/{id} {default_status}` if needed.
- Field editors: each change is one `PATCH /items/{id}`; move to list is `POST /items/bulk {ids: [id], changes: {list_id}}`; Complete moves to the list's first `done` status (and back to the default status). The recurrence editor previews with `GET /recurrences/preview` (debounced 250 ms, latest answer wins) and saves with `POST /recurrences {..., adopt_item_id}` or `PATCH /recurrences/{id}`; Pause/Resume/End are the rule endpoints.

Status and tag colours end up in CSS, so the server accepts only a hex colour (`#rgb`, `#rgba`,
`#rrggbb`, `#rrggbbaa`) or a colour name (`service/colors.py`, used by the status and tag write
paths; anything else is a 400). The board checks again wherever it builds a `style` value
(`safeColor` in `lib/mdcore.ts`, through `statusColor` in `lib/activity.ts`): a stored value from
before the check is ignored and the status kind's theme colour shows instead.

Markdown anyone posts is drawn for everyone who opens it, so `lib/mdcore.ts` renders in time that
grows with the text: no pattern rescans the line from each opening, a table over 100 columns stays
text, and at most 10,000 cells per body are added to fill short rows up to their header.
`lib/slowtext.test.ts` holds the crafted inputs and checks how the time grows with each one
("Speed checks" in `docs/repository-checks.md`); a new pattern gets one there.

## A card an agent is working on

While `pickup.isWorking` holds, two things move together: a band of light crosses the card every
4 seconds (`.card-sweep` in `Card.svelte`, with a thin accent edge), and stripes run through the
agent pill (`.stripes` in `AgentBadge.svelte`; the pill in the List and Table layouts has them too).
The task window's full badge pulses its dot instead (`.pulse-ring`, `design.css`). Every other card
is still. The sweep lies inside the card's border, so the priority stripe, the needs-you ring and the
selected outline are untouched, and a dragged card drops it. Both animate `translate` only. Under
reduced motion the edge and the stripes stay, without moving.

The pill fits itself to its row (`container: agent-pill` on a card's
`.card-agent` and a row's `.agent-slot`). "Working" is never cut:
the agent's name shortens first; up to 260px the link shows only its arrow and a percent replaces
the age; up to 190px (compact density) the dot and age go; up to 140px (a kiosk column) the robot and
name go. The tooltip always has all of it. Tests: `pickup.test.ts`, `Card.test.ts`,
`e2e/agents.spec.ts`.

## Comment dots

`Card.svelte` shows one dot in the bottom-right corner (`.card-dot`, `board.css`) when a comment is
new to the viewer since they last opened the card: `agent` (small gray), `human` (blue; guests are
people) or `mention` (blue, pulsing `card-dot-pulse` on its `.pulse-ring`; still glow under reduced
motion, held still while nobody is at the board, see "Pulsing dots" in `docs/design-system.md`), strongest wins. Rules and SQL: `service/item_reads.py`. Per-account, so they are not in the item view (the
item cache serves one view to everyone): `board.commentDots` is loaded from `GET /me/comment-dots`
with the board and reloaded (150 ms debounce) when `lib/commentdots.ts dotsChangedBy` says an event
may change it: someone else's `item.commented`, `comment.edited`, `item.mentioned`,
`comment.assigned`, or this account's own `item.read` (another device opened the card).
A comment is new when it was written after the account's `item_reads.read_at` for that item (or
after the account was created), and the account's own comments never count. A dot clears when
the account opens the card OR reads/clears its Inbox entry (`inbox.svelte.ts` calls `board.markItemRead`, and `dotsChangedBy` also reloads on `inbox.read`/`inbox.cleared`). `POST /items/{id}/read`
records one `item.read` event whose subject is the account and which has no `item_id`, so it
stays out of the item's history.
`board.open(id)` clears the dot locally and sends `POST /items/{id}/read` (writes nothing when
nothing is new); a reload while the card is open reads its dot at once. The upper right corner is
the complete circle and ⋯, so the dot shares the corner with the copy-ID button
and fades out on hover. E2E: `e2e/comment-dots.spec.ts`.

## Quick-add grammar

Whitespace-separated words; tokens can sit anywhere. `#tag` (lowercased, deduped), `@handle` (lowercased), `~list`, `!urgent|!high|!normal|!low` or `!1`..`!4` (urgent, high, normal and low in that order; the board always shows a priority as its word, never as a number; other bang words stay in the title), `due:today|tomorrow|<weekday or 3+ letter prefix>|YYYY-MM-DD` and `start:` likewise (a weekday is the next one, today if it is that day; resolved on the workspace calendar; numeric slash dates such as `11/2` follow the account's `date_order` preference or the browser's locale when set to Auto). An unrecognised `due:` stays in the title. Bare dates, times and repeats are read too (`docs/task-window.md`, "Quick add"). Everything else, single-spaced, is the title; an empty title does not submit.

## Run and test

All from `web/`, with system Node (v22 or later; CI uses 22).

```
npm ci
npm run dev          # Vite on :5173, proxies /api and /mcp to 127.0.0.1:8000 (run uv run slate serve too)
npm run check        # svelte-check, warnings fail
npm run build        # -> web/dist
npm test             # unit (Vitest) then e2e (Playwright); e2e needs a fresh `npm run build`
npm run test:unit    # Vitest only: src/**/*.test.ts
npm run e2e          # Playwright only
```

**E2E** (`e2e/`, `playwright.config.ts`): Playwright's `webServer` runs `uv run slate migrate && uv run slate serve --port 8765` from the repo root on a fresh SQLite file in `web/.e2e/` (wiped by the runner at start), with `SLATE_STATIC_DIR=web/dist`, the scheduler off, the workspace timezone and the browser's set to `WORKSPACE_TIMEZONE` from `e2e/seed.ts`, raised read and write rate limits (one token runs the whole suite) and a fixed test `SLATE_SECRET_KEY`. Setting `SLATE_E2E_NOW` to an instant runs the server through `e2e/serve.py` instead, with the clock frozen there (asyncio timers stay real), and `seed.calendarNow()` reads the same instant. So the tests exercise the production path: FastAPI serving the built board. `e2e/global-setup.ts` bootstraps `alex` (admin), creates an agent account with a write token, a section, a list (Open/Ready/Done) and items, and writes tokens and ids to `web/.e2e/seed.json`. Tests skip the token screen with `addInitScript` setting `localStorage['slate.token']`. Chromium only, one worker; tests share the seeded database and each opens its own page. `SLATE_SCREENSHOTS=1 npm run e2e` writes dark-mode screenshots to `docs/img/` (not checked in). `SLATE_E2E_PORT` changes the port; `SLATE_E2E_CHROMIUM=/path/to/chrome` uses a preinstalled Chromium of another revision (cloud sandboxes). `e2e/views.spec.ts` adds a section with a list whose items spread over the due columns, and runs at 1920×1080: HTML5 drag in Playwright does not autoscroll the board, so the target column must be on screen. On Windows, run the CLI with `node node_modules/@playwright/test/cli.js test -g …`: `npx.cmd` mangles quoted arguments when its path has a space.

The dropped-stream test uses `context.setOffline(true)`. That does not cut an open loopback socket, but it fires `offline`, which the store treats as a drop.
