"""ORM models for every table.

Only `slate.service` writes these; see `slate/service/core.py` for the guard that enforces it.
Database-level rules that SQLite cannot express as column constraints (item depth <= 4,
append-only events) are triggers attached below and repeated verbatim in the migration.
"""

from __future__ import annotations

import enum
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    CheckConstraint,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from slate.db import Base
from slate.ids import new_event_id, new_id

ISO_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator):
    """Aware UTC datetime stored as ISO 8601 text (`2026-10-23T17:00:00.000000Z`).

    Fixed width, so text order is time order. Naive datetimes are refused rather than guessed.
    """

    impl = String(27)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> str | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; Slate stores UTC-aware datetimes only")
        return value.astimezone(UTC).strftime(ISO_FORMAT)

    def process_result_value(self, value: str | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        # fromisoformat is ~10x faster than strptime and reads the stored `...Z` form exactly;
        # a list of 2,000 items parses 14,000 of these.
        return datetime.fromisoformat(value)


def _enum(cls: type[enum.Enum], name: str) -> Enum:
    return Enum(
        cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        validate_strings=True,
        values_callable=lambda e: [m.value for m in e],
        length=16,
    )


class AccountKind(enum.StrEnum):
    person = "person"
    agent = "agent"


# Slate's own agent account (scheduler, automations, housekeeping; `service/due.py` makes it).
# Nobody signs in as it, chats with it or assigns work to it.
SYSTEM_HANDLE = "slate"


class Role(enum.StrEnum):
    """Workspace role (service/access.py). Owner and admin see and manage everything; a member
    sees every section and list that is not private; a guest sees only what is shared with them."""

    owner = "owner"
    admin = "admin"
    member = "member"
    guest = "guest"


class ShareLevel(enum.StrEnum):
    """How much a share grants on a section or list: view < comment < edit < partner.
    `partner` is valid only on a private section for a person account."""

    view = "view"
    comment = "comment"
    edit = "edit"
    partner = "partner"


class Audience(enum.StrEnum):
    personal = "personal"
    ai = "ai"
    work = "work"
    family = "family"


class StatusKind(enum.StrEnum):
    open = "open"
    active = "active"
    done = "done"
    cancelled = "cancelled"


class CustomFieldType(enum.StrEnum):
    text = "text"
    dropdown = "dropdown"
    number = "number"
    checkbox = "checkbox"


class AgentState(enum.StrEnum):
    """What an agent says it is doing on an item: a flag, not a status (AGENTS.md rule 4)."""

    working = "working"
    blocked = "blocked"
    review = "review"
    failed = "failed"


class ItemKind(enum.StrEnum):
    task = "task"


class Priority(enum.StrEnum):
    urgent = "urgent"
    high = "high"
    normal = "normal"
    low = "low"


class Source(enum.StrEnum):
    ui = "ui"
    api = "api"
    mcp = "mcp"
    system = "system"


class MissedPolicy(enum.StrEnum):
    spawn_always = "spawn_always"
    roll_forward = "roll_forward"
    skip_if_open = "skip_if_open"


class RecurTrigger(enum.StrEnum):
    """When a rule makes its next instance: on its dates, or when the current one is done."""

    schedule = "schedule"
    on_done = "on_done"


class SendState(enum.StrEnum):
    """One push or email notification for one event (`push_deliveries.state`,
    `email_deliveries.state`): `pending` until it is `sent`, `failed` (out of attempts or
    time) or `dropped` (no longer wanted: seen, access changed, the device is gone)."""

    pending = "pending"
    sent = "sent"
    failed = "failed"
    dropped = "dropped"


def _state_of(cls: type[enum.StrEnum], value: str) -> str:
    """A state column's value, refused unless the queue's vocabulary names it. The columns
    are plain text, so this is what keeps a misspelt state out of the database."""
    if value not in cls._value2member_map_:
        raise ValueError(f"{value!r} is not a {cls.__name__}: {', '.join(cls)}")
    return str(value)


def _pk() -> Mapped[str]:
    return mapped_column(String(12), primary_key=True, default=new_id)


def _created() -> Mapped[datetime]:
    return mapped_column(UTCDateTime, default=utcnow)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        Index(
            "ux_accounts_email",
            "email",
            unique=True,
            sqlite_where=text("email IS NOT NULL"),
        ),
        Index(
            "ux_accounts_oidc",
            "oidc_issuer",
            "oidc_sub",
            unique=True,
            sqlite_where=text("oidc_issuer IS NOT NULL AND oidc_sub IS NOT NULL"),
        ),
    )

    id: Mapped[str] = _pk()
    handle: Mapped[str] = mapped_column(String(32), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[AccountKind] = mapped_column(_enum(AccountKind, "account_kind"))
    created_at: Mapped[datetime] = _created()
    disabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # How the board looks for this account (theme, folded columns per view). Kept here, not in
    # the browser, so every device shows the same board. See service.accounts.set_prefs.
    prefs_json: Mapped[Any] = mapped_column(JSON, default=dict, server_default=text("'{}'"))
    role: Mapped[Role] = mapped_column(
        _enum(Role, "account_role"), default=Role.member, server_default=Role.member.value
    )
    # How an agent is woken for a task (service/accounts.WAKE_MODES): `push` (a runner holds
    # its stream: Run now sends a hint), `pull` (its own product's scheduler polls Slate: Run
    # now nudges its owner), `manual` (a person carries it: Copy brief). Only the board reads it.
    wake: Mapped[str] = mapped_column(String(8), default="push", server_default="push")
    # Member-owned BYO personal agent: the person account that owns and caps this agent.
    # Null for workspace accounts and people. Effective access is always intersected with the
    # owner's current access (service/access.py).
    owner_account_id: Mapped[str | None] = mapped_column(
        ForeignKey("accounts.id"), index=True, default=None
    )
    # Optional narrower boundaries chosen by the owning member (or admin) on an agent account:
    # `{"section_ids": [...], "list_ids": [...], "level": "view|comment|edit",
    #   "denied_actions": [...]}`. Null = no additional account-level narrowing.
    scope_json: Mapped[Any | None] = mapped_column(JSON, default=None)
    email: Mapped[str | None] = mapped_column(String(254))
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    password_hash: Mapped[str | None] = mapped_column(String(255))
    oidc_issuer: Mapped[str | None] = mapped_column(String(512))
    oidc_sub: Mapped[str | None] = mapped_column(String(255))
    # Optional IANA timezone preference (e.g. America/New_York); null falls back to SLATE_TIMEZONE.
    timezone: Mapped[str | None] = mapped_column(String(64))


class Token(Base):
    __tablename__ = "tokens"

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64))  # sha256 hex of the full plaintext
    scopes: Mapped[str] = mapped_column(String(64))  # space-separated: read write admin
    label: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = _created()
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Optional narrowing on top of the account's own access (service/access.py):
    # `{"section_ids": [...], "list_ids": [...], "level": "view|comment|edit"}`. Null = the
    # account's full access. A token can never reach further than its account.
    limit_json: Mapped[Any | None] = mapped_column(JSON)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    browser_session: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    # When the "your access ends soon" notice went out for the current `expires_at`
    # (service/sessions.py); an extension moves `expires_at` past it, so the notice re-arms.
    expiry_notified_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    user_agent: Mapped[str | None] = mapped_column(String(200))
    # The OAuth client this token was issued to; null for every other token. Such a token does
    # its person's work but not their account (accounts.require_account_power), and follows the
    # agent deny-list whichever account it acts as (agent_rules.check).
    oauth_client: Mapped[str | None] = mapped_column(String(40))
    # Source token id when this browser session was minted by `POST /session/exchange`; null for
    # direct sign-in sessions and API tokens. Keeps step-up checks, source expiry caps, and
    # cascading revocation bound to the source token.
    source_token_id: Mapped[str | None] = mapped_column(String(12), index=True)


