from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Schemes that run code or read local data when a link is opened: never a badge link, whatever
# SLATE_LINK_SCHEMES says.
UNSAFE_LINK_SCHEMES = frozenset({"javascript", "data", "vbscript", "blob", "file"})
BOOTSTRAP_SECRET_MIN_LENGTH = 24


def safe_link_schemes(schemes: list[str]) -> list[str]:
    """`schemes` lower-cased, without the unsafe ones (the check behind every use)."""
    return [s.lower() for s in schemes if s.lower() not in UNSAFE_LINK_SCHEMES]


class Settings(BaseSettings):
    """Runtime configuration. Every value can be set as SLATE_<NAME> in the environment."""

    model_config = SettingsConfigDict(env_prefix="SLATE_", env_file=".env", extra="ignore")

    database_path: Path = Path("data/slate.db")
    # SQLite durability mode (`PRAGMA synchronous`): FULL (default, durable across power loss),
    # NORMAL (faster WAL commits, safe against process crashes), EXTRA, or OFF.
    sqlite_synchronous: str = "FULL"
    timezone: str = "UTC"
    static_dir: Path | None = None  # built board; None = not served
    scheduler_enabled: bool = True
    scheduler_interval_seconds: float = 60.0
    # The automations engine (slate.scheduler). Separate from the scheduler so the board's e2e
    # tests can run rules live while recurrence and due events stay off.
    automations_enabled: bool = True
    # Phone and desktop notifications (service/push.py). Also needs secret_key (VAPID is derived).
    push_enabled: bool = True
    # The key encrypts automation signing secrets and derives the Web Push signing key.
    secret_key: str | None = None
    # Where automation `webhook` actions and Web Push may post. Private targets (loopback,
    # LAN and tailnet ranges, link-local, bare names, .local and friends) are refused unless
    # this is true, both when a URL is saved and again when it is resolved at send time:
    # otherwise any write token could probe the services next to Slate. Turn it on when a
    # receiver runs on the same host or network.
    outbound_private_targets: bool = False
    # Hosts a browser's Web Push endpoint may be on (glob patterns). "*" allows any https
    # host whose addresses are public (private ones need outbound_private_targets); the
    # default is the push services of the common browsers.
    push_endpoint_hosts: list[str] = [
        "fcm.googleapis.com",
        "*.push.apple.com",
        "*.push.services.mozilla.com",
        "*.notify.windows.com",
        "*.push.samsungosp.com",
    ]
    # The VAPID contact push services see (a mailto: or https: URL). Empty = public_url when it
    # is https, else a placeholder (slate.webpush `subject`).
    push_subject: str = ""
    # Per-token rate limits (slate.ratelimit): requests per minute, refilled continuously, with
    # a burst of the same size. 0 turns one off; rate_limit_enabled=false turns both off.
    # Stored files (attachments, doc files and revisions, chat files) one member, guest or agent
    # may upload in total; owners and admins are not limited. 0 turns the limit off.
    storage_per_account_bytes: int = 2 * 1024**3
    # Characters of text (task and page saves with their history, comments, messages) one member,
    # guest or agent may write in a day; owners and admins are not limited. 0 = no limit.
    text_per_account_per_day: int = 200_000_000
    # Total in-flight upload body bytes allowed across concurrent upload requests (0 = unlimited).
    upload_max_concurrent_bytes: int = 100 * 1024 * 1024
    rate_limit_enabled: bool = True
    rate_limit_reads_per_minute: int = 1200
    rate_limit_writes_per_minute: int = 300
    # Items stay in the trash this many days, then the scheduler deletes them for good
    # (their events stay). 0 keeps the trash until someone empties it.
    trash_days: int = 30
    # The Health page (slate.monitor, service/health.py): a call at least this slow counts as
    # slow, and a background poller that fails this many runs in a row raises an alert.
    health_slow_ms: float = 1000.0
    health_alert_after: int = 3
    # URL schemes an agent may use for its `url` and `thread.url` (the badge's Open link). Add
    # a desktop app's scheme (`["http","https","myapp"]`) so a card can open the agent's own
    # chat window; the board reads the list from `GET /me` and trusts no other scheme.
    link_schemes: list[str] = ["http", "https"]
    # How many inflated bytes the server will read out of one uploaded file to index its text
    # for search and compare (a DOCX or XLSX part after unzipping, a PDF's content streams
    # after FlateDecode). An upload over it still succeeds and is stored and viewable; it is
    # only not indexed (`has_text` false). Generous, so a real spreadsheet never trips it:
    # the cap exists for a 1 MB file that inflates to 300 MB.
    doc_extract_max_bytes: int = 64 * 1024 * 1024
    # AI add (service/aiadd.py): Claude (Anthropic Messages API) or an Ollama server Slate asks
    # to turn plain words into a task (list, title, details, owner, dates, recurrence, priority,
    # tags). Off unless ai_api_key (Anthropic) or ai_url (Ollama) is set; GET /me says `ai_add`
    # so the board shows the switch only when configured.
    ai_provider: str = ""  # "anthropic", "ollama", or "" (auto from ai_api_key / ai_url)
    ai_api_key: str = ""
    ai_url: str = ""
    ai_model: str = ""  # empty = provider default (claude-sonnet-5-5 / gemma4:latest)
    ai_timeout: float = 60.0
    ai_keep_alive: str = "60m"
    # Per-account sliding-window caps on `POST /items/ai` (0 = unlimited).
    ai_rate_limit_per_minute: int = 20
    ai_daily_limit_per_account: int = 200
    # Whether guest accounts (including project Partners) may invoke paid hosted cloud AI
    # providers (Anthropic, OpenAI, ChatGPT OAuth, Gemini). Off by default to protect billing;
    # local CLI providers remain blocked for guests regardless of this setting.
    ai_allow_guests: bool = False
    # The token a host CLI bridge (scripts/ai_cli_bridge.py) was started with. Slate sends it as
    # a Bearer token to an auto-detected bridge, and to a saved Bridge URL that has no key of its
    # own. Same variable name the bridge reads, so one value in a shared env file serves both.
    bridge_token: str = ""
    # Self-update checks and optional host updater helper (service/updates.py).
    # Set update_check_enabled=false on air-gapped or private installs.
    update_check_enabled: bool = True
    update_repo: str = "SmelterLabs/Slate"
    updater_url: str = ""
    updater_token: str = ""
    # Email notifications (service/email.py): any SMTP server. Port 465 is
    # implicit TLS, anything else uses STARTTLS when the server offers it. Empty host = off
    # (the board hides the Email column). `public_url` is the board's address, so a link in
    # an email opens the right place (e.g. https://slate.example.com).
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    public_url: str = ""
    # First-run bootstrap guard: if set, POST /bootstrap requires this secret even on loopback.
    # Otherwise a one-time setup secret is generated on first boot and printed to server logs.
    bootstrap_secret: str = ""
    # Optional OIDC sign-in (Google, GitHub, or any standard OIDC provider).
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_provider_name: str = ""
    oidc_scopes: str = "openid email profile"

    @model_validator(mode="before")
    @classmethod
    def blank_timezone_is_unset(cls, data: dict[str, object]) -> dict[str, object]:
        """A blank `SLATE_TIMEZONE` (Compose passes one when `.env` names none) is no choice."""
        if isinstance(data.get("timezone"), str) and not str(data["timezone"]).strip():
            data = {k: v for k, v in data.items() if k != "timezone"}
        return data

    @field_validator("sqlite_synchronous")
    @classmethod
    def valid_sqlite_synchronous(cls, value: str) -> str:
        mode = value.strip().upper()
        if mode not in {"FULL", "NORMAL", "EXTRA", "OFF"}:
            raise ValueError("sqlite_synchronous must be one of FULL, NORMAL, EXTRA, OFF")
        return mode

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(
                "timezone must be a valid IANA timezone (e.g. America/New_York)"
            ) from None
        return value

    @field_validator("bootstrap_secret")
    @classmethod
    def valid_bootstrap_secret(cls, value: str) -> str:
        # Length (>= 24 chars) is enforced while unclaimed in `accounts.init_bootstrap_secret()`
        # and `current_bootstrap_secret()`, so an already-claimed server with a legacy short value
        # in `.env` still boots cleanly.
        return value.strip()

    @field_validator("link_schemes")
    @classmethod
    def no_unsafe_link_schemes(cls, value: list[str]) -> list[str]:
        unsafe = sorted({s.lower() for s in value} & UNSAFE_LINK_SCHEMES)
        if unsafe:
            raise ValueError(
                f"link_schemes may not include {', '.join(unsafe)}: such a link runs code or "
                "reads local files when opened"
            )
        return value

    @property
    def timezone_explicit(self) -> bool:
        """True when the server names a zone in SLATE_TIMEZONE (env or .env); blank is unset."""
        return "timezone" in self.model_fields_set

    @property
    def database_url(self) -> str:
        if str(self.database_path) == ":memory:":
            return "sqlite+pysqlite:///:memory:"
        return f"sqlite+pysqlite:///{self.database_path.as_posix()}"


settings = Settings()
