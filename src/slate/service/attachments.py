"""Files attached to an item. Bytes live in `attachment_blobs` (the same SQLite file, so the
nightly online backup covers them); the `attachments` row is the metadata. Anyone who can write
may attach or remove; removal is recorded with the file's metadata (the bytes go).

Pasted media: an image pasted into a comment or a body as a base64 `data:` URI cannot be shown
there (the card renderer draws no images), so `split_pasted` cuts it out of the text, leaving a
short note, and `attach_pasted` saves it on the item like any upload."""

from __future__ import annotations

import base64
import binascii
import mimetypes
import re
import time
from typing import Any, NamedTuple

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from slate.ids import new_id
from slate.models import (
    Account,
    Attachment,
    AttachmentBlob,
    DocFile,
    Item,
    MessageFile,
    Role,
    utcnow,
)
from slate.service import access
from slate.service.core import Actor, Change, apply_change, snapshot
from slate.service.errors import Invalid, NotFound
from slate.service.items import get_item
from slate.settings import settings

_CTYPE = re.compile(r"^[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*$")

MAX_BYTES = 25 * 1024 * 1024
_UNSAFE = re.compile(r'[\x00-\x1f/\\"]+')
# `![alt](data:type;base64,...)`, `[alt](data:...)` or a bare `data:type;base64,...` (one run of
# base64 characters). Every quantifier ends where the next part cannot start, and the alt text is
# capped, so a long line of `![` or of spaces is read in one pass, not once per position.
_PASTED = re.compile(
    r"!?\[(?P<alt>[^\]\n]{0,200})\]\(\s*"
    r"data:(?P<ctype>[a-z]+/[a-z0-9.+-]+);base64,(?P<data>[A-Za-z0-9+/=\s]+)\)"
    r"|data:(?P<bare_ctype>[a-z]+/[a-z0-9.+-]+);base64,(?P<bare_data>\s?[A-Za-z0-9+/=]+)"
)
_NAME_JUNK = re.compile(r"[^A-Za-z0-9._-]+")


class Pasted(NamedTuple):
    filename: str
    content_type: str
    data: bytes


def _filename(value: str | None) -> str:
    name = _UNSAFE.sub("_", (value or "").strip()).strip(". ")
    if not name:
        raise Invalid("filename is empty")
    return name[:255]


def decode_base64(value: str) -> bytes:
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as e:
        raise Invalid("content_base64 is not valid base64") from e


def get_attachment(session: Session, attachment_id: str) -> Attachment:
    att = session.get(Attachment, attachment_id)
    if att is None:
        raise NotFound(f"attachment {attachment_id} not found")
    return att


def attachments_of(session: Session, item_id: str) -> list[Attachment]:
    return list(
        session.scalars(
            select(Attachment).where(Attachment.item_id == item_id).order_by(Attachment.created_at)
        )
    )


def attachment_views(session: Session, item_id: str) -> list[dict[str, Any]]:
    """`attachments_of` as the caller may read it: a guest is not told a workspace agent's."""
    return access.scrub(session, [snapshot(a) for a in attachments_of(session, item_id)])


def read_bytes(session: Session, attachment_id: str) -> tuple[Attachment, bytes]:
    att = get_attachment(session, attachment_id)
    blob = session.get(AttachmentBlob, att.id)
    if blob is None:
        raise NotFound(f"attachment {attachment_id} has no stored content")
    return att, blob.data


def add_attachment(
    session: Session,
    actor: Actor,
    item_id: str,
    *,
    filename: str,
    data: bytes,
    content_type: str | None = None,
) -> Attachment:
    item = get_item(session, item_id)
    with apply_change(session, actor) as cx:
        return _attach(cx, item, filename, data, content_type)


def _limited(session: Session, account_id: str) -> Account | None:
    """Whose allowance `account_id` uses: its own, or its owner's for a personal agent (so
    registering another agent buys no more room). None for owners and admins: not limited."""
    account = session.get(Account, account_id)
    if account is not None and account.owner_account_id is not None:
        account = session.get(Account, account.owner_account_id)
    return None if account is None or account.role in (Role.owner, Role.admin) else account


def check_storage(session: Session, account_id: str, adding: int) -> None:
    """Refuse an upload that takes `account_id` past `SLATE_STORAGE_PER_ACCOUNT_BYTES` of stored
    files (task attachments, doc files and their revisions, chat files), a member and their
    personal agents together. Owners and admins are not limited; 0 turns the limit off. Every
    upload calls this before its row is written."""
    cap = settings.storage_per_account_bytes
    if not cap:
        return

    with access.unrestricted(session):  # the account's own files, wherever they now are
        account = _limited(session, account_id)
        if account is None:
            return
        mine = select(Account.id).where(
            or_(Account.id == account.id, Account.owner_account_id == account.id)
        )
        used = sum(
            session.scalar(
                select(func.coalesce(func.sum(m.size), 0)).where(m.uploaded_by.in_(mine))
            )
            or 0
            for m in (Attachment, DocFile, MessageFile)
        )
    if used + adding > cap:
        raise Invalid(
            f"this upload would pass your storage limit of {cap // 2**20} MB "
            f"({used // 2**20} MB used); remove files you no longer need or ask an admin"
        )


