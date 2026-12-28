# Trash, the Archive page, export, backup and duplicates

Where work goes when it leaves the board, and how data leaves Slate.

## Trash, Archive page, export and backup

- **Trash** (`service/trash.py`, column `items.trashed_at`). `trash_item`
  stamps the item and its subtasks (`trashed_at`, and `archived_at` when not archived already), one
  `item.trashed` each. `restore_item` brings back the item and the subtasks trashed in the same
  instant; a subtask with a trashed parent is refused (restore the parent). Restoring clears
  `trashed_at`, and clears `archived_at` only where the trash set it (its value equals
  `trashed_at`), so an item that was archived before it was trashed returns to the archive, not
  the board. `purge_item` (trashed
  only) deletes the item and its subtasks with `item.purged` (comments, checklists, files and links
  cascade; events stay), deepest level first with a flush per level (`items.parent_id` has no
  ORM relationship, so one flush would delete in id order and break the foreign key).
  `empty_trash` (admins) purges everything in batches. The scheduler hook `purge_expired` purges
  items trashed more than `settings.trash_days` (`SLATE_TRASH_DAYS`, default 30; 0 keeps them
  until emptied) ago, as the `slate` system agent, one change per top item so one failing tree
  cannot hold back the rest. Archive and unarchive (one item or bulk `archive`) reach every
  subtask at any depth (`items._set_archived`). `unarchive_item` and bulk `archive: false`
  refuse trashed items. Bulk `trash: true|false` (sent alone in `POST /items/bulk`)
  calls `trash_items` / `restore_items`: one change for the whole set, all at one instant, so the
  board's multi-select Delete is one call and its Undo is one restore call (`board.trashMany`). Item
  views carry `trashed_at` and `purge_at`.
- **Query filters** on `GET /items` (and `slate_item list`): `archived=true|false` (true = archived,
  not trashed), `trashed=true` (only the trash; trashed items are excluded everywhere else,
  `include_archived` included), `closed=true|false` (status kind done/cancelled vs open/active),
  `order=position|completed|archived|trashed|updated|created` (anything but position is newest
  first, nulls last). Reading one item by id still works when it is trashed (the task window shows a
  Restore banner).
- **REST**: `POST /items/{id}/trash` and `POST /items/{id}/restore` (item), `POST /items/{id}/purge` (204), `POST
  /trash/empty` (admin, `{purged}`), `GET
  /export?format=json|csv&list_id=|section_id=&include_archived=` (attachment; CSV has a BOM for
  Excel, and a text cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets a
  leading `'` so a spreadsheet shows it as text instead of running it, as does one after a `;`, tab
  or line break inside a cell, where a spreadsheet may split it), `GET /admin/backup`
  (the owner, as a person: it holds every account's private data; SQLite online backup into a temp folder, removed after the response, or at once when
  the copy fails). **MCP**: `slate_item` `trash|restore|purge`; `slate_export` `json` (JSON only, because
  the stdio binding parses every REST answer as JSON) and `empty_trash` (admin).
- **Export** (`service/export.py`): JSON is `{format: "slate-export", version: 1, exported_at,
  scope, accounts, sections, lists (with statuses), tags, items (the API item shape), comments,
  checklists, checklist_items, links, docs, messages, message_reactions}`; chat follows the scope (a
  list's channel; a section's channel and its lists' channels; every channel, General too, for
  everything), replies are messages with `parent_id`, read cursors are left out; never token hashes
  or secrets. CSV is one row per task (`CSV_COLUMNS`), names instead of ids. The JSON contains current document data and file revision metadata, not file bytes,
  every historical revision, or a restorable database. Exports omit trashed tasks. The SQLite
  backup includes file bytes and private data and requires a person with the owner role and an
  unrestricted admin token. Preserve the server secret key separately.
- **Board**: `ArchivePage.svelte` at `#/archive` (`?tab=archived|lists|trash`): Done
  (`closed=true&archived=false&order=completed`), Put away, Lists and sections (the
  archived ones), Trash (Restore, Delete forever with a confirm, admin Empty trash,
  days left). Header: Export JSON/CSV and owner Backup, downloaded through a blob because they need
  the token (`lib/archive.ts`). A tab reads its whole list with `fields=` cut to what a row shows
  (`FIELDS`), and reads it again (250 ms debounce) only on an event that can add, remove, reorder or
  reword one of its rows (`changesRows`): a comment, a report or a priority change asks for nothing.
  It draws 100 rows and **Show more** adds 300 (`lib/rowgroups.svelte.ts`); the filter searches
  every row, and a row finds its parent's title through one map. A field a row starts to show goes in
  `FIELDS`. "Move to trash" is in
  the task window ⋯, the card menu and the palette, with Undo (restore) in the toast; list and
  section ⋯ menus export that scope. The reducer treats `item.trashed`/`item.restored` like archive
  (sets `trashed_at` and `archived_at`; restore of an unknown item refetches) and `item.purged` like
  delete. The inbox counts `item.trashed` as "archived".

## Duplicates

- **Link kind** `duplicates` (`LinkKind`, a non-native enum held by a CHECK on
  `item_links`). From an item's side
  the kinds are `duplicate_of` and `duplicated_by`; item views and `GET /items/{id}/links` carry
  both lists (`links.LINK_KEYS` is the one list of link fields). Duplicate links never block.
- **Board**: cards and table rows of an open duplicate show a *Duplicate* badge (always on, not a
  card field). The Dependencies panel lists *Duplicate of* and *Duplicates* and offers *Duplicate
  of* as a link kind. History phrases for the duplicate link kinds are in `lib/history.ts`.