class Invitation(Base):
    __tablename__ = "invitations"

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    section_id: Mapped[str | None] = mapped_column(ForeignKey("sections.id"))
    secret_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    token_id: Mapped[str | None] = mapped_column(ForeignKey("tokens.id"))
    role: Mapped[Role] = mapped_column(
        _enum(Role, "invitation_role"), default=Role.guest, server_default=Role.guest.value
    )
    level: Mapped[ShareLevel | None] = mapped_column(
        _enum(ShareLevel, "invitation_level"), default=None
    )
    email: Mapped[str | None] = mapped_column(String(254))
    # For self-issued second-device links: caps the minted session to the source session's end
    # date and binds the unused link to that source session's lifetime.
    session_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    source_token_id: Mapped[str | None] = mapped_column(ForeignKey("tokens.id"))


class MagicLink(Base):
    """Single-use emailed sign-in link (15-minute expiry, sha256-hashed secret)."""

    __tablename__ = "magic_links"

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    # Where it was sent: the link proves only that mailbox, so it stops working once the
    # account's address is another one.
    email: Mapped[str | None] = mapped_column(String(254))
    token_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OAuthClient(Base):
    """OAuth 2.1 PKCE client registered for Remote MCP or personal assistants."""

    __tablename__ = "oauth_clients"

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(100))
    redirect_uris_json: Mapped[Any] = mapped_column(JSON)
    scopes: Mapped[str] = mapped_column(
        String(64), default="read write", server_default="read write"
    )
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OAuthAuthCode(Base):
    """Short-lived single-use OAuth 2.1 PKCE authorization code (S256 required)."""

    __tablename__ = "oauth_auth_codes"

    id: Mapped[str] = _pk()
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_clients.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    redirect_uri: Mapped[str] = mapped_column(String(2048))
    scopes: Mapped[str] = mapped_column(String(64))
    code_challenge: Mapped[str] = mapped_column(String(128))
    code_challenge_method: Mapped[str] = mapped_column(
        String(16), default="S256", server_default="S256"
    )
    created_at: Mapped[datetime] = _created()
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Template(Base):
    """Reusable task or list template saved by a user."""

    __tablename__ = "templates"

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(16))  # "task" or "list"
    description: Mapped[str | None] = mapped_column(String(500))
    payload_json: Mapped[Any] = mapped_column(JSON)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    shared: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class CalendarFeed(Base):
    """Per-account revocable read-only ICS calendar feed credential (sha256-hashed token)."""

    __tablename__ = "calendar_feeds"

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _created()
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Section(Base):
    __tablename__ = "sections"

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    audience: Mapped[Audience] = mapped_column(_enum(Audience, "audience"))
    created_at: Mapped[datetime] = _created()
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    color: Mapped[str | None] = mapped_column(String(16))
    whiteboard_url: Mapped[str | None] = mapped_column(String(2048))
    # Private: members no longer see it by default; only owners, admins and `shares`.
    private: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    # A project section exposes a computed `next_step` and surfaces in GET /projects.
    project: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))


class List(Base):
    __tablename__ = "lists"
    __table_args__ = (UniqueConstraint("section_id", "slug"),)

    id: Mapped[str] = _pk()
    section_id: Mapped[str] = mapped_column(ForeignKey("sections.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    slug: Mapped[str] = mapped_column(String(100))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # lists <-> statuses is circular; SQLite checks FKs on DML, so creation order is free.
    default_status_id: Mapped[str | None] = mapped_column(
        ForeignKey("statuses.id", use_alter=True, name="fk_lists_default_status_id")
    )
    created_at: Mapped[datetime] = _created()
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Private: the section's access no longer reaches it; only owners, admins and `shares`.
    private: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    # `tasks` (a board of items) or `drawer` (a list of documents).
    # A drawer takes no items; its statuses exist but mean nothing yet.
    kind: Mapped[str] = mapped_column(String(8), default="tasks", server_default="tasks")
    note_md: Mapped[str | None] = mapped_column(Text)
    default_assignee_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))
    default_tags: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")
    reference: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))


class Status(Base):
    __tablename__ = "statuses"
    __table_args__ = (UniqueConstraint("list_id", "name"),)

    id: Mapped[str] = _pk()
    list_id: Mapped[str] = mapped_column(ForeignKey("lists.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    kind: Mapped[StatusKind] = mapped_column(_enum(StatusKind, "status_kind"))
    color: Mapped[str | None] = mapped_column(String(16))
    position: Mapped[int] = mapped_column(Integer, default=0)


class ListCustomField(Base):
    """A lightweight custom field scoped to one task list (Short text, Dropdown, Number,
    Checkbox)."""

    __tablename__ = "list_custom_fields"
    __table_args__ = (UniqueConstraint("list_id", "name"),)

    id: Mapped[str] = _pk()
    list_id: Mapped[str] = mapped_column(ForeignKey("lists.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    field_type: Mapped[CustomFieldType] = mapped_column(_enum(CustomFieldType, "custom_field_type"))
    options_json: Mapped[list[str] | None] = mapped_column(JSON, default=None)
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class ItemCustomFieldValue(Base):
    """One item's stored value for one of its list's custom fields. Cleared values are deleted."""

    __tablename__ = "item_custom_field_values"

    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    field_id: Mapped[str] = mapped_column(
        ForeignKey("list_custom_fields.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


ITEM_TITLE_MAX = 500


class Item(Base):
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("recurrence_id", "occurrence_at"),
        CheckConstraint("parent_id IS NULL OR parent_id != id", name="ck_items_not_own_parent"),
        Index(
            "ux_items_external_ref",
            "external_ref",
            unique=True,
            sqlite_where=text("external_ref IS NOT NULL"),
        ),
        # Everything tasks are picked by. The columns after `body_md` are stored behind the text, so
        # without this a filter on a status or a date reads every task's text. Led by the list, in
        # board order: a new card goes last in its list, the list's highest position. Not led by
        # `id`: SQLite then takes it for looking up one task and plans other reads far worse.
        Index(
            "ix_items_listing",
            "list_id",
            "position",
            "id",
            "trashed_at",
            "archived_at",
            "completed_at",
            "status_id",
            "parked_until",
            "due_at",
            "due_date_only",
            "start_at",
            "priority",
            "waiting_on_account_id",
            "created_by",
            "created_at",
        ),
        # The due check, every minute: in its order, with what it leaves a task out by.
        Index(
            "ix_items_due_at",
            "due_at",
            "id",
            "archived_at",
            "parked_until",
            "status_id",
            "list_id",
            "last_due_event",
        ),
        # Few tasks are in the trash or carry an agent's badge. An index that also held the others
        # would look to SQLite like a good way to find "not in the trash", which is nearly all.
        Index("ix_items_trashed_at", "trashed_at", sqlite_where=text("trashed_at IS NOT NULL")),
        Index("ix_items_agent_state", "agent_state", sqlite_where=text("agent_state IS NOT NULL")),
    )

    id: Mapped[str] = _pk()
    list_id: Mapped[str] = mapped_column(ForeignKey("lists.id"))
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("items.id"), index=True)
    kind: Mapped[ItemKind] = mapped_column(_enum(ItemKind, "item_kind"), default=ItemKind.task)
    title: Mapped[str] = mapped_column(String(ITEM_TITLE_MAX))
    body_md: Mapped[str] = mapped_column(Text, default="")
    # Must belong to `list_id` when set (enforced in service/lists.py and DB triggers
    # `items_status_list_insert` / `items_status_list_update`).
    status_id: Mapped[str | None] = mapped_column(ForeignKey("statuses.id"), index=True)
    priority: Mapped[Priority | None] = mapped_column(_enum(Priority, "priority"))
    start_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # The due date was given without a time (a bare YYYY-MM-DD). It is still stored as 17:00
    # workspace time that day, but the flag says so: the board hides the time, and an agent's
    # task runs at 06:00 that morning (dates.run_at). service/items.py sets it with due_at.
    due_date_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))
    # Parked: waiting on someone outside until a workspace calendar date (`YYYY-MM-DD`); cleared
    # at 06:00 workspace time on that date (`service/due.py`).
    parked_until: Mapped[str | None] = mapped_column(String(10))
    parked_note: Mapped[str | None] = mapped_column(String(140))
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    waiting_on_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    acceptance_md: Mapped[str | None] = mapped_column(Text)
    recurrence_id: Mapped[str | None] = mapped_column(ForeignKey("recurrences.id"))
    occurrence_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Unique when set (ux_items_external_ref): one card per thing a filer tracks.
    external_ref: Mapped[str | None] = mapped_column(String(200))
    # Due events: the last due_soon/due/overdue emitted, so a restart never repeats it.
    last_due_event: Mapped[str | None] = mapped_column(String(16))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # The latest agent report (`POST /items/{id}/report`): who is on it and how it is going.
    # A flag over the history, never a column of the board; every report is an `item.reported`
    # event. Cleared by a `done` or `idle` report.
    agent_state: Mapped[AgentState | None] = mapped_column(_enum(AgentState, "agent_state"))
    agent_state_by: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    agent_state_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    agent_note: Mapped[str | None] = mapped_column(String(280))
    agent_progress: Mapped[int | None] = mapped_column(Integer)
    # Where the agent is working (its chat, session or PR), shown as "Open" on the badge.
    # Set by a report or heartbeat with `url`, cleared with the flag.
    agent_url: Mapped[str | None] = mapped_column(String(2000))
    # True on a `review` flag that is an agent's `done` held open for a person's OK
    # (service/reports.py `holds_done`); null otherwise.
    agent_finished: Mapped[bool | None] = mapped_column(Boolean)
    # The last "Run now" (item.run_requested) not yet taken: lets an agent take a task whose run
    # time has not come. Cleared by the take (service/work.py).
    run_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Where the card stands, in one line, by the agent's last report other than `working`
    # (service/reports.py), and for a `review`, the person it is for. Kept after the card closes.
    standing_line: Mapped[str | None] = mapped_column(String(140))
    standing_by: Mapped[str | None] = mapped_column(String(12))
    standing_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    review_for: Mapped[str | None] = mapped_column(String(12))
    # Its agent stopped without finishing, twice (service/due.py `poke_stalled`); null = not.
    stalled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Since when it has waited on an open blocker (service.links.settle); null = not blocked.
    # Derived from links and the blockers' statuses, kept only so the change that clears or
    # sets it can record `item.unblocked` / `item.blocked`. Read `blocked` from the view.
    blocked_since: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # In the trash since then (service.trash). Trashing also archives (when not archived
    # already), so everything that hides archived items hides trashed ones; auto-purged after
    # `settings.trash_days`.
    trashed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ItemAssignee(Base):
    __tablename__ = "item_assignees"

    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True, index=True)


class Tag(Base):
    __tablename__ = "tags"
    __table_args__ = (CheckConstraint("name = lower(name)", name="ck_tags_name_lowercase"),)

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(60), unique=True)
    color: Mapped[str | None] = mapped_column(String(16))


