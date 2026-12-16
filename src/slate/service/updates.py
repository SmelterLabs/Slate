"""Self-update checks and optional one-click updates through a host-side updater helper.

Slate compares its running build (`__version__` and `build.build_info()`) against GitHub on the
workspace's chosen channel (`updates.channel` in `workspace_settings`):

- `stable` (default): checks the latest GitHub Release (`vX.Y.Z`) of `SLATE_UPDATE_REPO`.
- `main`: checks the tip commit of `main` on `SLATE_UPDATE_REPO`.

Checks are cached in memory for `CACHE_TTL_SECONDS` (20 minutes) and can be disabled entirely with
`SLATE_UPDATE_CHECK_ENABLED=false` for air-gapped installs. The in-process scheduler calls `poll()`
on its tick loop; whenever a fresh check finds a change in update availability, it broadcasts an
id-less `updates.available` message on the live SSE bus so open admin boards surface the update
without reloading or visiting Settings.

When a host-side updater helper (`scripts/slate_updater.py`, installed by `deploy/server/deploy.sh`)
is configured via `SLATE_UPDATER_URL` and `SLATE_UPDATER_TOKEN`, an owner or admin person can
trigger a backup + pull + restart directly from the board. Without the helper, the UI shows the
manual update command instead.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import UTC, datetime
from typing import Any, Literal

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from slate import __version__, build, db
from slate.models import WorkLease, WorkspaceSetting, utcnow
from slate.service import access
from slate.service.bus import bus
from slate.service.core import Actor, apply_change
from slate.service.errors import Invalid, Unavailable
from slate.settings import settings

CHANNEL_KEY = "updates.channel"
CHANNELS: tuple[Literal["stable", "main"], ...] = ("stable", "main")
DEFAULT_CHANNEL: Literal["stable", "main"] = "stable"
EVENT_TYPE = "updates.available"
CACHE_TTL_SECONDS = 20 * 60
GITHUB_TIMEOUT = 8.0
UPDATER_TIMEOUT = 5.0
NOTES_MAX_CHARS = 4000

_SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:[-+].*)?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

_cache_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_last_poll_at: dict[tuple[str, str], float] = {}
_last_announced: tuple[str, bool, str | None, int | None] | None = None


def clear_cache() -> None:
    """Drop all cached update checks (used on channel change and in tests)."""
    global _last_announced
    with _cache_lock:
        _cache.clear()
        _last_poll_at.clear()
        _last_announced = None


def active_run_count(session: Session) -> int:
    """Number of currently active agent task leases (work that a restart would interrupt)."""
    now = utcnow()
    return int(
        session.scalar(select(func.count()).select_from(WorkLease).where(WorkLease.until > now))
        or 0
    )


def format_version(version: str, commits_ahead: int | None, commit: str | None) -> str:
    """`v0.2.0` on a tagged release, or `v0.2.0+N · <sha>` when ahead of the last tag."""
    base = f"v{version.lstrip('v')}"
    if commits_ahead and commits_ahead > 0:
        return f"{base}+{commits_ahead} · {commit}" if commit else f"{base}+{commits_ahead}"
    return base


def require_admin_person(session: Session, actor: Actor) -> None:
    """Only an owner or admin *person* may change update settings or trigger an update."""
    access.require_admin_person(session, actor, "manage Slate updates")


def channel(session: Session) -> Literal["stable", "main"]:
    """Read the workspace's update channel (`stable` by default)."""
    row = session.get(WorkspaceSetting, CHANNEL_KEY)
    if row is not None and row.value_json in CHANNELS:
        return row.value_json
    return DEFAULT_CHANNEL


def set_channel(session: Session, actor: Actor, value: str) -> Literal["stable", "main"]:
    """Change the workspace's update channel (`stable` or `main`). Admin person only."""
    require_admin_person(session, actor)
    if value not in CHANNELS:
        raise Invalid("channel must be 'stable' or 'main'")
    with apply_change(session, actor) as cx:
        row = session.get(WorkspaceSetting, CHANNEL_KEY)
        before = (
            row.value_json if row is not None and row.value_json in CHANNELS else DEFAULT_CHANNEL
        )
        if before == value:
            return before
        if row is None:
            row = WorkspaceSetting(key=CHANNEL_KEY)
            session.add(row)
        row.value_json = value
        cx.record("settings.changed", field=CHANNEL_KEY, before=before, after=value, covers=[row])
    clear_cache()
    return value  # type: ignore[return-value]


