# Hermes adapters

Optional `--exec` commands for the generic Slate runner (`docs/agents/runner.md`). The server
knows nothing about Hermes. Deleting `integrations/` does not break `tests/`.

## Capability contract

These commands print one JSON capability declaration and exit without reading stdin,
credentials or profile settings, contacting either service, or starting an agent:

```sh
python integrations/hermes/run_task.py --capabilities
python integrations/hermes/run_task_cli.py --capabilities
```

| Adapter | `work_kinds` | `resume` | `approvals` | `remote_stop` | `on_close` | `settle` |
|---|---|---|---|---|---|---|
| `hermes-gateway` | `task`, `chat`, `doc` | `session` | `inline-and-native` | `true` (card turns) | `true` | `true` |
| `hermes-cli` | `task` | `fresh-process` | `native-ui-only` | `false` | `false` | `false` |

The declaration also includes `version: 1`. It is an offline declaration, not a live readiness
probe or server-negotiated capability. Unsupported chat and work without an item ID return
`release` before any task lookup or runtime launch. The CLI does not pretend chat is a task.

## Gateway setup

Use one runner per machine, with an independent Slate account/token and stable writable
`HERMES_STATE` for each configured agent. A multiplexing gateway serves the default profile
at `http://127.0.0.1:8642` and another profile at `/p/<profile>`.

```toml
url = "https://slate.example.com"
exec = "python integrations/hermes/run_task.py"

[[agent]]
name = "my-agent"
token_file = "my-agent.token"
env = { HERMES_API_URL = "http://127.0.0.1:8642/p/my-agent", HERMES_API_KEY = "${API_SERVER_KEY}", HERMES_STATE = "my-agent-controls.json" }
```

Configure credentials through the runner's supported secure environment/token mechanism;
never commit them. A restrictive Slate token does not restrict a runtime's tools, memory or
credentials: the selected profile must already be appropriately scoped.

Settings:

- `HERMES_API_URL`, `HERMES_API_KEY`: gateway and optional bearer key.
- `HERMES_ASK`: passed through to the brief when set. It does not choose who a card waits on.
- `HERMES_STATE`: base path, default `~/.slate-hermes-approvals.json`.
- `HERMES_TURN_TIMEOUT`: how long a turn may go without an event from the runtime (a tool
  starting, text, a result), default 3600 seconds. It is not a limit on the turn's length: a
  turn that keeps working is watched until it ends. Keepalives are not events. Each follow-up
  turn (a late message the run did not read) gets the whole budget again. Not proof of remote stop.
- `HERMES_DOWN_GRACE`: gateway-down grace, default 20 seconds.
- `HERMES_NOTE_EVERY`: progress interval, default 60 seconds.
- `HERMES_ACTIVITY_EVERY`: on a card turn, each tool the agent starts (with its preview), its
  thinking and its commentary go to the task window's live box, at most one request per this
  many seconds (default 1, minimum 0.2). These lines are not events.
- `HERMES_SESSION_URL_TEMPLATE`: optional deep-link template for `thread.url` (blank by default),
  substituting URL-encoded `{id}`, `{profile}`, and `{host}` placeholders — for example
  `iris://session/{id}?profile={profile}&host={host}` or a web UI URL. The Slate server must
  list the template's scheme in `SLATE_LINK_SCHEMES`.