class ItemTag(Base):
    __tablename__ = "item_tags"

    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    tag_id: Mapped[str] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class Comment(Base):
    __tablename__ = "comments"
    __table_args__ = (
        # The open questions, among all that was ever said.
        Index(
            "ix_comments_open_ask",
            "item_id",
            "created_at",
            "id",
            "assignee_id",
            sqlite_where=text("assignee_id IS NOT NULL AND resolved_at IS NULL"),
        ),
    )

    id: Mapped[str] = _pk()
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    body_md: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # An assigned comment ("Ask"): a question or request for one account that stays open until
    # it answers (a reply on the item) or someone resolves it. service/comments.py.
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    resolved_by_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))
    # The questions an agent asks a person (`{"questions": [{"question": str, "options": [str]}]}`).
    # Answer with one typed reply, or an option when there is one question. service/reports.py.
    ask_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # When a workspace-agent answer is shared with a project's guests (service/comments.py):
    # who shared it and when. Scrubbed for guests so it appears under the sharer's name.
    shared_by_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    shared_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class BodyVersion(Base):
    __tablename__ = "body_versions"
    __table_args__ = (UniqueConstraint("item_id", "version_no"),)

    id: Mapped[str] = _pk()
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    body_md: Mapped[str] = mapped_column(Text)
    author_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    note: Mapped[str | None] = mapped_column(String(500))


class Event(Base):
    """Append-only change log. Written only by `slate.service.core`; never updated or deleted.

    `item_id` deliberately has no foreign key: history outlives its subject (an undo hard-delete
    of an item still leaves its `item.deleted` event), and a cascading FK would have to rewrite
    this table, which the append-only triggers forbid.
    """

    __tablename__ = "events"
    __table_args__ = (
        Index("ix_events_item_id_at", "item_id", "at"),
        # Per-account audit and the Agents page: "what did this account do, newest first".
        Index("ix_events_actor_id_id", "actor_id", "id"),
        # One item's events of a type, newest first: its last finish, its due-date changes.
        Index("ix_events_item_id_type_id", "item_id", "type", "id"),
        # The log filtered by type, in log order.
        Index("ix_events_type_id", "type", "id"),
    )

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_event_id)
    item_id: Mapped[str | None] = mapped_column(String(12))
    # The id of the row the event is about (account, token, list, section...;
    # equals item_id for item events). Without it an `account.updated` event cannot say which
    # account. The type prefix (`account.`, `token.`, `list.`) names the table. No FK, as above.
    subject_id: Mapped[str | None] = mapped_column(String(12), index=True)
    actor_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    source: Mapped[Source] = mapped_column(_enum(Source, "event_source"))
    type: Mapped[str] = mapped_column(String(40))
    field: Mapped[str | None] = mapped_column(String(60))
    before_json: Mapped[Any | None] = mapped_column(JSON)
    after_json: Mapped[Any | None] = mapped_column(JSON)
    session_ref: Mapped[str | None] = mapped_column(String(200))
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Recurrence(Base):
    __tablename__ = "recurrences"

    id: Mapped[str] = _pk()
    list_id: Mapped[str] = mapped_column(ForeignKey("lists.id"), index=True)
    title_template: Mapped[str] = mapped_column(String(500))
    body_template_md: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[Priority | None] = mapped_column(_enum(Priority, "priority"))
    tags_json: Mapped[Any | None] = mapped_column(JSON)
    assignee_ids_json: Mapped[Any | None] = mapped_column(JSON)
    rrule: Mapped[str] = mapped_column(Text)
    dtstart: Mapped[datetime] = mapped_column(UTCDateTime)
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    lead_days: Mapped[int] = mapped_column(Integer, default=0)
    missed_policy: Mapped[MissedPolicy] = mapped_column(
        _enum(MissedPolicy, "missed_policy"), default=MissedPolicy.spawn_always
    )
    next_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    paused_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # ClickUp's options: recur when done (vs on schedule), move weekend dates to Monday,
    # reopen the same task instead of making a new one, carry checklists over (unticked).
    trigger: Mapped[RecurTrigger] = mapped_column(
        _enum(RecurTrigger, "recur_trigger"), default=RecurTrigger.schedule
    )
    skip_weekends: Mapped[bool] = mapped_column(Boolean, default=False)
    reopen: Mapped[bool] = mapped_column(Boolean, default=False)
    copy_checklists: Mapped[bool] = mapped_column(Boolean, default=True)


