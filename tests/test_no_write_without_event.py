"""AGENTS.md rule 3, proven by walking the service package.

Every public function in `slate.service.*` must be classified below. A new function that is not
classified fails `test_every_service_function_is_classified`, so its author has to decide: is it
a read, or a mutation (then add a scenario that calls it)? Each mutation scenario must leave at
least one new event row whose actor is the caller. The flush guard (test_service_core) covers
writes that bypass these functions entirely.
"""

from __future__ import annotations

import base64
import hashlib
import importlib
import inspect
import pkgutil
from collections.abc import Callable

import pytest
from sqlalchemy import func, select

import slate.service
from slate import webpush
from slate.models import Event, Source
from slate.service import (
    accounts,
    agent_rules,
    ai_settings,
    aiadd,
    attachments,
    automations,
    chat,
    chat_files,
    checklists,
    comments,
    custom_fields,
    doc_files,
    doc_pages,
    doc_threads,
    favorites,
    inbox,
    items,
    links,
    lists,
    oauth,
    permissions,
    push,
    recurrences,
    reminders,
    reports,
    sections,
    tags,
    trash,
    updates,
    views,
    watchers,
    work,
    workspace_settings,
)
from slate.service.core import Actor

READS = {
    "slate.service.item_reads": {"comment_dots"},
    # AI add: context, prompt, parsing and provider checks read only; `commit` is in MUTATIONS.
    "slate.service.aiadd": {
        "cli_prompt",
        "call_model",
        "clean",
        "enabled",
        "fallback_parse",
        "first_sentence",
        "model_name",
        "parse_async",
        "prepare",
        "prompt",
        "provider",
        "queued",
        "reset_rate_limits",
        "test_connection",
    },
    "slate.service.ai_settings": {
        "bridge_headers",
        "require_admin_person",
        "cli_detected",
        "detected_bridge_url",
        "discover_models",
        "is_active",
        "oauth_start",
        "refresh_chatgpt_token",
        "resolve",
        "secret_key_ready",
        "slot_active",
        "status_reason",
        "view",
    },
    "slate.service.connections": {
        "view",
        "list_connections",
        "capabilities_summary",
        "dispatch_mismatch",
    },
    # Registrations, pending consents and codes live in memory; only the token is a row.
    "slate.service.oauth": {
        "approve_consent",
        "authenticate_consent_cookie",
        "bind_consent_session",
        "consent_context",
        "deny_consent",
        "get_client",
        "get_pending",
        "normalize_scopes",
        "register_client",
        "reset",
        "start_authorize",
        "validate_code_challenge",
        "validate_redirect_uri",
        "verify_pkce",
    },
    "slate.service.workspace_settings": {"get_schedule", "sync_from_db"},
    "slate.service.collaboration": {
        "whiteboard_url",
        "project",
        "send_invite_email",
        "preview",
        "list_invitations",
    },
    "slate.service.catchup": {"changes_card", "missed"},
    "slate.service.guests": {
        "workspace_agent",
        "is_guest",
        "read_here",
        "viewer_is_guest",
        "workspace_agent_ids",
        "workspace_agents",
        "may_reach",
        "guest_barred",
        "refuse",
        "refuse_guest",
        "reachable_handles",
    },
    "slate.service.permissions": {
        "list_shares",
        "effective",
        "who_can_see",
        "members",
        "private_preview",
    },
    "slate.service.audit": {"page", "facets", "export_csv", "external_effects_of"},
    "slate.service.revert": {"is_reversible_event", "preview_run"},
    "slate.service.accounts": {
        "list_accounts",
        "get_account",
        "account_count",
        "has_scope",
        "hash_token",
        "get_prefs",
        "list_tokens",
        "list_sessions",
        "unrevoked_sessions",
        "unrevoked_exchanged_from",
        "has_joined",
        "is_default_guest_browser",
        "token_is_limited",
        "require_account_power",
        "ends_at",
        "init_bootstrap_secret",
        "current_bootstrap_secret",
        "clear_bootstrap_secret",
        "timezone_of",
        "timezone_name",
        "require_self_or_admin",
        "require_self_owner_or_admin",
        "is_owner_of",
        "list_personal_agents",
        "usage",
        # Writes only Token.last_used_at, the one listed bookkeeping exemption (core.BOOKKEEPING).
        "resolve_token",
        "authenticate",
        "principal_for_token_id",
        "touch_token",
        "needs_touch",
    },
    "slate.service.human_auth": {
        "normalize_email",
        "hash_password",
        "verify_password",
        "require_full_power",
        "send_magic_link_email",
        "oidc_enabled",
        "oidc_provider_label",
        "oidc_start",
    },
    "slate.service.oauth_server": {
        "list_clients",
    },
    "slate.service.templates": {
        "template_view",
        "list_templates",
        "get_template",
    },
    "slate.service.importer": {
        "preview_csv",
    },
    "slate.service.feeds": {
        "get_active_feed",
        # Writes only CalendarFeed.last_used_at, listed in core.BOOKKEEPING.
        "render_ics_for_token",
    },
    "slate.service.sections": {
        "free_slug",
        "get_section",
        "list_sections",
        "next_step_for",
        "section_views",
        "list_projects",
    },
    "slate.service.lists": {
        "can_file_inbox",
        "get_list",
        "inbox_list_id",
        "list_lists",
        "on_work_list",
        "statuses_of",
        "statuses_by_list",
        "resolve_status",
        "require_tasks",
        "valid_default_assignee",
    },
    "slate.service.custom_fields": {
        "field_view",
        "get_field",
        "fields_by_list",
        "list_fields",
        "values_for_items",
        "item_values",
    },
    "slate.service.tags": {"normalize", "list_tags", "get_tag", "usage_counts"},
    # The deny-list check runs inside every change (core.Change); it only reads.
    "slate.service.agent_rules": {
        "denied",
        "owner_denied",
        "effective_denied",
        "allow_member_byo",
        "view",
        "covering",
        "check",
        "check_read",
    },
    "slate.service.updates": {
        "active_run_count",
        "clear_cache",
        "format_version",
        "poll",
        "require_admin_person",
        "channel",
        "status",
        "validate_ref",
        "apply_update",
    },
    "slate.service.links": {"links_of", "blocked_item_ids"},
    # Builds item views it is missing with items.views(); writes only its in-memory cache.
    "slate.service.item_cache": {"render", "warm", "trim"},
    "slate.service.items": {
        "depth_of",
        "descendants_of",
        "descendant_levels",
        "resolve_account",
        "get_item",
        "views",
        "item_events",
        "body_versions",
        "comments_of",
        "subtasks_of",
        "item_detail",
        "query_items",
        "priority_sort_key",
    },
    "slate.service.comments": {
        "answered_of",
        "ask_headline",
        "ask_view",
        "authorizing",
        "check_share",
        "mentions_of",
        "typed_in_charge",
        "get_comment",
        "clean_emoji",
        "comment_snippet",
        "latest_comments_of",
        "mentions_in",
        "not_about_deleted_comment",
        "reactions_of",
        "resolved_reasons_of",
        "comment_views",
        "run_steps_of",
        "seen_of",
        "open_asks",
        "asks_of",
        "authors_of",
        "reply_target",
    },
    "slate.service.chat": {
        "members_only_post",
        "place",
        "parse_channel",
        "get_message",
        "item_refs",
        "readable",
        "message_views",
        "messages",
        "thread",
        "unread",
        "unread_messages",
        "read_check",
        "list_channels",
        "agent_turns",
        "channel_view",
        "default_title",
        "writable",
        "muted_channels",
    },
    "slate.service.chat_files": {"view", "files_of", "unsent", "get_file"},
    "slate.service.checklists": {"get_checklist", "get_entry", "checklists_of"},
    "slate.service.attachments": {
        "check_storage",
        "check_written",
        "decode_base64",
        "get_attachment",
        "attachment_views",
        "attachments_of",
        "read_bytes",
        "split_pasted",
        "clean",
    },
    "slate.service.watchers": {"watchers_of", "watcher_ids", "auto_watches"},
    "slate.service.reports": {
        "flag_of",
        "holds_done",
        "check_url",
        "done_status",
        "check_thread",
        "thread_of",
        "first_line",
        "with_thread_ref",
        "check_ask",
        "standing_line",
        "refuse_person_wait",
    },
    "slate.service.work": {
        "refuse_asked_close",
        "lease_seconds",
        "check_later",
        "last_failure",
        "unanswered_ask",
        "asked_turn",
        "may_close_asked",
        "turn_asks",
        "turn_messages",
        "turn_control",
        "run_log",
        "is_running",
        "pending_asks",
        "eligible",
        "is_takeable",
        "remaining",
        "lease_view",
        "lease_state",
        "context",
        "held_by",
        "attempts_by",
        "retry_info",
        "holds",
        "live_activity",
        "as_event",
        "may_free_work",
        "agent_assignees",
        "nudge_fields",
    },
    "slate.service.agents": {"roster", "plan"},
    "slate.service.search": {"search"},
    "slate.service.turns": {
        "live",
        "lease_view",
        "remaining",
        "state",
        "turn_view",
        "doc_turns",
        "section_around",
        "held_by",
    },
    "slate.service.brief": {"brief", "closing_line", "default_ask", "files_note", "quoted"},
    "slate.service.checkin": {"checkin", "queue", "why"},
    "slate.service.activity": {"activity"},
    "slate.service.favorites": {"list_favorites", "get_favorite", "favorite_out"},
    "slate.service.attention": {
        "loudness",
        "event_level",
        "quiet_until",
        "open_questions",
        "original_event",
        "pending",
        "released",
        "latest_cursor",
        "collect_event",
    },
    "slate.service.inbox": {
        "entry_view",
        "follows",
        "follows_among",
        "person_recipients",
        "reason_for",
        "entries",
        "unread_count",
        "made_wait",
        "waits_among",
        "waiting_covers",
        "runs_behind",
    },
    "slate.service.today": {
        "today",
        "sweep",
        "waiting_on_others",
        "lead_days_for",
        "sweep_weekday_for",
        "is_parked",
        "is_later",
        "is_stale",
    },
    "slate.service.trash": {"purge_due_at"},
    "slate.service.export": {
        "scope_of",
        "filename",
        "export_json",
        "export_csv",
        "csv_cell",
        "backup_to",
    },
    "slate.service.views": {
        "can_edit",
        "validate_config",
        "view_out",
        "get_view",
        "list_views",
    },
    "slate.service.due": {"pending_stages"},
    "slate.service.automations": {
        "send",
        "catalog",
        "clean_trigger",
        "clean_conditions",
        "clean_actions",
        "get_automation",
        "list_automations",
        "run_stats",
        "describe",
        "automation_view",
        "automation_views",
        "list_runs",
        "run_views",
        "trigger_fires",
        "conditions_hold",
        "signing_secret",
    },
    "slate.service.doc_pages": {
        "all_docs",
        "ancestors",
        "backlinks",
        "body_ref",
        "depth",
        "diff",
        "doc_out",
        "doc_ref",
        "doc_summary",
        "drawer_listing",
        "embeds_in",
        "fresh_doc",
        "get_doc",
        "get_version",
        "height",
        "in_scope",
        "kind_counts",
        "list_docs",
        "live",
        "outline",
        "parse_facts",
        "pinned_first",
        "place",
        "renumber",
        "replace_section",
        "root_of",
        "section_documents",
        "siblings",
        "snippet",
        "summaries",
        "sync_links",
        "tags_of",
        "templates",
        "top_of",
        "tree_order",
        "unified",
        "version_out",
        "versions_of",
    },
    "slate.service.doc_files": {
        "created_from_name",
        "current_revisions",
        "date_in_name",
        "extract",
        "file_out",
        "file_rows",
        "get_file",
        "get_revision",
        "revision_out",
        "revision_row",
        "revisions_of",
        "text_kind",
    },
    "slate.service.doc_threads": {
        "activity",
        "comments_of",
        "compare",
        "counts",
        "current_revision",
        "get_comment",
        "view",
        "views",
    },
    "slate.service.health": {
        "require_viewer",
        "report",
        "summary",
        "worst",
        "backup_status_path",
    },
    "slate.service.reminders": {
        "effective_at",
        "reminder_view",
        "reminders_of",
        "upcoming",
        "digest_settings",
        "digest_for",
    },
    "slate.service.push": {
        "subscription_view",
        "endpoint_allowed",
        "list_subscriptions",
        "notification_for",
        "reasons_for",
        "watch_verb",
    },
    "slate.service.email": {"address", "confirmation", "compose", "reasons_for", "seen", "seen_by"},
    "slate.service.recurrences": {
        "can_edit",
        "get_recurrence",
        "list_recurrences",
        "occurrences",
        "next_occurrences",
        "default_lead_days",
        "recurrence_view",
        "render",
        "preview",
        "describe_rule",
        "next_after_done",
        "upcoming",
    },
}

