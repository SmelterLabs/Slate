# Permissions: roles, sharing, private lists, limited tokens, audit log

`service/access.py` and what it enforces, how every read and write is filtered, the live
gate, and the audit log. The guest-session contract is `docs/collaboration.md`.

## Permissions: roles, sharing, private lists, limited tokens, audit log

`service/access.py` (the rules and the two hooks), `service/permissions.py` (roles, shares, privacy
writes), `service/audit.py`, `api/permissions.py`, MCP `slate_share` and `slate_audit`, board
`components/members/`, `components/audit/`, `ShareDialog.svelte`, `lib/permissions.ts`.

- **Model.** `accounts.role` (owner, admin, member, guest), `sections.private`, `lists.private`,
  `shares(account_id, scope_kind section|list, scope_id, level view|comment|edit|partner)`,
  `tokens.limit_json` (`{section_ids, list_ids, level}`). Owner/admin see everything; members
  everything not private; guests only shares. A section share covers its non-private lists; a list
  share reaches into a private list. Shares only add. The account `POST /bootstrap` creates is
  the owner.
- **Project Partner (`ShareLevel.partner`).** Partner belongs to the share on a private section,
  not to the account's workspace role; everywhere else the person remains a guest (or whatever
  workspace role they hold). `partner` is accepted only on `scope_kind: "section"` where
  `sections.private` is true and only for active `person` accounts (never agents, never lists,
  never non-private sections; turning `private` off downgrades any `partner` shares on that
  section to `edit` in the same change). A list inherits at most `edit` from a section share, and
  member-owned personal agents never inherit `partner` authority. On their partner section, a
  partner can edit everything in the project, see who has access (`GET /sections/{id}/access`,
  omitting workspace agents), view and manage non-partner guest invitations for that section
  (`GET`/`POST /invitations`, `/extend`, `/reissue` before the guest joins, `DELETE`), adjust
  existing non-partner guests' section share levels (`view|comment|edit`), and remove non-partner
  guests from that section (`DELETE /sections/{id}/access/{account_id}`). Partners can only issue
  or reissue links for new guests or unjoined guests they themselves invited (never for an account
  an owner or admin has invited or shared, or once the guest has joined or holds access elsewhere),
  and any unused partner-issued link stops working (`410`) as soon as that changes. A session
  minted from a partner-issued link is an ordinary guest session: it follows the account's shares,
  so a `partner` share or another project the owner grants later takes effect in it at once. A
  partner cannot extend or revoke the session of a guest who holds a share in another project,
  remove or change the owner, an admin, a workspace member, a project agent, themselves or another
  partner; grant
  `partner`; invite workspace members/admins or enumerate accounts outside their section; toggle
  `private`; manage list-level shares; share any agent elsewhere; or reach any workspace setting,
  other section or workspace agent. Product rule 12 holds identically for partners: workspace
  agents remain invisible and their answers reach partners only when explicitly shared by an
  owner or admin. Every check is enforced in `service/access.py` (`Access.is_partner`,
  `require_section_manager`, `check_object`) across REST, MCP (`slate_share`) and the live
  stream (`EventGate` reloads on promotion and narrows/closes on demotion or removal).