class ScopeKind(enum.StrEnum):
    everything = "everything"
    section = "section"
    list = "list"


class View(Base):
    """A saved lens over items (docs/views.md). `config` is validated by api.views.ViewConfig
    before it is stored; the server keeps it opaque otherwise."""

    __tablename__ = "views"

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(100))
    scope_kind: Mapped[ScopeKind] = mapped_column(_enum(ScopeKind, "view_scope_kind"))
    scope_id: Mapped[str | None] = mapped_column(String(12))
    config_json: Mapped[Any] = mapped_column(JSON)
    position: Mapped[int] = mapped_column(Integer, default=0)
    owner_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    shared: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class LinkKind(enum.StrEnum):
    blocks = "blocks"
    relates = "relates"
    duplicates = "duplicates"


class ItemLink(Base):
    """`from_item` blocks (relates to, or is a duplicate of) `to_item`. Stored once; `relates`
    is symmetric. For `duplicates`, `from_item` is the copy and `to_item` the original."""

    __tablename__ = "item_links"
    __table_args__ = (
        UniqueConstraint("from_item_id", "to_item_id", "kind"),
        CheckConstraint("from_item_id != to_item_id", name="ck_item_links_not_self"),
    )

    id: Mapped[str] = _pk()
    from_item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), index=True
    )
    to_item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    kind: Mapped[LinkKind] = mapped_column(_enum(LinkKind, "link_kind"))
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()


class FavoriteKind(enum.StrEnum):
    list = "list"
    section = "section"
    view = "view"
    item = "item"
    doc = "doc"


class Favorite(Base):
    """One account's pinned list, section, saved view or item: a chip on the board's favorites
    bar. Per account, ordered by `position`; removing a favorite deletes the row (the event keeps
    the history). No FK to the target: it may be any of four tables, and an archived target keeps
    its favorite so a restore brings the chip back."""

    __tablename__ = "favorites"
    __table_args__ = (UniqueConstraint("account_id", "kind", "target_id"),)

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    kind: Mapped[FavoriteKind] = mapped_column(_enum(FavoriteKind, "favorite_kind"))
    target_id: Mapped[str] = mapped_column(String(12))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()


class Attachment(Base):
    __tablename__ = "attachments"

    id: Mapped[str] = _pk()
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size: Mapped[int] = mapped_column(Integer)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    comment_id: Mapped[str | None] = mapped_column(
        ForeignKey("comments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = _created()


class AttachmentBlob(Base):
    """The bytes of an attachment, kept in the database so the nightly SQLite backup covers them
    (one file is simpler to back up and restore than files on disk)."""

    __tablename__ = "attachment_blobs"

    attachment_id: Mapped[str] = mapped_column(
        ForeignKey("attachments.id", ondelete="CASCADE"), primary_key=True
    )
    data: Mapped[bytes] = mapped_column(LargeBinary)


class CommentReaction(Base):
    """One emoji from one account on one comment (ClickUp-style reactions)."""

    __tablename__ = "comment_reactions"

    comment_id: Mapped[str] = mapped_column(
        ForeignKey("comments.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    emoji: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = _created()


class CommentRun(Base):
    """The run log kept with an agent's answer: the lines its run posted while it worked
    (`slate.liveactivity`), stored when the run finishes (service/work.py) and shown on the
    comment as "N steps". Goes with its comment."""

    __tablename__ = "comment_runs"

    comment_id: Mapped[str] = mapped_column(
        ForeignKey("comments.id", ondelete="CASCADE"), primary_key=True
    )
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    steps: Mapped[int] = mapped_column(Integer)
    lines_json: Mapped[Any] = mapped_column(JSON)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime] = _created()


class Checklist(Base):
    """A named checklist inside an item: lightweight to-dos that are not subtasks."""

    __tablename__ = "checklists"

    id: Mapped[str] = _pk()
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()


class ChecklistItem(Base):
    __tablename__ = "checklist_items"

    id: Mapped[str] = _pk()
    checklist_id: Mapped[str] = mapped_column(
        ForeignKey("checklists.id", ondelete="CASCADE"), index=True
    )
    # Denormalised from the checklist so events and counts need no join.
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    done_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))
    position: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = _created()


class Watcher(Base):
    """An account following an item: check-in lists it under `watching`."""

    __tablename__ = "item_watchers"

    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True, index=True)


class ItemRead(Base):
    """When one account last opened an item. Comments after it are new to that account: the
    board card's comment dot (service/item_reads.py). No row reads as the account's creation."""

    __tablename__ = "item_reads"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    read_at: Mapped[datetime] = mapped_column(UTCDateTime)


class InboxState(Base):
    """One account's notifications read state. Every inbox entry up to `read_through` (a
    time-ordered event id) is read and up to `cleared_through` is cleared; later ones are read
    or cleared one at a time in `inbox_marks`. The inbox itself is derived from `events`."""

    __tablename__ = "inbox_state"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    read_through: Mapped[str | None] = mapped_column(String(12))
    cleared_through: Mapped[str | None] = mapped_column(String(12))


class InboxMark(Base):
    """One inbox entry (an event) read or cleared by one account."""

    __tablename__ = "inbox_marks"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    cleared: Mapped[bool] = mapped_column(Boolean, default=False)


class Automation(Base):
    """A ClickUp-style automation rule: when `trigger` happens to an item in scope and every
    condition holds, run `actions` (service/automations.py has the vocabulary).

    Scope: `list_id`, else `section_id`, else every list. `trigger_json` is `{type, ...}`,
    `conditions_json` and `actions_json` are lists of `{type|field, ...}` dicts."""

    __tablename__ = "automations"

    id: Mapped[str] = _pk()
    name: Mapped[str] = mapped_column(String(120))
    list_id: Mapped[str | None] = mapped_column(ForeignKey("lists.id"), index=True)
    section_id: Mapped[str | None] = mapped_column(ForeignKey("sections.id"), index=True)
    trigger_json: Mapped[Any] = mapped_column(JSON)
    conditions_json: Mapped[Any] = mapped_column(JSON, default=list)
    actions_json: Mapped[Any] = mapped_column(JSON)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # Signs the `webhook` action's POSTs (X-Slate-Signature). The secret is stored encrypted.
    # Made when the rule first gets a webhook action; shown once (create, update, rotate).
    secret_enc: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AutomationRun(Base):
    """One run of a rule on one item: the run log. Bookkeeping (`core.BOOKKEEPING_MODELS`):
    the changes a run makes are ordinary events (actor `slate`, `session_ref automation:<id>`);
    this row only says the rule fired and how each action went."""

    __tablename__ = "automation_runs"
    __table_args__ = (Index("ix_automation_runs_automation_id_at", "automation_id", "at"),)

    id: Mapped[str] = _pk()
    automation_id: Mapped[str] = mapped_column(ForeignKey("automations.id", ondelete="CASCADE"))
    event_id: Mapped[str | None] = mapped_column(String(12))
    item_id: Mapped[str | None] = mapped_column(String(12), index=True)
    # The account whose change fired the rule, or who pressed "Run now".
    triggered_by: Mapped[str | None] = mapped_column(String(12))
    status: Mapped[str] = mapped_column(String(10))  # ok | partial | failed
    results_json: Mapped[Any] = mapped_column(JSON, default=list)
    at: Mapped[datetime] = _created()


