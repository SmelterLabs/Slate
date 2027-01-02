"""Human authentication: Argon2id passwords, emailed magic links, and optional OIDC sign-in.

All human browser sign-ins mint an HttpOnly, SameSite=Strict `slate_session` cookie backed by a
`Token(browser_session=True)` whose scopes follow the person's workspace role.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from collections import OrderedDict
from datetime import timedelta
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from slate import mailer
from slate.ids import new_id
from slate.models import (
    Account,
    AccountKind,
    Invitation,
    MagicLink,
    Role,
    Source,
    Token,
    utcnow,
)
from slate.service import accounts
from slate.service.core import Actor, Change, apply_change, one_change
from slate.service.errors import Busy, Conflict, Forbidden, Gone, Invalid, NotFound, Unavailable
from slate.settings import settings

log = logging.getLogger(__name__)

MIN_PASSWORD_LEN = 10
MAX_PASSWORD_LEN = 128
MAGIC_LINK_MINUTES = 15
MAGIC_LINKS_PER_HOUR = 5  # to one mailbox
MAGIC_RE = re.compile(r"^magic_([0-9A-Za-z]{12})_([A-Za-z0-9_-]{43})$")

# Argon2id parameters: OWASP-recommended interactive minimum (64 MiB, 2 iterations, 1 lane).
_ARGON2_ITERATIONS = 2
_ARGON2_MEMORY_KIB = 65536
_ARGON2_LANES = 1
_ARGON2_LENGTH = 32
_DUMMY_SALT = b"slate-dummy-salt"
# Each derivation holds 64 MiB and a core, and anyone who reaches the sign-in page starts one.
_deriving = threading.BoundedSemaphore(4)
_DERIVE_WAIT_SECONDS = 3.0


def normalize_email(email: str | None) -> str | None:
    if email is None:
        return None
    cleaned = email.strip().lower()
    if not cleaned:
        return None
    if len(cleaned) > 254 or not accounts.EMAIL_RE.match(cleaned):
        raise Invalid("email must be a valid email address")
    return cleaned


def _derive_argon2id(
    password: str, salt: bytes, *, iterations: int, memory_cost: int, lanes: int
) -> bytes:
    kdf = Argon2id(
        salt=salt,
        length=_ARGON2_LENGTH,
        iterations=iterations,
        lanes=lanes,
        memory_cost=memory_cost,
    )
    if not _deriving.acquire(timeout=_DERIVE_WAIT_SECONDS):
        raise Busy("too many people are signing in at once; try again in a moment")
    try:
        return kdf.derive(password.encode("utf-8"))
    finally:
        _deriving.release()


def hash_password(password: str) -> str:
    """Hash a password with Argon2id; returns a self-describing string."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise Invalid(f"password must be at least {MIN_PASSWORD_LEN} characters")
    if len(password) > MAX_PASSWORD_LEN:
        raise Invalid(f"password must be at most {MAX_PASSWORD_LEN} characters")
    salt = secrets.token_bytes(16)
    digest = _derive_argon2id(
        password,
        salt,
        iterations=_ARGON2_ITERATIONS,
        memory_cost=_ARGON2_MEMORY_KIB,
        lanes=_ARGON2_LANES,
    )
    s_b64 = base64.urlsafe_b64encode(salt).decode("ascii")
    d_b64 = base64.urlsafe_b64encode(digest).decode("ascii")
    return f"argon2id${_ARGON2_ITERATIONS}${_ARGON2_MEMORY_KIB}${_ARGON2_LANES}${s_b64}${d_b64}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time Argon2id verification; runs a dummy derivation when `stored` is absent."""
    if not stored or not stored.startswith("argon2id$"):
        _derive_argon2id(
            password or "",
            _DUMMY_SALT,
            iterations=_ARGON2_ITERATIONS,
            memory_cost=_ARGON2_MEMORY_KIB,
            lanes=_ARGON2_LANES,
        )
        return False
    parts = stored.split("$")
    if len(parts) != 6:
        return False
    try:
        iterations = int(parts[1])
        memory_cost = int(parts[2])
        lanes = int(parts[3])
        salt = base64.urlsafe_b64decode(parts[4].encode("ascii"))
        expected = base64.urlsafe_b64decode(parts[5].encode("ascii"))
    except (ValueError, TypeError):
        return False
    actual = _derive_argon2id(
        password, salt, iterations=iterations, memory_cost=memory_cost, lanes=lanes
    )
    return hmac.compare_digest(actual, expected)