# The change path itself and its helpers: not mutations of Slate data on their own.
INFRASTRUCTURE = {
    # Mention hooks run inside the original post or page change. Heartbeat moves only a lease.
    "slate.service.chatwake": {"on_posted", "on_mentioned"},
    "slate.service.turns": {"on_doc_mentioned", "wake_mentioned", "heartbeat", "end", "fold"},
    # Called inside a comment or item change (it takes the `cx`); each file records its own
    # `item.attachment_added` (tests/test_inline_media.py).
    "slate.service.attachments": {"attach_pasted"},
    # Called inside the change that closes a card (it takes the `cx`); each question it closes
    # records its own `comment.resolved` (tests/test_assigned_comments.py).
    "slate.service.comments": {"close_open_asks"},
    # Called inside an item, assignment or comment change (it takes the `cx`); each watcher it
    # adds records its own `item.watched` (field "auto", tests/test_watchers.py).
    "slate.service.watchers": {"auto_watch"},
    # Called inside a share change or an invitation cancel (it takes the `cx`); each link it
    # retires records its own `invitation.revoked` (tests/test_invitation_links.py).
    "slate.service.permissions": {"retire_links"},
    # A pure check on a status or tag colour, called by those write paths before their change:
    # it touches no row, so it records nothing itself.
    "slate.service.colors": {"clean_color"},
    "slate.service.core": {
        "check_session_ref",
        "apply_change",
        "one_change",
        "jsonable",
        "snapshot",
        "event_payload",
        "guard_flush",
        "guard_bulk",
        "guard_cursor",
        "write_lock_stats",
        "in_change",
        # Writes only the `last_used_at` columns listed in core.BOOKKEEPING.
        "stamp_used",
    },
    "slate.service.bus": set(),
    "slate.service.errors": set(),
    # The permission hooks (read filter, write check) and their helpers.
    "slate.service.access": {
        "count_events",
        "effective_preview",
        "agent_projects",
        "guest_visible_comment",
        "has_partner_share",
        "hidden_agents",
        "is_token_expired",
        "reading_as",
        "require_section_manager",
        "scrub",
        "scrub_excerpt",
        "session_deadline",
        "shown_to_guest",
        "visible_session_expires_at",
        "attach",
        "refresh",
        "bind",
        "participant_ids",
        "check_object",
        "check_record",
        "compute",
        "doc_place",
        "doc_place_of",
        "digest_snapshot",
        "event_snapshots",
        "hook_urls_for",
        "masked_hook_urls",
        "reads_hook_urls",
        "webhook_host",
        "current",
        "level_rank",
        "read_criteria",
        "require_admin",
        "require_admin_person",
        "require_list_level",
        "check_scope",
        "unrestricted",
        "caller",
        "grants_admin",
        "scope_narrows",
        "refuse_steering",
        "without_identity",
        "is_admin",
        "is_personal",
        "levels_on",
    },
    # Take an open Change (`cx`); they only run inside another mutation's apply_change().
    "slate.service.lists": {"move_item_to_status"},
    "slate.service.custom_fields": {"cleanup_item_values"},
    # Runs inside the change that marks an instance done (move_item_to_status).
    "slate.service.recurrences": {"on_item_done"},
    # Runs inside bootstrap's change (it takes the `cx`), recording settings.changed.
    "slate.service.workspace_settings": {"apply_bootstrap_timezone"},
    # Runs inside a status change (move_item_to_status), recording item.reported.
    "slate.service.reports": {"clear_flag", "hold_agent_close"},
    # Runs at the end of every apply_change(), adding item.blocked / item.unblocked to it.
    "slate.service.links": {"settle"},
    # Engine cursors, poison-event quarantine and bookkeeping replays/outbox delivery.
    "slate.service.cursors": {
        "engine_cursor",
        "follow",
        "quarantine_event",
        "list_quarantined",
        "replay_quarantined",
    },
    "slate.service.automations": {"drain_webhook_outbox"},
    "slate.service.health": {"replay_quarantined"},
}