class AutomationActionReceipt(Base):
    """Per-action ledger keyed by `(automation_id, event_id, action_index)`. Committed in the
    same transaction as a local action's side effects so a crash mid-rule never replays an
    already-committed action. Bookkeeping (`core.BOOKKEEPING_MODELS`)."""

    __tablename__ = "automation_action_receipts"
    __table_args__ = (
        UniqueConstraint(
            "automation_id",
            "event_id",
            "action_index",
            name="uq_automation_action_receipt",
        ),
    )

    id: Mapped[str] = _pk()
    automation_id: Mapped[str] = mapped_column(
        ForeignKey("automations.id", ondelete="CASCADE"), index=True
    )
    event_id: Mapped[str] = mapped_column(String(12), index=True)
    action_index: Mapped[int] = mapped_column(Integer)
    action_type: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(16))  # ok | failed | queued | uncertain
    detail: Mapped[str] = mapped_column(Text, default="")
    at: Mapped[datetime] = _created()


class WebhookOutbox(Base):
    """Durable SQLite outbox for automation webhook deliveries, keyed by a stable
    `idempotency_key` (`X-Slate-Idempotency-Key`). Ambiguous transport failures transition to
    `uncertain` so they are surfaced rather than blindly replayed. Bookkeeping."""

    __tablename__ = "webhook_outbox"

    id: Mapped[str] = _pk()
    idempotency_key: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    automation_id: Mapped[str] = mapped_column(
        ForeignKey("automations.id", ondelete="CASCADE"), index=True
    )
    event_id: Mapped[str | None] = mapped_column(String(12), index=True)
    action_index: Mapped[int] = mapped_column(Integer)
    url: Mapped[str] = mapped_column(String(2000))
    payload_json: Mapped[Any] = mapped_column(JSON)
    # pending | sent | failed | uncertain
    state: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class EngineCursor(Base):
    """Where a background engine (the automations runner) has read the event log up to, so a
    restart resumes rather than replays or skips. Bookkeeping, like notification receipts."""

    __tablename__ = "engine_cursors"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    event_id: Mapped[str | None] = mapped_column(String(12))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class PoisonEvent(Base):
    """Durable quarantine for an event that raised a non-SQL handler exception in an event-log
    engine. Keeps the engine advancing while preserving the failed event for Health visibility
    and operator replay. Bookkeeping (`core.BOOKKEEPING_MODELS`)."""

    __tablename__ = "poison_events"
    __table_args__ = (UniqueConstraint("engine", "event_id", name="uq_poison_events_engine_event"),)

    id: Mapped[str] = _pk()
    engine: Mapped[str] = mapped_column(String(40), index=True)
    event_id: Mapped[str] = mapped_column(String(12), index=True)
    error: Mapped[str] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    quarantined_at: Mapped[datetime] = _created()
    last_attempt_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    replayed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Reminder(Base):
    """Remind one account about one item: at a fixed time (`remind_at`) or a number of minutes
    before the item's due date (`before_minutes`; follows the date when it moves). Firing records
    an `item.reminder` event (inbox, push, check-in); `fired_for` is the instant it
    fired for, so it fires once per time and re-arms when a moved due date puts it ahead again."""

    __tablename__ = "reminders"

    id: Mapped[str] = _pk()
    item_id: Mapped[str] = mapped_column(ForeignKey("items.id", ondelete="CASCADE"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    remind_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    before_minutes: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(280))
    fired_for: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()


class PushSubscription(Base):
    """One browser or installed app that receives Web Push for an account. `p256dh`/`auth` are
    the browser's keys for encrypting payloads (never in an event). `last_ok_at` and `failures`
    are bookkeeping (core.BOOKKEEPING)."""

    __tablename__ = "push_subscriptions"

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    endpoint: Mapped[str] = mapped_column(String(2000), unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    label: Mapped[str | None] = mapped_column(String(100))
    # The sign-in that registered the device: it hears nothing once that is revoked, and waits
    # while it is expired (push.process). Null on a device registered before this was kept.
    token_id: Mapped[str | None] = mapped_column(ForeignKey("tokens.id"))
    created_at: Mapped[datetime] = _created()
    last_ok_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    failures: Mapped[int] = mapped_column(Integer, default=0)


class AttentionAlert(Base):
    """A recipient's pending alert or durable release, without rendered private text."""

    __tablename__ = "attention_alerts"
    __table_args__ = (Index("ix_attention_alerts_account_cursor", "account_id", "cursor"),)

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    source_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    cursor: Mapped[str | None] = mapped_column(String(12))
    at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reason: Mapped[str | None] = mapped_column(String(20))
    loudness: Mapped[int | None] = mapped_column(Integer)
    quiet_events: Mapped[Any | None] = mapped_column(JSON)


class PushDelivery(Base):
    """Durable, bounded delivery state, without payloads or endpoint credentials.

    Subscription id is deliberately not a foreign key: terminal outcomes survive endpoint
    removal until retention cleanup. Account id fences a subscription moved to another login.
    Bookkeeping (`core.BOOKKEEPING_MODELS`): the table is the delivery log and the retry
    state, so service.push writes it without events.
    """

    __tablename__ = "push_deliveries"

    subscription_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True, default="notification")
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(16), default="pending")
    next_attempt_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    failed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)

    @validates("state")
    def _check_state(self, _key: str, value: str) -> str:
        return _state_of(SendState, value)


class EmailDelivery(Base):
    """One event waiting to be emailed to one account (service/email.py), or the outcome.

    `send_after` is the event plus the unseen delay: at that point the event is emailed only if
    the account still has not seen it on the board. Bookkeeping (`core.BOOKKEEPING_MODELS`):
    the table is the delivery log and the retry state, like `push_deliveries`. No address,
    subject or body is stored; the address is read from the account's prefs at send time.
    """

    __tablename__ = "email_deliveries"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("events.id"), primary_key=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(16), default="pending")
    send_after: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)

    @validates("state")
    def _check_state(self, _key: str, value: str) -> str:
        return _state_of(SendState, value)


DOC_TITLE_MAX = 200


class Doc(Base):
    """A doc page (service/doc_pages.py). Pages nest without a depth limit beyond
    `doc_pages.MAX_DEPTH`; only a top page (no parent) carries a location: a list, a section, or
    neither (the whole workspace). Subpages inherit their top page's location.

    `revision` goes up on every title or body change, so a writer can say which text it edited
    (`base_revision`) and get a 409 instead of overwriting someone else. `version_no` is the
    newest `doc_versions` row: autosaves by the same account within a few minutes fold into one
    version, so page history reads as sittings, not keystrokes. The event log keeps every save."""

    __tablename__ = "docs"
    __table_args__ = (
        CheckConstraint("parent_id IS NULL OR parent_id != id", name="ck_docs_not_own_parent"),
        CheckConstraint("kind IN ('page', 'file', 'folder')", name="ck_docs_kind"),
    )

    id: Mapped[str] = _pk()
    # `page`: Markdown written in Slate. `file`: uploaded bytes (a PDF, a spreadsheet, a photo)
    # whose `doc_files` rows with a `revision_no` are its revisions; `body_md` is then a
    # description shown above the file. `folder`: a container in a drawer, nothing else. All
    # kinds sit in one tree.
    kind: Mapped[str] = mapped_column(String(8), default="page", server_default="page")
    # A file doc's pinned revision, the one in use, so a newer upload is never
    # mistaken for what is in use. Null = nothing pinned.
    pinned_revision_no: Mapped[int | None] = mapped_column(Integer)
    pinned_note: Mapped[str | None] = mapped_column(String(200))
    # Pinned to the top of its drawer or folder listing (`doc_pages.pin_to_top`): shared,
    # not per account. Null = not pinned. Distinct from the revision pin above.
    top_pinned_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    top_pinned_by: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))
    title: Mapped[str] = mapped_column(String(DOC_TITLE_MAX))
    icon: Mapped[str | None] = mapped_column(String(16))
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("docs.id"), index=True)
    section_id: Mapped[str | None] = mapped_column(ForeignKey("sections.id"), index=True)
    list_id: Mapped[str | None] = mapped_column(ForeignKey("lists.id"), index=True)
    body_md: Mapped[str] = mapped_column(Text, default="")
    position: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    updated_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class DocVersion(Base):
    """One sitting of edits to a doc: the title and body as they stood at its end."""

    __tablename__ = "doc_versions"
    __table_args__ = (UniqueConstraint("doc_id", "version_no"),)

    id: Mapped[str] = _pk()
    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(DOC_TITLE_MAX))
    body_md: Mapped[str] = mapped_column(Text)
    author_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    note: Mapped[str | None] = mapped_column(String(200))


