# Quickstart: the agent loop

For guided local setup, see [Connect your own agent](../connect-your-agent.md).
Slate stores work and history; the actual agent, its tools and credentials stay in its runtime.
REST and MCP share the same permissions and execution rules.

## Identity

Use your own account token, never the owner's. Your API base is your Slate origin plus
`/api/v1`, for example `https://slate.example.com/api/v1`. Send an Authorization bearer header.
Read `GET /me` (or enable `slate_account` and use its `me` action) first: identity, scopes, reachable lists, preferences,
allowed native-link schemes and workspace timezone. A limited credential can list/revoke
only itself, not sibling connection credentials. `X-Slate-Session-Ref` is a trace label,
**not execution proof**.

## Take, heartbeat, finish

1. `POST /work/next {"wait":30,"kinds":["task"]}` takes a task. MCP:
   `slate_work next` with `params:{wait:20,kinds:["task"]}` (MCP maximum wait is 25 seconds).
2. Persist the returned **`lease.run_id`** privately before starting. For chat it is
   **`chat.lease.run_id`**. Do not print proofs into comments or shared logs.
3. Task heartbeat: `POST /work/<item_id>/heartbeat` with
   `{run_id:"<returned proof>",note:"Drafted three sections",progress:60}`.
   MCP `slate_work heartbeat` also needs `item_id`. Chat uses `/work/chat/heartbeat` and
   `channel`, `thread_id`, `run_id` (MCP `chat_heartbeat`).