def _setup(db):
    account, _, plaintext = accounts.bootstrap(
        db, handle="alex", display_name="Alex", seed_starter=False
    )
    actor = Actor(account_id=account.id, source=Source.api, session_ref="walk")
    return actor, accounts.resolve_token(db, plaintext)


def _create_account(db, actor, principal):
    accounts.create_account(db, actor, handle="agent", display_name="Agent", kind="agent")


def _create_token(db, actor, principal):
    accounts.create_token(db, actor, account_id=actor.account_id, scopes=["read"])


def _revoke_token(db, actor, principal):
    token, _ = accounts.create_token(db, actor, account_id=actor.account_id, scopes=["read"])
    accounts.revoke_token(db, actor, token_id=token.id, by=principal)


def _section(db, actor):
    return sections.create_section(db, actor, name="Personal", audience="personal")


def _list(db, actor):
    return lists.create_list(db, actor, section_id=_section(db, actor).id, name="Todo")


def _item(db, actor, **fields):
    return items.create_item(db, actor, list_id=_list(db, actor).id, title="Thing", **fields)


def _custom_field(db, actor, list_id=None, **kw):
    kw.setdefault("name", "Stage")
    kw.setdefault("field_type", "text")
    return custom_fields.create_field(db, actor, list_id or _list(db, actor).id, **kw)


def _view(db, actor):
    return views.create_view(
        db, actor, name="Mine", scope_kind="list", scope_id=_list(db, actor).id, config={}
    )


def _comment(db, actor):
    return comments.add_comment(db, actor, _item(db, actor).id, body_md="hi @alex")


def _message(db, actor):
    return chat.post(db, actor, f"list:{_list(db, actor).id}", body_md="hi @alex")


def _checklist(db, actor):
    return checklists.create_checklist(db, actor, _item(db, actor).id, name="List", items=["a"])


def _entry(db, actor):
    return checklists.add_entry(db, actor, _checklist(db, actor).id, title="call")


def _chat_file(db, actor):
    return chat_files.upload(db, actor, "general", filename="a.png", data=b"png")


def _attachment(db, actor):
    return attachments.add_attachment(
        db, actor, _item(db, actor).id, filename="a.txt", data=b"hello"
    )


def _doc(db, actor, **kw):
    kw.setdefault("title", "Plan")
    return doc_pages.create_doc(db, actor, **kw)


def _archived_doc(db, actor):
    return doc_pages.archive_doc(db, actor, _doc(db, actor).id)


def _doc_file(db, actor):
    return doc_files.add_file(db, actor, _doc(db, actor).id, filename="a.png", data=b"png")


def _doc_comment(db, actor, **kw):
    return doc_threads.add_comment(db, actor, _doc(db, actor).id, body_md="hi", **kw)


def _suggestion(db, actor):
    doc = _doc(db, actor, body_md="Price 12")
    return doc_threads.add_comment(
        db, actor, doc.id, body_md="x", anchor={"quote": "12"}, suggestion_md="14"
    )


