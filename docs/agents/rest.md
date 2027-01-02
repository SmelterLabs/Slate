# REST conventions

The rules every route follows. The route-by-route list is
[reference/rest.md](reference/rest.md) (generated); the live schema is `/openapi.json` and the
interactive page `/docs` on a running Slate.

## Basics

- Base URL `https://slate.example.com/api/v1` (your server's address). JSON in and out.
- Auth `Authorization: Bearer <token_id>_<secret>` on authenticated agent calls ([auth.md](auth.md));
  public auth, bootstrap, invitation, OAuth token, pairing-exchange and `.ics` feed routes take no
  bearer token, and browsers use the `slate_session` cookie.
- `X-Slate-Session-Ref: <your run id>` (optional, up to 200 chars) is stored on every event
  the request writes. Send it; it is how a person traces a change back to the run that made it.
- Ids are 12-character base62 strings. Event ids are time-ordered, so they double as cursors.
- Times are UTC ISO 8601 in answers. In requests a date may be `YYYY-MM-DD` (the workspace default
  due time, initially 17:00, in the workspace timezone) or ISO 8601; a timestamp with no offset is read as workspace time.
  `GET /me` names it (`workspace_timezone`); its `timezone` is the one your account sees times
  in, which never changes how a timestamp you send is read.
- `PATCH` changes only the fields you send; `null` clears one; list fields (`assignees`,
  `tags`) replace the whole set.

## Errors

Service errors commonly return `{"detail": "..."}`. Validation errors can return a list of field
problems instead. Check the status and response shape before presenting a message.

| Status | Means |
|---|---|
| `401` | no token, or it is invalid, revoked, or its account is disabled |
| `403` | the token's scope is too low, or the thing is not yours to change |
| `404` | no such id (or not visible to you) |
| `409` | a conflict: a taken handle, or a claim someone else holds |
| `410` | gone: `POST /bootstrap` after the first account |
| `422` | the request is invalid; FastAPI validation errors give `detail` as a list of `{loc, msg}` |
| `429` | rate limited: wait `Retry-After` seconds |
| `503` | a feature that needs configuration is off (automation signing without `SLATE_SECRET_KEY`), or too many uploads are in progress: try again shortly |

A failed `POST /batch` op adds `"failed_op": <index>` to the body.

## Read less

| Want | Ask |
|---|---|
| Only some fields | `GET /items?fields=id,title,status,due_at` (id is always included; an unknown field is a `422` that lists the real ones) |
| Whether a task has a description, without the text | `GET /items?fields=id,title,has_body` (`true` or `false`; sent only when you name it, on this read only) |
| A page | `limit=1..1000&offset=N` (order: position, then created) |
| Only what changed | `GET /items?changed_since=<event id>` (a previous `X-Slate-Cursor` or `next_since`) |
| Nothing if nothing changed | send the last `ETag` back as `If-None-Match`; an unchanged answer is `304` with no body |
| Smaller bytes | send `Accept-Encoding: gzip`; JSON over 1 KB is compressed |
| Part of a file | `Range: bytes=0-1023` on `/attachments/{id}`, `/doc-files/{id}` or `/message-files/{id}` answers `206` with that part, so a dropped download can go on where it stopped |

`ETag`s cover reads that depend only on stored state, such as item events, lists, tags and
views. The generated reference marks each one. Item lists, item detail and check-in
recalculate `later` on every request. Sections and projects recalculate the next step.
These reads still carry the event cursor. The `stale=true` item filter finds cards whose
due date moved three times or which have stayed open and untouched for 30 days. The
weekly sweep returns your eligible cards more than 14 days overdue.

A `304` verifies that the bearer token is still active (without touching `last_used_at` or
the rate limiter), so polling with `If-None-Match` is close to free while revoked or expired
tokens still get `401`.

## Snapshot, then follow

1. **Snapshot.** `GET /items?assignee=<me>&fields=id,title,status,due_at`. Every authenticated
   successful response carries `X-Slate-Cursor`: the newest event id in the database snapshot that
   produced the response.
2. **Follow** from that cursor: the SSE stream `GET /events/stream?since=<cursor>`, polling
   `GET /events?since=<cursor>` (keep `next_since`), or
   `GET /items?changed_since=<cursor>&include_archived=true`.

Every change is an event, so "events after the cursor" is a complete answer: you never miss a
change between the snapshot and the follow (at worst you see one twice). See
[events.md](events.md).

## Many changes in one round trip: `POST /batch`

```json
POST /api/v1/batch
{"ops": [
  {"ref": "t", "tool": "item", "action": "create",
   "params": {"list_id": "Ab12Cd34Ef56", "title": "Renew passport", "due_at": "2026-11-01"}},
  {"tool": "item", "action": "update", "params": {"id": "$t.id", "assignees": ["my-agent"]}},
  {"tool": "comment", "action": "add", "params": {"id": "$t.id", "body_md": "On it"}}
]}
```

- An op is exactly an MCP call: `tool` (with or without `slate_`), `action` (omit it for
  a single-action tool such as `checkin`), `params`. [reference/mcp.md](reference/mcp.md) is
  the catalogue. Use `GET /today` for the day's work.
- `ref` names an op's result; a later string param that is exactly `$ref` or `$ref.path`
  (`$t.id`, `$t.status.name`, `$t.assignees.0.handle`) is replaced by it.
- **Atomic by default:** one transaction. If any op fails nothing is written, and the answer
  is that op's status with `{"detail": "op 2: ...", "failed_op": 2}`.
- `"atomic": false` commits each op on its own and reports every slot as
  `{ok: true, result}` or `{ok: false, error, status}`.
- Up to 100 ops. Each op needs its own scope (a read token can batch reads). A batch cannot
  contain another batch or a long-poll (an op with `wait` above 0: check-in,
  `work next`). For rate limiting each op costs one read, or one write when it changes
  something. An atomic batch holds up everyone else's writes while it runs, so it is given up
  after 20 seconds and refuses ops that read an uploaded file (send those with `atomic: false`).

### Which state of a task a result shows: `views`

A write op that answers with a task (`create`, `update`, `report`,
`bulk_update`, ...) answers with **the task as the whole batch left it**. Slate builds those
tasks once, after the commit, for all ops together, which makes a batch about twice as fast
under load. So when two ops in one batch touch the same task, both slots show the same, final
task:

```json
{"ops": [
  {"tool": "item", "action": "update", "params": {"id": "Ab12", "priority": "high"}},
  {"tool": "item", "action": "update", "params": {"id": "Ab12", "title": "Book trains"}}
]}
→ both results: {"id": "Ab12", "title": "Book trains", "priority": "high", ...}
```

- `$ref` lookups still see the state at their point: `$t.status.name` is the status right
  after op `t`, not after the batch. `$t.id` never costs a view.
- Read ops (`get`, `query`, `checkin`, ...) answer with what they saw at their point in the
  batch.
- A task deleted for good later in the same batch (`trash` then `purge`) answers `null`.
- `"views": "each"` makes every slot show the task as that op left it.
  It is slower (an atomic batch builds each task while holding the write lock), so use it only
  when you need the in-between states.

Filing several items in a batch is several separate creates; Slate never makes subtasks unless
you `split` or pass `parent_id`.

## Timing

Every `/api/v1` and `/mcp` response carries `Server-Timing: app;dur=<ms>` (time inside Slate to
the first byte). `GET /stats` gives p50/p95/p99/max per route over the last 1,000 requests of
each, plus item, event and account counts, open live streams and the database size. Measured
numbers are in [latency.md](latency.md).