- **Roles and shares over REST** (`api/permissions.py`): `GET /members` (admin: role, share count,
  last activity, plus `invited_by_partner` and `invited_by_name` for guest people originally
  invited by a non-admin Partner, which `ShareDialog.svelte` uses to warn admins before sharing
  another project with that guest), `PUT /accounts/{id}/role` (admin), `GET /accounts/{id}/access`
  (`permissions.effective`; an admin, or the account itself; a personal agent's owner reads the
  same through its effective-access preview), `GET /shares` (admin), `PUT /shares` (`level` null
  revokes; admin, or a project Partner for existing non-partner guests in their section),
  `DELETE /shares/{id}` (admin, or Partner for a non-partner guest's section share),
  `GET /sections/{id}/access` (admin, or Partner on that section; includes `handle`,
  `display_name`, `kind`, `role`, `invited_by_id`, `invited_by_name`) and
  `GET /lists/{id}/access` (admin; `permissions.who_can_see`: each account's level and `via` role,
  section or share), `DELETE /sections/{id}/access/{account_id}`
  (`permissions.remove_from_section`: admin, or Partner removing a non-partner guest in their
  section; deletes the account's shares in that section, cancels its invitations for that section
  and any unused invitations it issued there, and—when it is a guest with no remaining shares
  elsewhere—revokes all of its browser sessions on all devices in one change; when an owner or
  admin removes a Partner, guests that Partner invited keep their access by default unless
  `remove_invited_guests=true` is passed), and `GET /sections/{id}/private-preview` /
  `GET /lists/{id}/private-preview` (`permissions.private_preview`: admin; lists workspace members
  and agents who would lose access and have active work there—assigned, asked or watching—plus the
  count of other accounts losing access). `PATCH /sections/{id}` and `PATCH /lists/{id}` with
  `private: true` accept an optional `keep_account_ids` list to grant direct `edit` shares and turn
  `private` on in one atomic change; plain `private: true` without `keep_account_ids` removes
  default access for all unshared members and workspace agents (assigned agents without a share
  are no longer offered their cards). Nobody changes their own role; only the owner makes or
  unmakes an owner or admin, and making someone owner turns the old owner into an admin in the
  same change. A share change on a section also records `section.participants_changed`, and removing
  a section share cancels that account's unused invitation links there (`permissions.retire_links`).
- **Enforcement is not in the routes.** `api.auth` and the MCP `LocalBackend` call `access.bind()`,
  which puts an `Access` on the request's session (`session.info["slate_access"]`). Then two hooks
  on every `Session` (`slate.db`) do the work: `read_criteria` (do_orm_execute) adds
  `with_loader_criteria` for items, lists, sections, chat messages, events, and every table with an
  `item_id` or `list_id` column (found by walking the mappers), so any ORM read (search, check-in,
  export, audit, batch) only returns rows the caller can see; `core.Change` calls
  `access.check_object()` / `check_record()` on every create/set/delete/record, so a write below the
  needed level raises `Forbidden` (403). Unseen rows are absent (404), never "forbidden" (no
  existence leak). Needed level: `comment` for comments, reactions and chat; `view` for watching,
  reminders, read marks and favorites; `edit` otherwise; moving an item checks the destination list
  too, and moving a list checks edit on the list and on both the old and new sections.
- **Low cost for unrestricted callers.** `attach()` always binds `CALLER_KEY` on the session so `read_criteria()` can still filter personal events and private saved views (including for owners and admins), using per-caller criteria caches and falling back to the full criteria set when referenced tables cannot be narrowed. An owner or admin with an unlimited token (or a member with nothing private anywhere, checked via one `EXISTS` query per request) skips the share-set criteria.
- **Criteria are lambdas** (`lambda c: c.list_id.in_(lists)`): plain expressions do not follow
  aliases (`statuses AS item_status` breaks them), and lambdas bind the closure values as
  parameters so the compiled-statement cache stays shared (a test runs two guests back to back).
- **A row that belongs to a task is checked by one lookup** of that task (`access._item_seen`, a
  correlated `EXISTS` on its primary key: `_has`), and a link by one for each end: both must be
  visible. `IN (SELECT every visible task)` there makes a card's read cost the whole board, and two
  of them on a link make SQLite try every pair of visible tasks. The hops go the same way: an event
  to its task or message, a reaction or a file to its comment, attachment or message, and, for a
  guest, an event to the comment it is about (`_hidden_comment`). Deleted agent comments are the
  exception, listed once per statement: finding one by its subject would read a card's whole
  history for each of its events.
- **Token scopes never outrank the role.** `accounts._lookup` drops `admin` from a non-admin's token
  (it becomes write) and from any limited token; `create_token` does the same at mint time. `GET
  /me` returns `access` (all, level, manage, limited, general, sections, lists); the board reads it
  to hide what it cannot do, the server enforces regardless.
- **Who counts as an admin: one rule.** `access.grants_admin(role, scopes, limit)`: an owner or
  admin account, through a token with the `admin` scope and no list or section limit. Every check
  asks it: `access.is_admin(session)` (reads the bound caller, `session.info["slate_caller"]`,
  which `attach` keeps even for an unrestricted caller; with no bound caller it is the named
  account's role, else Slate's own session), `access.require_admin`, `Principal.is_admin` and
  `Access.is_admin`; `GET /me` `access.manage` is the same answer. So the same owner on a write
  token, or on a list-limited one, acts as a member. Never test "no `Access` on the session" for
  admin: an unrestricted member has none either.
- **Live paths.** The SSE stream builds an `access.EventGate` per connection: replays read through
  the caller's filter, live events pass `gate.allows()` (item -> list cache; message events by
  `after.channel`), and the gate reloads on `share.*`, `account.role_changed`, `list.*`,
  `section.*`. Web Push uses the same gate for the subscription's owner. The
  board reloads `/me` and its data when an event changes its own access
  (`lib/permissions.affectsMyAccess`). The replay and the gate agree: a restricted member with
  General gets `tag.*` and `account.*` from both.