def _file_doc(db, actor):
    doc = _doc(db, actor, kind="file", title="Spec")
    doc_files.add_revision(db, actor, doc.id, filename="s.pdf", data=b"%PDF", note="first")
    return doc


def _rule(db, actor):
    return recurrences.create_recurrence(
        db, actor, list_id=_list(db, actor).id, title_template="Trash {date}", rrule="FREQ=DAILY"
    )


def _adopt(db, actor):
    rule = _rule(db, actor)
    item = items.create_item(db, actor, list_id=rule.list_id, title="Trash", due_at="2030-01-09")
    return recurrences.adopt_instance(db, actor, rule.id, item.id)


def _automation(db, actor):
    return automations.create_automation(
        db,
        actor,
        name="Tag shipped",
        list_id=_list(db, actor).id,
        trigger={"type": "status_changed", "to_kind": "done"},
        actions=[{"type": "add_tag", "tag": "shipped"}],
    )


def _reminder(db, actor):
    return reminders.add_reminder(db, actor, _item(db, actor).id, at="2030-01-09T15:00:00Z")


def _trashed(db, actor):
    return trash.trash_item(db, actor, _item(db, actor).id)


def _subscribe(db, actor, endpoint="https://push.example.com/abc"):
    return push.subscribe(
        db,
        actor,
        endpoint=endpoint,
        p256dh=webpush.b64url(b"\x04" + b"\x01" * 64),
        auth=webpush.b64url(b"\x02" * 16),
        label="Phone",
    )


def _pin(db, actor):
    return favorites.add_favorite(db, actor, kind="list", target_id=_list(db, actor).id)


def _reorder(db, actor):
    lst = _list(db, actor)
    first = favorites.add_favorite(db, actor, kind="list", target_id=lst.id)
    second = favorites.add_favorite(db, actor, kind="section", target_id=lst.section_id)
    return favorites.reorder_favorites(db, actor, [second.id, first.id])


def _unlink(db, actor):
    a, b = _linked(db, actor)
    links.remove_link(db, actor, a.id, kind="blocks", other_id=b.id)


def _linked(db, actor):
    a = _item(db, actor)
    b = items.create_item(db, actor, list_id=a.list_id, title="Other")
    links.add_link(db, actor, a.id, kind="blocks", other_id=b.id)
    return a, b


def _guest(db, actor):
    return accounts.create_account(
        db, actor, handle="guest", display_name="Guest", kind="person", role="guest"
    )


def _share(db, actor, principal):
    return permissions.share(
        db,
        actor,
        by=principal,
        account_id=_guest(db, actor).id,
        scope_kind="list",
        scope_id=_list(db, actor).id,
        level="view",
    )


def _invite(db, actor, principal):
    from slate.service import collaboration

    section = sections.create_section(db, actor, name="Customer", audience="work")
    permissions.set_private(
        db, actor, by=principal, scope_kind="section", scope_id=section.id, private=True
    )
    return collaboration.issue(
        db, actor, by=principal, section_id=section.id, handle="invited-guest", display_name="Guest"
    )


def _revoke_invitation(db, actor, principal):
    from slate.service import collaboration

    row, _ = _invite(db, actor, principal)
    collaboration.revoke(db, actor, by=principal, invitation_id=row.id)


def _reissue_invitation(db, actor, principal):
    from slate.service import collaboration

    row, _ = _invite(db, actor, principal)
    return collaboration.reissue(db, actor, by=principal, invitation_id=row.id)