def _parse_semver(raw: str | None) -> tuple[int, int, int] | None:
    if not raw:
        return None
    m = _SEMVER_RE.match(raw.strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _is_newer_release(current: str, latest: str) -> bool:
    cur_v = _parse_semver(current)
    lat_v = _parse_semver(latest)
    if cur_v is not None and lat_v is not None:
        return lat_v > cur_v
    return latest.strip().lstrip("v") != current.strip().lstrip("v")


def _manual_command(ch: Literal["stable", "main"], target_ref: str | None) -> str:
    if ch == "main":
        tag = "SLATE_IMAGE_TAG=main"
        return f"{tag} docker compose pull && {tag} docker compose up -d"
    if target_ref:
        return "docker compose pull && docker compose up -d"
    return "docker compose pull && docker compose up -d"


def _updater_configured() -> bool:
    url = settings.updater_url.strip()
    token = settings.updater_token.strip()
    return bool(url and token and url.startswith(("http://", "https://")))


def _github_headers() -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"Slate/{__version__}",
    }


def _fetch_github(
    repo: str, ch: Literal["stable", "main"], current_commit: str | None = None
) -> dict[str, Any]:
    """Query GitHub for the latest release (stable) or main tip commit / delta (main)."""
    if not _REPO_RE.match(repo):
        return {"error": f"Invalid SLATE_UPDATE_REPO: {repo!r}"}

    now_iso = datetime.now(UTC).isoformat()
    try:
        with httpx.Client(timeout=GITHUB_TIMEOUT, follow_redirects=False) as client:
            if ch == "stable":
                url = f"https://api.github.com/repos/{repo}/releases/latest"
                resp = client.get(url, headers=_github_headers())
                if resp.status_code == 404:
                    return {
                        "latest_version": None,
                        "latest_title": None,
                        "notes_md": None,
                        "release_url": f"https://github.com/{repo}/releases",
                        "published_at": None,
                        "commits_behind": None,
                        "target_ref": None,
                        "checked_at": now_iso,
                        "error": None,
                    }
                resp.raise_for_status()
                data = resp.json()
                tag = str(data.get("tag_name") or "").strip() or None
                title = str(data.get("name") or tag or "").strip() or None
                body = str(data.get("body") or "").strip()
                if len(body) > NOTES_MAX_CHARS:
                    body = body[:NOTES_MAX_CHARS].rstrip() + "\n…"
                return {
                    "latest_version": tag,
                    "latest_title": title,
                    "notes_md": body or None,
                    "release_url": str(data.get("html_url") or "") or None,
                    "published_at": str(data.get("published_at") or "") or None,
                    "commits_behind": None,
                    "target_ref": tag,
                    "checked_at": now_iso,
                    "error": None,
                }

            # channel == "main": try /compare/{current_commit}...main for exact commit delta first.
            commits_behind: int | None = None
            if current_commit and re.match(r"^[0-9a-fA-F]{7,40}$", current_commit):
                cmp_url = f"https://api.github.com/repos/{repo}/compare/{current_commit}...main"
                cmp_resp = client.get(cmp_url, headers=_github_headers())
                if cmp_resp.status_code == 200:
                    cmp_data = cmp_resp.json()
                    ahead_by = cmp_data.get("ahead_by")
                    if isinstance(ahead_by, int) and ahead_by >= 0:
                        commits_behind = ahead_by
                    commits = cmp_data.get("commits") or []
                    if commits:
                        tip = commits[-1]
                        sha = str(tip.get("sha") or "").strip()
                        short = sha[:8] if sha else None
                        commit_obj = tip.get("commit") or {}
                        full_msg = str(commit_obj.get("message") or "").strip()
                        first_line = full_msg.splitlines()[0].strip() if full_msg else None
                        committer = commit_obj.get("committer") or {}
                        published_at = str(committer.get("date") or "") or None
                        # Summarize up to the latest 8 commit titles for the pre-update prompt.
                        summary_lines = []
                        for item in reversed(commits[-8:]):
                            msg = str((item.get("commit") or {}).get("message") or "")
                            subj = (msg.splitlines() or [""])[0].strip()
                            if subj:
                                summary_lines.append(f"- {subj}")
                        notes = "\n".join(summary_lines)
                        if len(commits) > 8:
                            notes += f"\n…and {len(commits) - 8} more commit(s)"
                        return {
                            "latest_version": short,
                            "latest_sha": sha or None,
                            "latest_title": first_line,
                            "notes_md": notes[:NOTES_MAX_CHARS] or None,
                            "release_url": str(
                                cmp_data.get("html_url") or tip.get("html_url") or ""
                            )
                            or None,
                            "published_at": published_at,
                            "commits_behind": commits_behind,
                            "target_ref": "main",
                            "checked_at": now_iso,
                            "error": None,
                        }
                    if commits_behind == 0:
                        return {
                            "latest_version": current_commit[:8],
                            "latest_sha": current_commit,
                            "latest_title": None,
                            "notes_md": None,
                            "release_url": f"https://github.com/{repo}/commits/main",
                            "published_at": None,
                            "commits_behind": 0,
                            "target_ref": "main",
                            "checked_at": now_iso,
                            "error": None,
                        }

            url = f"https://api.github.com/repos/{repo}/commits/main"
            resp = client.get(url, headers=_github_headers())
            resp.raise_for_status()
            data = resp.json()
            sha = str(data.get("sha") or "").strip()
            short = sha[:8] if sha else None
            commit_obj = data.get("commit") or {}
            full_msg = str(commit_obj.get("message") or "").strip()
            first_line = full_msg.splitlines()[0].strip() if full_msg else None
            committer = commit_obj.get("committer") or {}
            published_at = str(committer.get("date") or "") or None
            if len(full_msg) > NOTES_MAX_CHARS:
                full_msg = full_msg[:NOTES_MAX_CHARS].rstrip() + "\n…"
            return {
                "latest_version": short,
                "latest_sha": sha or None,
                "latest_title": first_line,
                "notes_md": full_msg or None,
                "release_url": str(data.get("html_url") or "") or None,
                "published_at": published_at,
                "commits_behind": commits_behind,
                "target_ref": "main",
                "checked_at": now_iso,
                "error": None,
            }
    except httpx.HTTPStatusError as exc:
        return {
            "checked_at": now_iso,
            "error": f"GitHub returned HTTP {exc.response.status_code}",
        }
    except (httpx.HTTPError, ValueError) as exc:
        return {
            "checked_at": now_iso,
            "error": f"Could not reach GitHub: {exc}",
        }