- **Personal events** (`access.is_personal`: `account.prefs_changed`, `account.digest`,
  `channel.read`, `item.read`, `inbox.*`, `push.*`, `token.*`, `favorite.*`,
  `session.*`, `agent.connection_*`, `message.file_uploaded|discarded` (a file not posted yet) and
  the historical `webhook.*`) are about one account's own
  settings and bookkeeping. Only that
  account and an admin read them, whatever else the caller reaches and whether or not anything is
  private: a criterion `read_criteria` adds for every bound non-admin caller (`_owned`: the
  subject is the caller, the payload's `account_id` is, or the subject is a token,
  favorite or push device it owns), and `EventGate._owns` for live events. `health.*` and
  `updates.*` are an admin's alone, and an unshared template's `template.*` its owner's
  (`_template_events`).
- **Chat.** `parse_channel` 404s a channel the caller cannot read; General is hidden from guests and
  list-limited tokens; a section seen only through one of its lists has no section channel.
- **A project agent stays in one project.** A list shared with one cannot move to another section
  until that share is removed (`lists._refuse_followed_chat`): its chat would go along.
- **A project agent's chat starts at its share.** `agent:<id>` is one
  global channel, so a guest or limited token that reaches an agent through `Access.agents` (an
  agent shared into a section or list it sees) reads it only from the share's `created_at` on:
  `Access.agent_since` (`_project_agents`, the earliest live share; revoke-and-regrant starts the
  clock over). The read filter's `_chat_visible` expresses that in SQL (an `EXISTS` on `shares`, so
  a share granted after the access was computed still counts), used for `messages` and for message
  events (so the stream's replay and the audit log agree); `EventGate._allows_outer` compares the
  live payload's `at` with `Access.agent_chat_since(channel)`. The agent itself, members and admins
  read the whole chat. `ChatWake` rows have no date and keep the plain channel rule.
- **Docs.** A page's level is its top page's place (`access.doc_place`, read past the filter with
  autoflush off): the list's level, else the section's (0 if the section is only seen through a
  list), else the workspace's (members yes; guests and list-limited tokens no). The read filter uses
  a recursive CTE (`_visible_docs`) to hand the top page's place down to subpages, and filters
  `doc_versions`/`doc_files` by it. Creating, editing, archiving and moving need edit; a move checks
  both the old and new place. The stream gate caches doc -> place and clears it on `doc.moved`.
- **Sections.** Guests and list-limited tokens cannot create sections or change a section's
  `position` (`check_object`), even in a section they edit; editing a section's own fields needs
  edit on it. A section editor may add lists to it.
- **NULL-scoped rows are General's too.** A row with `list_id IS NULL` or `item_id IS
  NULL` (workspace-wide automations and their webhook URLs, automation runs with no item) is
  visible only with General access: `and_(is NULL, general)`. `Automation` has its own criteria:
  its list, else its `section_id` among the caller's sections at view or better, else General. `View` is
  filtered by its scope (`list`/`section` the caller sees; `everything` for General; the caller's
  own views; and `SEED_VIEWS`, Slate's landing views, for everyone, so `#/today` keeps working for a
  guest). A view with `shared` false is its owner's alone, admins included: a `View` criterion and
  a `view.*` event criterion for every bound caller, and `EventGate._sees_view`. Changing or
  archiving a view is for its owner or an admin, a landing view for an admin only
  (`views._require_may_change`). The owner of a shared view who can no longer edit where it is
  shared can only stop sharing it. `DocTag` follows the doc (`_visible_docs`).
