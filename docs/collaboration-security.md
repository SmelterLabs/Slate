# Collaboration security: digest snapshots and DOCX extraction

## Current-access digest contract

`account.digest` is account-subject history containing nested task snapshots; ownership of
that account event is not authorization for its nested tasks. Scheduler digest generation
computes recipient access before reading Today/assigned tasks. Retained assignments
cannot recover revoked project access. Scoped request sessions keep their token
restrictions.

For restricted readers, `access.digest_snapshot` checks every snapshot ID against the
current Item/list mapping with explicit SQL (not an identity-map lookup). Missing, deleted,
moved-out-of-scope and unauthorized references are excluded. It returns only the known
snapshot fields and recomputes each group's count from its retained, deduplicated entries.
Historical digests store at most ten snapshots per group, so these safe counts are counts of
retained snapshot entries, **not reconstructed full historical totals**. An authorized partial
digest remains useful; an empty pending push is canceled. Privileged unrestricted readers
see the original history.

Projection is read-only: stored events and actors are never edited and no event is written.
The shared serializer covers Inbox, check-in and REST/SSE replay; Audit JSON/CSV uses the
same snapshot helper. Live SSE projects a new recipient-specific dictionary, never mutating
the bus payload. Push reprojects on delivery/retry after fresh recipient authorization.
Export contains documents
and tasks, not digest events; its current-access gate is checked with the other surfaces in
`tests/test_collaboration_security_final.py`.

The other account-subject notification/bookkeeping events
(`inbox.read/cleared`, `channel.read`, account preferences) carry cursors, IDs or preferences
rather than nested task-title/count snapshots; push receipts are bookkeeping rows
(`push_deliveries`, no event), holding only ids and retry state.
Task reminders are item-scoped and have their own exact-read contract. Shared-chat
task-reference push rendering checks the referenced task independently.
This is not a general redactor for user-written text, and notifications already delivered
cannot be recalled.

## Extraction cap

One setting bounds every parser that reads inside an upload: `SLATE_DOC_EXTRACT_MAX_BYTES`
(`settings.doc_extract_max_bytes`, default 64 MiB), counted in **inflated** bytes: a DOCX or
XLSX part after unzipping, a PDF's content streams after FlateDecode. A small workspace uploads few
spreadsheets and PDFs and should meet no friction when it does, so the cap never blocks an upload:
over it, the original is stored and viewable (the board renders xlsx/docx/pdf client-side) and
the revision is simply not indexed (`has_text` false, the same contract as an unreadable
file). Revisions say so (`has_text`, "not searchable" in the history panel) and compare
answers `kind: none` with a `message` naming the unindexed revision instead of parsing.

**The parsers run in a process of their own** (`slate/extract.py`, started by
`doc_files.extract`): checks made beforehand bound the ways a hostile file is known to cost
hours or gigabytes, and the process bounds the rest. It is ended after `READ_SECONDS` (40 s);
on Linux it may map at most `MEMORY_BYTES` (1 GiB) and use `CPU_SECONDS` (30); at most
`READERS` (2) run at once, and an upload that waits over `READ_WAIT_SECONDS` for its turn is
a 503 to try again. The child gets the file on stdin and none of Slate's environment, so it
holds no secret. A child that dies or is ended leaves the file unindexed. The caller's right to
store the file is checked before it is read, and an atomic batch, which holds the write lock,
refuses the ops that read one.

- **XLSX** (`_check_archive`, before `openpyxl.load_workbook`, which loads
  `xl/sharedStrings.xml` whole even read-only; the row/column limits apply only after that): only
  stored and deflated members are read (Python inflates the other methods without a limit); every
  zip member's declared `file_size` and their total must fit the cap; a member over 4 MiB that
  inflates 200x or more from its `compress_size` is a bomb, not a workbook (real OOXML deflates
  10-50x); then each member is inflated in 64 KiB chunks under the same running budget, because
  a central directory can lie. A hand-built 1 MB workbook whose shared strings inflate to
  300 MB (146 s, +1.5 GB RSS when opened) is refused from the headers in milliseconds, under
  4 MB traced. Bytes do not bound the work, so `_count_elements` then walks each part once as a
  stream and refuses a DOCTYPE (found by the parser, whatever the encoding or part name) and a
  row of over `MAX_ROW_CELLS` (16,384) cells, and `_open_workbook` opens the first
  `MAX_TABLE_SHEETS` (64) sheets only, refuses two sheets that name one part (openpyxl parses a
  part once per sheet that names it) and refuses a part it would load whole as a tree with over
  `MAX_TREE_ELEMENTS` (250,000) elements. All of it runs under one `XLSX_SECONDS` (15 s)
  deadline.