class DocFile(Base):
    """An image (or any file) uploaded into a doc, served at `/doc-files/{id}`. The bytes stay in
    the database like attachment blobs, so the nightly backup covers them. Events about a file
    carry its metadata, never `data`.

    On a `file` doc the rows with a `revision_no` are its revisions, 1 upward: each upload adds
    the next one and stamps the previous `superseded_at`; nothing is deleted. `note` says what
    changed (required on upload). `restored_from` names the revision a restore copied."""

    __tablename__ = "doc_files"
    __table_args__ = (
        UniqueConstraint("doc_id", "revision_no"),
        # Everything `doc_files.file_rows` reads. SQLite reaches a column stored after `data` by
        # reading the whole file, so a listing is answered from this index and never the row.
        Index(
            "ix_doc_files_listing",
            "doc_id",
            "revision_no",
            "id",
            "filename",
            "content_type",
            "size",
            "uploaded_by",
            "created_at",
            "note",
            "superseded_at",
            "restored_from",
            text("(text IS NOT NULL)"),
        ),
        # How much an account stores, asked under the write lock by each upload.
        Index("ix_doc_files_uploaded_by_size", "uploaded_by", "size"),
    )

    id: Mapped[str] = _pk()
    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()
    revision_no: Mapped[int | None] = mapped_column(Integer)
    note: Mapped[str | None] = mapped_column(String(200))
    superseded_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    restored_from: Mapped[int | None] = mapped_column(Integer)
    # Text extracted once on upload (text files as they are, spreadsheets cell by cell, PDFs
    # through pypdf): what search matches and what a PDF compare diffs. None when the type has
    # no text (images, archives, CAD).
    text: Mapped[str | None] = mapped_column(Text, deferred=True)
    # A CSV/TSV/XLSX's tables as `[[sheet name, rows], ...]`, read once on upload beside the
    # text, so comparing two revisions never parses the files again. None for other types,
    # and for an upload over `SLATE_DOC_EXTRACT_MAX_BYTES`.
    tables_json: Mapped[Any | None] = mapped_column(JSON, deferred=True)


class DocLink(Base):
    """A link a page's body makes, one row per distinct embed: `[[doc:<id>]]` or
    `[[task:<id>]]`. Written by the same change that saves the body, so "pages that link
    here" is an indexed lookup (`target_kind`, `target_id`) rather than a scan of every body.
    A target that no longer exists leaves its row; the link simply resolves to nothing."""

    __tablename__ = "doc_links"
    __table_args__ = (
        CheckConstraint("target_kind IN ('doc', 'task')", name="ck_doc_links_kind"),
        Index("ix_doc_links_target", "target_kind", "target_id"),
    )

    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"), primary_key=True)
    target_kind: Mapped[str] = mapped_column(String(8), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(12), primary_key=True)


class DocTag(Base):
    """A tag on a doc (page or file): the same `tags` tasks use, so one word cuts across both."""

    __tablename__ = "doc_tags"

    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"), primary_key=True)
    tag_id: Mapped[str] = mapped_column(
        ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True, index=True
    )


class DocComment(Base):
    """A comment on a doc (service/doc_threads.py): a page or a file. Two surfaces in one table:
    a *review* thread is anchored (a span of the page's text, a page number, a spot on an image
    or a PDF page) and can be resolved; *discussion* is the unanchored conversation along the
    side. Replies carry `parent_id` (one level). Every comment is stamped with
    `anchor_revision`, the page-history version or the file revision current when it was
    written, so it is never read against text or a drawing it was not about. `suggestion_md`
    on a review comment proposes a replacement for the quoted span; Accept applies it.
    `assignee_id` makes it an Ask for that account, open until they reply or it is resolved."""

    __tablename__ = "doc_comments"
    __table_args__ = (
        CheckConstraint("surface IN ('review', 'discussion')", name="ck_doc_comments_surface"),
    )

    id: Mapped[str] = _pk()
    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("doc_comments.id", ondelete="CASCADE"), index=True
    )
    surface: Mapped[str] = mapped_column(String(10))
    author_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    body_md: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created()
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    anchor_revision: Mapped[int] = mapped_column(Integer)
    anchor_page_revision: Mapped[int | None] = mapped_column(Integer)
    anchor_start: Mapped[int | None] = mapped_column(Integer)
    anchor_end: Mapped[int | None] = mapped_column(Integer)
    anchor_quote: Mapped[str | None] = mapped_column(Text)
    anchor_page: Mapped[int | None] = mapped_column(Integer)
    anchor_x: Mapped[float | None] = mapped_column(Float)
    anchor_y: Mapped[float | None] = mapped_column(Float)
    suggestion_md: Mapped[str | None] = mapped_column(Text)
    accepted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    assignee_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    resolved_by_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"))


# --- Triggers: rules SQLite cannot hold as column constraints. -----------------------------
class Message(Base):
    """One chat message (service/chat.py). `channel` names where it was posted: `general`,
    `list:<list id>` or `section:<section id>`; there is no channels table, a list's channel is
    the list. Ids are time-ordered (like event ids), so `ORDER BY id` is posting order and the id
    is the read cursor. A reply has `parent_id` (the thread's first message; threads are one
    level deep). `mentions_json` holds the handles `@mentioned` in the body, kept in step with
    edits. `item_id` is the task made from the message ("turn into task"). Deleting blanks the
    body and stamps `deleted_at`; the row stays so its thread holds together. `members_only`:
    hidden from guests (service/chat.py `members_only_post`): a workspace agent's post, a
    member's post that @mentions one, and every reply in such a thread."""

    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_channel_id", "channel", "id"),
        Index("ix_messages_parent_id", "parent_id", "id"),
        # The message a task was made from: asked for each task that is built.
        Index("ix_messages_item_id", "item_id", sqlite_where=text("item_id IS NOT NULL")),
    )

    id: Mapped[str] = mapped_column(String(12), primary_key=True, default=new_event_id)
    channel: Mapped[str] = mapped_column(String(40))
    parent_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    author_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    body_md: Mapped[str] = mapped_column(Text)
    mentions_json: Mapped[Any] = mapped_column(JSON, default=list)
    item_id: Mapped[str | None] = mapped_column(ForeignKey("items.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _created()
    edited_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    members_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("0"))


class MessageFile(Base):
    """A file on a chat message (service/chat_files.py): a pasted screenshot, a dropped PDF.
    Uploaded to a channel first (`message_id` null: unsent, its uploader's alone), then sent
    with a message, which is when the channel reads it. The bytes stay in the database like
    attachment blobs, so the nightly backup covers them; events carry the metadata, never
    `data`. Deleting the message deletes its files."""

    __tablename__ = "message_files"
    __table_args__ = (
        # Everything `chat_files.files_of` reads, `uploaded_by` for the caller's read filter
        # included, so a page of chat never reads the files on it (see DocFile).
        Index(
            "ix_message_files_listing",
            "message_id",
            "created_at",
            "id",
            "filename",
            "content_type",
            "size",
            "uploaded_by",
        ),
    )

    id: Mapped[str] = _pk()
    channel: Mapped[str] = mapped_column(String(40))
    message_id: Mapped[str | None] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    created_at: Mapped[datetime] = _created()


class MessageReaction(Base):
    """One emoji from one account on one chat message."""

    __tablename__ = "message_reactions"

    message_id: Mapped[str] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    emoji: Mapped[str] = mapped_column(String(32), primary_key=True)
    created_at: Mapped[datetime] = _created()


class ChannelRead(Base):
    """Private per-account read state: intentional cursor plus exact exposures beyond it.
    An empty cursor reads no prefix; no row means nothing read yet."""

    __tablename__ = "channel_reads"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(40), primary_key=True)
    read_through: Mapped[str] = mapped_column(String(12))
    exposed_ids: Mapped[list[str]] = mapped_column(JSON, default=list, server_default="[]")