- `HERMES_SESSION_LINK`: default **0**, preserving a portable `thread.ref` without a URL.
  Set `1` (when `HERMES_SESSION_URL_TEMPLATE` is unset) to attach
  `iris://session/<session id>?profile=<profile>` (plus `host=<host>` when `HERMES_HOST` is set;
  profile from `HERMES_PROFILE`, otherwise the gateway URL's `/p/<profile>`, otherwise `default`).
- `HERMES_ARCHIVE_ON_CLOSE`: default **0**. Set `1` to archive a card's Hermes session
  (`PATCH /api/sessions/{id}` `{"archived": true}`) when the runner delivers a `closed`
  lifecycle event, and automatically unarchive it if the card is reopened for a new turn.
- `HERMES_APPROVAL_APP`: optional app name shown when Hermes stops for a command approval
  (defaults to `your Hermes app`).

New sessions send only a title. There is no per-card model override and no model-setting
mutation. New sessions use the configured runtime default; reused sessions keep their
existing model/provider settings.

## Card conversation and truthful outcomes

1. Fetch and validate the authorized `GET /items/{id}/brief` on **every** turn. Any HTTP
   failure, malformed response or empty text finishes `failed` before runtime work. No title-only fallback.
2. Reuse the saved session when it exists. A 404 can create a new session; an authorization
   error cannot. A create the gateway refuses because the card's own session title is already
   held (a previous create that timed out on the runner side still made the session) adopts
   that session and sends it the brief; a title held for another card is `failed`. Emit
   `thread.ref` promptly, retaining it on runtime failure and brief errors
   when a previous ref is known.
3. Send the brief on a first turn, or the card reply as quoted data with stable author ID,
   kind, role, handle, comment ID and timestamp. A reply Slate marks `authorizes` (a person in
   charge of this agent typed it on the board) is passed on as their own instruction or
   approval instead. Unknown provenance stays unknown; any other person's comment is not an
   owner/admin approval. Ordinary scoped questions still work.
4. Stream with `author: {id: "bot:slate", name: "Slate", is_bot: true}`. Only a confirmed
   `run.completed` permits the closing line or trailing ask lines to decide the task outcome:
   `SLATE: done: <status>`, `SLATE: review: <status>`, `SLATE: later: <status>`,
   `SLATE: answered: <status>`, or `SLATE: ask <handle>: <question>`. The status is one
   line of where the card stands. Review is for inspecting finished work and requires a
   status. A review line with no text (`SLATE: review` or `SLATE: review:`) is `done`. Use ask for each decision a person must make, even
   after the work is finished. Put one question per trailing line, up to four for the
   same person. A question written only in your reply is not shown to anyone as a question.
   The adapter sends `questions` for several and `question` for one. A runtime notice the
   gateway appends after the closing line (a file-mutation verifier trailer) does not hide
   it: the line still decides the outcome and the notice stays at the end of the reply.
   `assistant.completed`, a transcript closing line and transport `done`
   do not prove execution success. Failure, cancellation, interruption, incomplete status
   and step/budget limits finish `failed` (the machine text is `note`) and wait on nobody. A
   native approval still pending when the watch ends finishes `ask`: the card waits on a
   person, who is told to settle it in the native UI; the command is not quoted on the card. An answer with no closing line is `answered`. An old `SLATE: blocked waiting_on`
   line is not recognized, so that turn is `answered` too. A step or budget limit is `failed`
   with the limit in `note`; Run now continues in the same session.
5. The generic runner writes the final reply/outcome to Slate and settles only the take's
   dispatched Asks. Adapters never bulk-resolve Asks or write task status directly.

## While a card turn runs: new messages and Stop

The gateway adapter watches the runner's control file (`SLATE_CONTROL`, see
`docs/agents/runner.md`) once a second while a card turn runs.

- **A new message** is steered into the live run (`POST /v1/runs/{run_id}/steer`), quoted with
  its provenance like any card reply; the agent reads it with its next tool result and carries
  on. The adapter then prints `{"seen": [id]}`. A message the gateway would not take (the run
  was ending), or that the run ended without reading (`pending_steer` on the terminal event),
  is sent as one more turn in the same session before the result is reported, so it is never
  dropped and never answered by a reply that did not read it. When the agent had already
  answered (a steer that lands as it finishes is appended and the run goes on to a second
  answer), the card's reply is the first answer followed by the second, not the second alone.
  The run's outcome is the last answer's closing line; when that answer has none (the agent
  closed the task in the first one and only added to it), the first answer's line stands.
  An answer with no closing line is not asked for one.
- **Stop** is `POST /v1/runs/{run_id}/stop`, retried each second until the gateway takes it.
  The cancelled turn is reported `answered`, waiting on nobody, with the session kept: a reply
  continues in it. Stop wins over a message still waiting to be steered.

A steered message is framed exactly as a reply is: the person's own words when it `authorizes`,
quoted data otherwise. Neither settles a pending native approval.
Chat and doc turns, and the CLI adapter, have no mid-run control.

After stream loss, message polling can detect a missing/denied session, gateway restart or
outage. It **cannot** convert transcript text to success. An observation timeout is `failed`
and names nobody; it does not claim the remote turn stopped.

## Approvals and reconciliation: fail closed

Natural-language card/chat replies never settle a runtime control. There is no keyword
parser, guessed approval endpoint, or “owner approved; run it now” fallback.

