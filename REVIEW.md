# Reviewing a change to Slate

For anyone, person or model, who reviews a change before it merges — including quick fixes made in a chat. GitHub already runs linting, backend and board tests, browser tests, benchmarks, secret scanning, static security checks and the private-terms check, so spend the review on what those cannot see.

Read the surrounding code and its callers, not only the diff. Point to a file and line, and say what goes wrong for a person or agent. The rules below come from [AGENTS.md](AGENTS.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

## Blockers

Fix every blocker before merging.

### The guides are behind the change

The change adds, changes or removes something a user can see or do, or how the app works, and the guides that describe it are not updated in the same pull request. USER-GUIDE.md covers what users do, FEATURE-MAP.md lists every feature, ARCHITECTURE.md and its docs/ topic files cover how it works, CHANGELOG.md covers what users will notice. If no guide needs a change, the pull request says why.

To check it:

- Look for each new or changed button, setting, label, limit, message, route, MCP action, event type, wire shape and default in the guides by its exact words. A guide that still describes the old behaviour is as wrong as one that says nothing.
- A file that was merely touched is not proof. Read what it says now.
- A removed feature is removed from the guides too. `CHANGELOG.md` keeps its past releases.
- Route, MCP action, docstring or event changes also regenerate `docs/agents/reference/` (`uv run slate docs`) and update hand-written `docs/agents/` pages when agent contracts change.
- A refactor, test-only change or internal speedup that nobody notices usually needs no guide edit; the pull request still says so in one line.

### The change misses the request or breaks a product rule

- Compare the diff against the request and any agreed "done when" lines. Name any requirement not met.
- `POST /items` creates subtasks on its own (subtasks come only from `POST /items/{id}/split` or `POST /items` with `parent_id`).
- An assignee is stored or treated as a runtime profile name, email or free text instead of an account (`person` or `agent`).
- A database mutation skips `service/core.py:apply_change()` or omits its event row and `Actor`.
- Agent state (`running`, `blocked`, `in review`) is turned into list columns instead of events, badges or flags.
- Anything under `src/` imports, names or knows a specific agent runtime, or `tests/` depends on `integrations/`.
- A mutation fails to reach connected boards through SSE within a second, or the board adds polling.
- The change adds an external daemon, broker or second database instead of staying one process, one SQLite file, one container.
- A feature sends its own notification instead of routing loudness and timing through `service/attention.py`.
- An out-of-scope feature from `AGENTS.md` is added without a maintainer decision, or an unasked-for user-facing behaviour change is not called out explicitly in the pull request.

### A card lies about whose move it is, or breaks the wire contract

- An agent leaves a card waiting on a person without an explicit `ask` question — a failure, finished answer or mention never leaves a card waiting on someone.
- Answering, sending back, approving, closing or reopening leaves stale open questions, mismatched Needs-you counts, or silently re-dispatches an agent without a new trigger.
- A state machine is re-derived or duplicated outside its single source of truth (`docs/state-machines.md`).
- A change to a state, run ending, closing line or wire shape is not updated together across `clients/`, `integrations/` and `web/`.

### Guest, permission, sign-in or secret boundaries can leak

- A guest sees anything outside their shared private section(s), or sees a workspace agent (name, handle, answer, run log, presence or chat) unless an authorized team member explicitly shared that single answer.
- A new read path skips `access.scrub` / access filters, a new write path skips scope or `agent_rules` checks, or a new GET route lacks coverage in `tests/test_guest_boundary.py`.
- A project Partner can affect owners, admins, other Partners, workspace settings, other sections, or accounts outside their project.
- A secret, token, password, invitation secret, magic link or encrypted credential reaches a log, event payload, error text, URL query/path (sign-in links use fragments only, stripped before rendering), browser storage beyond `@browser-session`, or unencrypted external SMTP.
- A browser write skips `X-Slate-Client: browser` or same-origin checks, a limited/OAuth/agent credential can alter human sign-in credentials, or an unauthenticated sign-in/invitation route skips rate limiting or reveals whether an account or link exists.
- Outbound HTTP (webhooks, push, AI, OIDC) bypasses SSRF, redirect, size or timeout bounds, or file uploads/downloads skip extraction sandboxing or `Cache-Control: no-store`.

### Data can be lost or corrupted

- An Alembic migration drops or corrupts existing SQLite data, fails on an upgraded database, or lacks a migration test.
- Unsent drafts, comments, edits, attachments, document versions or repeating rules can be silently dropped, overwritten on reconnect/reload, or left inconsistent under concurrent writes.

### Tests

- Changed behaviour has no test that fails without the change, or the pull request does not say why it cannot have one.
- An existing test was removed, skipped or loosened to get a pass.

### Public, product-only repository

- Personal names, family names, private hostnames, local machine paths, private agent names, real workspace data or working notes appear in code, tests, fixtures, guides, commit messages or pull request text. Examples are invented (`alex`, `my-agent`, `other-agent`, `example.com`).

## Warnings

Raise as a warning unless it breaks something for a user.

- **Screen sizes, themes and keyboard:** desktop and phone layouts, Classic and Quiet glass (light and dark), keyboard navigation, focus retention after sending (so typing does not trigger board shortcuts), and reduced motion. Nothing essential depends on hovering.
- **Same words everywhere:** cards, Needs you, My Work, Inbox, the task window and notifications name one state or action in the same plain words.
- **Cost at rest and large workspaces:** work added to the scheduler tick, SSE fan-out, item cache, inbox/archive queries or board boot is paid continuously across thousands of tasks.
- **Missing UI states:** a new screen or control without empty, loading, error or offline/reconnecting states, or an error that does not explain what went wrong and what to do next.
- **Repeated code and error handling:** duplicated helpers or validation rules, single-caller helpers, or broad `try`/`except` hiding real failures.

## Leave out

- Formatting or lint style already accepted by `ruff` or `svelte-check`, and personal naming taste.
- Pre-existing issues untouched by the change. Mention a serious one once, separately.
- Anything not confirmed in the code. Cite `file:line` and explain what a user or agent would see go wrong.

After a repair, review what changed since your last review. Do not start over.
