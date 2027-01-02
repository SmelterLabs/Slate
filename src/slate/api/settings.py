"""Workspace settings for agent restrictions, default filing, and AI task creation."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from slate.api.auth import AdminAuth, DbSession
from slate.db import release
from slate.service import (
    agent_rules,
    ai_settings,
    aiadd,
    lists,
    reports,
    updates,
    workspace_settings,
)

router = APIRouter(tags=["settings"])

ActionKey = Literal[tuple(agent_rules.ACTIONS)]  # type: ignore[valid-type]
AiProviderKey = Literal[tuple(ai_settings.PROVIDERS)]  # type: ignore[valid-type]


class AgentAction(BaseModel):
    key: ActionKey
    label: str = Field(description="What it covers, read after 'Agents may not …'")


class AgentRulesOut(BaseModel):
    denied: list[ActionKey] = Field(description="What agent accounts may not do, whatever token")
    default: bool = Field(description="True until someone saves a list: the default applies")
    allow_member_byo: bool = Field(
        default=True,
        description="Whether workspace members may register and connect their own personal agents",
    )
    actions: list[AgentAction] = Field(description="Every key the list can name")


class AgentRulesIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    denied: list[ActionKey] | None = Field(
        default=None,
        description="The full list to keep (replaces it); [] lets agents do everything",
    )
    allow_member_byo: bool | None = Field(
        default=None,
        description="Whether workspace members may register and connect their own personal agents",
    )


class InboxListSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inbox_list_id: str | None = Field(
        description="Inbox list id, or null to require a list when filing"
    )


class WorkspaceScheduleOut(BaseModel):
    timezone: str = Field(description="Workspace IANA timezone")
    timezone_from_env: bool = Field(
        default=False,
        description="True when SLATE_TIMEZONE was explicitly configured on the server",
    )
    default_due_time: str = Field(
        description="24-hour HH:MM clock time given to a date-only due date (default 17:00)"
    )
    agent_start_time: str = Field(
        description="24-hour HH:MM clock time when agents start date-only tasks and parked "
        "cards return (default 06:00)"
    )


class WorkspaceScheduleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timezone: str | None = Field(
        default=None,
        max_length=64,
        description="Workspace IANA timezone (e.g. Europe/London); null resets to SLATE_TIMEZONE",
    )
    default_due_time: str | None = Field(
        default=None,
        description="24-hour HH:MM clock time for date-only due dates; null resets to 17:00",
    )
    agent_start_time: str | None = Field(
        default=None,
        description="24-hour HH:MM clock time for date-only agent starts; null resets to 06:00",
    )


class AgentDoneSetting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hold: bool = Field(
        description="True: an agent's done leaves the card open, marked finished, until a "
        "person closes it. False: an agent's done closes the card"
    )


class AiBackupOut(BaseModel):
    enabled: bool
    active: bool
    provider: AiProviderKey | None
    model: str
    url: str
    has_api_key: bool


class AiSettingsOut(BaseModel):
    enabled: bool
    active: bool = Field(description="True when enabled and the provider has credentials/endpoint")
    provider: AiProviderKey | None
    model: str
    url: str
    has_api_key: bool
    oauth_connected: bool
    oauth_account: str | None
    source: Literal["db", "env", "none"]
    cli_detected: dict[str, bool]
    bridge_url: str | None = None
    status_reason: str = ""
    secret_key_ready: bool
    defaults: dict[str, str]
    backup: AiBackupOut


class AiBackupIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    provider: AiProviderKey | None = None
    model: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool | None = None


class AiSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool | None = None
    provider: AiProviderKey | None = None
    model: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    clear_api_key: bool | None = None
    backup: AiBackupIn | None = None


class AiModelsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: AiProviderKey | None = None
    url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    slot: Literal["primary", "backup"] = "primary"


class AiModelOption(BaseModel):
    id: str
    label: str


class AiModelsOut(BaseModel):
    models: list[AiModelOption]
    error: str | None = None


class AiTestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: AiProviderKey | None = None
    model: str | None = Field(default=None, max_length=200)
    url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)
    slot: Literal["primary", "backup"] = "primary"


class AiTestOut(BaseModel):
    ok: bool
    provider: str | None
    model: str
    latency_ms: int
    detail: str


class OAuthStartOut(BaseModel):
    authorize_url: str
    state: str
    redirect_uri: str


class OAuthCompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    callback: str = Field(min_length=1, max_length=4000)
    state: str | None = Field(default=None, max_length=200)


@router.get("/settings/inbox", response_model=InboxListSetting)
def get_inbox_list(_: AdminAuth, session: DbSession) -> InboxListSetting:
    """Read the workspace's default filing list."""
    return InboxListSetting(inbox_list_id=lists.inbox_list_id(session))