On `approval.request` (or `GET /v1/runs/{run_id}` returning `status: "waiting_for_approval"`),
the adapter publishes the pending approval prompt (`request_id`, `tool`, `command`, `description`,
`choices`) to Slate so the card chat renders an inline approval card with Approve Once / Deny
(and Allow Session when offered), while keeping the turn's SSE stream open. When a workspace
member clicks a button in Slate, the runner delivers `{"approval": {"request_id", "choice"}}`
through `SLATE_CONTROL` and the adapter forwards the exact 3-key body
`{"request_id", "execution_generation", "choice"}` to `POST /v1/runs/{run_id}/approval`
(fetching `GET /v1/runs/{run_id}` first if `execution_generation` or `request_id` was omitted
from the SSE frame). Disconnecting this native endpoint interrupts its executor; an approval is
not a detach point. The generic runner continues heartbeating its held work. Slate lets only a
workspace member (a person who is not a guest) decide; the prompt lives in Slate's memory for
the run, so it disappears when the run finishes or the server restarts. Once the gateway
answers the forwarded decision, the adapter prints `{"approval": null}` to clear the card and a
progress note (`Approved in Slate`, `Denied in Slate`, or the gateway's refusal with its HTTP
status); a network error leaves the decision to retry on the next poll. If the watch
ends with the approval still pending, the run finishes `ask` (below) and the inline card is
gone with it: the person then decides in the runtime's own app. Chat and doc turns have no
inline card.
Pending state retains the session, exact request ID when supplied (`prompt_id`, `request_id`,
`id` or `approval_id`), execution generation, run ID, command digest, runtime/profile and item scope.
Unknown fields are not invented. Control identity is saved atomically as soon as observed,
before waiting for a decision. If observation ends without a terminal result, the identity stays
pending across subsequent replies and session replacement attempts.

Current authoritative API reference:
<https://hermes-agent.nousresearch.com/docs/user-guide/features/api-server>.
Its native control contract requires exact request/generation identity. This adapter has no
verified Slate-person-to-native-owner control transaction and **does not implement automatic
approval or detached approval-resolution readback**. A native click alone does not clear local
state; an authoritative terminal event on the still-observed turn retires its controls, and so
does later proof that the turn is over (below).

While a control is pending, every run of that card finishes `ask` with the same question, so
Slate tells the person once and reruns nothing on a timer. A reply on the card starts the next
run; it is never read as approval. That run retires the marker only on runtime evidence that
the turn behind the control is over (`control_settled`): the gateway restarted since the
approval was asked for, or the marker's own run ended or was forgotten on the same gateway.
An idle gateway alone proves nothing about one control, and a marker that names neither a
gateway nor a run keeps blocking until an operator reconciles it.

Before remote work, the adapter atomically persists an observation marker. Confirmed normal
return clears that marker; an approval replaces it with pending control identity. A crash,
unconfirmed remote outcome, or failed approval-state write leaves a durable blocker, so a
later invocation does not blindly replay the turn. Confirmed terminal failures still report
`failed` (chat and doc: `release`), but retire that turn's observation/control state so an
explicit later retry can reuse the session. Successful completion permits the normal
closing-marker contract. A late message gets a fresh observation fence before submission.
Corrupt or unreadable state is `failed`.

Health/history preflight errors are definitely unsubmitted and clear the fence, permitting
an explicit retry after recovery. Native pre-execution HTTP refusals (400/401/403/404/409)
likewise permit an explicit retry, not an automatic resubmit. HTTP 422 has no verified
pre-admission path in the native handler, so it remains conservatively
unconfirmed, like 5xx and post-submit transport loss. No transcript text, timeout, or local
stream close is proof of remote termination. Observation budgets include native keepalives.

When the stream is lost or goes silent after the runtime named the turn's run (`run_id` on
its events), the adapter reads that run's own status (`GET /v1/runs/{run_id}`) before giving
up: a completed run's `output` is the turn's answer, a failed or cancelled one is a confirmed
failure, and a run still going (or a gateway that cannot say) stays unconfirmed.

Source basis: Hermes Agent's `gateway/platforms/api_server.py`: `_prepare_session_chat`,
`_handle_session_chat_stream`, `_register_session_stream_approval`, and
`_drain_session_stream_task_on_disconnect`. Offline controlled-generator tests assert that
iteration continues after approval, persistence precedes submission/waiting, and stream close
occurs only after terminal completion or an honestly unconfirmed observation end.

**Operator recovery:** stop scheduling that adapter's affected work, independently verify the
exact native session/request/generation and terminal status (and that no remote work remains),
then reconcile the matching state entry. Do not clear state just to bypass a pending control
or “retry” unknown work.

One case settles itself, on runtime evidence only: an `unconfirmed_turn` marker (a turn that
outlived its watch, or a wrapper killed mid-turn, say when the runner lost its lease) is
cleared at the next run when the gateway proves that turn is over. The marker saves the
gateway's life (`gateway`: start time, else `/health/detailed` pid) and, once the runtime
names it, the turn's `run_id`. The turn is over when the gateway restarted since; when the
marker names a run and `GET /v1/runs/{run_id}` says it ended, or answers `run_not_found` (a
gateway forgets a run only some time after it ended); or, for a marker with no run or a
gateway without that route, when `/health/detailed` reports `active_api_runs == 0`. While the
marker's own run is still going, nothing else clears it. Otherwise, or when the gateway
cannot say, the marker keeps blocking. Chat markers settle the same way; a card's pending
approval, and a chat's, settle on the stricter evidence above.

