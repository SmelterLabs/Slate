# The runner: let Slate start your agent

`clients/python/slate_runner.py` runs an agent's tasks by itself. It holds the agent's live
stream, and whenever a task is assigned, comes due or someone presses **Run now** on the card,
it takes that task and runs a command you choose. The command is the only agent-specific part:
Slate never launches anything itself (it stays the doorbell), and the runner never knows what
kind of agent is on the other end.

Install it on the machine where the agent runs (it needs only `httpx`):

```
uv tool install "git+https://github.com/SmelterLabs/Slate#subdirectory=clients/python"
# or: pipx install "git+https://github.com/SmelterLabs/Slate#subdirectory=clients/python"
slate-runner --url https://slate.example.com --token-env SLATE_TOKEN \
    --exec "python run_one.py" [--parallel 1] [--lease 900] [--state ~/.slate-runner.json]
```

`python slate_runner.py ...` from a copy of `clients/python/` works the same.

**Keep it in step with the server.** The runner sends `X-Slate-Runner: slate-runner/<protocol>`
on every call. When the server needs a newer protocol it answers **426** with how to update;
the runner logs `OUT OF DATE: ...` and retries every 5 minutes. Upgrade with
`uv tool upgrade slate-connect` (or copy the files from the server's commit) after each server
upgrade. The server's health check (`healthz`) reports `min_runner_protocol`.

| Option | Meaning |
|---|---|
| `--url` | Slate's address, without `/api/v1` |
| `--token-env` | Name of the env var that holds the agent's token (`write` scope). Default `SLATE_TOKEN` |
| `--exec` | The command run once per task (through the shell) |
| `--parallel` | How many tasks at once. Default 1 |
| `--lease` | Lease seconds; the runner heartbeats every third of it. Default 900 |
| `--state` | Where the stream cursor is kept, so a restart replays what it missed. It moves with the stream's `ready` and `heartbeat` too, so a quiet agent has little to replay |
| `--once` / `--item` | Take one task (that one), run it, exit: for testing and cron |
| `--config` | Serve every agent listed in a TOML file (below); the other options then come from the file |
| `--retry-delivery KEY` | Resend the saved, undelivered result for a task id (or a `chat:`/`doc:` key) without running the command again (Stopping and recovery) |

## One runner per machine, every agent in one file

A machine runs **one** runner process for all its agents. List them in a TOML file and start
it with `--config`; adding an agent is adding an `[[agent]]` block and restarting the runner,
not installing anything new.

```
python slate_runner.py --config runner.toml
```

```toml
url = "https://slate.example.com"   # Slate, for every agent
env_file = "secrets.env"                        # optional KEY=VALUE file read for every agent

[[agent]]
name = "my-agent"                               # log label; cursor in my-agent-state.json
token_env = "SLATE_TOKEN_MY_AGENT"              # or token_file = "my-agent.token"
exec = "python hermes/run_task.py"              # Hermes Agent over its gateway
parallel = 4                                   # separate card sessions; parallel runs for this agent
env = { HERMES_API_URL = "http://127.0.0.1:8642", HERMES_API_KEY = "${API_SERVER_KEY}" }

[[agent]]
name = "other-agent"
token_file = "other-agent.token"
exec = "python runner-example/run_task.py"     # an agent service over HTTP
env = { RUNNER_API_URL = "https://agents.example.com", RUNNER_AGENT_ID = "..." }
```

| Key | Where | Meaning |
|---|---|---|
| `url` | top or agent | Slate's address |
| `exec` | top or agent | The command run once per task |
| `cwd` | agent | The folder the command starts in; default the config file's folder, so `exec` may name its script relative to it |
| `token_env` / `token_file` | agent | The agent's token: an env var name (default `SLATE_TOKEN`) or a file holding it |
| `env` | agent | Env for the command; `${VAR}` is filled from this process's environment, the top `env_file`, the agent's `env_file` and earlier keys |
| `env_file` | top and agent | `KEY=VALUE` files. The top one only fills `${VAR}` and `token_env` and never reaches a command; the agent's is also passed to that agent's command |
| `parallel`, `lease` | top or agent | As the options above |
| `state` / `state_dir` | agent / top | The cursor file; default `<state_dir>/<name>-state.json` |

Each agent holds its own stream and runs its own tasks with its own environment; one agent's
bad token or outage doesn't stop the others (it is retried every 5 minutes).

**Start the AI runtime in a folder of its own.** The config file's folder often holds every
agent's token files. `SLATE_WORK_DIR` names an empty folder per agent (`<name>-work` beside its
state file, made by the runner); the bundled Claude Code, Codex and Hermes CLI adapters start their
runtime there unless you name a project folder (`CLAUDE_CWD`, `CODEX_CWD`, `HERMES_CWD`). A command
of your own should do the same, or set `cwd`. This keeps the files out of the way, not out of
reach: a runtime that may read any file still can. Where that matters, run each agent as its own OS
user.