def _fetch_updater_status() -> dict[str, Any] | None:
    if not _updater_configured():
        return None
    base = settings.updater_url.rstrip("/")
    try:
        with httpx.Client(timeout=UPDATER_TIMEOUT) as client:
            resp = client.get(
                f"{base}/status",
                headers={"Authorization": f"Bearer {settings.updater_token.strip()}"},
            )
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else None
    except (httpx.HTTPError, ValueError):
        return {
            "state": "unreachable",
            "stage": "unreachable",
            "detail": "Updater helper is not responding.",
        }


def status(
    ch: Literal["stable", "main"],
    *,
    force: bool = False,
    include_updater: bool = True,
    active_runs: int = 0,
) -> dict[str, Any]:
    """Return update availability for `ch`. Safe to run off-session (network I/O)."""
    info = build.build_info()
    current_version = __version__
    current_rev = info["rev"]
    current_commit = info["commit"]
    commits_ahead = info.get("commits_ahead")
    display_version = format_version(current_version, commits_ahead, current_commit)
    enabled = bool(settings.update_check_enabled)
    repo = settings.update_repo.strip() or "SmelterLabs/Slate"
    configured = _updater_configured()

    remote: dict[str, Any] = {}
    fetched = False
    if enabled:
        key = (repo, ch)
        now = time.monotonic()
        with _cache_lock:
            entry = _cache.get(key)
        if not force and entry is not None and (now - entry[0]) < CACHE_TTL_SECONDS:
            remote = entry[1]
        else:
            remote = _fetch_github(repo, ch, current_commit=current_commit)
            fetched = True
            # Cache clean responses for CACHE_TTL_SECONDS; skip errors so retries work.
            if not remote.get("error"):
                with _cache_lock:
                    _cache[key] = (now, remote)

    latest_version = remote.get("latest_version")
    target_ref = remote.get("target_ref")
    commits_behind = remote.get("commits_behind")
    available = False
    if enabled and not remote.get("error") and latest_version:
        if ch == "stable":
            available = _is_newer_release(current_version, latest_version)
        else:
            if isinstance(commits_behind, int):
                available = commits_behind > 0
            elif current_commit:
                latest_sha = str(remote.get("latest_sha") or latest_version)
                available = not latest_sha.lower().startswith(current_commit.lower())

    updater_state = _fetch_updater_status() if include_updater else None

    result = {
        "enabled": enabled,
        "channel": ch,
        "current_version": current_version,
        "current_rev": current_rev,
        "current_commit": current_commit,
        "commits_ahead": commits_ahead,
        "commits_behind": commits_behind,
        "display_version": display_version,
        "active_runs": active_runs,
        "available": available,
        "latest_version": latest_version,
        "latest_title": remote.get("latest_title"),
        "notes_md": remote.get("notes_md"),
        "release_url": remote.get("release_url"),
        "published_at": remote.get("published_at"),
        "checked_at": remote.get("checked_at"),
        "error": remote.get("error"),
        "updater_configured": configured,
        "updater_status": updater_state,
        "target_ref": target_ref,
        "manual_command": _manual_command(ch, target_ref),
    }
    if fetched and enabled and not remote.get("error"):
        _publish_if_changed(result)
    return result


