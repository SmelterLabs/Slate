# Private shared projects and guest sessions

What a guest of a private section gets, how the browser session is minted, extended and
re-issued, and where the security contracts are. The permission model itself is
`docs/permissions.md`; the invitation/session contract is `docs/shared-project-collaboration.md`;
digest privacy and extraction bounds are `docs/collaboration-security.md`.

## Private shared projects

See [shared-project collaboration](shared-project-collaboration.md) for the invitation/session
security contract, section project home, scoped directory/event rules, and
sidebar behavior. Browser guests use expiring HttpOnly sessions; bearer tokens work alongside
them.

The guest invitation screen previews a valid unused link through `POST /api/v1/invitations/preview`
(subject to the same per-client attempt limiter and `Cache-Control: no-store`, returning `410` with
no names for invalid, used, revoked or expired links) so it can name the inviter, project, access
and sign-in handle in plain words and explain why setting an optional password helps on other
devices. When a link cannot be used, it offers **Already joined? Sign in** first and explains how
to add a device without a password; opening a new link clears prior errors. `invitationRecovery`
uses `ApiError.status`, not text matching. Missing invitation secrets are explained without
submitting. Signed-in persons with a browser session can mint a 1-hour single-use second-device
link via `POST /api/v1/me/device-link` (in **Settings → Account**), bound to their source session
and capped to the same scopes, `limit_json` and `session_expires_at` (never extending or raising
access, and revoked immediately on source sign-out or guest removal). See
`web/e2e/invitation-recovery.spec.ts` and `web/e2e/invite-and-second-device.spec.ts`.

**Sessions follow the shares, end visibly for guests, renew while used for Partners, and can be
extended or re-issued.**
`collaboration.accept` mints an owner/admin-invited guest's browser token with
`limit={"level": "edit"}` and no `section_ids` pin, so their reach is exactly the account's shares
(including `partner` shares on private sections) and a section shared later appears without a new
link (the live stream reloads on `share.*`). A browser token minted from a Partner-issued link is
pinned to `limit={"section_ids": [section.id], "level": "edit"}` so it can never reach another
project, and any such partner-minted sessions are revoked if an owner/admin invitation for that
guest is later accepted. `GET /me` carries `session_expires_at` for expiring guest cookie sessions and re-sets
the cookie's `max-age` on every browser load for all browser sessions (including Partners); the
sidebar footer shows "Access ends <date>" to non-partner guests. For an account holding a
`ShareLevel.partner` share on a private section (`access.has_partner_share`), browser sessions
have no fixed end date: active use slides the 30-day inactivity deadline forward from
`last_used_at` (`access.session_deadline`), `GET /me` and `GET /invitations` return
`session_expires_at: null`, and `service/sessions.py:notify_expiring` skips them (promoting a
guest refreshes active sessions and revokes any already-expired ones so they cannot revive;
demoting back to guest restores a 30-day end date; removing the partner revokes all browser
sessions across every device immediately). For expiring guests,
`service/sessions.py:notify_expiring` (Health key `sessions`) records `session.expiring` three
days before the end for the guest and for the inviter (falling back to the workspace owner if the
inviter was a Partner who has since been removed), inbox reason `access`, pushed by default,
idempotent through `tokens.expiry_notified_at` and re-armed by an extension. Routes
`POST /invitations/{id}/extend` (`session.extended`, +30 days from now, refused once cancelled or
signed out, and an admin's or the owner's only by someone who outranks them; a session that only
ran out is extended too, and a browser that still holds its cookie is back in) and
`POST /invitations/{id}/reissue` (a fresh single-use secret for the same guest and section,
`after.reissued_from`; the old link stays valid) are available to owners/admins, and to project
Partners for non-partner guests in their section (`reissue` only before the guest has joined and
only when the guest has no access outside that section), backing the **Extend 30 days** and
**Copy a link for another device** / **Copy a new link** buttons in `InvitationPanel.svelte`. Rows
show the person's name, Partner badge when applicable, inviter attribution (`invited_by_name` for
owners/admins, preserving the share's original creator or first accepted invitation so later
reissues never re-attribute a guest), device or date,
and session status (`Active · no end date` for live Partners; pending rows offer **Cancel
invitation**; live sessions offer **Sign out this device**, while **Remove** in
`ShareDialog.svelte` calls `DELETE /sections/{id}/access/{account_id}` to end the share, section
links, any unused links that person issued there, and—when no other shares remain—every browser
session across all devices; when removing a Partner, the owner sees an unchecked-by-default option
`remove_invited_guests` to also remove guests that Partner invited). `lib/collaboration.ts:inviteSecretFrom`
lets `board.signIn` accept a pasted invitation link (the installed app has no address bar)
through `POST /invitations/accept` in cookie mode. Gotcha: `GET /invitations` rows and `/me`
read the token row, so a sign-out shows as `session_revoked_at`; the panel reloads on
`invitation.*`, `session.extended`, `token.revoked`, `share.changed`, `share.revoked` and
`section.participants_changed`. Tests:
`tests/test_guest_sessions.py`, `tests/test_partner.py`, `tests/test_access_removal_and_private.py`,
`web/src/lib/collaboration.test.ts`, the pasted-link path in `web/e2e/collaboration.spec.ts`,
`web/e2e/partner.spec.ts`, and `web/e2e/access-removal-and-private.spec.ts`.