def require_full_power(session: Session, by: accounts.Principal, what: str) -> None:
    """Refuse a credential weaker than its account's role. A limited, read-only, OAuth, or agent
    credential — even when exchanged into a browser cookie session — must never change how the
    account signs in."""
    if by.account.kind != AccountKind.person:
        raise Forbidden(f"only a person account can {what}")
    accounts.require_account_power(session, what, token_id=by.token_id)
    if not by.has("admin" if by.account.role in (Role.owner, Role.admin) else "write"):
        raise Forbidden(f"this token has less than your account's full access, so it cannot {what}")


def set_password(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    new_password: str,
    current_password: str | None = None,
    by: accounts.Principal | None = None,
    revoke_api_tokens: bool = False,
) -> Account:
    """Set or change a person account's local password. Every other way in a stranger could
    hold closes with it: browser sessions, unused sign-in links and unused invitations. API and
    assistant tokens stay by default so agents and integrations keep running; pass
    `revoke_api_tokens=True` to revoke non-session API and OAuth tokens in the same transaction."""
    account = accounts.get_account(session, account_id)
    if account.kind != AccountKind.person:
        raise Invalid("passwords are only for person accounts")
    if account.disabled_at is not None:
        raise Invalid("account is disabled")
    if by is not None:
        require_full_power(session, by, "set or change a password")
        if by.account.id == account.id:
            if account.password_hash and not verify_password(
                current_password or "", account.password_hash
            ):
                raise Forbidden("current password is incorrect")
        else:
            if not by.is_admin:
                raise Forbidden("only an admin or the account itself can change this password")
            accounts._require_outranks(by, account, "change the password of")
    hashed = hash_password(new_password)
    keep_id = by.token_id if by is not None and by.account.id == account.id else None
    with apply_change(session, actor) as cx:
        close_other_ways_in(cx, account, keep_token_id=keep_id, revoke_api_tokens=revoke_api_tokens)
        cx.set(account, "password_hash", hashed, "account.password_changed")
    return account


def close_other_ways_in(
    cx: Change,
    account: Account,
    *,
    keep_token_id: str | None,
    revoke_api_tokens: bool = False,
) -> None:
    """End the account's browser sessions but one, its unused sign-in links and invitations,
    and optionally its non-session API and assistant tokens."""
    session, now = cx.session, utcnow()
    links = session.scalars(
        select(MagicLink).where(MagicLink.account_id == account.id, MagicLink.used_at.is_(None))
    ).all()
    invitations = session.scalars(
        select(Invitation).where(
            Invitation.account_id == account.id,
            Invitation.accepted_at.is_(None),
            Invitation.revoked_at.is_(None),
        )
    ).all()
    tokens = list(accounts.unrevoked_sessions(session, account.id))
    if revoke_api_tokens:
        tokens.extend(
            session.scalars(
                select(Token).where(
                    Token.account_id == account.id,
                    Token.browser_session.is_(False),
                    Token.revoked_at.is_(None),
                )
            ).all()
        )
    for token in tokens:
        if token.id != keep_token_id:
            cx.set(token, "revoked_at", now, "token.revoked")
    for link in links:
        cx.set(link, "used_at", now, "auth.magic_link_cancelled")
    for invitation in invitations:
        cx.set(invitation, "revoked_at", now, "invitation.revoked")


@one_change
def set_email(
    session: Session,
    actor: Actor,
    *,
    account_id: str,
    email: str | None,
    by: accounts.Principal | None = None,
) -> Account:
    """Set or clear a person account's sign-in email address."""
    account = accounts.get_account(session, account_id)
    if account.kind != AccountKind.person:
        raise Invalid("email addresses are only for person accounts")
    if by is not None:
        require_full_power(session, by, "change an account email")
        accounts.require_self_or_admin(by, account_id)
        accounts._require_outranks(by, account, "change the email of")
    cleaned = normalize_email(email)
    if cleaned is not None:
        existing = session.scalar(
            select(Account.id).where(Account.email == cleaned, Account.id != account.id)
        )
        if existing is not None:
            raise Conflict("email address is already in use")
    verified = bool(
        cleaned is not None and (by is None or (by.is_admin and by.account.id != account.id))
    )
    with apply_change(session, actor) as cx:
        cx.set(account, "email", cleaned, "account.updated")
        cx.set(account, "email_verified", verified, "account.updated")
    return account