- **DOCX** uses a streaming reader; its part limit is the same setting, with the same rules for
  a member, at most `MAX_WORD_ELEMENTS` (2 million) elements and `DOCX_SECONDS` (15 s).
- **CSV/TSV**: a row that runs on past `MAX_ROW_CHARS` (2 million characters) ends the table there.
- **PDF** (`_pdf_text`): before a page is opened, its `/Contents` streams and form XObjects are
  measured with `zlib.decompressobj().decompress(raw, remaining + 1)`, so a stream past the
  budget costs at most the budget to find out; pages past it are not opened, and the `MAX_TEXT`
  character cap still applies. Images and nested forms inside forms are not measured (pypdf's
  text extraction does not inflate images).
- **Compare never parses on read.** Upload stores a CSV/TSV/XLSX's tables as JSON
  (`doc_files.tables_json`) beside the text; `compare` reads only the
  two stored columns. A revision with `tables_json` or `text` NULL (over the cap or unreadable)
  compares as "not indexed"; uploading the file again as a new revision indexes it.
- **Attachments inside the share work for guests** (`access.check_object`): the blob row has
  no `item_id`, so it is checked through its attachment's task instead of hitting the guest
  catch-all; outside the share an upload is still refused (`tests/test_guest_scope.py`).
- **Chat files follow their message** (`chat_files.get_file`): a file is read through the
  caller's read filter on its message, so a guest reads the files of the messages it can read
  and no others (a members-only message's file is a 404), and an unsent upload is its
  uploader's alone (`tests/test_chat_files.py`).
- **Upload bodies are counted, not trusted** (`api/uploads.read_body`): attachments, chat files
  and both doc upload routes stream `request.stream()` with a running count and stop at the cap with a 422,
  so a chunked request (no `Content-Length`) cannot skip the pre-check and be buffered whole; a
  non-numeric length is a 422, not a 500.
- **Every request body is capped** (`api/uploads.BodyLimit`, outermost middleware): 36 MB on the
  routes a file may come through (`/mcp`, `/mcp/stdio`, `/batch`, attachments, files and revisions), which
  fits a 25 MB file sent as base64 JSON; 8 MB on every other route; 64 KB on the OAuth forms. A
  body that sends nothing for 30 s, or takes over 10 minutes, is a 408. Bodies over 64 KB share
  `SLATE_UPLOAD_MAX_CONCURRENT_BYTES` (100 MB) of memory, about half of it for any one account;
  one that finds no room in 20 s is a 503. A body takes room for its whole declared length before
  its first byte is read, so parallel uploads take turns instead of each holding a part and waiting
  for the rest; what comes without a declared length, or beyond it, is counted as it arrives. A body
  that sends nothing for 5 s gives back the room it has not used, so a client that vanished does not
  keep the next upload out. When it sends again it takes room for all the rest if there is some, and
  is otherwise counted as it arrives. An upload its client abandons ends without an error in the
  log. Bodies over 1 MB get room in the order they came; 8 MB is kept for smaller ones, so a page
  save goes through while large files are on their way. A declared `Content-Length` over the cap is a 413
  before any byte is read; a chunked body is refused with 413 the moment it passes the cap, so no
  JSON route buffers an unbounded body. The long text fields have their own limits
  (`api/schemas.py`): a task's body and acceptance 200,000 characters, a comment 50,000, a page
  body 1,000,000, a split 100 children, `content_base64` a 25 MB file's length. The service then
  holds a page body to 500,000 characters (`doc_pages.MAX_BODY`, `docs/docs-and-files.md`).
- **A request with no verified credential** (bootstrap, invitation accept, pairing exchange, or a
  stranger with missing, malformed or revoked credentials) is capped at 64 KB
  (`uploads.MAX_ANONYMOUS_BYTES`) before anything parses it; `BodyLimit` verifies the bearer token
  or `slate_session` cookie lazily (without touching `last_used_at`) only once a declared or
  streamed body exceeds 64 KB.
- **Stored files per account** (attachments, doc files and revisions, chat files, summed by
  `uploaded_by`) are capped at `SLATE_STORAGE_PER_ACCOUNT_BYTES` (default 2 GB, 0 = off) for
  members, guests and agents (`attachments.check_storage`, called by every upload); owners and
  admins are not limited. A member and their personal agents (at most 20) share one allowance.
- **Text written per account** is capped at `SLATE_TEXT_PER_ACCOUNT_PER_DAY` characters (default
  200 million, 0 = off; `attachments.check_written`, called by `apply_change` as it commits):
  history keeps every version, so text fills a disk as files do. Counted in memory, for the same
  accounts as stored files.
- **Served files** (`uploads.file_response`): an inline text file is sent as `text/plain`, so an
  uploaded script never loads as one from Slate's address; `+xml` types and everything else not
  shown inline download as `application/octet-stream`.
- **A served file is sent in pieces** (`uploads.PIECE_BYTES`, 1 MB). Access is checked once, then
  the request's connection goes back to the pool and each piece is a read of its own
  (`db.read_blob`), so a slow client holds a piece or two in memory and no connection or snapshot.
  Each piece finds its row by id, never by a remembered rowid: SQLite gives a deleted row's rowid
  to the next upload. A file deleted while it is being sent ends the connection instead of the
  file. One `Range` is answered with 206 (416 past the end), checked for access like any other
  request; several ranges, or `If-Range` (no answer carries a validator), get the whole file.
  Text is compressed on the way (`doc_files.text_kind`); everything else goes as it is stored.
- **Conditional GETs** answer 304 only to the exact ETag (never `*`), and only with a bearer
  header (the tag is derived from the token), so a made-up token learns nothing.

Tests: `tests/test_collaboration_security_final.py` (xlsx bomb refused before openpyxl, under
4 MB traced; absurd ratio; a small workbook still indexes; PDF budget),
`tests/test_doc_compare.py` (compare reads stored tables with every parser monkeypatched to
fail; the not-indexed message; an over-cap upload succeeds, opens, is unindexed),
`tests/test_file_downloads.py` (pieces, slow readers, `Range`), `tests/test_uploads.py` (chunked
bodies through httpx), `tests/test_body_limits.py` (the app
cap, declared and chunked; 25 MB raw and base64 uploads still pass; the field limits),
`tests/test_doc_extract_limits.py` (the per-format extraction budgets).

## What one caller may use

Slate is one process with one writer, so what one request costs everyone waits for. The rate
limits (`ratelimit.Limiter`) count requests; these bound what a single one may do:

| What | Limit | Where |
| --- | --- | --- |
| Tags or assignees named in one request; statuses of a list | 50 | `api/schemas.py` |
| Checklist entries on a task; checklists | 500; 50 | `service/checklists.py` |
| Reminders on a task, for one account | 20 | `service/reminders.py` |
| A repeating rule's text; `BYSETPOS` entries; how far `upcoming` looks | 500 characters; 10; 10 years | `service/recurrences.py` |
| A saved view's settings; one filter value; views per account | 32,000 characters; 500; 200 | `service/views.py` |
| A template; templates per account | 1 million characters; 200 | `service/templates.py` |
| One duplicate of a page | 500 documents, 200 MB of files | `service/doc_pages.py` |
| Comments by one account on one task or page | 1,000, 5 million characters | `comments.check_share` |
| One change | 20,000 events, 60 million characters | `service/core.py` |
| One batch | 20 s under the write lock; 1 million characters pasted by `$ref` | `batch.py` |
| One page of events or history | its `limit`, or 10 million characters | `db.page_within` |
| Words of a search matched as text | 10 | `db._terms` |
| Live streams; long-polls waiting; automation runs; audit exports, for one account | 30; 50; 2; 1 | `ratelimit.Slots` |
| Webhook sending time for one author's rules | 60 s in 10 minutes | `service/automations.py` |
| Passwords being checked at once, everyone together | 4 | `service/human_auth.py` |
| Opening a connection to the end of the request's headers | 15 s | `wire.py` |
| Requests still open when the server stops, slow downloads included | 10 s | `wire.py` |

A limit refuses with a 422 that says what to do instead, a 429 when the same request works in
a moment. A batch that only reads takes no lock, and each of its ops is charged. Streams and
long-polls read in threads of their own, beside the ones ordinary requests use. The scheduler's
own changes are not limited by size; a rule that copies a long checklist leaves the rest to its
next tick. Tests: `tests/test_write_limits.py`, `tests/test_request_load.py`.

## DOCX resource contract

`extract._docx_text` reads only `word/document.xml`, in 64 KiB chunks, under the
extraction cap above. A custom XML target builds no tree and never rescans descendants.
Text and paragraph separators consume a running `MAX_TEXT` budget **before** StringIO writes;
there is no full-output join followed by truncation. Parsing continues after the output cap
so a malformed tail cannot bypass rejection. Nested paragraphs/text elements and nesting
over 128 elements are rejected; DTD/entity declarations are rejected. Normal paragraph
order, table paragraphs and split runs are retained. Invalid uploads stay unindexed via the
`doc_files.extract` failure contract, without affecting the uploaded original.

The nested-paragraph test in `tests/test_collaboration_security_final.py` uses a
1,000-deep / 10,000-character input and requires rejection with
less than 2 MB traced peak allocation. A valid 1 MB XML stream with a 1,000-character output
budget must remain below 2.5 MB traced peak. Additional probes cover depth, nested text,
paragraph separators, and invalid tails after the text budget is exhausted.

## Test coverage

The tests use synthetic in-memory databases and fake push senders.
