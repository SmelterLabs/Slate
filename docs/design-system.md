# Design system, polish, phone and installed app

The look (tokens, motion, icons, shared pieces, the Quiet glass style, the build revision) and
everything the phone and the installed app (PWA) need: manifest, service worker, touch drag,
sheets, share target.

## Design system and polish

One look across every screen, ClickUp-style, with a violet brand.

- **Tokens** live at the top of `web/src/design.css`: surfaces (`--bg` main, `--panel` sidebar/top
  bar/inputs, `--raised` menus and windows, `--card`, `--card-hover`), semantic surfaces and borders
  (`--surface-card`, `--surface-panel`, `--surface-float`, `--surface-float-blur`, `--border-card`,
  `--shadow-float-pop`, `--shadow-float-modal`), ink (`--text`, `--muted`, `--faint`), lines
  (`--line`, `--line-strong`), brand (`--accent`, `--accent-hover`, `--accent-ink` for text on soft
  backgrounds, `--accent-soft`, `--brand-gradient`), status colours (`--danger`, `--overdue`,
  `--success`, `--warning`), depth (`--shadow-sm|md|pop|modal`, `--scrim`, `--focus-ring`), layers
  (`--z-base|sticky|drawer|modal|sheet|toast|pop|top`), shape (`--radius-sm|md|radius|lg|pill`),
  rhythm (`--sp-1..6`, 6-step crisp type scale `--fs-xs|sm|sub|md|lg|xl`) and motion (`--ease`,
  `--ease-spring`, `--dur-1..3`). Dark is `:root`; light is a single `:root[data-scheme='light']`
  block (driven by `lib/theme.ts`). Use semantic tokens, not raw colours, in new styles: the Quiet
  glass style (below) re-points them so cards, panels, dialogs and secondary pages inherit glass
  surfaces automatically. A label on `--accent-fill` uses `--on-accent-fill` (white in Classic, dark
  on Quiet glass's softer dark-scheme violet). Base type is 14 px. Breakpoints standardize around
  `760px` (phone), `1024px` (tablet) and `1280px` (desktop).
- **`web/src/design.css`** holds the tokens and what spans components. `main.ts` imports the
  global sheets in this order: `design.css`, `app.css`, `board.css`, `subtasks.css`, `work.css`,
  `docs.css`, `chat.css`, `members.css`, then the bundled Inter (`@fontsource-variable/inter`) and the three Quiet glass sheets
  (`themes/glass.css`, `glass-dark.css`, `glass-light.css`). Custom properties resolve at use, so
  the order matters only for a class two sheets style (see "One class name" below). `design.css`
  covers focus and selection, scrollbars, hover and press feedback, menu and window
  entrances, skeletons, empty states and `.sr-only`. The sidebar, favorites bar, toast, reconnect
  banner, sign-in screen and view bar are styled once, in their own sheet. `app.css` is the shell
  and the features, `board.css` the board.
- **Toasts**: `board.flash(message)` says what happened, in the calm style; `board.fail(error or
  sentence)` says what went wrong or was refused, in red with the warning icon. Red means nothing else.
- **Motion rules**: animate only `opacity` and the individual `scale`/`translate` properties, never
  `transform` (the sheet, list settings and toast centre themselves with `transform`; the task
  window uses `translate`). The task window only fades, because the phone e2e measures it right
  after it opens. `prefers-reduced-motion` cuts every animation and transition to 1 ms.
  An animation that never ends (`infinite`) must not animate anything else, such as `box-shadow` or
  `background-position`: the browser would repaint on every frame for as long as it is on screen. A
  dot that pulses wears `.pulse-ring` (`design.css`), whose ring is a pseudo-element that scales and
  fades. `lib/animations.test.ts` fails on a new one and lists the one exception.
- **Pulsing dots hold still while nobody is at the board** (`lib/stillness.ts`, installed by `App`):
  an endless animation makes the browser draw the page at the screen's full rate for as long as it is
  on screen, however small it is. When the window is not in front, or a minute after the last pointer
  move, press, wheel turn or key, `<html>` gets `data-still` and one rule in `design.css` pauses the
  dots it names where they are; the next input, or the window coming to the front, sets them going.
  Monitor mode (`?kiosk=1`) is left out, and so are the stripes and the light band on a card an agent
  is working on. A new endless animation joins that rule, or `MOVES_ON` in `lib/animations.test.ts`
  with its reason; the test fails until it does.
- **Icons**: one set, `components/Icon.svelte` (`IconName` type; 24 px grid, `stroke` prop, `fill`
  for solid stars). Use this component in the task window too. Add a path
  here rather than an emoji or text glyph (the `↻` on Make recurring is the one kept, since tests
  name that button by it).
- **Section colour** (`Section.color`, optional; one of twelve presets picked from the section's
  ⋯ → **Colour…**, `components/SectionColour.svelte`, an inline panel under the section heading
  that reuses the global `.swatch`). It fills the section's letter mark in the nav
  (`.space-mark`, `--space`) in place of the audience colour, and its "Also show" switch. On every
  page, a card or list row whose section has a colour (`BoardState.sectionColours`) gets
  `.section-tint` and `--section-color`: a flat, translucent wash of the colour across the whole
  card or row (`13%` `color-mix` into `--card`, `17%` into `--card-hover` on hover; `board.css`,
  end of file), while the opaque 3px left edge keeps its priority or overdue colour. On a page that mixes sections (Everything, or a list
  page with another section switched on in "Also show"), its `.section-pill` (a `.pill.muted-pill`
  holding a `.section-dot` and the section's name) shows when the `list` card field is on, and always on a card a list
  page brings in from another section, colour or not. Whether the page mixes, and each section's
  checked colour, is worked out once per page in `BoardState.sectionMix`; every stored colour goes
  through `safeColor` (`lib/mdcore.ts`) before it reaches a `style`. The Table layout does not
  show it.
- **Tags look the same everywhere**: `TagPill.svelte` (the tag's own colour, else a stable palette
  pick from `lib/cards.ts tagColor`) is used by the card, list row, table, task window tag editor,
  My Work and the tag manager. Don't hand-roll `.chip` tags.
- **Every layout has the same task actions**: board cards, list rows and table rows all open the
  task window on click and the same `CardMenu` on ⋯ / right-click. In the table, the name opens the
  task; the pencil renames in place.
- **Scoped class names must not reuse global ones**: Svelte scopes a component's `<style>`, but
  app.css rules on `.row`, `.card`, `.chip`, `.menu`, `.banner` still reach any element with that
  class. `.row` is the List layout's row grid, so an inner element given that class renders as a
  tall box; inner wrappers use prefixed names (`ab-row`, `ho-row`, `form-row`).
  `lib/classnames.test.ts` fails if a component's `<style>` defines `.row` or `.card` again.
- **One class name, one feature, across the global sheets**: `main.ts` imports the global CSS
  files in a fixed order, so a later file that styles a class on its own restyles every element
  with it. Doc-page names carry a prefix (`doc-sub-icon`, `doc-picker-list`, and `md-table-wrap`
  round a rendered Markdown table; `table-wrap` is the Table layout's scroller).
  `lib/classnames.test.ts` fails when two global sheets style the same class, unless the class
  is in its `LAYERED` list with the reason. A selector lives in one sheet.
- **Escape**: `Dropdown` and `Menu` listen in the capture phase and stop the event, so Escape closes
  the open panel only; App's window handler then closes one thing per press, in this order: the
  media viewer, the palette, the shortcut sheet, the task window, the selection, the phone nav. A
  text field that has focus also loses it. The task title, the view filter box and a table cell
  being renamed stop Escape themselves so it only undoes or leaves that field.
- **Shared pieces**: `Skeleton.svelte` (first load), `EmptyState.svelte` (icon, title, hint,
  optional action buttons as children). ScopePage shows "No tasks match" when a search or filter
  hides everything, and "Nothing here yet" for empty list and table layouts (the board keeps its
  own empty columns). While `board.partial` it says what is still loading instead of either.
  `PageLoad.svelte` stands in for an on-demand page while it loads (see
  `docs/board.md`).
- **Build identity** (`src/slate/build.py`, `web/src/lib/build.svelte.ts`): the sidebar shows
  `vX.Y.Z` from `/healthz` and adds `+N` when `commits_ahead` is positive. In that case the
  tooltip also shows the short commit when known. For owners and admins the badge opens
  **Settings → Updates**. `rev` is a separate checkout commit count or `dev`, not the label.
  `SLATE_REV` selects environment metadata (`SLATE_COMMIT` and `SLATE_COMMITS_AHEAD`);
  otherwise Slate reads `src/slate/build.json`, then tries Git. The Docker build writes the
  file with `scripts/build_metadata.py` using build arguments or repository history. Use a
  full checkout with release tags for a reliable distance. Zero means on the tag; a shallow
  clone or missing tag leaves distance unknown. Neither case shows `+0`.
- **Reload detection** (`web/src/lib/freshness.ts`): reconnecting or showing a tab checks
  `/healthz`. A version change alone does not reload the page. Slate compares the running
  entry script with `board`, the served bundle path. When both are known and differ, it
  defers a reload while a visible tab has an active editor. See `tests/test_build.py`,
  `tests/test_portable_package.py`, `web/e2e/build.spec.ts` and `web/e2e/freshness.spec.ts`.
- **Shell**: the nav runs the full height on the left (`grid-row: 2 / 4`); the favorites bar sits
  over the main column (`grid-column: 2`, full width on phones). The nav has a brand header with the
  live/reconnecting dot, sections as spaces with a coloured initial by audience
  (`.space-mark.aud-*`), and a footer with the person's avatar and one gear, a link named Settings.
- **Settings** (`components/settings/SettingsPage.svelte`, `#/settings[/<category>]`): the one home
  for anything that is a setting, so nothing of the kind is added to the sidebar, its footer or a
  toolbar menu. A category list on the left (`lib/route.ts SETTINGS_CATEGORIES`, read by
  `settingsCategoryOf`), grouped "You" (Appearance, Notifications, Shortcuts, Account) and
  "Workspace" (Tags, General, AI task creation, Agent rules, Members, Health, Audit log; the ones
  marked `admin` are listed for an owner or admin only, and say "Owners and admins only" to anyone
  else who opens their address). `#/members`, `#/health` and `#/audit` stay valid addresses and
  open as their category. Notifications, Tags, Members, Health and the Audit log are each their
  own chunk (`pages.*`), drawn as a `.work-page` section, not a dialog. A new category is an entry
  in `SETTINGS_CATEGORIES` and in the page's `GROUPS`. Below 860 px the list is one drop-down
  (`.set-pick`) that names every category. The toolbar's **Customize** menu holds only what belongs to the view (`config`): the
  card details as chips (`.cz-chip`, each still a `role="switch"` checkbox that fills the chip),
  card size and the column options. e2e `settings.spec.ts`.

## Quiet glass

A second style a person can pick beside Classic: **Settings → Appearance → Style** (or `>` in the command
palette), saved on the account as `prefs.style` (`classic`, the default and stored as absent, or
`glass`; `service/accounts.STYLES`), so it follows them to every device like the theme. Light and
dark still come from the theme, so Quiet glass has a light and a dark palette. Classic is never
touched by it: every Quiet glass rule is scoped to `<html data-style="glass">`.

- **Drawn by `lib/theme.ts`**: `applyStyle` sets `data-style`, `applyTheme` sets `data-theme` (when a
  theme is picked) and always `data-scheme`, the light or dark actually on screen (`schemeOf`;
  `auto` follows the system through a `matchMedia` listener). `applyLook(prefs)` does both, from
  `/me` and from each `account.prefs_changed` event. localStorage `slate.style` only serves the
  first paint.
- **Shape and colour are split.** `web/src/themes/glass.css` holds the shape: radii, the pane edge,
  ghost buttons, rounded rows, visible keyboard focus rings (2 px accent outline on buttons and selects, inset accent ring on text fields and wrappers), which things are frosted. It contains no
  colour. `themes/glass-dark.css` and `themes/glass-light.css` are palettes only, each keyed on
  `[data-style='glass'][data-scheme=…]`. A palette fills the fixed set of roles the shape reads
  (`--glass-ambient` the page's glow, `--glass-wash`/`-hover`/`-active`, `--glass-bar`/`-hover`
  for the bars that rest on the page itself, `--glass-panel`,
  `--glass-card`/`-hover`, `--glass-float`, `--glass-selected`, `--glass-fill`/
  `-hover`, `--glass-on-fill`, `--glass-edge`, `--glass-sheen`, `--glass-hairline`/
  `-strong`, `--glass-shadow`, `--glass-lift`/`-near`, `--glass-tint-text`) and points the board's
  tokens (`--bg`, `--scrim`,
  `--card`, `--line`, `--muted`, …) at them, which is what carries most screens. The dark palette
  is its own indigo-charcoal with one violet; the light one keeps Classic light's colours. A new
  palette is a new file filling the same roles.
- **Three depths.** The page is `--bg` lit by `--glass-ambient` (a fixed `:root[data-style='glass']::before`
  backdrop layer at `z-index: -1` with `pointer-events: none` so iOS Safari scrolls cleanly; surfaces
  that used to paint `--bg` are made clear so it shows). Panes that rest on it
  (cards, rows, the sidebar, home panels, secondary pages) are translucent with `--g-pane`: a rim, a sheen along
  the top and a soft shadow that lifts the pane, and no border. On the light palette the rim is
  white and the page a pale grey-lavender under calm glows: enough colour for a white pane to
  show against, calm enough that a card's section wash keeps its hue. Bars on the page (search,
  quick add, the view switch, the Show cards from bar) are white frost there, lighter than the
  page, while washes inside a pane or window stay a trace of ink so they show on white; the veil behind a window is the palette's `--scrim`, light
  in the light palette, so a frosted window stays bright. Things that float (menus, dropdowns, the task window, the
  palette, every `.settings` and `.picker` dialog, toasts, the phone sidebar drawer) get
  `--glass-float` and a backdrop blur.
  Blur is kept off still panes on purpose: it costs on every scroll. Sticky headers content scrolls
  under get a plain blur (`--g-frost`, the board's column heads and the sidebar ends) or an
  opaque-ish wash (`--g-sticky`, table and drawer heads).
- **No boxes in boxes, no side stripes.** Classic's bordered panels, card priority stripes and the
  coloured left edges of rows are switched off by name in `glass.css`; a status keeps its colour as
  a tint behind readable text (`.needs-you`, tags), and the needs-you ring stays
  (`--need-ring`, `docs/task-window.md`). Tags carry their colour as
  `--tag` on the pill (`TagPill.svelte`, `Card.svelte`) because the pill's inline style would
  otherwise win. A section colour still washes its cards (`--tint`, re-applied over the pane).
- **Type and icons**: Inter is bundled (`@fontsource-variable/inter`, the `Inter Variable` family,
  used by both Classic and Quiet glass with `cv11`/`ss01`); icons draw at a 1.6 stroke.
- **Gotchas.** Prefer `--surface-card`, `--surface-panel`, `--surface-float`, `--border-card` and
  `--card-shadow` on new panels so they inherit Quiet glass automatically; a new component that
  draws a custom bordered box or coloured edge still needs to be listed in `glass.css`.
  `backdrop-filter` makes an element the containing block of its `position: fixed` children, so
  overlays inside frosted or `overflow: hidden` ancestors portal to `document.body` (`portal` and
  `placePopover` in `lib/popover.ts`, used by `Dropdown float`, `Menu` and `AssigneePicker`), and
  `.tw` paints its frosted backdrop on `.tw::before` (with `isolation: isolate` on `.tw`) so
  Chromium's nested `backdrop-filter` limitation does not strip blur from inline popovers opened
  inside the task window (`.datepick-pop`, `.prio-list`, `.status-menu`, `.picker-pop`,
  `.watch-pop`, `.suggest`, `.mentions`, `.react-pop`). A box that wraps a text field (the
  composer, chat composer, search boxes) is listed in the `:focus-within` rule so it shows no ring.
  A panel that becomes translucent and also
  masks content scrolling under it needs a sticky treatment, not just a wash.
- **Tests**: `themes/glass.test.ts` fails on a colour written in `glass.css`, on a selector not
  scoped to Quiet glass, on a palette missing a role, and on text under 4.5:1. The contrast check
  composites every surface text sits on (page, sidebar, card, hovered and selected rows, menus,
  task window regions) over both the plain page and the brightest point of the glow (the glows
  are sampled on a grid; menus are also checked over a card, since they are see-through), for
  `--text`, `--muted` and `--accent-ink`, plus the filled button,
  status tints and the default tag palette. `lib/theme.test.ts` covers the attributes; e2e
  `wide-board.spec.ts` picks the style in Settings and watches a second device follow.

## Phone and installed app (PWA)

Slate installs to a phone's home screen as a standalone app. Everything is static and lives in
`web/`; FastAPI serves it from `SLATE_STATIC_DIR` like the rest of the board (Python's `mimetypes`
already maps `.webmanifest` to `application/manifest+json`).

- `web/public/manifest.webmanifest` (name, `display: standalone`, theme colours) and
  `web/public/icons/` (`icon.svg` is the source for the tab icon and `icon-192/512.png`: a chalk S
  on a rounded slate tile with transparent corners, so it reads as an app icon on a Windows taskbar;
  `maskable.svg` is the full-bleed copy, art scaled into the 80% safe zone, for `maskable-512.png`
  and `apple-touch-icon.png`, since iOS and Android crop those themselves. The PNGs were rendered
  from the SVGs with Chromium and are committed, so no build step needs an image tool; re-render
  them if you change either SVG).
- `web/public/sw.js`, registered from `main.ts` in production builds only. It caches the shell,
  never data: a navigation to the board (`/`) is network-first with the cached `/` as the offline
  fallback and as the answer while the server returns a 5xx during a restart (so a deploy shows on
  the next open), and only a page that loads the board's entry bundle is stored as the shell; `/assets/*` are cache-first (hashed names) and pruned to what the latest
  `index.html` references, icons and the manifest are stale-while-revalidate. `/api/`, `/mcp`,
  `/healthz`, `/health`, `/docs`, `/redoc`, `/openapi.json` and any other page are never
  intercepted, so the live stream, every write and the server's own pages go straight to it. A
  notification tap opens only a URL on the board's own origin (anything else opens the inbox).
  Bump `CACHE` in `sw.js` only if the caching strategy itself changes.
- FastAPI serves the board through `BoardFiles` (`app.py`): every file except `/assets/*` is sent
  with `Cache-Control: no-cache`, so the browser HTTP cache (which the service worker's
  network-first fetch goes through) can never hand back an `index.html` older than the deploy;
  `/assets/*` are `immutable`. Result: every device runs the deployed build on its next load. A
  board left open across a deploy reloads itself (`lib/freshness.ts`): when the live stream comes
  back (a deploy restarts the server) or the tab is shown again, it compares the entry bundle it
  runs with `/healthz` `board` (the bundle the served `index.html` loads, `app.board_bundle()`,
  re-read when the file changes) and reloads if they differ, waiting while an input, textarea or
  editable element has focus. It asks `/healthz`, not `/`, because the service worker answers
  non-navigation requests for `/` from its cache and never intercepts `/healthz`. `index.html` is in
  `docgen._NOT_EVENTS` because it looks like an event type. View settings (group, sort, filters,
  card fields) live in saved views on the server. Toolbar edits are drafts until Save or Revert,
  kept on the account as prefs `view_drafts` (per view key, only the settings that differ from the
  saved view, newest 40; saved 400 ms after the last change, flushed with a keepalive fetch on
  `pagehide`; while one is unsent, incoming prefs keep this device's copy so an echo cannot undo a
  newer change). Prefs `last_view` (per scope key, newest 100) is the tab last opened there; with no
  `/v/` in the URL, `board.active` shows it. Code: `lib/lastview.ts`,
  `store.setConfig/#setDraft/rememberView`. E2E specs that touch the toolbar clear both keys in
  `beforeEach`. The rest of how the board looks (theme, folded columns per view) is
  `accounts.prefs_json`, read from `GET /me` (`prefs`) and merged by `PATCH /me/prefs` (null removes
  a key); the board applies `account.prefs_changed` live, so a second device follows at once.
  localStorage holds the token (`slate.token`), first-paint copies of the theme and style
  (`slate.theme`, `slate.style`), and what belongs to the device rather than the person: the
  quick-add list per view (`slate.quickadd.<viewKey>`), the AI add switch (`slate.aiAdd`), the
  task window's size and dock (`slate.taskWindow`), the chat panel (`slate.chatPanel`) and unsent
  drafts (`slate.draft.<key>`). Rule for new board settings: they go in a saved view (shared) or
  in prefs (per account); localStorage is only for something that depends on the screen or device.
  A browser that still holds a theme or folds in localStorage hands them to the account on its
  next load (`adoptLocalPrefs`).
  The list page's Also show switches use the `also_show` pref. It maps list ids to objects with
  `sections` (up to 100 string section ids), optional `everyone` (false for Mine, true for
  Everyone) and optional `hide_own` (true hides the list's own cards while a section is on). An
  omitted `everyone` means Mine. The board omits a list entry when all its switches
  are off and sends `also_show: null` to remove the map when it is empty.
- `index.html`: `viewport-fit=cover`, theme-color per colour scheme, Apple web-app metas and the
  apple-touch-icon. iOS status bar style is `default`, so content never sits under the clock.
- Layout: the `/* --- phone and installed app (PWA) --- */` block at the end of `app.css` holds the
  phone rules shared by every screen: `100dvh` instead of `100vh`, safe-area insets on the topbar,
  nav, main, toasts and list settings (the task window pads itself), 16 px text fields on touch
  screens (iOS zooms into anything smaller), horizontal scroll-snap on `.kanban`, 85vw columns
  (`.column.collapsed` excluded), dropdowns and ⋯ menus as bottom sheets, 40 px tap targets. Its
  selectors are one notch more specific than the base rules, because other stylesheets can load
  after `app.css`. Put new phone tweaks there rather than in component styles.
- **Touch drag** (`lib/touchdrag.ts`, installed once in `main.ts`): browsers start an HTML drag only
  from a mouse, so a long press (350 ms, 8 px slop) on any `draggable="true"` element dispatches the
  same `dragstart`/`dragenter`/`dragover`/`dragleave`/`drop`/`dragend` events (a `DragEvent` with a
  stand-in `dataTransfer`) to whatever is under the finger. Every mouse drop target (board columns,
  list and table groups, favorites bar, nav lists, docs tree) works by
  finger with no per-component code. A clone follows the finger (`.touch-ghost`), the original gets
  `.touch-lifted`, `html.touch-dragging` turns off the board's scroll-snap; `autoScroll` scrolls the
  nearest scroller near an edge (falling back to the boxes the drag started in when the finger is
  past them). A touch keeps going to the element it began on, so when a redraw takes that part of the
  card off the page its events are heard on the element itself (`onStray`). Hold and let go without moving dispatches `contextmenu` (the card menu). While a
  finger is down on a draggable, trusted `contextmenu`, `dragstart` (iOS/Android native drag) and
  `selectstart` are cancelled, and the element's `draggable` is set to `false` (class
  `.touch-pressed` keeps selection off) until the finger lifts: iOS 15+ and Android start their own
  drag from a long press on a draggable, which claims the touch and sends `touchcancel`, so
  cancelling its `dragstart` alone comes too late. `haptic()` vibrates on Android and flips a hidden
  `<input switch>` for iOS 18's haptic. E2E: `e2e/touch.spec.ts` drives real touch through CDP
  `Input.dispatchTouchEvent` (note: opening a CDP session resets `context.setOffline`).
- **A button that must not start a drag** inside a draggable card (the copy-ID chip, `.card-copy`):
  make it `draggable="true"` itself with a `dragstart` that calls `preventDefault()` and
  `stopPropagation()` (a mouse drag starts from the nearest draggable, so this cancels it before the
  card sees it), and give it `data-no-drag` so `touchdrag.ts` skips it for a finger. Its click calls
  `stopPropagation()` so the card does not open. `lib/clipboard.ts` `copyText()` falls back to
  `execCommand` where `navigator.clipboard` is missing (plain-http LAN pages).
- **Manual order** (`lib/slots.ts`): when a view's first sort key is manual ascending
  (`views.isManual`), a card or row dropped between two others lands there: one PATCH of `position`
  (midpoint of the gap, or a STEP=1024 past an end), or, when there is no integer gap, one renumber
  of the group through `/batch` (`board.reposition`). BoardView and ListLayout track the dragged id
  from the bubbling `dragstart` (dragover can't read drag data) and show `.slot-before` /
  `.slot-end`.
- **Drops on the board** (`BoardView.svelte`): Board columns are only as tall as their cards
  (`align-self: flex-start`), so `.kanban` itself handles `dragover`/`drop` outside any column and
  hands them to the column above the pointer (`columnBelow`); otherwise a card let go below a
  short column would be silently ignored. A group with `drop: null` still accepts the drag (grey
  `.nodrop.over` outline) and the drop flashes `views.refusal(g)` (the group's `refuse` text) unless
  it is the column the card came from. Tag groups drop `{kind:'tag'}` (swap the source column's tag,
  known from `dragFrom` on the board and the `application/x-slate-group` drag data,
  `views.GROUP_TYPE`/`markSourceGroup`, in List and Table) and section groups `{kind:'section'}`
  (move into its only list, else a note). `e2e/drag.spec.ts` drags with real mouse moves and by
  finger. Checklist entries reorder the same way (PATCH per write).
- **Subtask lines** (`SubtaskLinks.svelte`, `web/src/subtasks.css`): with `show_subtasks` on,
  BoardView adds `.linked` (position: relative) and one 1×1 overflow-visible SVG drawn over the
  cards (pointer-events none). It measures `.cards > .card[data-item]`, and for a card not built yet
  the `data-rest` element holding its place (at least one end is a built card), on the next animation frame
  after a scroll (capture listener, columns scroll on their own), a resize (ResizeObserver on the
  board and each linked card) or a DOM change (MutationObserver, ignoring changes inside the SVG so
  redraws do not loop). Same column: an elbow down the 14px subtask indent; other column: a
  horizontal S-curve. Ends scrolled out of their column are pinned to its edge and dashed. Hidden
  while dragging. The "Subtask of …" label is in `Card.svelte` (`.card-parent`), so it shows
  wherever a subtask card renders. Gotcha: board columns are flex items, whose default `min-width:
  auto` is their widest unbreakable content, so a nowrap line (the label) would stretch its
  column. `.cu-board .column` and the subtask card set `min-width: 0` so the label ellipsizes
  instead; `subtask-links.spec.ts` checks every column keeps the same width.
- **Swipe rows** (`lib/swipe.ts`, `use:swipe`): My Work rows and List-layout rows; right =
  `toggleComplete` (Reopen on a finished row), left = `board.snooze` (tomorrow, keeping the time
  of day, with Undo; not offered on a finished row, and a card already due tomorrow just says so). Board cards don't swipe: the phone
  board scrolls sideways. The strip under the row is a `.swipe-under` element inserted before the
  row while swiping.
- **Keyboard** (`lib/viewport.ts`): `--kb` on `<html>` is the on-screen keyboard height from
  `visualViewport` (0 under 80 px), `html.keyboard-open` while it is up; `.shell` and the task
  window size to `100dvh - var(--kb)`, so composers stay above the keys.
- **Pull to refresh** (`PullToRefresh.svelte`): a vertical pull at scrollTop 0 inside `.main` (not
  in the task window, sheets or fields) calls `board.refresh()` (`start()` again behind the stream)
  and fires `slate:refresh` on window.
- **Offline**: `api()` turns a failed fetch into `ApiError(0, …)` with a plain message (offline vs
  weak connection, read vs write); `board.online` follows the browser's events and App shows "You're
  offline" instead of "Reconnecting". Writes are not queued while offline (they fail with that
  message).
- **Sheets**: under 760 px dropdowns and ⋯ menus are bottom sheets that dim the page (a 100vmax
  box-shadow) and slide up.
- Service workers (and so the installed app) require a real HTTPS certificate: serve Slate at an
  address such as `https://slate.example.com` through a TLS proxy (Tailscale Serve, Caddy, nginx).
  A private-network-only address means the phone must be on that network. On iOS the
  installed app has its own storage, separate from Safari, so it asks for the token once more.
- **Share target:** `manifest.webmanifest` declares `share_target`
  (`action: "/"`, GET, params `title`, `text`, `url`), so the installed app appears in the phone's
  share sheet and is launched at `/?title=…&text=…&url=…`; an in-app link can use `#/share?…` the
  same way. `lib/share.ts` is pure: `shareParamsFrom(search, hash)` finds the params, `shareDraft`
  turns them into `{line, body}` (title from `title`, else the first line of `text`; the URL from
  `url`, else the first http(s) link in the text, goes first in the body with the remaining text
  under it; a link shared on its own becomes `Read host/path`, or `Watch …` for video hosts;
  `#`/`@`/`~`/`!` words in a shared title are backslash-escaped so quick add keeps them literal) and
  `takeShare()` reads the address, strips the params with `history.replaceState` (as the invite
  route does with its secret) and lands on the current list or section, else `#/everything`, whose
  picker defaults to the last-used list. `App.readHash` puts the draft in `lib/share.svelte.ts`;
  `QuickAddBar` takes `line` into the box once (focused) and sends `body` as `body_md` in the one
  `POST /items` (a chip shows it; "drop the note" discards it). The share sheet
  reads the manifest at install time, so an already-installed app must be reinstalled (or updated,
  which Android does on its own after a while) before Slate shows up in the sheet; iOS Safari does
  not support `share_target` at all, so there the route is reachable only as a link. Tests:
  `lib/share.test.ts`, the share flow in `e2e/mobile.spec.ts`.
- Tests: `web/e2e/mobile.spec.ts` (manifest and icons served, worker registers and serves the shell
  offline, worker never answers `/api/`, no sideways scroll at 390 px, 16 px inputs, sheets on
  screen, task window without sideways overflow).
