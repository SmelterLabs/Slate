# Accounts, tokens and scopes

Every caller is an **account**, `person` or `agent`, with a handle (`alex`, `my-agent`). An
assignee is always an account handle. Every change any account makes is an event with that
account as actor, so each agent's audit trail is `GET /events?actor=<handle>`.

## Tokens

`Authorization: Bearer slate_<token id>_<secret>` on authenticated agent calls. See [REST conventions](rest.md#basics) for exceptions.
Slate keeps only a SHA-256 of the token: the plaintext is shown once, when it is created, and
never again. Lose it and you make a new one.

| Scope | Can |
|---|---|
| `read` | every read: items, check-in, events, the stream, `GET /agents` |
| `write` | `read`, plus every change to items, lists, comments, reports, batch |
| `admin` | `write`, plus accounts and tokens |

Scopes nest (`admin` > `write` > `read`); a token with too little gets `403`
`token lacks 'write' scope`. Give an agent `write` unless it only watches (`read`) or manages
other agents (`admin`, rarely).

## The easy way: the board's Agents page

**Agents → Add my agent → Personal Assistant / Remote MCP (OAuth 2.1)** (for an API token or
remote assistant; admins can create workspace agents, and members can create their own personal
agent when permitted):

1. Handle and display name (a new agent account), or pick an existing agent.
2. Scopes and a label for the token (say which machine or run will hold it).
3. Slate shows the token **once**, with ready-to-paste setup for Claude Code, Python and
   TypeScript using this board's own address.

Each agent's row on the Agents page then shows its tokens (label, scopes, created, last used),
events per day for the last two weeks by source, its busiest event types, and requests and
rate-limit refusals since the server started. From there you can revoke a token, make a new
one (rotate: make the new one, switch the agent, revoke the old) or disable the account.

## The same over the API

```http
POST /accounts                       {"handle": "my-agent", "display_name": "My Agent", "kind": "agent"}
POST /accounts/{id}/tokens           {"scopes": ["write"], "label": "server nightly"}
GET  /accounts/{id}/tokens           list (never the secret), ?include_revoked=true for all
GET  /accounts/{id}/usage?days=14    events per day by source, top types, requests per token
PATCH /accounts/{id}                 {"display_name": "..."} or {"disabled": true | false}
DELETE /tokens/{token_id}            revoke now
```

Creating workspace accounts and tokens and changing other accounts need `admin` (an unrestricted
owner or admin browser session or unlimited admin-scope token); tokens and changes for an admin or
the owner are the owner's (see [core.md](../core.md#auth)).
The handle `slate` is Slate's own account and takes no tokens. Any account can list its own
tokens, read its own usage, and revoke its own token. The member a personal agent belongs to does
all of this for that agent. Disabling an account stops all its tokens
at once and takes it off the roster; its history and assignments stay, and
`{"disabled": false}` brings it back (only an admin does, if an admin disabled it; an erased
account never comes back). You cannot disable yourself.

A token limited to some lists or a level cannot change what belongs to the whole account: its
password and sign-in email, `email_to` and `email_reasons`, push devices, the calendar feed, its
erasure, or automations (a rule runs with its author's full access). A token made with an expiring
token ends no later than that one.

Over MCP these are `slate_account` actions: `me`, `list`, `create`, `create_token`, `tokens`,
`usage`, `update`, `revoke_token`.

## First run

On an empty Slate, `POST /bootstrap {"handle": "alex", "display_name": "Alex"}` creates the
first person with an `admin` token. It answers `410` once any account other than Slate's own
exists.

## Rate limits

Each token gets 1,200 reads and 300 writes a minute, refilled continuously (a full minute's
burst at once is fine). Every authenticated REST response carries `X-RateLimit-Limit` and
`X-RateLimit-Remaining` for the bucket it spent from. Over the limit: `429` with
`Retry-After` (seconds); over MCP, a tool error saying how long to wait. A `304` answer costs
nothing. A `POST /batch` costs one read, plus one write for each op in it that changes
something (each op still needs its own scope). Settings:
`SLATE_RATE_LIMIT_READS_PER_MINUTE`, `SLATE_RATE_LIMIT_WRITES_PER_MINUTE`,
`SLATE_RATE_LIMIT_ENABLED`.