def login_with_password(
    session: Session,
    *,
    identifier: str,
    password: str,
    label: str | None = None,
    user_agent: str | None = None,
) -> tuple[Account, Token, str]:
    """Authenticate a human person by handle or email + password and mint a browser session."""
    ident = (identifier or "").strip().lower()
    account = (
        session.scalar(select(Account).where(or_(Account.handle == ident, Account.email == ident)))
        if ident
        else None
    )
    ok = verify_password(password or "", account.password_hash if account else None)
    if (
        not ok
        or account is None
        or account.disabled_at is not None
        or account.kind != AccountKind.person
    ):
        raise Forbidden("invalid handle, email, or password")
    actor = Actor(account_id=account.id, source=Source.ui)
    token, plaintext = accounts.create_browser_session(
        session,
        actor,
        account_id=account.id,
        label=label or "Password sign-in",
        user_agent=user_agent,
    )
    return account, token, plaintext


def _email_opens(session: Session, account: Account) -> bool:
    """Whether proving the account's address may sign its person in. An invitation makes the
    account before anyone accepts, so until its person joins, their address opens it only while
    an invitation still stands: cancelling or expiry closes that door too."""
    if account.disabled_at is not None or account.kind != AccountKind.person:
        return False
    return accounts.has_joined(session, account) or bool(
        session.scalar(
            select(Invitation.id)
            .where(
                Invitation.account_id == account.id,
                Invitation.accepted_at.is_(None),
                Invitation.revoked_at.is_(None),
                Invitation.expires_at > utcnow(),
            )
            .limit(1)
        )
    )


# --- Magic links ---------------------------------------------------------------------------


def request_magic_link(session: Session, *, email: str) -> tuple[MagicLink, str, str] | None:
    """Create a 15-minute single-use sign-in link for `email` if it belongs to an active person.

    Returns `(row, secret, to_email)` or `None` when no active person matches, or when their
    mailbox had one within a minute or `MAGIC_LINKS_PER_HOUR` within the hour (callers still
    answer 202 so email existence is never leaked). The caller sends the email after answering."""
    if not mailer.enabled():
        raise Unavailable("email sign-in is not configured on this server")
    cleaned = normalize_email(email)
    if not cleaned:
        return None
    account = session.scalar(
        select(Account).where(
            Account.email == cleaned,
            Account.kind == AccountKind.person,
            Account.disabled_at.is_(None),
        )
    )
    if account is None or not _email_opens(session, account):
        return None
    now = utcnow()
    recent = session.scalars(
        select(MagicLink.created_at)
        .where(MagicLink.account_id == account.id, MagicLink.created_at > now - timedelta(hours=1))
        .order_by(MagicLink.created_at.desc())
    ).all()
    if len(recent) >= MAGIC_LINKS_PER_HOUR or (recent and recent[0] > now - timedelta(minutes=1)):
        return None
    ident = new_id()
    secret = f"magic_{ident}_{secrets.token_urlsafe(32)}"
    actor = Actor(account_id=account.id, source=Source.ui)
    with apply_change(session, actor) as cx:
        row = cx.create(
            MagicLink(
                id=ident,
                account_id=account.id,
                email=cleaned,
                token_hash=accounts.hash_token(secret),
                created_at=now,
                expires_at=now + timedelta(minutes=MAGIC_LINK_MINUTES),
            ),
            "auth.magic_link_created",
        )
    return row, secret, cleaned


def send_magic_link_email(to_email: str, secret: str) -> None:
    """Deliver a magic-link email using the configured SMTP server."""
    base = settings.public_url.rstrip("/")
    link = f"{base}/#/magic/{secret}" if base else secret
    body = (
        "Use this single-use link to sign in to Slate "
        f"(valid for {MAGIC_LINK_MINUTES} minutes):\n\n{link}\n\n"
        "If you did not request this link, you can safely ignore this email."
    )
    error = mailer.send(to_email, "Sign in to Slate", body, sign_in=True)
    if error:
        log.warning("a sign-in link could not be emailed: %s", error)


def verify_magic_link(
    session: Session, *, token: str, user_agent: str | None = None
) -> tuple[Account, Token, str]:
    """Consume a single-use magic link and mint a browser session."""
    match = MAGIC_RE.fullmatch((token or "").strip())
    if not match:
        raise Gone("This sign-in link is invalid, expired, or already used.")
    with apply_change(session, Actor("pending", Source.ui)) as cx:
        row = session.get(MagicLink, match[1], populate_existing=True)
        if (
            row is None
            or row.used_at is not None
            or row.expires_at <= utcnow()
            or not hmac.compare_digest(row.token_hash, accounts.hash_token(token.strip()))
        ):
            raise Gone("This sign-in link is invalid, expired, or already used.")
        account = session.get(Account, row.account_id)
        if account is None or account.email != row.email or not _email_opens(session, account):
            raise Gone("This sign-in link is no longer available.")
        cx.actor = Actor(account.id, Source.ui)
        cx.set(row, "used_at", utcnow(), "auth.magic_link_used")
        if not account.email_verified:
            cx.set(account, "email_verified", True, "account.updated")
        session_token, plaintext = accounts.create_browser_session(
            session,
            cx.actor,
            account_id=account.id,
            label="Email sign-in",
            user_agent=user_agent,
        )
    return account, session_token, plaintext