# account id -> [when its day began, characters written since]. In memory, so a restart forgives.
_written: dict[str, list[float]] = {}
EVENT_CHARS = 500  # what an event and its row weigh beside their text


def check_written(session: Session, account_id: str, change: Change) -> None:
    """Refuse a change that takes `account_id` past `SLATE_TEXT_PER_ACCOUNT_PER_DAY` characters
    in a day: history keeps every version of a task or a page, so text saved again and again
    fills the disk as surely as files do. Called by `apply_change` as it commits, under the
    write lock. Owners and admins are not limited; 0 turns the limit off."""
    cap = settings.text_per_account_per_day
    if not cap or not change.events:
        return
    with access.unrestricted(session):
        account = _limited(session, account_id)
    if account is None:
        return
    now = time.monotonic()
    day = _written.setdefault(account.id, [now, 0])
    if now - day[0] >= 86_400:
        day[:] = [now, 0]
    weight = change.chars + EVENT_CHARS * len(change.events)
    if day[1] + weight > cap:
        raise Invalid(
            f"this account has written its {cap // 10**6} million characters for today; "
            "try again tomorrow or ask an admin"
        )
    day[1] += weight


def clean(
    filename: str | None,
    data: bytes,
    content_type: str | None,
    *,
    limit: int = MAX_BYTES,
    noun: str = "attachment",
) -> tuple[str, str]:
    """The stored name and type of an upload, or `Invalid` (no name, empty, over `limit`).
    Every upload is checked by these rules: attachments, chat files (service/chat_files.py) and
    doc files (service/doc_files.py, `noun` "file")."""
    name = _filename(filename)
    if not data:
        raise Invalid(f"{noun} is empty")
    if len(data) > limit:
        raise Invalid(f"{noun} is larger than {limit // (1024 * 1024)} MB")
    ctype = (content_type or "").split(";")[0].strip().lower()
    if not _CTYPE.match(ctype) or ctype == "application/octet-stream":
        # Anything but a `type/subtype` token (a CR/LF, say) is replaced, never served.
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return name, ctype[:127]


def _attach(
    cx: Change,
    item: Item,
    filename: str,
    data: bytes,
    content_type: str | None,
    *,
    comment_id: str | None = None,
) -> Attachment:
    name, ctype = clean(filename, data, content_type)
    check_storage(cx.session, cx.actor.account_id, len(data))
    att_id = new_id()
    att = Attachment(
        id=att_id,
        item_id=item.id,
        filename=name,
        content_type=ctype,
        size=len(data),
        uploaded_by=cx.actor.account_id,
        comment_id=comment_id,
        created_at=utcnow(),
    )
    cx.session.add(att)
    blob = AttachmentBlob(attachment_id=att.id, data=data)
    cx.session.add(blob)
    cx.record(
        "item.attachment_added",
        item_id=item.id,
        subject_id=att.id,
        after={
            "id": att.id,
            "filename": name,
            "content_type": att.content_type,
            "size": att.size,
            **({"comment_id": comment_id} if comment_id is not None else {}),
        },
        covers=[att, blob],
    )
    return att


def split_pasted(text: str) -> tuple[str, list[Pasted]]:
    """Cut base64 `data:` media out of markdown. Returns the text with a `📎 name (attached)`
    note in each one's place, and the files. Anything that does not decode is left as written."""
    files: list[Pasted] = []
    if "base64," not in (text or ""):
        return text, files

    def cut(m: re.Match[str]) -> str:
        try:
            data = decode_base64(re.sub(r"\s+", "", m["data"] or m["bare_data"]))
        except Invalid:
            return m[0]
        if not data:
            return m[0]
        ctype = m["ctype"] or m["bare_ctype"]
        ext = mimetypes.guess_extension(ctype) or ""
        stem = _NAME_JUNK.sub("-", (m["alt"] or "").strip()).strip("-.")
        if not stem:
            kind = "image" if ctype.startswith("image/") else "file"
            stem = f"{kind}-{len(files) + 1}"
        name = stem if ext and stem.lower().endswith(ext) else f"{stem}{ext}"
        files.append(Pasted(name, ctype, data))
        return f"📎 {name} (attached)"

    return _PASTED.sub(cut, text), files


def attach_pasted(
    cx: Change, item: Item, files: list[Pasted], *, comment_id: str | None = None
) -> None:
    """Save what `split_pasted` cut out as attachments of `item`, inside the caller's change."""
    if files:
        cx.session.flush()  # a new item is in its table before its files point at it
    for f in files:
        _attach(cx, item, f.filename, f.data, f.content_type, comment_id=comment_id)


def remove_attachment(session: Session, actor: Actor, attachment_id: str) -> None:
    att = get_attachment(session, attachment_id)
    with apply_change(session, actor) as cx:
        cx.record(
            "item.attachment_removed",
            item_id=att.item_id,
            subject_id=att.id,
            before={"id": att.id, "filename": att.filename, "size": att.size},
            covers=[att],
        )
        session.delete(att)  # the blob goes by ON DELETE CASCADE