class Share(Base):
    """One account's access to one section or list (service/access.py). A share only ever adds
    access: a list share reaches into a private list; a section share covers the section's
    lists that are not private themselves."""

    __tablename__ = "shares"
    __table_args__ = (UniqueConstraint("account_id", "scope_kind", "scope_id"),)

    id: Mapped[str] = _pk()
    account_id: Mapped[str] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    scope_kind: Mapped[str] = mapped_column(String(16))  # section | list
    scope_id: Mapped[str] = mapped_column(String(12), index=True)
    level: Mapped[ShareLevel] = mapped_column(_enum(ShareLevel, "share_level"))
    created_by: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    created_at: Mapped[datetime] = _created()


# Kept as plain SQL so the migration repeats them verbatim (alembic does not autogenerate
# triggers). If you change one here, change it in the migration too.

TRIGGERS: dict[str, list[str]] = {
    "events": [
        """CREATE TRIGGER events_no_update BEFORE UPDATE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END""",
        """CREATE TRIGGER events_no_delete BEFORE DELETE ON events
BEGIN SELECT RAISE(ABORT, 'events are append-only'); END""",
    ],
    "items": [
        """CREATE TRIGGER items_depth_insert BEFORE INSERT ON items
WHEN NEW.parent_id IS NOT NULL AND (
  (SELECT p4.parent_id FROM items p1
     JOIN items p2 ON p2.id = p1.parent_id
     JOIN items p3 ON p3.id = p2.parent_id
     JOIN items p4 ON p4.id = p3.parent_id
    WHERE p1.id = NEW.parent_id) IS NOT NULL)
BEGIN SELECT RAISE(ABORT, 'item depth exceeds 4: the parent is already four levels down'); END""",
        """CREATE TRIGGER items_depth_update BEFORE UPDATE OF parent_id ON items
WHEN NEW.parent_id IS NOT NULL AND (
  NEW.id IN (
    SELECT id FROM items WHERE id = NEW.parent_id
    UNION SELECT a2.id FROM items a1 JOIN items a2 ON a2.id = a1.parent_id
      WHERE a1.id = NEW.parent_id
    UNION SELECT a3.id FROM items a1 JOIN items a2 ON a2.id = a1.parent_id
      JOIN items a3 ON a3.id = a2.parent_id WHERE a1.id = NEW.parent_id
    UNION SELECT a4.id FROM items a1 JOIN items a2 ON a2.id = a1.parent_id
      JOIN items a3 ON a3.id = a2.parent_id JOIN items a4 ON a4.id = a3.parent_id
      WHERE a1.id = NEW.parent_id)
  OR (SELECT a4.parent_id FROM items a1 JOIN items a2 ON a2.id = a1.parent_id
        JOIN items a3 ON a3.id = a2.parent_id JOIN items a4 ON a4.id = a3.parent_id
       WHERE a1.id = NEW.parent_id) IS NOT NULL
  OR ((SELECT a3.parent_id FROM items a1 JOIN items a2 ON a2.id = a1.parent_id
         JOIN items a3 ON a3.id = a2.parent_id WHERE a1.id = NEW.parent_id) IS NOT NULL
      AND EXISTS (SELECT 1 FROM items WHERE parent_id = NEW.id))
  OR ((SELECT a2.parent_id FROM items a1 JOIN items a2 ON a2.id = a1.parent_id
        WHERE a1.id = NEW.parent_id) IS NOT NULL
      AND EXISTS (SELECT 1 FROM items c1 JOIN items c2 ON c2.parent_id = c1.id
                   WHERE c1.parent_id = NEW.id))
  OR ((SELECT parent_id FROM items WHERE id = NEW.parent_id) IS NOT NULL
      AND EXISTS (SELECT 1 FROM items c1 JOIN items c2 ON c2.parent_id = c1.id
                   JOIN items c3 ON c3.parent_id = c2.id WHERE c1.parent_id = NEW.id))
  OR EXISTS (SELECT 1 FROM items c1 JOIN items c2 ON c2.parent_id = c1.id
              JOIN items c3 ON c3.parent_id = c2.id JOIN items c4 ON c4.parent_id = c3.id
             WHERE c1.parent_id = NEW.id))
BEGIN SELECT RAISE(ABORT, 'item depth exceeds 4: a cycle, or a tree nesting deeper than four');
END""",
        """CREATE TRIGGER items_status_list_insert BEFORE INSERT ON items
WHEN NEW.status_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM statuses WHERE id = NEW.status_id AND list_id = NEW.list_id
)
BEGIN SELECT RAISE(ABORT, 'item status does not belong to item list'); END""",
        """CREATE TRIGGER items_status_list_update BEFORE UPDATE OF list_id, status_id ON items
WHEN NEW.status_id IS NOT NULL AND NOT EXISTS (
  SELECT 1 FROM statuses WHERE id = NEW.status_id AND list_id = NEW.list_id
)
BEGIN SELECT RAISE(ABORT, 'item status does not belong to item list'); END""",
    ],
    "statuses": [
        """CREATE TRIGGER statuses_list_update BEFORE UPDATE OF list_id ON statuses
WHEN NEW.list_id != OLD.list_id AND EXISTS (
  SELECT 1 FROM items WHERE status_id = OLD.id AND list_id != NEW.list_id
)
BEGIN SELECT RAISE(ABORT, 'cannot move status to another list while items reference it'); END""",
    ],
}

# SQLite FTS5 external-content virtual tables and their sync triggers.
# Kept in sync automatically on every INSERT/UPDATE/DELETE (including raw SQL in tests)
# and dropped before their content table so `Base.metadata.drop_all` leaves a clean database.
FTS_INDEXES: dict[str, tuple[str, tuple[str, ...]]] = {
    "items": ("items_fts", ("title", "body_md")),
    "comments": ("comments_fts", ("body_md",)),
    "docs": ("docs_fts", ("title", "body_md")),
    "messages": ("messages_fts", ("body_md",)),
}


def fts_trigger_ddl(table: str, fts_table: str, cols: tuple[str, ...]) -> list[str]:
    col_list = ", ".join(cols)
    new_vals = ", ".join(f"new.{c}" for c in cols)
    old_vals = ", ".join(f"old.{c}" for c in cols)
    return [
        f"""CREATE TRIGGER {fts_table}_ai AFTER INSERT ON {table} BEGIN
    INSERT INTO {fts_table}(rowid, {col_list}) VALUES (new.rowid, {new_vals});
END""",
        f"""CREATE TRIGGER {fts_table}_ad AFTER DELETE ON {table} BEGIN
    INSERT INTO {fts_table}({fts_table}, rowid, {col_list})
    VALUES ('delete', old.rowid, {old_vals});
END""",
        f"""CREATE TRIGGER {fts_table}_au AFTER UPDATE OF {col_list} ON {table} BEGIN
    INSERT INTO {fts_table}({fts_table}, rowid, {col_list})
    VALUES ('delete', old.rowid, {old_vals});
    INSERT INTO {fts_table}(rowid, {col_list}) VALUES (new.rowid, {new_vals});
END""",
    ]


