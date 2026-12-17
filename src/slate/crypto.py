"""Encryption at rest for automation signing secrets.

Slate needs the plaintext automation secret to sign an action's request. Slate encrypts the secrets
with AES-256-GCM under a key derived from `SLATE_SECRET_KEY` (32+ random
bytes, given as hex or base64). The row id is the associated data, so a ciphertext copied onto
another row does not decrypt. Stored form: `v1:<base64(nonce || ciphertext+tag)>`.

Losing or changing the key makes every stored secret unreadable: deliveries then fail with a
clear error, and each subscriber must be re-created. Generate a key with
`python -c "import secrets; print(secrets.token_hex(32))"`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import os
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from slate.settings import settings

log = logging.getLogger(__name__)
MIN_KEY_BYTES = 32
_PREFIX = "v1:"
SECRET_KEY_FILENAME = ".secret_key"


class SecretKeyError(RuntimeError):
    """SLATE_SECRET_KEY is missing or weak, or a stored secret does not decrypt with it."""


def _decode(value: str) -> bytes:
    value = value.strip()
    try:
        return bytes.fromhex(value)
    except ValueError:
        pass
    try:
        return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=False)
    except (binascii.Error, ValueError):
        return b""


def ensure_secret_key() -> str | None:
    """Return `SLATE_SECRET_KEY`, auto-generating and persisting one next to the SQLite file when
    unset so first-run requires no manual key generation. In-memory databases stay unset."""
    if settings.secret_key:
        return settings.secret_key
    if str(settings.database_path) == ":memory:":
        return None
    data_dir = Path(settings.database_path).parent
    key_file = data_dir / SECRET_KEY_FILENAME
    if key_file.is_file():
        existing = key_file.read_text(encoding="utf-8").strip()
        if len(_decode(existing)) >= MIN_KEY_BYTES:
            settings.secret_key = existing
            return existing
    data_dir.mkdir(parents=True, exist_ok=True)
    generated = secrets.token_hex(32)
    tmp_file = data_dir / f"{SECRET_KEY_FILENAME}.tmp.{os.getpid()}"
    try:
        fd = os.open(tmp_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(generated + "\n")
        os.replace(tmp_file, key_file)
        if os.name != "nt":
            os.chmod(key_file, 0o600)
    except OSError:
        if tmp_file.exists():
            tmp_file.unlink(missing_ok=True)
        raise
    settings.secret_key = generated
    log.info("Generated and persisted Slate secret key at %s", key_file)
    return generated


def require_key() -> bytes:
    """The 32-byte AES key, or `SecretKeyError` if SLATE_SECRET_KEY is unset or too short."""
    if not settings.secret_key:
        ensure_secret_key()
    raw = _decode(settings.secret_key or "")
    if len(raw) < MIN_KEY_BYTES:
        raise SecretKeyError(
            "SLATE_SECRET_KEY must contain at least 32 random bytes (hex or base64)"
        )
    # A fixed-length key from any 32+ byte input; the input is already high-entropy.
    return hashlib.sha256(b"slate-webhook-secrets\x00" + raw).digest()


def encrypt(plaintext: str, *, aad: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(require_key()).encrypt(nonce, plaintext.encode(), aad.encode())
    return _PREFIX + base64.b64encode(nonce + ct).decode()


def decrypt(stored: str, *, aad: str) -> str:
    key = require_key()
    if not stored.startswith(_PREFIX):
        raise SecretKeyError("stored secret has an unknown format")
    try:
        blob = base64.b64decode(stored[len(_PREFIX) :], validate=True)
        if len(blob) < 12 + 16:
            raise ValueError("too short")
        return AESGCM(key).decrypt(blob[:12], blob[12:], aad.encode()).decode()
    except (InvalidTag, ValueError):  # binascii.Error is a ValueError
        raise SecretKeyError(
            "stored automation signing secret does not decrypt; was SLATE_SECRET_KEY changed?"
        ) from None