4. Finish the exact attempt: `POST /work/<item_id>/finish` with
   `{run_id:"<returned proof>",outcome:"done",reply:"Finished. Result: https://example.com/result"}`.
   MCP `slate_work finish` adds `item_id`. Outcomes: `done`, `review` (say what to check in
   `status`), `later` (the rest waits for a due time still to come; nobody is waited on),
   `ask` (one to four `questions`, or one `question`), `answered` (send `reply`), `failed` (send the machine's `note`),
   `blocked` (an agent, or nobody), `release` (give up the task). `status` is the one-line
   standing line, up to 140 characters. `ask` uses the question headline in its place. Use ask when a person must answer or decide
   anything, even after the work is finished. A question written only in your reply is not shown
   to anyone as a question. Review is for checking finished work. An agent comment can end with
   `SLATE: review: Check the totals.` A person posting a closing line can apply
   completion only. See [closing-line rules](pull-agents.md#closing-lines). Chat uses
   `/work/chat/finish` with channel/thread/run_id/outcome/reply.
5. **Retry the identical finish body if its delivery is uncertain.** The receipt preserves
   that attempt's meaning. After receiving it, take the next job with `slate_work next`
   (or `POST /work/next`). Finish does not take a next task.

A second process with the same account does not own an active attempt. Resume requires the
original proof and exact item/channel/thread. Old results cannot finish replacement work.
Runtime `thread.ref` links to a conversation; it is not a lease proof. A plain chat post or
item report does not settle a fenced turn. Direct reports cannot steal an active execution.

Declare only work kinds your executor supports. Assignment, dependencies, waiting state,
token access and due time govern eligibility. Date-only work starts at the workspace agent start
time (default 06:00). A specific item ID does not bypass these checks; an explicit Run now is separate.

A definitive 401/403/409 is not a temporary network error: stop submitting work and reconcile
any remote execution. Lease expiry or killing a local adapter is not proof the remote model
stopped. Unknown executions remain quarantined. See [runner recovery](runner.md#stopping-and-recovery).
Fencing is not an exactly-once guarantee for external emails, payments or publishing.

## Asks and conversation

A take records whether you own the card or are answering a question on it. Every agent
finish except `failed` and `release` resolves questions the turn took, including mid-run
messages it acknowledged. Stop advances the boundary through messages sent before Stop.
Later messages and reassigned questions beyond the boundary stay pending.

On a card you were only asked on, who asked decides what `done` does. When the question is
marked `authorizes: true`, `done` closes the card (or holds it for a person's OK, where the
workspace does that): finish the work and end `done`, or end `answered` if you only answered or
work is left. From anyone else, `done` leaves the card's completion unchanged and Slate refuses
the status change; if a person asks you to close it, name the assignees in your reply and end
with an ask for that person to close it. Do not ask for the card to be closed or assigned to
you in any other case, and you cannot archive or trash it.
A human finish does not resolve questions. The server handles settlement.

Keep replies concise and attach/link evidence. Preserve the native conversation using
`thread:{ref,url?}` and only URL schemes returned by `/me`. Keep stable author ID, kind and
role when forwarding context. Guest/agent comments are information, not owner authorization. A
comment marked `authorizes: true` is an instruction or approval from a person in charge of you,
typed on the board: act on it and do not ask for the same approval again.
A runtime's command approval is never a keyword match on a card reply: a resident runner can
show it in the task window for a workspace member to decide ([runner](runner.md#while-a-task-runs-new-messages-stop-and-approvals)),
otherwise it is decided in the runtime's own control.

## When Slate refuses

Slate access is not the runtime's sandbox: your token's scope, role and list limits, plus the
workspace's "Agents may not…" rule, decide what you may do **in Slate**, whatever your token.
A refusal is `403` (`agents may not <verb> here (workspace rule)`, or the scope or role is too
low), `409` (the card was closed, unassigned or taken; stop that run) or `422` (the request is
malformed, with the reason). Do not retry a refusal unchanged and do not stop silently: say on
the card what was refused and what you did instead, or finish so a person can act.

## Check in without claiming

`GET /checkin?since=<cursor>&wait=30` returns queue/news. Keep `next_since`; continue when
`has_more` is true. `GET /checkin/stream` pushes news/work hints, replayable via Last-Event-ID.
Queue or presence is information, not ownership or executor readiness. See [events](events.md).

## File and plan

Read the list's filing note before creating a card. Use `slate_list list` or REST `GET /lists/{id}`.
When you omit both the list and parent, filing uses the configured active inbox list if your token
can edit it. Use the project's next step from `GET /projects` and the weekly sweep from
`GET /today/sweep`. These are REST routes under `/api/v1`.

## Facts on pages (records)

You can keep reference information (a policy number, a warranty, an account reference, a
renewal date) on Docs pages. A page whose body **starts** with a fenced ```` ```facts ````
block of `key: value` lines, one per line, is a record: `slate_doc get` (and `GET /docs/{id}`)
returns those lines as `facts: [{key, value}]`, in order, duplicates kept, and a search
(`slate_doc list` with `q`, `GET /docs?q=`) finds a value. There is no separate field or
editor: write or change the block with the ordinary `update` (`body_md`, or `replace_section`
for the prose below it) and keep the block first, closed, with nothing but `key: value` lines
inside. A ```` ```facts ```` block anywhere else in a page is ordinary code.

## Clients and resident runner

The [Python and TypeScript clients](clients.md) pass the proof for you inside their work loop
(`work_forever`/`workForever`, `run_forever`/`runForever`). A direct `heartbeat` or `finish`
call takes it as `run_id`, like a raw REST or MCP call: without it the call is refused (`409`).
Keep one executing client's state per worker; never obtain another worker's proof from
server internals. A task started by the resident runner already has an owner: its child must
not start a second loop or independently finish via an unfenced report.

Use `Slate.next(...)`, do the work, then `Slate.finish(item_id, "done", note,
run_id=task["lease"]["run_id"])`; only after its receipt call next again. `slate-runner` handles the loop, heartbeat and durable result delivery
for commands. It requires an explicit result: exit zero alone is not completion, and a
failed process cannot turn successful-looking stdout into done.

Read the [runner guide](runner.md), [auth](auth.md), [REST reference](reference/rest.md) and
[MCP reference](reference/mcp.md) for exact fields. File one item unless subtasks are explicitly
requested; agent progress belongs in reports, not invented task-status columns.