- **Project first page, guest menu and hidden assignees.** `GET /sections/{id}/project` also returns `invited_by_name` for a guest viewer (from their section invitation or share, only when created by a person) so a single-project guest lands on their project with a short welcome, a **Needs you here** list (open questions and tasks assigned to them, count matching rendered rows, or one plain sentence when empty), then tasks and pages; guests in several projects land on **My Work**. For everyone, tasks appear first above a compact foldable **Project home** panel remembered per person (`prefs.project_home_folded`). Guest menus omit **Repeating**, **Agents**, **Templates**, **Import CSV**, **External whiteboard settings**, **Save as template** and task-history **Revert** while keeping server permissions unchanged, and opening Chat waits for the channel list to open a readable channel instead of requesting `general`. On cards assigned to a workspace agent, `ItemOut.assigned_hidden` is `true` for guests so the UI shows **With the team** with no name, kind, count or activity; `GET /me` exposes `system_account_id` so Slate reminders and system events read **Slate** instead of **Someone**. Tests: `tests/test_guest_first_page_and_team_flag.py`, `web/e2e/guest-first-page.spec.ts`, `web/e2e/guest-nav.spec.ts`.

- **Sharing one workspace-agent answer with project guests.** Workspace-agent comments stay hidden from guests by default (`access.guest_visible_comment`). On cards in projects with person guests, `ActivityPanel.svelte` shows non-guests `"Guests can't see this"` with **Share with \<name\>** (or **Share with guests**), and `Composer.svelte` warns before sending when `@mention`ing or asking a guest while the newest workspace-agent answer is still hidden. `POST /comments/{id}/share` and `DELETE /comments/{id}/share` (`comments.share_comment`, `comments.unshare_comment`) require section-sharing authority (`AdminAuth`) and are governed by `agent_rules.ACTIONS["share"]` so agents are refused unless a person explicitly allowed `"share"`. Sharing sets `comments.shared_by_id`/`shared_at` in one change (`comment.shared` / `comment.unshared`, never sharing questions, run logs, card status or other answers). `access.scrub` is the single place rewriting a shared comment's `author_id`/`author_handle`/`author_kind` (and any `attachments.comment_id` pasted file's `uploaded_by`) to the sharer while nulling `shared_by_id`/`shared_at`/`run_steps`; `_guest_criteria` and `search.py` share `access.guest_visible_comment`, stored history hides `comment.shared`/`comment.unshared` from guests, and `EventGate._for_guest` projects live `comment.shared` as `item.commented` (under the sharer) and `comment.unshared` as `comment.deleted` so guests receive live updates with zero agent or hidden-state hint. Tests: `tests/test_share_agent_answer.py`, `tests/test_guest_boundary.py`, `web/e2e/share-agent-answer.spec.ts`.

- **Questions between people, Waiting on others, and scrubbed Inbox excerpts.** Replying to a person-to-person question in the board (through its **Reply** button, or via a plain comment when it is the only open person question to you on the card) passes `answers_comment_id` on `POST /items/{id}/comments` so the reply and `comment.resolved (reason: "answered")` commit in one change, with a visible **Keep it open** toggle above the composer; askers see **Answered** (`CommentOut.resolved_reason`) and one-click **Reopen** (`PATCH /comments/{id}`), while questions to/from agents and REST/MCP calls without `answers_comment_id` keep their existing rules. Typing `@name` of one person with `?` offers a non-automatic **Ask \<Name\>** toggle. `GET /today/waiting` (`today.waiting_on_others`) feeds **Waiting on others** on My Work (grouped by person, oldest first, folded when empty, people only, no notifications or badges). `GET /inbox` attaches a scrubbed `excerpt` via `access.scrub_excerpt` for comments, questions, doc comments and chat (returning `None` for hidden workspace-agent authors and stripping hidden `@handles`), and the sidebar badge and Inbox **Unread** tab count the same unread notifications (`isLoudEntry`). Tests: `tests/test_step6_questions_waiting_inbox.py`, `web/e2e/questions-waiting-inbox.spec.ts`.