- **Tags.** The catalog is workspace-wide and `item_tags.tag_id` cascades, so
  renaming, recolouring, merging or deleting a tag touches items outside a restricted caller's reach
  with no event for those rows: `tags.update_tag`, `merge_tag` and `delete_tag` call
  `access.require_admin` (an admin by the rule above; members are refused whether or not
  anything is private).
  Creating a tag and applying it are not admin-only (`Tag` is in `_GUEST_GLOBAL`). `tags.list_tags`
  gives a restricted caller only the tags on an item or doc it can see (the `ItemTag`/`DocTag`
  criteria do the work) plus those it created (`tag.created` events by it, read unrestricted). The
  board's tag manager hides rename/merge/delete and the colour swatch below `canManage`.
- **Watchers and reminders.** `watchers._someone` and `reminders.add_reminder` let a
  caller below edit on the item's list act only on itself; naming someone else needs edit
  (`require_list_level`). Being removed as a watcher by someone else is inbox reason `watching`
  (`item.unwatched` whose `before` is you; `inbox.entries` adds the condition).
  `items.resolve_account` resolves a handle for a restricted caller only within
  `access.participant_ids()` and answers `no account '<ref>'` for both unknown and out-of-reach
  handles, so watch/assign/reminder references cannot enumerate accounts. A caller that asks about
  certain accounts passes them (`among`): the cards in reach are read only when a role or a share
  does not already settle every one of them. `GET /stats` is gated like
  `/health` (`health.require_viewer`): it names the database file and counts accounts.
- **Audit log.** `GET /audit` (filters: actor, actor_kind, source, type with `prefix.`,
  item/list/section, since/until, q; cursor `before`), `/audit/facets`, `/audit.csv` (50,000 rows),
  `POST /audit/revert-preview` and `POST /audit/revert-run`.
  It reads the events table through the same filter, so non-admins see their lists' history plus
  their own actions. `audit.VERBS` turns event types into the one-line summary; `audit._rows`
  attaches `run_key` / `run_label` (from `session_ref` or agent work windows) and `reversibility` /
  `external_effects` (`webhook`, `email`, `push`, omitted for guests and never exposing URLs or
  addresses). The `source`
  filter separates the board from agents: `api/auth.py` `request_source` records `ui` only when a
  REST call authenticates via an unrestricted `slate_session` human browser cookie (cookie guests
  included) and carries both `X-Slate-Client: browser` and `X-Slate-Source: ui`; every other REST
  call (API bearer tokens, OAuth tokens, limited tokens, agent tokens) is `api`, and no header can
  claim `mcp` or `system`.
- **Bypass on purpose:** `access.unrestricted(session)` for reads that must see the whole table
  (computing someone else's access, the gate's item lookup). Scheduler, CLI and services called
  directly in tests have no `Access` at all.