MUTATIONS: dict[str, dict[str, Callable]] = {
    "slate.service.aiadd": {
        "commit": lambda db, a, p: aiadd.commit(
            db,
            a,
            aiadd.prepare(db, a, _list(db, a).id, "Water the plants.", {}),
            {"title": "Water the plants", "body_md": ""},
        ),
    },
    "slate.service.connections": {
        # Issuer at exchange, exact agent at heartbeat/revoke, no supplied session_ref:
        # test_connection_lifecycle_events_have_exact_actor_and_no_session_input.
        "issue": None,
        "exchange": None,
        "heartbeat": None,
        "revoke": None,
    },
    "slate.service.collaboration": {
        "issue": _invite,
        "revoke": _revoke_invitation,
        "accept": None,  # guest/ui actor rather than issuer; test_collaboration checks attribution
        # Needs an accepted (guest-attributed) invitation first: tests/test_guest_sessions.py
        # checks the admin's `session.extended`.
        "extend": None,
        "reissue": _reissue_invitation,
        # Guest actor rather than admin; tests/test_invite_preview_and_device_link.py
        # checks attribution.
        "issue_device_link": None,
    },
    "slate.service.human_auth": {
        # Tested end-to-end with event attribution in tests/test_human_auth_and_security.py.
        "set_password": None,
        "set_email": None,
        "login_with_password": None,
        "close_other_ways_in": None,
        "request_magic_link": None,
        "verify_magic_link": None,
        "oidc_complete": None,
    },
    "slate.service.oauth_server": {
        # Tested end-to-end with event attribution in tests/test_human_auth_and_security.py.
        "register_client": None,
        "revoke_client": None,
        "authorize": None,
        "exchange_code": None,
    },
    "slate.service.templates": {
        # Tested end-to-end with event attribution in tests/test_onboarding_and_pm_essentials.py.
        "save_task_template": None,
        "save_list_template": None,
        "apply_template": None,
        "delete_template": None,
    },
    "slate.service.importer": {
        # Tested end-to-end with event attribution in tests/test_onboarding_and_pm_essentials.py.
        "import_csv": None,
    },
    "slate.service.feeds": {
        # Tested end-to-end with event attribution in tests/test_onboarding_and_pm_essentials.py.
        "create_or_rotate_feed": None,
        "revoke_feed": None,
    },
    "slate.service.sessions": {
        # Records as the `slate` system agent from the scheduler: tests/test_guest_sessions.py.
        "notify_expiring": None,
    },
    "slate.service.permissions": {
        "set_role": lambda db, a, p: permissions.set_role(
            db, a, by=p, account_id=_guest(db, a).id, role="member"
        ),
        "share": _share,
        "revoke_share": lambda db, a, p: permissions.revoke_share(
            db, a, by=p, share_id=_share(db, a, p).id
        ),
        "remove_from_section": lambda db, a, p: (
            (sec := _section(db, a)),
            (guest := _guest(db, a)),
            permissions.share(
                db,
                a,
                by=p,
                account_id=guest.id,
                scope_kind="section",
                scope_id=sec.id,
                level="edit",
            ),
            permissions.remove_from_section(db, a, by=p, section_id=sec.id, account_id=guest.id),
        ),
        "set_private": lambda db, a, p: permissions.set_private(
            db, a, by=p, scope_kind="list", scope_id=_list(db, a).id, private=True
        ),
    },
    "slate.service.links": {
        "add_link": lambda db, a, p: _linked(db, a),
        "remove_link": lambda db, a, p: _unlink(db, a),
    },
    "slate.service.inbox": {
        "mark": lambda db, a, p: inbox.mark(db, a, cleared=True, everything=True),
    },
    "slate.service.favorites": {
        "add_favorite": lambda db, a, p: _pin(db, a),
        "remove_favorite": lambda db, a, p: favorites.remove_favorite(db, a, _pin(db, a).id),
        "reorder_favorites": lambda db, a, p: _reorder(db, a),
    },
    "slate.service.attention": {"escalate": None, "release": None},
    # Act as the `slate` system account: covered in test_due_events.py & test_s6_planning.py.
    "slate.service.due": {
        "system_actor": None,
        "emit_due_events": None,
        "run_due_checks": None,
        "retry_failed_runs": None,
        "clear_stale_badges": None,
        "poke_stalled": None,
        "unpark_due": None,
    },
    "slate.service.automations": {
        "create_automation": lambda db, a, p: _automation(db, a),
        "update_automation": lambda db, a, p: automations.update_automation(
            db, a, _automation(db, a).id, {"enabled": False}
        ),
        "delete_automation": lambda db, a, p: automations.delete_automation(
            db, a, _automation(db, a).id
        ),
        "rotate_secret": lambda db, a, p: automations.rotate_secret(db, a, _automation(db, a).id),
        # Act as the `slate` system agent (session_ref automation:<id>); the run log rows are
        # bookkeeping. Covered in tests/test_automations.py.
        "system_actor_for": None,
        "run_rule": None,
        "run_now": None,
        "start": None,
        "process": None,
    },
    "slate.service.doc_files": {
        "promote_attachment": lambda db, a, p: doc_files.promote_attachment(
            db, a, _attachment(db, a).id
        ),
        "add_file": lambda db, a, p: _doc_file(db, a),
        "remove_file": lambda db, a, p: doc_files.remove_file(db, a, _doc_file(db, a).id),
        "add_revision": lambda db, a, p: _file_doc(db, a),
        "restore_revision": lambda db, a, p: doc_files.restore_revision(
            db, a, _file_doc(db, a).id, 1
        ),
        "pin_revision": lambda db, a, p: doc_files.pin_revision(db, a, _file_doc(db, a).id, 1),
        "unpin_revision": lambda db, a, p: doc_files.unpin_revision(
            db, a, doc_files.pin_revision(db, a, _file_doc(db, a).id, 1).id
        ),
    },
    "slate.service.doc_pages": {
        "pin_to_top": lambda db, a, p: doc_pages.pin_to_top(db, a, _file_doc(db, a).id),
        "unpin_from_top": lambda db, a, p: doc_pages.unpin_from_top(
            db, a, doc_pages.pin_to_top(db, a, _file_doc(db, a).id).id
        ),
        "to_drawer": lambda db, a, p: doc_pages.to_drawer(
            db, a, _doc(db, a, section_id=_section(db, a).id).id
        ),
        "create_doc": lambda db, a, p: _doc(db, a),
        "update_doc": lambda db, a, p: doc_pages.update_doc(
            db, a, _doc(db, a).id, {"body_md": "x"}
        ),
        "restore_version": lambda db, a, p: doc_pages.restore_version(db, a, _doc(db, a).id, 1),
        "duplicate_doc": lambda db, a, p: doc_pages.duplicate_doc(db, a, _doc(db, a).id),
        "create_task": lambda db, a, p: doc_pages.create_task(
            db, a, _doc(db, a, list_id=_list(db, a).id).id, title="Call"
        ),
        "move_doc": lambda db, a, p: doc_pages.move_doc(
            db, a, _doc(db, a).id, {"parent_id": _doc(db, a).id}
        ),
        "archive_doc": lambda db, a, p: _archived_doc(db, a),
        "unarchive_doc": lambda db, a, p: doc_pages.unarchive_doc(db, a, _archived_doc(db, a).id),
        "delete_doc": lambda db, a, p: doc_pages.delete_doc(db, a, _archived_doc(db, a).id),
        "ask_again": lambda db, a, p: (
            _create_account(db, a, p),
            doc_pages.ask_again(db, a, _doc(db, a, body_md="Check @agent").id, "agent"),
        ),
    },
    "slate.service.doc_threads": {
        "add_comment": lambda db, a, p: _doc_comment(db, a),
        "edit_comment": lambda db, a, p: doc_threads.edit_comment(
            db, a, _doc_comment(db, a).id, body_md="changed"
        ),
        "resolve_comment": lambda db, a, p: doc_threads.resolve_comment(
            db, a, _doc_comment(db, a, anchor={"quote": "Plan"}).id
        ),
        "reopen_comment": lambda db, a, p: doc_threads.reopen_comment(
            db,
            a,
            doc_threads.resolve_comment(db, a, _doc_comment(db, a, anchor={"quote": "Plan"}).id).id,
        ),
        "assign_comment": lambda db, a, p: doc_threads.assign_comment(
            db, a, _doc_comment(db, a).id, "alex"
        ),
        "accept_suggestion": lambda db, a, p: doc_threads.accept_suggestion(
            db, a, _suggestion(db, a).id
        ),
    },
    "slate.service.trash": {
        "trash_item": lambda db, a, p: trash.trash_item(db, a, _item(db, a).id),
        "restore_item": lambda db, a, p: trash.restore_item(db, a, _trashed(db, a).id),
        "trash_items": lambda db, a, p: trash.trash_items(db, a, [_item(db, a)]),
        "restore_items": lambda db, a, p: trash.restore_items(db, a, [_trashed(db, a)]),
        "purge_item": lambda db, a, p: trash.purge_item(db, a, _trashed(db, a).id),
        "empty_trash": lambda db, a, p: (_trashed(db, a), trash.empty_trash(db, a)),
        # Runs as the `slate` system agent: covered in tests/test_trash.py.
        "purge_expired": None,
    },
    "slate.service.health": {
        # Records as the `slate` system agent from the scheduler: covered in tests/test_health.py.
        "record_change": None,
    },
    "slate.service.reminders": {
        "add_reminder": lambda db, a, p: _reminder(db, a),
        "remove_reminder": lambda db, a, p: reminders.remove_reminder(db, a, _reminder(db, a).id),
        # Record as the `slate` system agent: covered in tests/test_reminders.py.
        "fire_reminders": None,
        "send_digests": None,
        # Writes inside a recurrence's change (`cx.create`): covered in tests/test_recurrences.py.
        "copy_due_alerts": None,
    },
    "slate.service.push": {
        "subscribe": lambda db, a, p: _subscribe(db, a),
        "unsubscribe": lambda db, a, p: push.unsubscribe(db, a, _subscribe(db, a).id),
        "unsubscribe_endpoint": lambda db, a, p: push.unsubscribe_endpoint(
            db, a, _subscribe(db, a).endpoint
        ),
        # The engine: bookkeeping on the subscription and on `push_deliveries` (the receipts
        # table is the delivery log, core.BOOKKEEPING_MODELS), and `push.expired` as its owner
        # with source `system`. Covered in tests/test_push.py and tests/test_push_retry.py.
        "process": None,
        "send_test": None,
    },
    "slate.service.email": {
        # The engine: bookkeeping on `email_deliveries` only (core.BOOKKEEPING_MODELS) and the
        # `email` cursor; send_test writes nothing. Covered in tests/test_email_notify.py, and
        # confirm (it needs the mailed code first) in tests/test_signin_limits.py.
        "process": None,
        "send_test": None,
        "confirm": None,
    },
    "slate.service.accounts": {
        "create_account": _create_account,
        "create_personal_agent": lambda db, a, p: accounts.create_personal_agent(
            db, a, by=p, handle="my-agent", display_name="My agent"
        ),
        "create_token": _create_token,
        "create_browser_session": lambda db, a, p: accounts.create_browser_session(
            db, a, account_id=a.account_id
        ),
        "exchange_session": None,  # covered in test_human_auth_and_security: creates its own actor
        "revoke_token": _revoke_token,
        "revoke_all_sessions": lambda db, a, p: (
            accounts.create_browser_session(db, a, account_id=a.account_id),
            accounts.revoke_all_sessions(db, a, account_id=a.account_id, by=p),
        ),
        "delete_account": lambda db, a, p: accounts.delete_account(
            db,
            a,
            account_id=accounts.create_account(
                db, a, handle="tempuser", display_name="Temp", kind="person"
            ).id,
            by=p,
        ),
        # CLI recovery writes as owner with source `system` (test_human_auth_and_security.py).
        "reset_owner": None,
        "set_prefs": lambda db, a, p: accounts.set_prefs(db, a, {"theme": "dark"}),
        "set_timezone": lambda db, a, p: accounts.set_timezone(
            db, a, account_id=a.account_id, timezone="America/New_York", by=p
        ),
        "seed_starter_workspace": lambda db, a, p: accounts.seed_starter_workspace(db, a),
        "update_account": lambda db, a, p: accounts.update_account(
            db,
            a,
            account_id=accounts.create_account(
                db, a, handle="agent2", display_name="Agent 2", kind="agent"
            ).id,
            by=p,
            display_name="Renamed",
            disabled=True,
        ),
        "bootstrap": None,  # covered separately: it creates its own actor
    },
    "slate.service.sections": {
        "create_section": lambda db, a, p: _section(db, a),
        "update_section": lambda db, a, p: sections.update_section(
            db, a, _section(db, a).id, name="Home"
        ),
    },
    "slate.service.lists": {
        "create_list": lambda db, a, p: _list(db, a),
        "set_inbox_list": lambda db, a, p: lists.set_inbox_list(db, a, _list(db, a).id),
        "update_list": lambda db, a, p: lists.update_list(db, a, _list(db, a).id, name="Later"),
        "set_statuses": lambda db, a, p: lists.set_statuses(
            db, a, _list(db, a).id, [{"name": "todo"}, {"name": "done", "kind": "done"}]
        ),
    },
    "slate.service.custom_fields": {
        "create_field": lambda db, a, p: _custom_field(db, a),
        "update_field": lambda db, a, p: custom_fields.update_field(
            db, a, _custom_field(db, a).id, name="Phase"
        ),
        "reorder_fields": lambda db, a, p: (
            (lst := _list(db, a)),
            (f1 := _custom_field(db, a, lst.id, name="First")),
            (f2 := _custom_field(db, a, lst.id, name="Second")),
            custom_fields.reorder_fields(db, a, lst.id, [f2.id, f1.id]),
        ),
        "delete_field": lambda db, a, p: custom_fields.delete_field(db, a, _custom_field(db, a).id),
        "set_item_values": lambda db, a, p: (
            (it := _item(db, a)),
            (f := _custom_field(db, a, it.list_id, name="Owner note")),
            custom_fields.set_item_values(db, a, it.id, {f.id: "ready"}),
        ),
        "set_item_value": lambda db, a, p: (
            (it := _item(db, a)),
            (f := _custom_field(db, a, it.list_id, name="Count", field_type="number")),
            custom_fields.set_item_value(db, a, it.id, f.id, 3),
        ),
    },
    "slate.service.agent_rules": {
        "set_denied": lambda db, a, p: agent_rules.set_denied(db, a, ["export"]),
    },
    "slate.service.tags": {
        "create_tag": lambda db, a, p: tags.create_tag(db, a, name="h3"),
        "ensure_tags": lambda db, a, p: tags.ensure_tags(db, a, ["h3", "ai"]),
        "update_tag": lambda db, a, p: tags.update_tag(
            db, a, tags.create_tag(db, a, name="h3").id, name="h4"
        ),
        "merge_tag": lambda db, a, p: tags.merge_tag(
            db,
            a,
            items.update_item(db, a, _item(db, a).id, {"tags": ["h3", "ai"]}) and "h3",
            into="ai",
        ),
        "delete_tag": lambda db, a, p: tags.delete_tag(
            db, a, items.update_item(db, a, _item(db, a).id, {"tags": ["h3"]}) and "h3"
        ),
    },
    "slate.service.items": {
        "create_item": lambda db, a, p: _item(db, a, body_md="first"),
        "split": lambda db, a, p: items.split(db, a, _item(db, a).id, [{"title": "a"}]),
        "update_item": lambda db, a, p: items.update_item(
            db, a, _item(db, a).id, {"body_md": "x", "status": "done", "due_at": "2026-11-01"}
        ),
        "archive_item": lambda db, a, p: items.archive_item(db, a, _item(db, a).id),
        "unarchive_item": lambda db, a, p: items.unarchive_item(
            db, a, items.archive_item(db, a, _item(db, a).id).id
        ),
        "delete_item": lambda db, a, p: items.delete_item(db, a, _item(db, a).id),
        "bulk_update": lambda db, a, p: items.bulk_update(
            db, a, [_item(db, a).id], {"priority": "high"}
        ),
    },
    "slate.service.views": {
        "create_view": lambda db, a, p: _view(db, a),
        "update_view": lambda db, a, p: views.update_view(db, a, _view(db, a).id, {"name": "B"}),
        "set_archived": lambda db, a, p: views.set_archived(db, a, _view(db, a).id, archived=True),
        # Bootstrap seeds the landing views, so a second call has nothing to make:
        # test_bootstrap_writes_events_attributed_to_the_new_account checks those events.
        "seed_default_views": None,
    },
    "slate.service.comments": {
        "add_comment": lambda db, a, p: comments.add_comment(db, a, _item(db, a).id, body_md="hi"),
        "edit_comment": lambda db, a, p: comments.edit_comment(
            db, a, comments.add_comment(db, a, _item(db, a).id, body_md="hi").id, body_md="yo"
        ),
        "react": lambda db, a, p: comments.react(db, a, _comment(db, a).id, emoji="👍"),
        "unreact": lambda db, a, p: comments.unreact(
            db, a, comments.react(db, a, _comment(db, a).id, emoji="👍").id, emoji="👍"
        ),
        "assign_comment": lambda db, a, p: comments.assign_comment(
            db, a, _comment(db, a).id, "alex"
        ),
        "resolve_comment": lambda db, a, p: comments.resolve_comment(
            db,
            a,
            comments.add_comment(db, a, _item(db, a).id, body_md="?", assignee="alex").id,
        ),
        "delete_comment": lambda db, a, p: comments.delete_comment(
            db, a, comments.react(db, a, _comment(db, a).id, emoji="👍").id
        ),
        "answer": lambda db, a, p: comments.answer(
            db,
            a,
            comments.add_comment(
                db,
                a,
                _item(db, a).id,
                body_md="Go?",
                assignee="alex",
                ask=reports.check_ask("Go?", ["Yes", "No"]),
            ).id,
            option="Yes",
        ),  # fmt: skip
        # Need a workspace-agent comment first (whose event actor is the agent);
        # tests/test_share_agent_answer.py checks the admin's `comment.shared` / `comment.unshared`.
        "share_comment": None,
        "unshare_comment": None,
    },
    "slate.service.chat": {
        "post": lambda db, a, p: _message(db, a),
        "edit": lambda db, a, p: chat.edit(db, a, _message(db, a).id, body_md="yo"),
        "delete": lambda db, a, p: chat.delete(db, a, _message(db, a).id),
        "react": lambda db, a, p: chat.react(db, a, _message(db, a).id, emoji="👍"),
        "unreact": lambda db, a, p: chat.unreact(
            db, a, chat.react(db, a, _message(db, a).id, emoji="👍").id, emoji="👍"
        ),
        "make_task": lambda db, a, p: chat.make_task(db, a, _message(db, a).id),
        "mark_read": lambda db, a, p: chat.mark_read(db, a, _message(db, a).channel),
        "mark_all_read": lambda db, a, p: _message(db, a) and chat.mark_all_read(db, a),
        "set_muted": lambda db, a, p: chat.set_muted(db, a, "general", muted=True),
    },
    "slate.service.chat_files": {
        "upload": lambda db, a, p: _chat_file(db, a),
        "discard": lambda db, a, p: chat_files.discard(db, a, _chat_file(db, a).id),
        # Scheduler hook, as the `slate` system agent: covered in tests/test_chat_files.py.
        "sweep_unsent": None,
    },
    "slate.service.turns": {
        # Each records message.agent_turn or doc.agent_turn with the agent, system or person
        # as actor. Covered in tests/test_chat_wake.py, test_doc_wake.py and test_turn_recovery.py.
        "take": None,
        "finish": None,
        "reconcile": None,
        "retain_late_result": None,
        "expire": None,
        "clear": None,
    },
    "slate.service.checklists": {
        "create_checklist": lambda db, a, p: _checklist(db, a),
        "update_checklist": lambda db, a, p: checklists.update_checklist(
            db, a, _checklist(db, a).id, {"name": "Steps"}
        ),
        "delete_checklist": lambda db, a, p: checklists.delete_checklist(
            db, a, _checklist(db, a).id
        ),
        "add_entry": lambda db, a, p: checklists.add_entry(
            db, a, _checklist(db, a).id, title="call"
        ),
        "update_entry": lambda db, a, p: checklists.update_entry(
            db, a, _entry(db, a).id, {"done": True, "title": "ring"}
        ),
        "delete_entry": lambda db, a, p: checklists.delete_entry(db, a, _entry(db, a).id),
    },
    "slate.service.attachments": {
        "add_attachment": lambda db, a, p: _attachment(db, a),
        "remove_attachment": lambda db, a, p: attachments.remove_attachment(
            db, a, _attachment(db, a).id
        ),
    },
    "slate.service.reports": {
        "report": lambda db, a, p: reports.report(
            db, a, _item(db, a).id, state="done", note="shipped", waiting_on=None
        ),
        "set_hold_done": lambda db, a, p: reports.set_hold_done(db, a, True),
    },
    "slate.service.revert": {
        # The inverse change's event carries `session_ref` `revert:<event id>`, not the
        # caller's; tests/test_revert.py checks the actor, source and ref of that event.
        "revert_event": None,
        "revert_run": None,
    },
    "slate.service.work": {
        "take": lambda db, a, p: work.take(db, a, _item(db, a).id),
        "next_task": lambda db, a, p: (_item(db, a, assignees=["alex"]), work.next_task(db, a)),
        "heartbeat": lambda db, a, p: work.heartbeat(
            db,
            a,
            (lease := work.take(db, a, _item(db, a).id)).item_id,
            progress=30,
            run_id=lease.run_id,
        ),
        "finish": lambda db, a, p: work.finish(
            db,
            a,
            (lease := work.take(db, a, _item(db, a).id)).item_id,
            outcome="done",
            run_id=lease.run_id,
        ),
        "reconcile": lambda db, a, p: work.reconcile(
            db,
            a,
            (lease := work.take(db, a, _item(db, a).id)).item_id,
            run_id=lease.run_id,
            state="stopped",
            evidence="test control confirmed",
        ),
        "retain_late_result": lambda db, a, p: work.retain_late_result(
            db,
            a,
            (lease := work.take(db, a, _item(db, a).id)).item_id,
            run_id=lease.run_id,
            outcome="review",
            status="Late check",
            reply="Late reply",
        ),
        "set_retries": lambda db, a, p: work.set_retries(
            db,
            a,
            work.finish(
                db,
                a,
                (lease := work.take(db, a, _item(db, a).id)).item_id,
                outcome="failed",
                note="boom",
                run_id=lease.run_id,
            ).id,
            paused=True,
        ),
        "expire_leases": None,  # scheduler hook: writes as `slate` (tests/test_work.py)
        # Needs an agent's take first (events by the agent): tests/test_mid_run.py checks the
        # one `item.stop_requested` / `item.approval_decided` event.
        "request_stop": None,
        "decide_approval": None,
        "request_run": lambda db, a, p: (
            _create_account(db, a, p),
            work.request_run(db, a, _item(db, a, assignees=["agent"]).id),
        ),
    },
    "slate.service.item_reads": {
        # Needs someone else's comment first (an event by them): tests/test_comment_dots.py
        # checks the one `item.read` event is the caller's.
        "mark_read": None,
    },
    "slate.service.watchers": {
        "watch": lambda db, a, p: watchers.watch(db, a, _item(db, a).id),
        "unwatch": lambda db, a, p: watchers.unwatch(
            db, a, (i := _item(db, a)).id, watchers.watch(db, a, i.id)[0].id
        ),
        "set_watchers": lambda db, a, p: watchers.set_watchers(db, a, _item(db, a).id, ["alex"]),
    },
    "slate.service.ai_settings": {
        "save": lambda db, a, p: ai_settings.save(
            db,
            a,
            {"enabled": True, "provider": "ollama", "url": "https://ollama.example.com:11434"},
        ),
        # Requires an interactive PKCE callback + mocked OpenAI token exchange; covered in
        # tests/test_ai_settings.py.
        "oauth_complete": None,
        "oauth_disconnect": lambda db, a, p: ai_settings.oauth_disconnect(db, a),
    },
    # The approving person's actor, with no session_ref to pass on: covered separately below.
    "slate.service.oauth": {"exchange_code": None, "revoke_token": None},
    "slate.service.workspace_settings": {
        "set_schedule": lambda db, a, p: workspace_settings.set_schedule(
            db, a, default_due_time="16:00"
        ),
    },
    "slate.service.updates": {
        "set_channel": lambda db, a, p: updates.set_channel(db, a, "main"),
    },
    "slate.service.recurrences": {
        "create_recurrence": lambda db, a, p: _rule(db, a),
        "update_recurrence": lambda db, a, p: recurrences.update_recurrence(
            db, a, _rule(db, a).id, {"lead_days": 3}
        ),
        "pause_recurrence": lambda db, a, p: recurrences.pause_recurrence(db, a, _rule(db, a).id),
        "resume_recurrence": lambda db, a, p: recurrences.resume_recurrence(
            db, a, recurrences.pause_recurrence(db, a, _rule(db, a).id).id
        ),
        "end_recurrence": lambda db, a, p: recurrences.end_recurrence(db, a, _rule(db, a).id),
        # The cards are the rule's creator's (tests/test_guest_reach.py).
        "run_now": None,
        "adopt_instance": lambda db, a, p: _adopt(db, a),
        # Acts as each rule's creator with source `system`; covered separately below.
        "materialize": None,
    },
}