## Who gives an agent work

`guests.may_reach` is the one rule, asked by every path that asks, assigns, hands over
(`waiting_on_account_id`), mentions, starts or approves for an agent:

- a project's guest never reaches a workspace agent (below);
- a member's **personal agent** (`owner_account_id`) takes work only from its owner, or from another
  personal agent of the same owner. It runs on the owner's computer with the owner's access, so an
  admin is refused too. A mention by anyone else notifies and wakes nothing, a list's default
  assignee passes it only its owner's cards, and a repeating rule or an automation assigns it only
  when its owner wrote the rule (for **Run now**, also pressed it).

What gives the agent no work asks `guests.refuse_guest` instead, so any member may answer a question
the agent asked them, stop its run on a card they can edit, or clear its expired badge. When its
owner gives it a card someone else wrote or edited, the brief quotes the text as information and
names the writers (`brief._other_writers`). The board offers only accounts its viewer can direct
(`mayDirect`, `board.pickable`). Tests: `tests/test_personal_agent_owner.py`.

## Members-only chat (workspace agents on a project)

A **workspace agent** is any agent account that is not a guest and not Slate's own account
(`models.SYSTEM_HANDLE`). `guests.workspace_agent` is that rule for an account in hand and
`guests.workspace_agents()` the same rule in SQL; nothing else spells it out. A project's own
agent is a guest. `Message.members_only`
is set at post time by `chat.members_only_post`: a
workspace agent's post, a non-guest's post that @mentions one, and every reply in a thread whose
root is members-only; an edit that adds such a mention sets it and nothing ever clears it.
Guests (`Access.role == guest`, people and agents) are filtered in `access.read_criteria`
(`_chat_visible(..., members)`, which also covers the Events table through its message-subject
clause) and in the live gate (`EventGate._members_only`, cached per message id, for every
`message.*` event). `ChatWake` rows of workspace agents are hidden from guests (no "is
working…" line), `collaboration.project` omits workspace agents from a guest's participants, and
`access._project_agents(guest=True)` gives a guest only guest agents' own chats (no door to a
workspace agent's `agent:<id>`), and `chatwake.on_mentioned` stops a guest's `@mention` of a
workspace agent from waking it and a members-only post from waking a guest agent. Tests:
`tests/test_members_only_chat.py`. `members_only` is a chat flag only: card comments and items
are work, not conversation, and follow the rule below.

## Guests never see a workspace agent

Guests see no trace of a workspace agent. `service/guests.py` holds the
rule and its write-side refusals (Ask, reassign, assign, Run now: `Forbidden` with a generic
message that never reveals workspace agents exist; a guest's
mentions of a workspace agent are dropped before they notify or wake, in card comments, doc
threads, page bodies and chat; a guest's reply is never its turn). On a card assigned to a
workspace agent a guest changes neither what it asks nor when it runs: the write check
(`access.check_object` → `refuse_steering`) refuses a guest's change to the title, body,
acceptance, due or start date, Later/Parked (`parked_until`, `parked_note`), its repeating rule or
a checklist, clearing who it waits on (unless that is the guest), and bringing it back once
closed, archived or trashed (a list's closed status made open counts), with a message that names
nobody, so text a guest wrote never becomes the agent's instructions and a guest never opens its
due gate. A guest may still close it.

The same holds the long way round. An automation that a guest wrote, or that a guest's change set
off, assigns no workspace agent, reopens or reschedules no task of one, and mentions none
(`automations._refuse_for_guest`, `_mute`). A repeating rule files its cards as whoever wrote it,
whoever closes the last one or presses Run now (`recurrences._filer`), so a guest's rule never
files as a member. A guest cannot replace or clear a workspace agent's badge, give a new list a
note or filing defaults, or put a card in a workspace agent's `pool`. A retry after a failed run
asks only the agent that failed. Where a member hands a guest's words to an agent (assigning it
the card, making the card repeat, turning a chat message into a task), the brief quotes them as
the guest's (`brief._guest_writers`).

Tests: `tests/test_guest_steering.py`, `tests/test_guest_reach.py`. Read side, guests only:
`access._guest_criteria` hides Comment and DocComment rows by or addressed to a workspace agent,
its CommentReaction and MessageReaction rows, its ItemAssignee rows and its events. What others
did that tells of it is one rule, `_shown_to_guests`, asked by history and by the live gate alike:
the events of comments by or addressed to it (a member's answer to its question included), an
`item.assigned` whose only change is a workspace agent, its reminders, and its
supervision, wake and run transitions recorded under someone else (`_hidden_agent_transition`):
`item.retries_paused` and `item.retries_resumed`,
`item.run_requested`, `item.stop_requested`, and `item.approval_decided` whose `after.for` targets
only workspace agents (for any reason: `now`, `due`, `retry`, `stalled`), `doc.mentioned_agent` /
`message.mentioned_agent` targeting only workspace agents (one whose runner cannot take it is named in
`capability_mismatches`, which a guest's copy of a mixed mention loses with the entry), `doc.agent_turn` / `message.agent_turn`
for workspace agents, `doc.mentioned` mentioning only workspace agents, `item.reported` whose
`after.by` is a workspace agent (including `lease_expired`) or whose `after.state` returns to
`idle` from a workspace agent `before.by`, and `item.work_finished` whose `after.agent_id` is a
workspace agent (with historical reconciled rows lacking `after.agent_id` resolved through
`after.through` on `item.work_started` and failing closed when ambiguous); `items.views` drops its
agent badge, session links, waits and `created_by` (guest views are never cached:
`item_cache.render`), and `doc_pages._visible_editors` resolves `updated_by` to the last
visible editor so workspace-agent saves do not surface as `edited by Someone`.

What a visible row says about a workspace agent is blanked in one place, `access.scrub`: its id
becomes null, its handle too under a key that holds one (`_HANDLE_KEYS`), and its id, its handle or
an entry naming it (a rule's or a view's condition on it) drops out of a list (so mixed-target
events drop workspace agents from `after.for`, `after.nudge`, and `after.notify` while keeping
project guest agents intact).
`access.event_snapshots` applies it to every stored event's `before` and `after`, and
`core.event_payload` (the only way an event leaves the service layer; `EventOut` accepts no
stored row) blanks a workspace agent's `actor_id`, so history, `GET /events`, the audit log and
its CSV, the inbox, the activity feed, the check-in, a guest agent's work context and the export
all carry the same scrub. Views that hold account ids call it too: checklist entries, pages
(`created_by`, `updated_by`, versions, revisions), a task's body versions, comments and files,
saved views, automations, the export's raw rows (whose tags are
`tags.list_tags`, and whose links leave out an end the reader cannot see). The live gate
`EventGate._for_guest` asks `_shown_to_guests` about the stored event, lets through only a
workspace agent's plain edits to the work (`_AGENT_EDITS`, with its `actor_id` blanked; any other
type is dropped, a new one too), applies the same target rules to messages with no stored event,
and runs `_scrubbed` on what is left. `EventGate.load` resets `_agents` and
`_agent_handles` on every reload so open guest streams pick up newly created or promoted
workspace agents without reconnecting. `tests/test_guest_boundary.py` calls every GET route as a guest person
and as a guest agent and fails when a workspace agent's handle or id appears, or words that passed
between it and a member, so a new route cannot forget the rule. `tests/test_guest_sight.py` holds
the live gate to what history shows. Other tests: `tests/test_members_only_chat.py`,
`tests/test_guest_steering.py`, `tests/test_guest_chat.py`, `tests/test_guest_doors.py` (event
replay and error messages), `tests/test_revert_guest.py`.

**Words that leave the chat or a private list.** A task made from a members-only message in a list
a guest reads takes only a title of its own, not the message, its files or a link to it
(`chat.make_task`). A file moved to Docs & Files from a private list stays in that list, and a page
in a private list does not become a drawer. A member made a guest has their own agents turned off
(`permissions.set_role`); one an admin turns back on sees what its person sees.

## Digest privacy and extraction bounds

Digest privacy and hostile DOCX bounds: [security contract](collaboration-security.md).
Historical digest snapshots are projected for the current reader without changing stored
events; scoped counts describe retained snapshot entries, not unverifiable old totals.
DOCX extraction is a streaming, budgeted XML target, not repeated descendant traversal.