@router.put("/settings/inbox", response_model=InboxListSetting)
def set_inbox_list(body: InboxListSetting, auth: AdminAuth, session: DbSession) -> InboxListSetting:
    """Set or clear the workspace's default filing list (admin). Choose an active work list
    you can file in."""
    lists.set_inbox_list(session, auth.actor, body.inbox_list_id)
    return body


@router.get("/settings/schedule", response_model=WorkspaceScheduleOut)
def get_workspace_schedule(_: AdminAuth, session: DbSession) -> Any:
    """Read the workspace timezone, default date-only due time, and date-only agent start time."""
    return workspace_settings.get_schedule(session)


@router.put("/settings/schedule", response_model=WorkspaceScheduleOut)
def set_workspace_schedule(body: WorkspaceScheduleIn, auth: AdminAuth, session: DbSession) -> Any:
    """Update the workspace timezone, default due time, and/or agent start time (owner or admin
    person only)."""
    changes = body.model_dump(exclude_unset=True)
    return workspace_settings.set_schedule(session, auth.actor, **changes)


@router.get("/settings/agent-done", response_model=AgentDoneSetting)
def get_agent_done(_: AdminAuth, session: DbSession) -> AgentDoneSetting:
    """Read whether an agent's finished card waits for a person's OK."""
    return AgentDoneSetting(hold=reports.holds_done(session))


@router.put("/settings/agent-done", response_model=AgentDoneSetting)
def set_agent_done(body: AgentDoneSetting, auth: AdminAuth, session: DbSession) -> AgentDoneSetting:
    """Choose what an agent's finish does (owner or admin person only: an agent may not change
    this, even on an admin token). With `hold`, any agent-owned transition into `done` (report,
    work finish, closing line or direct status update) keeps the card open under a `review` flag
    marked `finished`, for the person who asked this turn, else the owner; that person closing
    the card is the OK."""
    reports.set_hold_done(session, auth.actor, body.hold)
    return body


@router.get("/settings/agents", response_model=AgentRulesOut)
def get_agent_rules(_: AdminAuth, session: DbSession) -> Any:
    """What agent accounts may never do in this workspace, whatever their token or role. With
    nothing saved, agents may not delete for good, archive sections or lists, share, or issue
    tokens. A person is not limited by this, owners and admins included, but an assistant they
    connected through OAuth is, whichever account it acts as."""
    return agent_rules.view(session)


@router.put("/settings/agents", response_model=AgentRulesOut)
def set_agent_rules(body: AgentRulesIn, auth: AdminAuth, session: DbSession) -> Any:
    """Replace what agent accounts may never do (`denied`, a list of action keys) and/or toggle
    whether workspace members may register and connect their own personal agents
    (`allow_member_byo`). Owner or admin people only: an agent may not change this, even on an
    admin token. Recorded as a `settings.changed` event."""
    return agent_rules.set_denied(
        session,
        auth.actor,
        list(body.denied) if body.denied is not None else None,
        allow_byo=body.allow_member_byo,
    )


@router.get("/settings/ai", response_model=AiSettingsOut)
def get_ai_settings(_: AdminAuth, session: DbSession) -> Any:
    """Read workspace AI task creation settings (credentials are never returned)."""
    return ai_settings.view(session)


@router.put("/settings/ai", response_model=AiSettingsOut)
def set_ai_settings(body: AiSettingsIn, auth: AdminAuth, session: DbSession) -> Any:
    """Save workspace AI provider, model, URL, and encrypted API key (admin people only)."""
    return ai_settings.save(session, auth.actor, body.model_dump(exclude_unset=True))


@router.post("/settings/ai/models", response_model=AiModelsOut)
async def list_ai_models(body: AiModelsIn, auth: AdminAuth, session: DbSession) -> Any:
    """Probe the selected AI provider and return its live available models (an admin person;
    a saved key is sent only to the saved provider's saved address)."""
    ai_settings.require_admin_person(session, auth.actor)
    release(session)
    return await run_in_threadpool(
        ai_settings.discover_models,
        session,
        provider=body.provider,
        api_key=body.api_key,
        url=body.url,
        slot=body.slot,
    )


@router.post("/settings/ai/test", response_model=AiTestOut)
async def test_ai_settings(body: AiTestIn, auth: AdminAuth, session: DbSession) -> Any:
    """Run a quick live round-trip against the configured or draft AI provider (an admin
    person; a saved key is sent only to the saved provider's saved address)."""
    ai_settings.require_admin_person(session, auth.actor)
    release(session)
    return await run_in_threadpool(
        aiadd.test_connection,
        session,
        provider_name=body.provider,
        model=body.model,
        url=body.url,
        api_key=body.api_key,
        slot=body.slot,
    )


@router.post("/settings/ai/oauth/start", response_model=OAuthStartOut)
def start_ai_oauth(auth: AdminAuth, session: DbSession) -> Any:
    """Start Sign in with ChatGPT (OpenAI OAuth 2.0 + PKCE) and return the authorize URL."""
    return ai_settings.oauth_start(session, auth.actor)


