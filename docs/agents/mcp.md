# MCP: Slate as tools

Slate is an MCP server with one tool per resource (`slate_item`, `slate_comment`,
`slate_work`, ...). A fresh connection lists five tools (`core`): `slate_work`, `slate_item`,
`slate_comment`, `slate_search`, `slate_list`. Named profiles select larger sets cleanly:

- `core` (default): `slate_work`, `slate_item`, `slate_comment`, `slate_search`, `slate_list`
- `task-worker`: core plus `slate_checklist`, `slate_checkin`, `slate_batch`
- `project-collaborator`: core plus `slate_chat`, `slate_doc`, `slate_section`, `slate_inbox`, `slate_reminder`
- `full` (alias `all`): every tool

Start with `--tools <profile>` (or `SLATE_MCP_TOOLS=<profile>`), combine profiles and tool names
(`--tools project-collaborator,slate_batch`), or pass `?profile=<name>` / `X-Slate-MCP-Profile`
on HTTP `/mcp`. A call to a tool that exists but is not listed is a one-line error naming that
flag. A name that is not a tool at all is `unknown tool`. Every tool called inside `slate_batch`
must also be listed for that connection.

Read due work with the `slate://today` resource or REST `GET /today`. Use
`slate_item update` to set assignees, tags or the list column, and `slate_comment add`
to post a comment. Finish returns the settled item. Call `slate_work next` separately for
another turn. Some routes have no MCP action and use REST: the agent plan (`GET /agents/plan`),
a person's turn-clear controls, inline command approvals (`POST /work/{id}/approval`,
`POST /items/{id}/approval`) and agent connection pairing (`/agent-connections`).

Every tool and action, with the REST call it matches, is in
[reference/mcp.md](reference/mcp.md) (generated). The short loop is
[the skill](../../integrations/claude-code/skills/slate/SKILL.md).

## Connect Claude Code (HTTP, recommended)

The server is part of Slate itself, at `/mcp` (streamable HTTP, stateless, JSON responses).
Make a token on the board's Agents page ([auth.md](auth.md)), then either:

```sh
claude mcp add --transport http --scope user slate \
  https://slate.example.com/mcp \
  --header "Authorization: Bearer $SLATE_TOKEN"
```

or put [`integrations/claude-code/mcp.json`](../../integrations/claude-code/mcp.json) in the
project as `.mcp.json` and export `SLATE_TOKEN` (and optionally `SLATE_SESSION_REF`, which
lands on every event the session writes):

```json
{
  "mcpServers": {
    "slate": {
      "type": "http",
      "url": "https://slate.example.com/mcp",
      "headers": {
        "Authorization": "Bearer ${SLATE_TOKEN}",
        "X-Slate-Session-Ref": "${SLATE_SESSION_REF:-claude-code}"
      }
    }
  }
}
```

Then copy [`integrations/claude-code/skills/slate/`](../../integrations/claude-code/skills/slate/)
to `~/.claude/skills/slate/` (or the project's `.claude/skills/`): the skill teaches Claude the
loop in [quickstart.md](quickstart.md). `/mcp` in Claude Code should list `slate` as
connected, with the `slate_*` tools.

The board's **Agents → Add my agent** dialog prints both snippets with the token and this
board's address filled in.

## Other MCP clients and OAuth 2.1

Any client that speaks streamable HTTP works in either of two ways:

- **Bearer token:** URL `https://<slate>/mcp` (optionally `?profile=project-collaborator`),
  header `Authorization: Bearer <token>`.
- **OAuth 2.1 PKCE (remote personal assistants):** point the assistant at
  `https://<slate>/mcp` (or `https://<slate>/mcp?profile=project-collaborator`). A `401`
  response advertises `/.well-known/oauth-protected-resource` (RFC 9728) and
  `/.well-known/oauth-authorization-server` (RFC 8414), supports dynamic client registration
  (`/oauth/register`), opens a human consent screen (`/oauth/authorize`) showing the exact
  project/list scope, optional agent identity for administrators only and active workspace action guardrails, and
  exchanges the PKCE S256 code (`/oauth/token`) for an expiring, revocable Slate bearer token.
  Every MCP call enforces the authorized account's exact effective access and rate limits, and
  the workspace's agent rules, even when the assistant acts as the person who approved it. The
  token cannot change that person's account: password, sign-in email, notification addresses and
  devices, calendar feed, or other tokens and agents.

## stdio (`slate-mcp`)

For clients that only run local commands, the `slate-mcp` console script (in the Slate
package) speaks MCP over stdio and forwards each call to the REST API:

```sh
SLATE_URL=https://slate.example.com SLATE_TOKEN=slate_... \
  uvx --from git+https://github.com/SmelterLabs/Slate slate-mcp
```

Same tools, same results. It starts without the server, lists the tools and says on the first
call that Slate cannot be reached; it starts faster when the server is up. When a proxy or a
network's sign-in page answers in Slate's place, the call fails and says so. Writes made this way are recorded with source `api` (they arrive
over REST); over HTTP they are `mcp`.

## How a call looks

```json
{"name": "slate_item",
 "arguments": {"action": "report",
               "params": {"id": "Ab12Cd34Ef56", "state": "working", "note": "On it"},
               "session_ref": "run-42"}}
```

- `action` picks the operation. A tool's schema is a `oneOf` of those actions under a
  root `type: object` (clients require an object at the root). Each branch lists only
  that action's fields. A tool with one action (`slate_checkin`, `slate_agents`,
  `slate_health`, `slate_batch`, `slate_events`) takes only `params`.
- `params` holds that action's fields; unknown fields are an error that names them.
- `session_ref` (optional, write tools) is recorded on every event the call writes.
- Results are JSON text with null fields dropped. Errors are tool results with
  `isError: true` and a plain-English message (not found, missing scope, rate limited...).
- Tool annotations mark read-only tools, so clients can auto-approve them.

## Resources

`slate://today` and `slate://item/{id}` render as Markdown for clients that read resources.