def _public_functions() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for info in pkgutil.iter_modules(slate.service.__path__, "slate.service."):
        module = importlib.import_module(info.name)
        found[info.name] = {
            name
            for name, obj in vars(module).items()
            if inspect.isfunction(obj) and obj.__module__ == info.name and not name.startswith("_")
        }
    return found


def test_every_service_function_is_classified():
    for module, names in _public_functions().items():
        known = (
            READS.get(module, set())
            | INFRASTRUCTURE.get(module, set())
            | set(MUTATIONS.get(module, {}))
        )
        assert names <= known, f"unclassified in {module}: {sorted(names - known)}"
        assert known <= names, f"stale classification in {module}: {sorted(known - names)}"


def test_no_read_opens_a_change():
    """A function listed under READS is never run by a scenario, so one that opens a change
    would escape the actor check below: it belongs under MUTATIONS."""
    opens = []
    for module, names in READS.items():
        mod = importlib.import_module(module)
        for name in names:
            source = inspect.getsource(getattr(mod, name))
            if "apply_change(" in source:
                opens.append(f"{module}.{name}")
    assert not opens, f"listed as reads but open a change: {sorted(opens)}"


SCENARIOS = [
    (module, name, fn) for module, fns in MUTATIONS.items() for name, fn in fns.items() if fn
]