def _publish_if_changed(data: dict[str, Any]) -> bool:
    """Broadcast `updates.available` on the live SSE bus when availability or target changes."""
    global _last_announced
    sig = (
        str(data["channel"]),
        bool(data["available"]),
        data.get("latest_version"),
        data.get("commits_behind"),
    )
    with _cache_lock:
        prev = _last_announced
        if prev == sig:
            return False
        _last_announced = sig
    if prev is None and not data["available"]:
        return False
    bus.publish_live(
        {
            "type": EVENT_TYPE,
            "at": utcnow().isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "after": data,
        }
    )
    return True


def poll(session: Session, now: datetime) -> dict[str, Any] | None:
    """Scheduler hook: refresh GitHub update status when the cache TTL expires and notify live
    admin boards when availability changes. Returns None when skipped (disabled or fresh)."""
    del now
    if not settings.update_check_enabled:
        return None
    ch = channel(session)
    repo = settings.update_repo.strip() or "SmelterLabs/Slate"
    key = (repo, ch)
    now_mono = time.monotonic()
    with _cache_lock:
        entry = _cache.get(key)
        last_try = _last_poll_at.get(key)
        if entry is not None and (now_mono - entry[0]) < CACHE_TTL_SECONDS:
            return None
        if last_try is not None and (now_mono - last_try) < CACHE_TTL_SECONDS:
            return None
        _last_poll_at[key] = now_mono
    active = active_run_count(session)
    db.release(session)
    data = status(ch, force=False, include_updater=False, active_runs=active)
    if data.get("error"):
        return {"error": data["error"]}
    return {"available": data["available"], "latest_version": data["latest_version"]}


_VALID_TAG_RE = re.compile(r"^v?\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.]+)?$")
_VALID_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")


def validate_ref(ref: str) -> str:
    """Only allow 'main', 'latest', a semver tag, or a 7-40 char hex commit SHA."""
    cleaned = (ref or "").strip()
    if cleaned in ("main", "latest"):
        return cleaned
    if _VALID_TAG_RE.fullmatch(cleaned) or _VALID_SHA_RE.fullmatch(cleaned):
        return cleaned
    raise Invalid("invalid update ref: must be 'main', 'latest', a semver tag, or a commit SHA")


def apply_update(ch: Literal["stable", "main"], target_ref: str | None = None) -> dict[str, Any]:
    """Ask the configured host-side updater helper to back up, pull and restart Slate."""
    if not _updater_configured():
        raise Unavailable(
            "One-click updates are not configured on this server. "
            "Update manually with docker compose pull && docker compose up -d."
        )
    ref = validate_ref(target_ref or ("main" if ch == "main" else "latest"))

    base = settings.updater_url.rstrip("/")
    try:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{base}/update",
                headers={"Authorization": f"Bearer {settings.updater_token.strip()}"},
                json={"channel": ch, "ref": ref},
            )
            if resp.status_code == 409:
                data = resp.json() if resp.content else {}
                return data if isinstance(data, dict) else {"state": "running", "stage": "running"}
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else {"state": "running", "stage": "starting"}
    except httpx.HTTPStatusError as exc:
        raise Unavailable(f"Updater helper returned HTTP {exc.response.status_code}") from None
    except (httpx.HTTPError, ValueError) as exc:
        raise Unavailable(f"Could not reach updater helper: {exc}") from None