# --- Optional OIDC sign-in -----------------------------------------------------------------

_OIDC_STATE_TTL = 600.0
_oidc_lock = threading.Lock()
_oidc_states: OrderedDict[str, dict[str, Any]] = OrderedDict()
_oidc_discovery_cache: dict[str, tuple[float, dict[str, Any]]] = {}
# Tests can inject a mock transport here.
oidc_transport: httpx.BaseTransport | None = None


def oidc_enabled() -> bool:
    return bool(settings.oidc_issuer.strip() and settings.oidc_client_id.strip())


def oidc_provider_label() -> str:
    if settings.oidc_provider_name.strip():
        return settings.oidc_provider_name.strip()
    issuer = settings.oidc_issuer.strip().lower()
    if "google" in issuer:
        return "Google"
    if "github" in issuer:
        return "GitHub"
    return "SSO"


def _is_github_oidc(issuer: str) -> bool:
    return issuer.rstrip("/").lower() == "https://github.com"


def _oidc_client() -> httpx.Client:
    return httpx.Client(timeout=15.0, follow_redirects=False, transport=oidc_transport)


def _oidc_metadata(issuer: str) -> dict[str, Any]:
    issuer = issuer.rstrip("/")
    if _is_github_oidc(issuer):
        return {
            "issuer": "https://github.com",
            "authorization_endpoint": "https://github.com/login/oauth/authorize",
            "token_endpoint": "https://github.com/login/oauth/access_token",
            "userinfo_endpoint": "https://api.github.com/user",
            "github": True,
        }
    now = time.monotonic()
    with _oidc_lock:
        cached = _oidc_discovery_cache.get(issuer)
        if cached and now - cached[0] < 3600:
            return cached[1]
    url = f"{issuer}/.well-known/openid-configuration"
    with _oidc_client() as client:
        resp = client.get(url)
        resp.raise_for_status()
        doc = resp.json()
    if (
        not isinstance(doc, dict)
        or "authorization_endpoint" not in doc
        or "token_endpoint" not in doc
    ):
        raise Unavailable("OIDC discovery document is invalid")
    with _oidc_lock:
        _oidc_discovery_cache[issuer] = (now, doc)
    return doc