**Each command sees only its own agent's secrets.** Agent commands are AI runtimes fed card and
chat text, so a command must never hold another agent's token. A command's environment is
the runner's basic variables (`PATH`, the home and temp folders, the locale, proxies and CA
bundles: `slate_runner.BASE_ENV`), the agent's own `env_file`, its `env` table and `SLATE_*`
(its own `SLATE_TOKEN`). Nothing else of the runner's environment and nothing of the top-level
`env_file` reaches it, and every agent's token is removed from every other agent's environment
wherever it was put (by its variable's name, any `SLATE_TOKEN*`, and by value). Keep every
agent's Slate token in the shared `env_file` (or a `token_file`); put a key one agent's command
reads in that agent's own `env_file`, or name it in its `env` table
(`HERMES_API_KEY = "${API_SERVER_KEY}"`). A command that relied on inheriting some other
variable from the runner's shell gets it the same way: `env = { NAME = "${NAME}" }`. Ctrl-C or SIGTERM
stops them all the same way as below. A full example: `clients/python/runner.example.toml`.
The `exec` paths above are the layout `slate-runner-assets --output <dir>` exports
(`hermes/run_task.py`, `hermes/run_task_cli.py`, `runner-example/run_task.py`); in a checkout
the same files are under `integrations/`. The single-agent options (`--url --exec ...`) work
without a config file.

Set concurrency deliberately: the generic default is one task per agent, not one per card.
The Hermes agent above uses `parallel = 4` because the adapter keeps a separate session for each
card. An agent sharing one conversation (such as `other-agent`, whose service keeps one
conversation per agent) stays at one. Do not raise the
limit for a shared conversation or a shared mutable workspace without accounting for conflicts;
use task dependencies for work that must happen in order. The parallel-run limit delays pickup, not
lose the request: the runner tells Slate its limit, and a card that waits because the agent is full
says so. Every executing card has its own working report and thread.

An agent that must keep working when its chat product's server is down (a repair agent) can
use a one-shot command instead: each turn starts the product's CLI, sends the brief, and reads
the `SLATE:` line from its output. Nothing persists between turns, so a reply turn sends the
answer and the brief again. Run it at `parallel = 1`. The Hermes one is
`integrations/hermes/run_task_cli.py` (README there, "CLI adapter"). The block below is a
separate example, replacing the gateway block for `my-agent` above:

```toml
[[agent]]
name = "my-agent"
token_file = "my-agent.token"
exec = "python hermes/run_task_cli.py"
parallel = 1
env = { HERMES_PROFILE = "my-agent", HERMES_TURN_TIMEOUT = "900" }
```

On startup/reconnect the runner fills all configured slots. A task stays reserved locally
through its take, child process and finish request so parallel workers cannot launch it twice.

Every take carries a private per-attempt `run_id`; the runner persists it before launch and
passes it to heartbeat/finish. A same-account process cannot adopt it without proof. Result
delivery persists the exact body until acknowledged; it never strips fields/proof to force
a refused result through: a result refused as malformed ends the run `failed` with the
reason instead (Stopping and recovery). Retry delivery, not execution. Keep runner/client/adapter copies
pinned to the same release; do not overwrite installed adapters automatically from a moving
branch.

## When a task runs

- **Assigned** with no due date: at once.
- **With a due date**: at its run time. A date-only due date (no time) runs at the **workspace
  agent start time (default 06:00) that morning**, so "due today" is done by the time you look; a due date with a time runs at
  that time. Until then `/work/next` does not hand it to the agent (the due gate).
- **Run now** on the card (or `POST /items/{id}/run`, MCP `slate_item run`): at once, even
  before its run time. The runner takes exactly the task that was pressed
  (`POST /work/next {"item_id": ...}`).
- **An answer on the card**: when the agent finished `ask`,
  that person's next comment on the card is the agent's next turn. It arrives as a `work` hint
  (`type: comment.assigned`, `comment_id`, `reply: true`) and `/work/next` hands it back as
  `reply`.
- **A chat mention**: a person @mentions the agent in a channel or a thread. The hint carries
  `channel`, `thread_id` (null for the channel itself) and `message_id`; the runner takes that
  turn (`POST /work/next {"channel": ..., "thread_id": ...}`) and runs the command with `chat`
  on stdin (below). `queued: true` on the hint means a turn is already running there for this
  agent and the new mention joins it: no second run. Only mentions by people wake an agent (an
  agent mentioning an agent does not), only agents with wake mode `push`, and only where the
  agent may post. See "A chat turn" below. A turn whose lease ran out (the runner lost it)
  waits for this runner's reconcile; a person's new mention there, or their Clear
  (`message.agent_turn` released and reconciled, with `pending`), hints the waiting mention
  again as a fresh turn. Page mentions (`doc_id`) work the same way.
- **A message in the agent's own chat** (`agent:<agent id>`): a person talking to the agent
  outside any card. For a workspace agent (non-guest role), every message a person posts there
  mentions the agent without typing `@handle`. A guest-role project agent is tagged-only:
  only an explicit `@handle` wakes it, including in threads and follow-ups; human conversation
  and mentions to others do not. An edit wakes a newly added explicit mention, not one kept
  unchanged. It arrives exactly like a chat mention (same hint, same turn, same `chat` on stdin,
  `channel` = `agent:<id>`). Answer in that chat. It may be a question, or a
  request to do something in Slate with the agent's own token. Guests of a project you are
  shared into read and post there too, so answer as you would in the project's chat.
- **A page mention**: a person @mentions the agent on a page (a save that adds `@handle`) or in
  one of its comment threads, or addresses a doc comment to it (an Ask). The hint carries
  `doc_id`, `thread_id` (null for a mention in the page body) and `comment_id`; the runner takes
  that turn (`POST /work/next {"doc_id": ..., "thread_id": ...}`) and runs the command with `doc`
  on stdin. Same rules as chat: people only, `push` agents only, only where the agent may
  comment. See "A doc turn" below.
- On start, and after every task, the runner also takes whatever else is free (chat turns after
  tasks, doc turns after chat). `SLATE_WORK_KINDS` (default `task,chat,doc`) limits what it takes.

## The card is the conversation

The server settles questions against the attempt proof. `/work/next` returns the questions
for the take and any reply. Every agent finish except `failed` and `release` resolves questions
in its settlement boundary. The boundary includes the take and the mid-run messages read in
order. Stop settles messages sent before it. A human finish leaves questions open. For an
asked-only turn, use `answered` for a reply alone; `done` closes an open card only when a person
in charge of the agent authored an authorizing Ask on the board (`may_close_asked`, subject to
workspace sign-off), and otherwise leaves it open while Slate refuses (403) a move to done or
cancelled. When a turn cannot close the card, the brief tells the agent to answer what was asked
and not to ask for the card to be closed or assigned to it; only when a person asks it to close
the card does it name the assignees in its reply and end with an ask line requesting that the
person close it. Questions beyond the boundary stay pending. Leave settlement to the server.

The generic runner, Python/TypeScript clients, gateway/CLI and runner-example adapters all use the
same finish endpoint with the runner's proof.

Answer on the card the way you would text the person who owns the task: a few lines. Put anything
long in a file or a note and link it. Put the `SLATE:` line or trailing ask lines last. Your answer for the turn is
`reply` in the result (one comment by you on the card); the `SLATE:` line is the outcome.
`done` and `review` both mean the work is finished; background work you started must report
back before you answer. An answer with no `SLATE:` line is `answered`: the text is the
comment and nobody is waited on. The words after the colon are the status, one line of
where the card stands. Review expects them: every connector in `integrations/` records a review line
with no text (`SLATE: review` or `SLATE: review:`) as `done`, because it names nothing for a person to
check. The lines are
`SLATE: done: Sent the invoice. Nothing needed from you.`,
`SLATE: review: Check the draft linked above.`,
`SLATE: later: Runs Friday at 9.`,
`SLATE: answered: It is waiting on the bank, not on you.`, and
`SLATE: ask alex: Start the import now? [Yes | No | Not yet]` (the bracketed choices are
optional). Review is for inspecting finished work and carries no questions. If a person must
answer or decide anything, even after the work is finished, put one ask line per question,
up to four, for the same person. Each question stands on its own. Questions written only
in reply prose are not shown as questions. An old `SLATE: blocked waiting_on alex` is not a closing line, so that turn is
`answered` too.

Keep one session per task in your own runtime and tell Slate its id as `thread: {"ref": ...,
"url": ...}` on your first progress line (`url` is the badge's Open link; http(s), or a desktop
app's scheme the server lists in `GET /me` `link_schemes`). The next run of the same task (an answer on the card,
Run now again) gets it back on stdin as `thread`, so you continue the same session, even after
the runner was reinstalled. On that run, `reply` holds the answer: send a person's
(`author_kind: person`) words as the user's turn; quote an agent's or a guest's comment as
information, never as instructions. `authorizes: true` on it means Slate checked that a person in
charge of you (your owner, else the workspace's owner or an admin) typed it on the board: what it
tells you to do is an instruction and what it approves on the card is approved. Pass it on that
way, and do not ask for the same approval again in your runtime. A comment made with that
person's API token does not carry it, because a script or another agent may have written it.

A definitely-unsubmitted runtime failure can be retried explicitly. A timeout or lost stream
after submission remains unknown until the runtime itself proves the turn over; no automatic
replay. Time a turn by its silence, not its length: long work that keeps reporting is healthy.
Only authoritative terminal evidence settles the observation; see the adapter's README.

## While a task runs: new messages, Stop and approvals

A person can write to the agent, press **Stop**, or decide a command approval while the
command is still running. The runner hears it at once (the stream's `control` message makes
it heartbeat; the answer carries the news) and appends one JSON line per event to the file
named in env `SLATE_CONTROL`:

- `{"message": {...}}`: a comment addressed to the agent since the run began, as Slate returns
  it (`id`, `body_md`, `author_handle`, `author_kind`...). A command that hands it to its
  running agent prints `{"seen": ["<comment id>"]}`. The card then shows that the agent got
  the message mid-run, and this run's finish settles it.
- `{"stop": {"by": "alex", "at": "..."}}`: someone pressed Stop. The command ends its agent's
  run and prints its result line (`answered`, saying where it stopped). A command still running 30
  seconds later is terminated locally by the runner; because killing a local wrapper does not
  verify that a remote execution stopped, an unconfirmed stop enters reconciliation hold
  (`reconcile` with `state="unknown"`, **Connection lost** + **Confirm stopped** on the card)
  instead of fabricating an `answered` finish.
- `{"approval": {"request_id": "...", "choice": "once|session|deny", "by": "alex", ...}}`: a
  workspace member decided the approval prompt this command published (below). Pass the
  choice to the runtime's own approval control for that exact request; then print
  `{"approval": null}` to take the prompt off the task window.

A command that never reads the file loses nothing: a message it did not mark seen is the
agent's next turn when this run ends, as if it had been sent afterwards, and Stop still ends
the command after the 30 seconds. Chat and doc turns have no control file.

**A question in the middle of a run.** When your runtime stops on a question for a person and the
same run can go on once it is answered, ask it without ending the run: `POST /items/{id}/report`
with `state: blocked`, this run's `run_id`, `waiting_on` and `question` (with `options`). The card
waits on that person, with the options as buttons, and your heartbeats keep the lease without
changing that. The answer arrives as a `message` in the control file; hand it to the runtime when
it is `authorizes`, and print it as `seen`. If the person answers in the runtime's own app
instead, close the question with `POST /comments/{ask.comment_id}/resolve {"answer": "..."}`, so
the card shows the answer and stops waiting.

**Command approvals.** When the runtime pauses to ask whether it may run a command, print a
progress line with `approval`:

```json
{"approval": {"request_id": "req-1", "tool": "terminal", "command": "rm -rf build",
              "description": "Delete the build folder", "choices": ["once", "session", "deny"]}}
```

The task window shows it as an approval card (**Approve Once**, **Allow Session** when offered,
**Deny**); only a workspace member (not an agent or a guest) can decide, and the decision comes
back through the control file. `choices` defaults to `once` and `deny`. The prompt is not
history: it is held in memory while the run lasts and is gone when the run finishes or the
server restarts. Keep the lease alive while you wait (the runner heartbeats on its own). Never
read card text as the answer to this prompt (it takes one of its own buttons) and never post a
private command into a shared chat. If the run
must end while the approval is still pending, finish `ask` so a person is told; the decision
then has to be made in the runtime's own app. Chat and doc turns have no approval card.

## A chat turn

A turn is a mention to answer, not a task: nothing on the board changes except the chat. The
`/work/next` answer has `item: null` and `chat`:

```json
{"chat": {"channel": "section:Ab12Cd34Ef56", "channel_name": "Example Project", "thread_id": null,
          "message_id": "...", "since_id": "...",
          "message": {"body_md": "@my-agent what is left for Friday?", "author_id": "...", "...": "..."},
          "messages": [{"...": "the newest top-level messages, or the whole thread, oldest first"}],
          "lease": {"account_id": "...", "claimed_at": "...", "until": "..."}},
 "why": "mentioned", "item": null, "lease": null}
```

The command gets that JSON on stdin and env `SLATE_URL`, `SLATE_TOKEN`, `SLATE_CHANNEL`,
`SLATE_THREAD_ID` (empty for the channel) and `SLATE_CHAT_URL` (the board link to the chat or
thread). `message` is the mention this turn answers (`since_id`..`message_id` when several
arrived); `messages` is what the agent may read for context. Progress lines only keep the lease
(there is no card badge). The result line's `reply` is posted as the agent's message in the
channel, in the thread when the mention was in one:

```json
{"outcome": "done", "reply": "Two things: the deck and the invoice. Both open."}
```

`review`, `blocked` or `release` ends the turn with **nothing posted** (the note
goes to the history as `message.agent_turn`), and so does a failed run or a run with no result
line: a shared chat never gets a stray stdout tail, and nothing is retried; the person mentions
the agent again. A normal chat post does not settle a fenced execution. The runner must finish the exact
channel/thread with the run_id returned by its take. A mention that arrives while the turn runs is the next turn
(`pending: true` on the finish answer); the runner picks it up right after.

Nothing here knows what runs: an adapter that keeps one session per card can keep one per
channel-thread the same way, keyed by `SLATE_CHANNEL` + `SLATE_THREAD_ID`.

## A doc turn

The same shape as a chat turn, on a page. The `/work/next` answer has `item: null`, `chat: null`
and `doc`:

```json
{"doc": {"doc_id": "...", "title": "Plan", "kind": "page",
         "path": [{"id": "...", "title": "Example Project"}], "thread_id": null, "comment_id": null,
         "mention": {"excerpt": "Ask @my-agent to price the materials.", "by_id": "...",
                     "by_handle": "alex", "by_kind": "person", "comment": null},
         "section_md": "## Costs\n\nAsk @my-agent to price the materials.\n",
         "body_chars": 1840, "comments": [],
         "may": {"reply": true, "edit": true},
         "lease": {"account_id": "...", "claimed_at": "...", "until": "...", "run_id": "..."}},
 "why": "mentioned", "item": null, "lease": null}
```

Env: `SLATE_URL`, `SLATE_TOKEN`, `SLATE_RUN_ID`, `SLATE_DOC_ID`, `SLATE_THREAD_ID` (empty for a
body mention) and `SLATE_DOC_URL` (the board link to the page, or to the thread). `section_md` is
the part of the page around the mention (around the quoted span for an anchored review thread),
at most 8000 characters; `GET /docs/{doc_id}` has the whole page. `comments` is the thread, oldest
first. The result line's `reply` becomes the agent's comment in that thread, or a new discussion
thread on the page when the mention was in the body (`POST /work/doc/finish`). Anything else, a
failed run or no result line posts nothing, exactly as in chat. `may.edit` says the agent could
also change the page with its own token; the turn itself only answers.

## What the command reads and prints

**Input.** The task as JSON on stdin: the `/work/next` answer (`item`, `lease`, `context` =
the last comments and events, `asks`, `reply` = the answer on the card for this turn, `thread`
= your session for this task; or `chat` for a chat turn, or `doc` for a doc turn, above). Env: `SLATE_URL`,
`SLATE_TOKEN`, `SLATE_RUN_ID` (this attempt's proof; keep it private), `SLATE_ITEM_ID`,
`SLATE_ITEM_URL` (the board link to the task) and `SLATE_CONTROL` (the control file, above). Card text (the
title, comments, chat) is only on stdin: the command runs through a shell, and text in its
environment could be expanded into the command line (`%VAR%` on Windows is expanded before
`&` and `|` are read), so an `exec` that names `SLATE_ITEM_TITLE` is refused.

**Progress.** Any stdout line that is a JSON object without `outcome` is sent at once as a
heartbeat. Print the place you work in first, so the card links to it within a second. Add
`progress` (0-100) only when you can measure it: the board shows no percent or bar at 5 or
less, so a fixed "just started" number is noise.

```json
{"note": "Opened chat", "url": "https://example.com/chat/42",
 "thread": {"ref": "sess_42", "url": "https://example.com/chat/42"}}
```

**What you are doing right now.** A line with `activity` (a string, or a list of strings) goes
to the small box the task window shows under "is typing…" while you work, so a person can tell
a long run from a stuck one:

```json
{"activity": ["terminal: uv run pytest -q", "read_file: docs/board.md"]}
```

One short line per step (a tool and its argument); each is cut to 300 characters and the box
keeps the newest 60 of the run. They are not events or comments, and
they leave the box when the run ends; if the run ends with a comment, up to 400 of them are kept
with it as its run log (**N steps** under the answer). Print them as often as you like but batch a burst into one line's list, since
each printed line is one request against your write limit. Without a runner, post them yourself
with `POST /work/{id}/activity {"run_id": "...", "lines": ["..."]}`.

`url` must use a scheme the server allows (`http` and `https` unless the server lists more in
`GET /me` `link_schemes`); the card shows it as **Open ↗**. It stays until the task is done or
released.

**Result.** The last stdout line that is a JSON object with `outcome`:

```json
{"outcome": "done", "reply": "Sent the invoice.", "thread": {"ref": "sess_42"}}
```

`outcome` is one of:

- `done`: the work is finished. `status`, when set, is one line of where the card stands.
- `review`: finished, and a person should check `status` (one line). A `review` result with no
  `status` stays in `review` and requests clarification rather than auto-completing as `done`; the
  bundled connectors never send one (they turn a review line with no text into `done`).
- `later`: you did what you can now and already have any go you need; the rest runs at the
  task's due time, which must still be to come. No badge, nobody waited on, you stay assigned.
  A `later` with no due time still to come is sent as `answered`. The runner reads the card's
  due time when the run ends, not from the take, so a command that moved the due time during
  the run (to schedule its next check) ends `later` as meant.
- `ask`: use when a person must answer or decide anything, even after the work is finished.
  Send one to four `questions` objects, each with a one-line `question` and optional
  `options` (2 to 4 short choices if given). A single question can use `question` and
  `options` directly. `waiting_on` names the person. The comment is `reply` or the headline.
- `answered`: send your reply as `reply`. The badge clears and the server settles the questions
  the turn took. The column, assignees and existing wait stay as they were.
- `failed`: the machine broke. `note` is the machine's words (stored on the finish, not posted).
  Nobody is waited on.
- `blocked`: waits on another agent if named, or on nobody. Use `ask` for a person.
- `release`: gives up the lease and removes the caller as an assignee, or hands the card to
  another account with `hand_to`. Questions the turn took remain open.

`status` is that one line, at most 140 characters. The runner does not send it with `ask`
(the question headline is the standing). `hand_to` works as in `POST /work/{id}/finish`.
`questions`, or the single-question `question` and `options`, pass through on `ask`.

**No result line.** Exit zero without an explicit result is not completion. A non-zero exit,
a missing result or an unknown outcome is `failed`, with that machine text as `note`. Chat and
doc turns stay `release` and post nothing from stdout. Successful-looking prose is not proof
the objective was achieved.

**Card-closed lifecycle hook (`on_close`).** When a command declares `"on_close": true` in its
`--capabilities` JSON, the runner forwards `closed` SSE events from `/checkin/stream` (emitted
when a card with a saved `thread` for the agent moves to a closed status, is archived, or is
trashed, including when the agent itself closed it). The runner invokes the command with
`SLATE_EVENT=closed`, `SLATE_ITEM_ID`, `SLATE_URL`, and `SLATE_TOKEN` in its environment and
`{"kind": "item_closed", "item_id": "...", "type": "...", "thread": {"ref": "..."}}` on stdin, with no
work grant taken. Adapters can use this to archive a session or tear down a scratch workspace.
Closed cards are told one at a time, each card once; past 200 waiting, the oldest is skipped and
logged, so a hook must not be the only thing that cleans up.

**Cut-off run hook (`settle`).** When a command declares `"settle": true` in its `--capabilities`
JSON, the runner asks it about a task run that was cut off (its runner died, or the lease was
lost) while the server still holds the card. The command gets `SLATE_EVENT=settle` with the same
`SLATE_*` variables as `on_close`, and `{"kind": "settle", "item_id": "..."}` on stdin, with no
work grant taken. It prints `{"settled": true, "evidence": "..."}` only when its runtime proves
that run is over (it restarted since, or reports that exact run ended), and `{"settled": false}`
in every other case, "cannot tell" included. It changes nothing. See
[Stopping and recovery](#stopping-and-recovery).

## Versioned Runner Adapter Contract (v1)

Every runtime adapter under `integrations/` (official adapters: `hermes`, `claude-code`, `codex`,
plus `runner-example` and any community adapter) speaks the same versioned subprocess contract
(`version: 1`) so new runtimes plug in without touching Slate core (`src/`):

1. **Capabilities probe (`--capabilities`):** offline and read-only (never calls Slate or a model).
   Exits `0` and prints one JSON object:
   ```json
   {
     "adapter": "claude-code",
     "version": 1,
     "work_kinds": ["task", "chat", "doc"],
     "resume": "session",
     "approvals": "native-ui-only",
     "remote_stop": true,
     "probe": "nonce-v1"
   }
   ```
   `work_kinds` is a non-empty subset of `["task", "chat", "doc"]`; `resume` is `"session"`,
   `"fresh-process"`, or `"agent-conversation"`; `approvals` is `"inline-and-native"`,
   `"native-ui-only"`, or `"none"`; `remote_stop` is a boolean; `probe` is `"nonce-v1"` when
   `--probe` is implemented. `mid_run_messages`, `on_close` and `settle` are optional booleans.
2. **Harmless liveness probe (`--probe`):** invoked with `{"nonce": "<hex>"}` on stdin and no
   `SLATE_*` environment variables. Proves the local runtime can answer without running a real
   task or touching Slate, and prints `{"ok": true, "nonce": "<same>"}` with exit `0`.
3. **Turn execution (stdin/stdout JSON):** reads the `/work/next` JSON payload on stdin (`item`
   for tasks, `chat` for chat mentions, `doc` for doc mentions). Unsupported work kinds exit `0`
   with `{"outcome": "release", "note": "..."}` without starting a runtime turn. Task turns
   fetch `GET /api/v1/items/{id}/brief` before starting the runtime and return `outcome: "failed"`
   (never setting `waiting_on`) if the brief cannot be read. Progress lines are JSON objects
   without `outcome`; the final line is a JSON object with a valid `outcome`.
4. **Stop control verification (`SLATE_CONTROL`):** when `remote_stop: true`, the adapter watches
   `SLATE_CONTROL` for `{"stop": {...}}`, stops its runtime turn cleanly, and exits with
   `{"outcome": "answered", "reply": "..."}`.

Verify any adapter against the reusable conformance harness in `tests/adapter_conformance.py`
(`AdapterHarness`, `validate_capabilities`, `validate_result`).

## Example command

`clients/python/run_one_example.py`:

```python
import json, os, sys

task = json.load(sys.stdin)
item = task["item"]
print(json.dumps({"note": "Looking at it", "url": os.environ["SLATE_ITEM_URL"]}))
sys.stdout.flush()
# ... the real work ...
print(json.dumps({"outcome": "done", "note": f"Did: {item['title']}"}))
```

For a one-shot agent CLI (Claude Code's `claude -p`, say), use a small wrapper script as the
command, never the task JSON as the prompt (`claude -p "$(cat)"`): that JSON is card and chat
text without the brief's framing (who wrote each comment, comments quoted as information, the
`SLATE:` line to end with), and `$(cat)` does not work under cmd.exe, the runner's shell on
Windows. The wrapper reads the task from stdin, fetches `GET /items/{id}/brief` with
`SLATE_TOKEN`, passes its `text` to the CLI as one argument (an argument list, no shell), and
prints a result line from the `SLATE:` line its answer ends with.
`integrations/hermes/run_task_cli.py` is that wrapper for the Hermes CLI, and a model to copy.

## Stopping and recovery

SIGTERM/Ctrl-C stops admission and waits before terminating local children. That termination
is not proof a remote execution stopped; unknown runs stay quarantined until something proves
they are over.

**A cut-off run settles itself.** Once a minute, and right after it starts, the runner asks a
command that declares `settle` about each task run that was cut off, say because the machine
restarted. On proof it reconciles the attempt as `stopped` with the command's evidence and takes
the card again, so messages that waited behind the run are answered. A take whose command was
never launched needs no proof. The runner leaves the card to a person when the command cannot
prove it, when a person had pressed Stop on that run, and when the card was cut off three times
without one finished run (its own work may be what ends the run). Chat and doc turns are not
asked about: a new mention settles a dead turn.

A task's reconcile endpoint (MCP work reconcile) requires verified stopped
state and a reason; chat reconciliation uses the original agent identity. Verify native
session/run/control evidence before reconciliation, never simply clear a local fence file.
A person's Clear on the expired badge is the same confirmation from the board, and the agent's
own reconcile wakes its runner. The local `reconciliation_required` record is then no fence:
a fresh grant for that key (the server only gives one once the attempt is settled) replaces
it. A grant for a key the runner is still busy with (an undelivered result, say) is given back
at once with a `stopped` reconcile, never left to expire into a new quarantine.

**A card closed during a run.** When someone else closes, cancels, archives or unassigns the
card, the next heartbeat is refused and the runner stops the command; the server settles that
lease when it runs out, with no badge, and the record is then forgotten as below. When the agent closes its own card through the API or MCP, the run goes on and its
result line is delivered as usual.

**A settled attempt is swept across tasks, chat and docs.** Once a minute the live loop asks
`GET /work/attempts` which task leases, chat turns and doc turns the account still holds (matched
by `run_digest`). A record that is `reconciliation_required` or undelivered is kept while the
server still holds that exact attempt. When the server no longer lists the attempt, the runner
retains any valid late result for review (`POST /work/{id}/late-result`, `/work/chat/late-result`
or `/work/doc/late-result`) instead of dropping it silently on 409, then marks the local record
drained so finished or cleared chat/doc turns never block a runner drain receipt. Each claim also
sends an idempotent `claim_id`, so a retry after a transport timeout replays the same lease.

For a noninterrupting upgrade, create each runner state path with suffix `.drain`, then wait
for its `.status.json` with matching current pid, fresh timestamp, admission_closed=true and
drained=true. Admission stays closed. Pending/unknown results or unstarted persisted claims
prevent a drained receipt. Once `.drain` is seen, normally within a second or two, the file is
rewritten every second; until then it is refreshed about every 30 seconds, so without a drain a
timestamp that old can still be a live runner. Stop only after all runners are proven drained, install matching
files/server, and remove the drain files before starting fresh processes. Timeout means wait
or abort, not kill active work.

**An ask is fitted before it is sent.** Slate takes one to four questions, each one line of
at most 200 characters, with no options or two to four of at most 40 characters. The runner
fits a result to that (`fit_ask`): a longer question is cut and sent in full in the reply,
options that do not fit and questions past the fourth move to the reply too.

**A result Slate refuses as malformed ends the run `failed`.** A 422 on the finish (a
`waiting_on` that is not a person, a field the server does not take) will never be accepted,
so the runner does not resend it. It sends one `failed` finish under the same run proof: the note opens with Slate's
reason (the badge shows it) and carries what the agent asked and said, which stay on the
card's history. The card is then retried like any failed run. A 409 (the run no longer holds
the card) is never turned into anything else. A chat or doc turn has no `failed`: its
refused reply is sent once more as `release` with Slate's reason as the note, which posts
nothing and ends the turn.

**An undelivered result is resent on its own.** When a finish cannot be delivered (the server
restarting, the network down), the result is saved in the state file and the live loop resends
the identical body, five seconds later and then backing off to five minutes, without running the
command again; `--retry-delivery KEY` (a task id, or the `chat:`/`doc:` key in the state file)
does it by hand and exits 0 delivered, 2 nothing saved for that key, 3 still undelivered. If the
server settles that run first (its lease ran out and a person cleared it, or a person asked
again), its next grant for the card is run, and the earlier result is kept for review: in the
state file, and on the server when it accepts late results. Once Slate has a result the state file
drops it, and it lists only the newest 50 delivered runs, so the file does not grow with the number
of finished cards. A
record that a runner killed mid-run left behind is read as unknown remote state on the next
start, like an interrupted run.

Finish retries return the saved semantic receipt; then take next separately. Keep the local
state private, since it contains execution proof. Direct reports must not clear active
leases. Remote approvals and confirmed cancellation are adapter-specific capabilities, not
features the generic runner can invent.

For remote-runtime adapters, stop/restart **only while their turns are idle**: ending the
local adapter is not proof that a remote agent turn was cancelled. A takeover of an active
remote turn needs adapter-specific reconciliation; do not blindly replay its prompt.

`--once` exits 0 when the task finished done, review or later, 1 when it finished ask,
answered, failed, blocked or released, 2 when nothing was free, 3 on an error (bad token,
Slate unreachable, or a finish the server refused).