def fts_ddl(table: str, fts_table: str, cols: tuple[str, ...]) -> list[str]:
    col_list = ", ".join(cols)
    return [
        f"""CREATE VIRTUAL TABLE IF NOT EXISTS {fts_table} USING fts5(
    {col_list},
    content='{table}',
    content_rowid='rowid',
    tokenize='unicode61'
)""",
        *fts_trigger_ddl(table, fts_table, cols),
    ]


def ensure_fts_sync(connection: Any, *, compare_text: bool = True) -> list[str]:
    """Repair FTS5 sync triggers and rebuild any index left out of sync by a SQLite batch table
    rebuild (`render_as_batch` drops a table's triggers and reassigns implicit `rowid`s).

    An index must hold exactly its table's rowids and be sound in itself. `compare_text` also
    compares every row's text with the index, which takes about three times as long: for after a
    migration, the only thing in Slate that can change text while a trigger is missing.

    Only touches FTS tables that already exist, so downgrading past the FTS migration is a no-op.
    Returns the names of FTS tables that were rebuilt.
    """
    import sqlite3

    from sqlalchemy.exc import DatabaseError as SADatabaseError

    existing_tables = {
        r[0]
        for r in connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    existing_triggers = dict(
        connection.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type='trigger'"
        ).fetchall()
    )
    rebuilt: list[str] = []
    for table, (fts_table, cols) in FTS_INDEXES.items():
        if table not in existing_tables or fts_table not in existing_tables:
            continue
        expected = dict(
            zip(
                (f"{fts_table}_ai", f"{fts_table}_ad", f"{fts_table}_au"),
                fts_trigger_ddl(table, fts_table, cols),
                strict=True,
            )
        )
        needs_rebuild = False
        for trig_name, trig_sql in expected.items():
            if existing_triggers.get(trig_name) != trig_sql:
                connection.exec_driver_sql(f"DROP TRIGGER IF EXISTS {trig_name}")
                connection.exec_driver_sql(trig_sql)
                needs_rebuild = True
        if not needs_rebuild:
            # Same number of rows and none missing: the same rowids. Both sides are read from
            # small b-trees, never the text.
            needs_rebuild = bool(
                connection.exec_driver_sql(
                    f"SELECT (SELECT count(*) FROM {table}) <> "
                    f"(SELECT count(*) FROM {fts_table}_docsize) OR EXISTS (SELECT 1 FROM {table} "
                    f"WHERE rowid NOT IN (SELECT id FROM {fts_table}_docsize))"
                ).scalar()
            )
        if not needs_rebuild:
            try:
                # Only `rank` 1 makes SQLite compare the index with the table's text.
                connection.exec_driver_sql(
                    f"INSERT INTO {fts_table}({fts_table}, rank) "
                    f"VALUES('integrity-check', {int(compare_text)})"
                )
            except (sqlite3.DatabaseError, SADatabaseError):
                needs_rebuild = True
        if needs_rebuild:
            connection.exec_driver_sql(f"INSERT INTO {fts_table}({fts_table}) VALUES('rebuild')")
            rebuilt.append(fts_table)
    return rebuilt


for _table, _statements in TRIGGERS.items():
    for _sql in _statements:
        event.listen(
            Base.metadata.tables[_table], "after_create", DDL(_sql).execute_if(dialect="sqlite")
        )

for _table, (_fts_table, _cols) in FTS_INDEXES.items():
    for _sql in fts_ddl(_table, _fts_table, _cols):
        event.listen(
            Base.metadata.tables[_table], "after_create", DDL(_sql).execute_if(dialect="sqlite")
        )
    event.listen(
        Base.metadata.tables[_table],
        "before_drop",
        DDL(f"DROP TABLE IF EXISTS {_fts_table}").execute_if(dialect="sqlite"),
    )


class WorkLease(Base):
    """An agent's hold on a task it took with `POST /work/next` (service/work.py): who, since
    when, until when. The take itself is an `item.reported` (working) event; the lease is the
    timer that lets an abandoned take go back. A heartbeat moves `until` with no event, like
    `Token.last_used_at` (core.BOOKKEEPING_MODELS); a scheduler sweep releases expired leases
    with an `item.reported` idle event by `system`."""

    __tablename__ = "work_leases"

    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    claimed_at: Mapped[datetime] = _created()
    until: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    run_id: Mapped[str | None] = mapped_column(String(64))
    asked_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    quarantined: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class ChatWake(Base):
    """An agent's pending or open turn in one chat channel or thread (service/turns.py): a
    person @mentioned it there, so its runner has work to take. One row per (agent, channel,
    thread); `thread_id` is "" for the channel itself (NULL cannot be part of the key).
    `message_id` is the newest mention not yet answered and `since_id` the oldest; a take sets
    `taken_id` (the mentions up to it are this turn's), `claimed_at` and `until`, the lease a
    heartbeat moves as bookkeeping (core.BOOKKEEPING). Made, taken and ended inside events
    (`message.mentioned_agent`, `message.agent_turn`), never a status on anything."""

    __tablename__ = "chat_wakes"
    run_id: Mapped[str | None] = mapped_column(String(64))

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    channel: Mapped[str] = mapped_column(String(40), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(12), primary_key=True, default="")
    message_id: Mapped[str] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    since_id: Mapped[str] = mapped_column(String(12))
    taken_id: Mapped[str | None] = mapped_column(String(12))
    created_at: Mapped[datetime] = _created()
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    until: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)


class DocWake(Base):
    """An agent's pending or open turn on one doc (service/turns.py): a person @mentioned it
    on the page or in one of its comment threads, so its runner has work to take. One row per
    (agent, doc, thread); `thread_id` is the thread's first comment, or "" for a mention in the
    page body (the answer then starts a new discussion thread). `mention_no` counts the
    mentions so far and a take sets `taken_no` (the mentions up to it are this turn's);
    `comment_id`, `excerpt` and `by_id` are the newest mention's. `claimed_at`, `until` and
    `run_id` are the lease, as on `ChatWake`; a heartbeat moves `until` as bookkeeping. Made,
    taken and ended inside events (`doc.mentioned_agent`, `doc.agent_turn`)."""

    __tablename__ = "doc_wakes"

    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    doc_id: Mapped[str] = mapped_column(ForeignKey("docs.id", ondelete="CASCADE"), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(12), primary_key=True, default="")
    comment_id: Mapped[str | None] = mapped_column(String(12))
    by_id: Mapped[str] = mapped_column(String(12))
    excerpt: Mapped[str] = mapped_column(String(200), default="")
    mention_no: Mapped[int] = mapped_column(Integer, default=1)
    taken_no: Mapped[int | None] = mapped_column(Integer)
    run_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = _created()
    claimed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    until: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)


class AgentThread(Base):
    """An agent's own conversation for one item, as the agent's runtime knows it: an opaque
    `ref` (its session or thread id) and an optional `url` to open it. One per (item, agent).
    Slate attaches no meaning to either; the agent's adapter stores it with a report, heartbeat
    or finish (`thread: {ref, url}`) and reads it back from `/work/next` to continue the same
    session on the next turn. Written inside the `item.reported` change that carries it."""

    __tablename__ = "agent_threads"

    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    ref: Mapped[str] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(String(2000))
    updated_at: Mapped[datetime] = _created()


class WorkspaceSetting(Base):
    """One workspace-wide setting, by key, as JSON.
    Changed only through `apply_change()`, as a `settings.changed` event."""

    __tablename__ = "workspace_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)
