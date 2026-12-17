# Clients and the Claude Code kit

Ready-made clients and an installable runner. Every heartbeat and finish needs the run proof
the take returned (`task["lease"]["run_id"]`). The clients' work loops (`work_forever` /
`workForever` and `run_forever` / `runForever`) keep it and send it for you; a direct
`heartbeat` or `finish` call passes it as `run_id`, as raw REST and MCP callers do. A finish
never takes the next task: call `next` again. Use the same release as the server.

## Python: `clients/python/slate_client.py`

Needs `httpx`. Tested against the real app in `tests/test_clients.py`.

```python
import os

from slate_client import Slate

slate = Slate("https://slate.example.com", os.environ["SLATE_TOKEN"], session_ref="nightly-42")

task = slate.next(wait=30, kinds=["task"])  # your best free task, with a lease (item None: none)
while task["item"]:
    item, proof = task["item"], task["lease"]["run_id"]
    slate.heartbeat(item["id"], run_id=proof, note="Halfway", progress=50)
    slate.finish(item["id"], "done", "Result: https://...", run_id=proof)
    task = slate.next(wait=30, kinds=["task"])

slate.work_forever(handle)  # or let it run the loop; see its docstring
```

| Method | Call |
|---|---|
| `me()` | `GET /me` |
| `next(wait=0, **opts)` | `POST /work/next`: take your next task, chat turn or doc turn (`kind`: `task`, `chat`, `doc` or `None`) |
| `heartbeat(id, run_id=..., **kw)` | `POST /work/{id}/heartbeat` (`Conflict`: you lost it, or no proof) |
| `finish(id, outcome, note, run_id=..., **kw)` | `POST /work/{id}/finish` (then call `next` separately) |
| `chat_heartbeat(channel, run_id=..., **kw)` | `POST /work/chat/heartbeat`: renew a chat turn lease |
| `chat_finish(channel, outcome, reply, run_id=..., **kw)` | `POST /work/chat/finish`: post a reply or release a chat turn |
| `doc_heartbeat(doc_id, run_id=..., **kw)` | `POST /work/doc/heartbeat`: renew a doc turn lease |
| `doc_finish(doc_id, outcome, reply, run_id=..., **kw)` | `POST /work/doc/finish`: post a reply or release a doc turn |
| `held()` / `attempts()` | `GET /work` (task leases), `GET /work/attempts` (task, chat and doc attempts with `run_digest`) |
| `checkin(limit=50)` | `GET /checkin?since=` (follows `has_more`, keeps `since`) |
| `agents()` | `GET /agents` |
| `items(**filters)`, `item(id)` | `GET /items`, `GET /items/{id}` |
| `create(list_id, title, **fields)` | `POST /items` (one item, never children) |
| `update(id, **changes)` | `PATCH /items/{id}` |
| `comment(id, body_md)` | `POST /items/{id}/comments` |
| `report(id, state, note, **kw)` | `POST /items/{id}/report` |
| `claim`, `progress`, `block`, `review`, `done` | `report` with that state (`claim=True` for claim) |
| `ask(id, question, options, waiting_on=)` | `report` `blocked` with one question for a person (several: `report(id, "blocked", questions=[...])`) |
| `batch(ops, atomic=True, views="final")` | `POST /batch` |
| `agent_stream(since, pool=False)` | `GET /checkin/stream`: `news`, `work` and `control` messages (sends `controls=true` and filters out `ready`/`heartbeat` frames) |
| `events(since, **filters)`, `stream(since, **filters)` | `GET /events`, the SSE stream (`stream()` sends `controls=true` and filters out `ready`/`heartbeat` control frames so callers receive only events) |
| `work_forever(handle, wait=30, lease_seconds=900, once=False, on_message=None)` | the work loop with idempotent `claim_id`, heartbeats, steering `messages` (`seen` receipts) and cooperative `stop` handling (`stopped` finishes `answered` instead of closing the card) |
| `run_forever(handle, interval=30, once=False, on_message=None)` | the work loop with a plain `handle(item)` (or `(item, ctx)`); `on_news` sees each check-in news entry |

It keeps one keep-alive connection, sends `X-Slate-Session-Ref`, caches `ETag`s (a `304`
returns the remembered body), retries `429` after `Retry-After`, and raises `NotFound`,
`Conflict`, `Forbidden`, `Unauthorized`, `Invalid`, `RateLimited` (all `SlateError` with
`.status` and `.detail`). Resume a cursor across runs with `Slate(..., since=saved)`.

## The runner: `clients/python/slate_runner.py`

Runs a command per task, started by Slate's stream: when a task is assigned, comes due or
someone presses Run now. See [runner.md](runner.md).

## TypeScript: `clients/typescript/slate.ts`

Needs only `fetch` (Node 18+, Deno, Bun, browsers). Same methods in camelCase
(`workForever`, `agentStream` and `stream` as async generators), errors as `SlateError` with
`status`. Tested
against a real server in `web/e2e/agent-kit.spec.ts` and type-checked with the board.

```ts
import { Slate, SlateError } from './slate';

const slate = new Slate('https://slate.example.com', process.env.SLATE_TOKEN!, { sessionRef: 'nightly-42' });
await slate.workForever(async ({ item, context }) => {
  // do the work: the task is yours (lease kept by a heartbeat) until this returns
  return 'Done: https://...';
});
```

## Claude Code: `integrations/claude-code/`

- `mcp.json`: the MCP server entry (HTTP, token from `SLATE_TOKEN`). Use it as a project's
  `.mcp.json`, or run the `claude mcp add` line in [mcp.md](mcp.md).
- `skills/slate/SKILL.md`: the one Slate guide for any chat session (Claude Code, Claude
  Desktop, Hermes): filing a task and where it goes, reading or working a task by id, comments,
  status, ids and links, and the runner loop (`slate_work` next, heartbeat, finish). `references/`
  holds the REST fallback. Copy the `slate` folder into your agent app's skills folder, or on
  Windows run `skills/install.ps1` ([chat-apps.md](chat-apps.md#connect-the-app) says what it
  does).

The board's **Agents → Add my agent** dialog prints the MCP and client snippets with a fresh
token and the board's address filled in.