- **Gotcha:** a new table with an `item_id` or `list_id` column is filtered automatically; a new
  table scoped some other way (like chat's `channel`) needs its own criteria in `read_criteria` and
  a branch in `check_object`.
- **One hop away.** `CommentReaction`, `AttachmentBlob`, `MessageReaction` and `MessageFile` have
  no `item_id` or channel to classify by: `read_criteria` follows the hop to their comment,
  attachment or message (an unsent chat file is its uploader's alone).
- **Saved views.** `views._may_share`: a view's scope must exist and be visible to the caller
  (404 otherwise), and a guest or list-limited token shares a view only in a list or section it
  can edit; anywhere else, the workspace-wide Everything scope included, its view is saved as its
  own (`shared: false`).
- **A project's next step** (`sections.next_step_for`) is chosen among the cards the caller can
  see, never chosen over all cards and dropped afterwards.
- **Rows that act on their scope.** An automation runs as
  the system agent over everything in its scope, so `check_object` makes a restricted caller scope
  it to a list or section it can edit (`access.check_scope`); a workspace-wide rule needs
  unrestricted access, and `run_now` needs edit on the item's list. The generic `list_id` branch
  also checks the destination of a `list_id` set (so a recurrence rule cannot be moved into a
  view-only list), and a `move_list` action needs edit on its target list when the rule is
  created or changed (`automations.clean_actions`). `EventGate.load` treats a disabled account or a revoked token as no
  access. The item cache holds one view for everyone; a restricted caller is given it only when it sees
  every item and message the view names, and a guest never (`item_cache.render`; "Who the cached view
  is for" in [`fast-lane.md`](fast-lane.md)).
- **Links.** Blocking a task needs edit on that task as well as on the one that blocks it. An event
  about a link leaves out the id of a task the reader cannot see (`access._visible_links`).
- **Templates** copy tasks, so a token limited to some lists neither sees nor saves one.
- **Webhook addresses.** An automation's `webhook` action URL often carries a secret, so only the
  rule's author and admins read it in full; anyone else who sees the rule or its
  `automation.*` events gets `scheme://host[:port]` (`access.masked_hook_urls`,
  `hook_urls_for`), in stored and live events alike.
- **Member-owned BYO personal agents.** Workspace members (not guests or agents) can register
  their own personal agent (`POST /me/agents`, `GET /me/agents`) and connect it
  (`POST /agent-connections/pairings`, `POST /accounts/{id}/tokens`), controlled by the workspace
  `allow_member_byo` toggle in `GET`/`PUT /settings/agents` (enabled by default). A personal agent
  carries `accounts.owner_account_id` and optional `accounts.scope_json` (`section_ids`, `list_ids`,
  `level`, `denied_actions`). Its effective access is always the intersection of (a) the owning
  member's current project/list/section access, (b) the narrower list/section/level/action
  boundaries in `scope_json` (plus any `Token.limit_json`), and (c) the workspace admin deny-list.
  A personal agent never receives workspace `admin` scope; narrowing or revoking the owner's shares
  or disabling the owner immediately narrows or stops the agent (including live SSE streams via
  `EventGate`). The owning member manages it as an admin manages any agent: its name, scope and
  delivery (`PATCH /accounts/{id}`), tokens, usage and connections. `GET /agents` names the owner
  (`account.owner_account_id`, null to a caller who does not see that member), and the board shows
  the controls by it (`canManageAgent`). Owning members can always disable their personal agent,
  revoke its tokens, and disconnect its connections even when `allow_member_byo` is turned off; one an admin disabled
  stays off until an admin turns it back on. No agent changes its own `scope_json`, and an agent
  whose scope names lists, sections or a level is never an admin, whatever its role
  (`access.scope_narrows`). Only the owner gives it work or approves its commands
  ([Who gives an agent work](collaboration.md#who-gives-an-agent-work)).
- **Effective-access preview.** `GET /accounts/{id}/effective-access` (optional `?token_id=`)
  returns the exact active projects/lists with levels, actions allowed/denied (annotated by
  `workspace` or `owner`), and active human-sign-off rules (`hold_done`, `completion_mode`,
  `runtime_approvals`) for an account or credential. Accessible to an admin, the owning member of a
  personal agent, or the account itself (a limited token previews only its own credential).
- **Tests:** `tests/test_permissions.py` (roles, shares, private places, limited tokens, the
  audit log), `tests/test_partner.py` (Partner level, sliding renewal, guest management, forbidden
  actions, owner keep/remove invited guests, REST/MCP/live-stream parity), `tests/test_byo_personal_agents.py` (member-owned BYO personal agents, permission
  ceiling, effective-access preview, capability-aware dispatch), `tests/test_access_model.py` (who is an admin), `tests/test_stream_gate.py`,
  `tests/test_security_regressions.py` (owner protection, automation permissions),
  `tests/test_scope_leftovers.py` (saved views, next step), `tests/test_service_accounts.py`,
  `tests/test_api_auth.py`, `web/e2e/permissions.spec.ts`, `web/e2e/partner.spec.ts`.

## Agent action deny-list ("Agents may not…")

`service/agent_rules.py`, `api/settings.py` (`GET/PUT /settings/agents`), MCP `slate_account
agent_rules` / `set_agent_rules`, board `components/members/AgentRules.svelte` (Settings → Agent
rules), `lib/permissions.ts` (`toggleDenied`, `changesAgentRules`).

Everything above limits what a token *reaches*. This limits what an **agent** may *do* at all:
one workspace rule, so an agent on an unlimited admin token, or a project agent a guest is
driving, cannot take an action the owner has ruled out. People are not limited by it, owners and
admins included, but an assistant a person connected through OAuth is, whichever account it acts
as (`tokens.oauth_client`). An invitation link signs its holder in, so issuing one needs both
`share` and `tokens` open.

- **Vocabulary** (`agent_rules.ACTIONS`, fixed; each key names the event types it covers,
  `type:field` where one type means several things):

  | Key | Covers |
  |---|---|
  | `delete` | `item.purged` (purge, empty the trash), `item.attachment_removed`, `doc.deleted`, `doc.file_removed` |
  | `trash` | `item.trashed` |
  | `archive_structure` | `section.archived`, `list.archived` |
  | `share` | `share.granted`/`changed`/`revoked`, `invitation.created`/`revoked`, `session.extended`, `account.role_changed`, `section.updated:private`, `list.updated:private`, `comment.shared`, `comment.unshared` |
  | `tokens` | `token.created`/`revoked`, `agent.connection_created`/`revoked`, `account.created`/`disabled`/`enabled`/`erased` |
  | `automations` | `automation.created`/`updated`/`deleted`/`secret_rotated` |
  | `export` | `GET /export` (JSON, CSV), `GET /audit.csv`, and `/admin/backup`: a read, checked in `export.py` and `audit.py` |

- **Default** with no row: `delete`, `archive_structure`, `share`, `tokens` denied. Stored as
  one `workspace_settings` row (key `agents.denied`, a JSON list). `GET` says `default: true`
  until someone saves.
- **Enforcement** is in the single change path: `core.Change.create/set/delete/record` call
  `agent_rules.check(session, actor, type, field=, obj=)` before `check_object()` /
  `check_record()`, so REST, MCP `LocalBackend` and batch are all covered and no route checks
  anything. An agent actor (account kind `agent`) doing a covered write under a denied key gets
  `Forbidden("agents may not <verb> here (workspace rule)")` (403). The lookup only happens for
  covered event types, so other writes pay nothing.
- **Not checked:** Slate's own work (an actor with source `system`, or the `slate` account:
  the trash purge after its days, automations, due events); consequences written with
  `Change.derive`; an agent revoking its *own* token or connection, or removing an attachment it
  uploaded itself (`_OWN_OK`); `item.deleted`, which is only the
  creator's 10-minute undo of a task it just filed (`items.delete_item`), not a delete of
  anything someone else owns.
- **Changing it:** `PUT /settings/agents {denied: [...]}` replaces the list (owner or admin
  *person*; an agent is refused even with the admin role). It is a `settings.changed` event
  (`field` `agents.denied`, `before`/`after` the lists) with its actor; saving the same list
  records nothing. The stream gate hides it from restricted callers; `AgentRules` reloads
  on it.
- **Gotcha:** a new destructive event type is not covered until its type is added to a key in
  `ACTIONS`; `export` is the one read, so a new export path calls `agent_rules.check_read`.
- Tests: `tests/test_agent_rules.py`.