@router.post("/settings/ai/oauth/complete", response_model=AiSettingsOut)
async def complete_ai_oauth(body: OAuthCompleteIn, auth: AdminAuth, session: DbSession) -> Any:
    """Complete Sign in with ChatGPT by exchanging the pasted callback URL or code."""
    return await run_in_threadpool(
        ai_settings.oauth_complete, session, auth.actor, callback=body.callback, state=body.state
    )


@router.post("/settings/ai/oauth/disconnect", response_model=AiSettingsOut)
def disconnect_ai_oauth(auth: AdminAuth, session: DbSession) -> Any:
    """Disconnect and delete stored ChatGPT OAuth credentials."""
    return ai_settings.oauth_disconnect(session, auth.actor)


class UpdateChannelIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    channel: Literal["stable", "main"] = Field(
        description="Update channel: 'stable' tracks GitHub Releases; 'main' tracks the main branch"
    )


class UpdateApplyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ref: str | None = Field(
        default=None,
        max_length=120,
        description="Optional tag or branch to update to (defaults to the channel's latest)",
    )
    confirm_password: str | None = Field(
        default=None,
        max_length=128,
        description=(
            "Your password: needed unless the call is a browser session's (its HttpOnly cookie, no "
            "Authorization header)"
        ),
    )


class UpdateStatusOut(BaseModel):
    enabled: bool
    channel: Literal["stable", "main"]
    current_version: str
    current_rev: str
    current_commit: str | None
    commits_ahead: int | None = None
    commits_behind: int | None = None
    display_version: str
    active_runs: int = 0
    available: bool
    latest_version: str | None
    latest_title: str | None
    notes_md: str | None
    release_url: str | None
    published_at: str | None
    checked_at: str | None
    error: str | None
    updater_configured: bool
    updater_status: dict[str, Any] | None
    target_ref: str | None
    manual_command: str


@router.get("/settings/updates", response_model=UpdateStatusOut)
async def get_update_status(_: AdminAuth, session: DbSession) -> Any:
    """Read the workspace's update channel and whether a newer Slate build is available (admin)."""
    ch = updates.channel(session)
    active = updates.active_run_count(session)
    release(session)
    return await run_in_threadpool(updates.status, ch, active_runs=active)


@router.put("/settings/updates", response_model=UpdateStatusOut)
async def set_update_channel(body: UpdateChannelIn, auth: AdminAuth, session: DbSession) -> Any:
    """Switch the workspace's update channel between `stable` releases and `main` (admin person)."""
    ch = updates.set_channel(session, auth.actor, body.channel)
    active = updates.active_run_count(session)
    release(session)
    return await run_in_threadpool(updates.status, ch, force=True, active_runs=active)


@router.post("/settings/updates/check", response_model=UpdateStatusOut)
async def check_updates_now(_: AdminAuth, session: DbSession) -> Any:
    """Bypass the cache and check GitHub for a newer Slate build right now (admin)."""
    ch = updates.channel(session)
    active = updates.active_run_count(session)
    release(session)
    return await run_in_threadpool(updates.status, ch, force=True, active_runs=active)


@router.post("/settings/updates/apply")
async def apply_update_now(
    request: Request,
    auth: AdminAuth,
    session: DbSession,
    body: UpdateApplyIn | None = None,
) -> dict[str, Any]:
    """Trigger the host-side updater helper to back up, pull and restart Slate (admin person).

    Requires non-script-readable auth (an HttpOnly browser session cookie) or a verified
    `confirm_password` step-up check so a leaked script-readable bearer token cannot trigger host
    updates. 403 without a password or with a wrong one, 429 after ten tries in a minute. An
    account with no password has none to confirm: its own full-access token is enough, since that
    token could choose one.
    """
    from slate.api.auth_human import password_attempts
    from slate.service import human_auth

    updates.require_admin_person(session, auth.actor)
    using_cookie = (
        auth.principal.browser_session
        and not auth.principal.exchanged
        and not request.headers.get("authorization")
    )
    if not using_cookie and not auth.account.password_hash:
        human_auth.require_full_power(session, auth.principal, "update Slate")
    elif not using_cookie:
        confirm = body.confirm_password if body else None
        password_attempts.take(auth.account.id)
        if not confirm:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail=(
                    "applying updates requires an HttpOnly browser session or "
                    "confirm_password step-up"
                ),
            )
        if not await run_in_threadpool(
            human_auth.verify_password, confirm, auth.account.password_hash
        ):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                detail="That password is not right. Slate was not updated.",
            )
    ch = updates.channel(session)
    ref = body.ref if body else None
    release(session)
    return await run_in_threadpool(updates.apply_update, ch, ref)