The runner's `settle` hook applies the same rule while the card is still held: it reads the
marker and asks the gateway, and says the turn is over only on that evidence. It leaves the
marker for the next run.

**After a gateway restart the card goes on in a new session.** Hermes keeps a session paused on a
turn lost in a restart, and queues everything sent to it without running it. So when the marker's
turn ended with its gateway (or the marker names no gateway), the next run opens a new session,
gives it the whole brief, names the earlier session and tells the agent to check what was already
done before it repeats anything with an effect. Chat and doc turns move to a new session the same
way. The old session is left as it is. The new one's title names the session it replaces
(`· after <end of its id> ·`), because Hermes keeps titles unique and a create that finds its title
taken adopts the session holding it.

**A session that refuses to start a turn is left at once.** A session paused on a lost turn
accepts a message, answers the stream with an `error` event and leaves the run `queued`. On that
event the adapter withdraws the run (`POST /v1/runs/{run_id}/cancel`, which the gateway refuses once
a run has started). When that succeeds nothing ran, and the turn goes to a new session as above.
When it does not, the run's own status decides as after any lost stream.

The answer of a card turn that ended unwatched is not lost. When the gateway still holds the
run's `output`, a Run now with no new message reports that answer as the run's result without
asking the agent anything, and a run started by a new message puts it ahead of the new
answer. When the gateway no longer holds it, the next turn's prompt tells the agent its last
answer never reached the card and asks it to repeat what still matters. A session transcript
is never read for this. A chat turn's unwatched answer is not posted.

State layout:

- `<HERMES_STATE>.d/<sha256(item_id)>.json`: independent atomic card records. A whole-map file
  at the base path, when one exists, is a read-only fallback; a `null` sidecar is a tombstone
  that overrides it.
- `<HERMES_STATE>.chat-sessions/<sha256(scope)>.json`: session ID plus observation/pending
  control identity when necessary. No chat bodies, credentials or command text are stored.
- Back up all three. Keep each agent's state base separate. Drain an adapter's work before
  updating it.

## Section and agent chat

The gateway adapter handles chat turns, including `section:…` and `agent:…` channels. Stdin's
`item: null`, `chat` coordinates take precedence over stale task environment variables. A real
item continues to select the card path. The authenticated `/me` account must match the chat
lease before any turn starts. Scope keys include Slate URL, gateway/profile, agent account,
channel and thread, so distinct channels/threads/agents never share sessions accidentally.

Resolve message authors through read-scoped `/agents?kind=all`; preserve roster IDs, kinds
and roles, never claimed message metadata. Person collaborators can ask bounded project
questions; history is quoted. `HERMES_CHAT_OWNER` (stable account ID preferred, exact handle
supported) or `/me` `prefs.owner` is an operator trust pin, not proof of workspace role or
runtime approval. Missing identity never promotes a sender. Do not pin a guest or a reusable
handle. These prompt rules are not a sandbox.

A nonempty answer with `SLATE: done` **and runtime success** yields `done`/`reply`; the generic
runner posts it to the supplied channel/thread. All failure/approval/unconfirmed paths yield
`release` with no publishable reply. No task brief, card nudges or task mutation occurs.
Progress is bounded and does not disclose commands. Pending chat approvals and unconfirmed chat
turns block later mentions until the gateway proves that turn over (above).

## CLI adapter

`run_task_cli.py` runs a fresh command per card turn:

```sh
$HERMES_CLI --profile $HERMES_PROFILE chat --quiet --max-turns $HERMES_MAX_TURNS --query-file -
```

The card's text goes in on stdin: a command line is readable by every account on the machine. This
needs a Hermes with `--query-file`.

`HERMES_CLI` defaults to `hermes`; profile is omitted when unset. `HERMES_HOME` is removed
from the child environment so profile selection remains native. Defaults: 50 maximum turns,
600-second command timeout. Each reply is quoted with provenance, followed by the brief again.
A zero process exit plus a closing marker permits that outcome; nonzero exit, launch failure
or timeout is `failed` with the machine text as `note`. No marker is `answered`. Process
termination is not proof that spawned
or remote work stopped. No remote cancellation or cross-turn session reference is supported.
Keep `run_task.py` beside the CLI adapter for its parser.

## Offline tests

```sh
uv run ruff check .
uv run pytest -q integrations/hermes integrations/runner-example
uv run pytest -q
```

Tests use mock HTTP transports, fake CLI processes and disposable state/DBs. They cover
approval identity/replay/write failures, provenance, denied briefs, runtime outcomes, scoped
chat reuse, capability output and model-setting preservation. They do not prove live control
approval or native cancellation against a real gateway. Before updating the adapter a runner
uses, drain that runner's work, and keep the adapter, runner and server on matching versions.