@pytest.mark.parametrize(("module", "name", "scenario"), SCENARIOS, ids=[s[1] for s in SCENARIOS])
def test_every_mutation_writes_an_event_with_its_actor(db, module, name, scenario):
    actor, principal = _setup(db)
    before = db.scalar(select(func.count()).select_from(Event))
    scenario(db, actor, principal)
    new = list(db.scalars(select(Event).order_by(Event.id).offset(before)))
    assert new, f"{name} wrote no event"
    assert all(e.actor_id == actor.account_id for e in new)
    assert all(e.session_ref == "walk" and e.source == Source.api for e in new)


def test_bootstrap_writes_events_attributed_to_the_new_account(db):
    account, _, _ = accounts.bootstrap(db, handle="alex", display_name="Alex")
    events = list(db.scalars(select(Event)))
    assert len(events) == 14  # account, token, two seeded views, starter workspace
    assert {e.actor_id for e in events} == {account.id}


def test_an_oauth_token_is_created_and_revoked_with_events(db):
    actor, principal = _setup(db)
    verifier = "v" * 43
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    uri = "https://example.com/callback"
    client = oauth.register_client(client_name="Assistant", redirect_uris=[uri])
    pending = oauth.start_authorize(
        client_id=client.client_id,
        redirect_uri=uri,
        response_type="code",
        code_challenge=challenge.decode(),
        code_challenge_method="S256",
    )
    before = db.scalar(select(func.count()).select_from(Event))
    code, _ = oauth.approve_consent(
        db, principal, pending_id=pending.pending_id, csrf_token=pending.csrf_token
    )
    issued = oauth.exchange_code(
        db,
        grant_type="authorization_code",
        code=code.code,
        redirect_uri=uri,
        client_id=client.client_id,
        code_verifier=verifier,
    )
    oauth.revoke_token(db, issued["access_token"])
    new = list(db.scalars(select(Event).order_by(Event.id).offset(before)))
    assert [e.type for e in new] == ["token.created", "token.revoked"]
    assert {e.actor_id for e in new} == {actor.account_id}


def test_materialize_writes_events_as_the_rule_creator_via_system(db):
    actor, _ = _setup(db)
    rule = _rule(db, actor)
    before = db.scalar(select(func.count()).select_from(Event))
    assert recurrences.materialize(db)
    new = list(db.scalars(select(Event).order_by(Event.id).offset(before)))
    assert new
    assert {(e.actor_id, e.source, e.session_ref) for e in new} == {
        (actor.account_id, Source.system, f"recurrence:{rule.id}")
    }