def _pkce_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def oidc_start(*, redirect_uri: str) -> dict[str, str]:
    """Start an OIDC + PKCE sign-in flow and return `{authorize_url, state}`."""
    if not oidc_enabled():
        raise NotFound("OIDC sign-in is not configured on this server")
    issuer = settings.oidc_issuer.strip().rstrip("/")
    meta = _oidc_metadata(issuer)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = _pkce_challenge(verifier)
    now = time.monotonic()
    with _oidc_lock:
        # Evict expired states
        expired = [k for k, v in _oidc_states.items() if v["expires_at"] <= now]
        for k in expired:
            _oidc_states.pop(k, None)
        while len(_oidc_states) >= 1024:
            _oidc_states.popitem(last=False)
        _oidc_states[state] = {
            "issuer": issuer,
            "verifier": verifier,
            "nonce": nonce,
            "redirect_uri": redirect_uri,
            "expires_at": now + _OIDC_STATE_TTL,
        }
    params: dict[str, str] = {
        "client_id": settings.oidc_client_id.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "read:user user:email" if meta.get("github") else settings.oidc_scopes.strip(),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if not meta.get("github"):
        params["nonce"] = nonce
    sep = "&" if "?" in meta["authorization_endpoint"] else "?"
    return {
        "authorize_url": f"{meta['authorization_endpoint']}{sep}{urlencode(params)}",
        "state": state,
    }


def _verify_oidc_identity(
    meta: dict[str, Any], token_data: dict[str, Any], *, issuer: str, nonce: str
) -> tuple[str, str | None]:
    """Return `(sub, verified_email)` from the provider's token response."""
    if meta.get("github"):
        access_token = str(token_data.get("access_token") or "")
        if not access_token:
            raise Forbidden("OIDC token exchange did not return an access token")
        headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        with _oidc_client() as client:
            user_resp = client.get("https://api.github.com/user", headers=headers)
            user_resp.raise_for_status()
            user = user_resp.json()
            sub = str(user.get("id") or "").strip()
            if not sub:
                raise Forbidden("GitHub user response lacked an id")
            email: str | None = None
            emails_resp = client.get("https://api.github.com/user/emails", headers=headers)
            if emails_resp.status_code == 200:
                entries = emails_resp.json()
                for entry in entries:
                    if entry.get("verified") and entry.get("primary") and entry.get("email"):
                        email = str(entry["email"]).strip().lower()
                        break
                if email is None:
                    for entry in entries:
                        if entry.get("verified") and entry.get("email"):
                            email = str(entry["email"]).strip().lower()
                            break
        return sub, email

    id_token = str(token_data.get("id_token") or "")
    if not id_token:
        raise Forbidden("OIDC token exchange did not return an id_token")
    jwks_uri = str(meta.get("jwks_uri") or "")
    if not jwks_uri:
        raise Unavailable("OIDC provider discovery lacked jwks_uri")
    with _oidc_client() as client:
        jwks_resp = client.get(jwks_uri)
        jwks_resp.raise_for_status()
        jwks_data = jwks_resp.json()
    header = jwt.get_unverified_header(id_token)
    kid = header.get("kid")
    keys = jwks_data.get("keys") or []
    matching = [k for k in keys if not kid or k.get("kid") == kid]
    if not matching:
        raise Forbidden("OIDC signing key not found")
    public_key = jwt.PyJWK(matching[0]).key
    try:
        claims = jwt.decode(
            id_token,
            public_key,
            algorithms=["RS256", "ES256", "EdDSA"],
            audience=settings.oidc_client_id.strip(),
            issuer=meta.get("issuer", issuer),
        )
    except jwt.PyJWTError as exc:
        raise Forbidden(f"OIDC id_token verification failed: {exc}") from None
    if claims.get("nonce") != nonce:
        raise Forbidden("OIDC nonce mismatch")
    sub = str(claims.get("sub") or "").strip()
    if not sub:
        raise Forbidden("OIDC id_token lacked sub")
    email = None
    if claims.get("email") and claims.get("email_verified") is True:
        email = str(claims["email"]).strip().lower()
    return sub, email


def oidc_complete(
    session: Session, *, code: str, state: str, user_agent: str | None = None
) -> tuple[Account, Token, str]:
    """Complete an OIDC callback: exchange code, verify identity, match account, mint session."""
    if not oidc_enabled():
        raise Unavailable("OIDC sign-in is not configured on this server")
    with _oidc_lock:
        saved = _oidc_states.pop(state, None)
    if saved is None or saved["expires_at"] <= time.monotonic():
        raise Forbidden("invalid or expired OIDC state")
    issuer = saved["issuer"]
    meta = _oidc_metadata(issuer)
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": saved["redirect_uri"],
        "client_id": settings.oidc_client_id.strip(),
        "code_verifier": saved["verifier"],
    }
    if settings.oidc_client_secret.strip():
        form["client_secret"] = settings.oidc_client_secret.strip()
    with _oidc_client() as client:
        resp = client.post(
            meta["token_endpoint"],
            data=form,
            headers={"Accept": "application/json"},
        )
        if resp.status_code >= 400:
            raise Forbidden("OIDC token exchange failed")
        token_data = resp.json()
    sub, verified_email = _verify_oidc_identity(
        meta, token_data, issuer=issuer, nonce=saved["nonce"]
    )
    account = session.scalar(
        select(Account).where(Account.oidc_issuer == issuer, Account.oidc_sub == sub)
    )
    linked = False
    if account is None and verified_email:
        account = session.scalar(
            select(Account).where(Account.email == verified_email, Account.email_verified.is_(True))
        )
        linked = account is not None
        if account is not None and not _email_opens(session, account):
            account = None
        if account is not None and account.oidc_sub and account.oidc_issuer == issuer:
            # The provider knows this account's person by another id, so whoever presents the
            # address now is someone else: a mailbox that was given to a new person.
            raise Forbidden(
                "this email belongs to a Slate account linked to a different "
                f"{oidc_provider_label()} identity; sign in another way, or ask an admin"
            )
    if account is None or account.disabled_at is not None or account.kind != AccountKind.person:
        raise Forbidden("no active Slate account matches this sign-in; ask an admin for an invite")
    actor = Actor(account_id=account.id, source=Source.ui)
    with apply_change(session, actor) as cx:
        if linked:
            cx.set(account, "oidc_issuer", issuer, "account.oidc_linked")
            cx.set(account, "oidc_sub", sub, "account.oidc_linked")
        session_token, plaintext = accounts.create_browser_session(
            session,
            actor,
            account_id=account.id,
            label=f"{oidc_provider_label()} sign-in",
            user_agent=user_agent,
        )
    return account, session_token, plaintext
