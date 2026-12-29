"""Document pages and drawers: their tree, versions, links, listings and views."""

from __future__ import annotations

import difflib
import re
import time
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.orm import Session, defer, load_only, undefer

from slate.db import contains, contains_all, fts_match, fts_query, text_matches_all
from slate.ids import new_id
from slate.models import (
    DOC_TITLE_MAX,
    Account,
    Doc,
    DocComment,
    DocFile,
    DocLink,
    DocTag,
    DocVersion,
    Event,
    Item,
    List,
    Section,
    Tag,
    utcnow,
)
from slate.service import access, doc_files, guests
from slate.service import attachments as attachments_svc
from slate.service import lists as lists_svc
from slate.service import tags as tags_svc
from slate.service.comments import mentions_in
from slate.service.core import Actor, Change, apply_change, one_change
from slate.service.errors import Conflict, Forbidden, Invalid, NotFound
from slate.service.lists import get_list
from slate.service.sections import get_section

MAX_BODY = 500_000
MAX_EMBEDS = 1_000  # tasks, and as many pages, one page links to
MAX_VERSIONS_LISTED = 1_000
# One duplicate copies at most this much: all of it is written in one change.
MAX_COPIED_DOCS = 500
MAX_COPIED_BYTES = 200 * 1024 * 1024
FOLD_MINUTES = 10
EMBED_RE = re.compile(r"\[\[(task|doc):([0-9A-Za-z]{12})\]\]")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


def _heading(line: str) -> tuple[int, str] | None:
    """`(level, text)` of a Markdown heading line, closing `#`s and spaces taken off the text.
    (The trailing marks are stripped here: `(.*?)\\s*#*\\s*$` took seconds per long line.)"""
    m = _HEADING_RE.match(line)
    if m is None:
        return None
    return len(m.group(1)), m.group(2).rstrip().rstrip("#").rstrip()


# Starting points offered by "New doc" on the board and `template` on create.
TEMPLATES: dict[str, dict[str, str]] = {
    "blank": {"label": "Blank page", "title": "Untitled", "icon": "", "body_md": ""},
    "meeting": {
        "label": "Meeting notes",
        "title": "Meeting notes",
        "icon": "🗓️",
        "body_md": "## Attendees\n\n- \n\n## Agenda\n\n1. \n\n## Notes\n\n\n\n"
        "## Decisions\n\n- \n\n## Action items\n\n- [ ] \n",
    },
    "plan": {
        "label": "Project plan",
        "title": "Project plan",
        "icon": "🧭",
        "body_md": "## Goal\n\nWhat done looks like, in one paragraph.\n\n## Why\n\n\n\n"
        "## Milestones\n\n| Milestone | Owner | Due | Status |\n| --- | --- | --- | --- |\n"
        "|  |  |  |  |\n\n## Tasks\n\nSelect a line and choose **Create task** to file it.\n\n"
        "## Risks\n\n- \n\n## Notes\n\n",
    },
    "decision": {
        "label": "Decision record",
        "title": "Decision: ",
        "icon": "⚖️",
        "body_md": "## Context\n\n\n\n## Options\n\n1. \n2. \n\n## Decision\n\n\n\n"
        "## Consequences\n\n- \n",
    },
    "runbook": {
        "label": "Runbook",
        "title": "Runbook: ",
        "icon": "📘",
        "body_md": "## When to use this\n\n\n\n## Steps\n\n- [ ] \n- [ ] \n- [ ] \n\n"
        "## If it goes wrong\n\n\n\n## Contacts\n\n- \n",
    },
    "agent_log": {
        "label": "Agent work log",
        "title": "Work log",
        "icon": "🤖",
        "body_md": "Agents append dated entries here (`append_md`).\n\n## Log\n\n",
    },
}


def templates() -> list[dict[str, str]]:
    return [{"key": k, **v} for k, v in TEMPLATES.items()]


def _title(value: Any) -> str:
    text = " ".join(str(value or "").split())
    if not text:
        raise Invalid("title is empty")
    if len(text) > DOC_TITLE_MAX:
        raise Invalid(f"title is longer than {DOC_TITLE_MAX} characters")
    return text


def _icon(value: Any) -> str | None:
    text = str(value or "").strip()
    if len(text) > 16:
        raise Invalid("icon is one emoji (16 characters at most)")
    return text or None


def _body(value: Any) -> str:
    text = str(value or "").replace("\r\n", "\n")
    if len(text) > MAX_BODY:
        raise Invalid(f"body is longer than {MAX_BODY:,} characters")
    return text


def embeds_in(body: str) -> dict[str, list[str]]:
    """The tasks and pages a body embeds or links, first-named first (at most MAX_EMBEDS of
    each: every one is looked up whenever the page is read)."""
    found: dict[str, dict[str, None]] = {"task": {}, "doc": {}}
    for kind, ref in EMBED_RE.findall(body):
        if len(found[kind]) < MAX_EMBEDS:
            found[kind][ref] = None
    return {"tasks": list(found["task"]), "docs": list(found["doc"])}


def outline(body: str) -> list[dict[str, Any]]:
    """Headings in order (outside fenced code): the page's table of contents."""
    out: list[dict[str, Any]] = []
    fenced = False
    for n, line in enumerate(body.split("\n")):
        if line.startswith("```"):
            fenced = not fenced
            continue
        h = None if fenced else _heading(line)
        if h and h[1]:
            out.append({"level": h[0], "text": h[1], "line": n})
    return out


_FACTS_OPEN_RE = re.compile(r"^\s*```\s*facts\s*$", re.IGNORECASE)
_FENCE_CLOSE_RE = re.compile(r"^\s*```\s*$")


def parse_facts(body: str) -> list[dict[str, str]]:
    """The page's reference facts: a fenced ```facts block at the very start of the body (blank
    lines before it allowed), one `key: value` per line. Keys and values are trimmed plain text;
    a value may be empty; a line without a key is skipped; duplicate keys keep their order
    (nothing is merged). Anywhere else in the page a ```facts block is ordinary code. The
    block stays in `body_md`, so agents write it with the usual `update`, search already
    finds a value, and the editor keeps it editable as text."""
    lines = body.split("\n")
    n = 0
    while n < len(lines) and not lines[n].strip():
        n += 1
    if n >= len(lines) or not _FACTS_OPEN_RE.match(lines[n]):
        return []
    out: list[dict[str, str]] = []
    for line in lines[n + 1 :]:
        if _FENCE_CLOSE_RE.match(line):
            return out
        key, sep, value = line.partition(":")
        if sep and key.strip():
            out.append({"key": key.strip(), "value": value.strip()})
    return []  # never closed: not a facts block


def body_ref(body: str, version_no: int) -> dict[str, int]:
    """What a page-save event records for a body: the page-history version that holds the text
    and its length, never the text itself (a page is up to MAX_BODY characters and is saved
    every few seconds while someone types; `GET /docs/{id}/versions/{n}` has the text). Saves
    by one author within FOLD_MINUTES fold into one version, which keeps the newest text."""
    return {"version_no": version_no, "chars": len(body)}


def versions_of(session: Session, doc_id: str) -> list[dict[str, Any]]:
    """Page history without bodies, newest first, at most MAX_VERSIONS_LISTED (an older one is
    still read by its number)."""
    get_doc(session, doc_id)
    rows = session.execute(
        select(DocVersion, func.length(DocVersion.body_md))
        .options(defer(DocVersion.body_md))
        .where(DocVersion.doc_id == doc_id)
        .order_by(DocVersion.version_no.desc())
        .limit(MAX_VERSIONS_LISTED)
    )
    return [_version_row(v, chars) for v, chars in rows]


def get_version(session: Session, doc_id: str, version_no: int) -> DocVersion:
    v = session.scalar(
        select(DocVersion).where(DocVersion.doc_id == doc_id, DocVersion.version_no == version_no)
    )
    if v is None:
        get_doc(session, doc_id)
        raise NotFound(f"doc {doc_id} has no version {version_no}")
    return v


def version_out(v: DocVersion) -> dict[str, Any]:
    return {**_version_row(v, len(v.body_md)), "body_md": v.body_md}


def _version_row(v: DocVersion, chars: int) -> dict[str, Any]:
    return {
        "id": v.id,
        "doc_id": v.doc_id,
        "version_no": v.version_no,
        "title": v.title,
        "author_id": v.author_id,
        "created_at": v.created_at,
        "updated_at": v.updated_at,
        "note": v.note,
        "chars": chars,
    }


def diff(
    session: Session, doc_id: str, from_version: int, to_version: int | None = None
) -> dict[str, Any]:
    """A unified diff of the body from one version to another (default: the current text),
    plus counts. Agents read what changed in a page without fetching both bodies."""
    doc = get_doc(session, doc_id)
    old = get_version(session, doc_id, from_version)
    if to_version is None:
        new_title, new_body, to_no = doc.title, doc.body_md, doc.version_no
    else:
        new = get_version(session, doc_id, to_version)
        new_title, new_body, to_no = new.title, new.body_md, new.version_no
    text, added, removed = unified(old.body_md, new_body, f"v{old.version_no}", f"v{to_no}")
    return {
        "doc_id": doc_id,
        "from_version": old.version_no,
        "to_version": to_no,
        "title_before": old.title,
        "title_after": new_title,
        "added": added,
        "removed": removed,
        "diff": text,
    }


MAX_DIFF_LINES = 3000  # per side; difflib's cost grows much faster than the line count
DIFF_SECONDS = 1.0


class _Matcher(difflib.SequenceMatcher):
    """Gives up after DIFF_SECONDS. difflib scans the lines again after each match it finds, so
    text laid out for it costs minutes at any line count worth comparing."""

    deadline = 0.0

    def find_longest_match(self, *args: Any, **kwargs: Any) -> Any:
        if time.monotonic() > self.deadline:
            raise TimeoutError
        return super().find_longest_match(*args, **kwargs)


def _comparable(old: list[str], new: list[str]) -> bool:
    if max(len(old), len(new)) > MAX_DIFF_LINES:
        return False
    matcher = _Matcher(None, old, new)
    matcher.deadline = time.monotonic() + DIFF_SECONDS
    try:
        matcher.get_matching_blocks()
    except TimeoutError:
        return False
    return True


def unified(before: str, after: str, from_label: str, to_label: str) -> tuple[str, int, int]:
    """A line-by-line unified diff and its added and removed line counts. Page versions and
    file revisions (`doc_threads.compare`) are compared by the same rule. Past MAX_DIFF_LINES
    lines on a side, or DIFF_SECONDS of work, there is no line diff, only the counts of lines
    found on one side alone."""
    old, new = before.splitlines(), after.splitlines()
    if not _comparable(old, new):
        gone, came = Counter(old) - Counter(new), Counter(new) - Counter(old)
        added, removed = sum(came.values()), sum(gone.values())
        return (
            f"Too long to compare line by line ({len(old)} and {len(new)} lines): "
            f"{added} lines only in {to_label}, {removed} only in {from_label}.",
            added,
            removed,
        )
    lines = list(
        difflib.unified_diff(
            old,
            new,
            fromfile=from_label,
            tofile=to_label,
            lineterm="",
        )
    )
    added = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    return "\n".join(lines), added, removed


def _version(session: Session, doc: Doc) -> DocVersion | None:
    return session.scalar(
        select(DocVersion).where(
            DocVersion.doc_id == doc.id, DocVersion.version_no == doc.version_no
        )
    )


def _checkpoint(
    session: Session,
    cx: Change,
    doc: Doc,
    latest: DocVersion | None,
    *,
    new: bool,
    note: str | None = None,
) -> DocVersion:
    """Record the doc's current title and body in page history: fold into `latest` (the newest
    version, read before the change began: a query here would flush uncovered rows) when it is
    the same author's open sitting, else start a version. Returns the row for the caller's
    event to cover."""
    now = utcnow()
    if (
        not new
        and latest is not None
        and latest.author_id == cx.actor.account_id
        and latest.note is None
        and now - latest.updated_at < timedelta(minutes=FOLD_MINUTES)
    ):
        latest.title = doc.title
        latest.body_md = doc.body_md
        latest.updated_at = now
        return latest
    doc.version_no = (latest.version_no if latest else doc.version_no) + (1 if latest else 0)
    v = DocVersion(
        id=new_id(),
        doc_id=doc.id,
        version_no=doc.version_no,
        title=doc.title,
        body_md=doc.body_md,
        author_id=cx.actor.account_id,
        created_at=now,
        updated_at=now,
        note=note,
    )
    session.add(v)  # no query may run before the caller's event covers it
    return v


def replace_section(body: str, heading: str, content: str) -> str:
    """Replace what sits under `heading` (any level, case-insensitive) up to the next heading of
    the same or a higher level. A missing heading is added at the end as `## heading`."""
    lines = body.split("\n")
    want = " ".join(heading.lstrip("#").split()).lower()
    fenced = False
    for n, line in enumerate(lines):
        if line.startswith("```"):
            fenced = not fenced
            continue
        h = None if fenced else _heading(line)
        if h and " ".join(h[1].split()).lower() == want:
            level = h[0]
            end = len(lines)
            inner = False
            for k in range(n + 1, len(lines)):
                if lines[k].startswith("```"):
                    inner = not inner
                    continue
                hk = None if inner else _heading(lines[k])
                if hk and hk[0] <= level:
                    end = k
                    break
            block = ["", *content.strip("\n").split("\n"), ""] if content.strip() else [""]
            return "\n".join([*lines[: n + 1], *block, *lines[end:]]).rstrip("\n") + "\n"
    base = body.rstrip("\n")
    sep = "\n\n" if base else ""
    return f"{base}{sep}## {' '.join(heading.lstrip('#').split())}\n\n{content.strip()}\n"


def _append(body: str, text: str) -> str:
    base = body.rstrip("\n")
    return f"{base}\n\n{text.strip(chr(10))}\n" if base else f"{text.strip(chr(10))}\n"


# --- writes ---------------------------------------------------------------------------------


def _new_doc(actor: Actor, **cols: Any) -> tuple[Doc, DocVersion]:
    """A doc and its version 1, ids and times set so nothing needs a flush before the event."""
    now = utcnow()
    doc = Doc(
        id=new_id(),
        revision=1,
        version_no=1,
        created_by=actor.account_id,
        updated_by=actor.account_id,
        created_at=now,
        updated_at=now,
        **cols,
    )
    version = DocVersion(
        id=new_id(),
        doc_id=doc.id,
        version_no=1,
        title=doc.title,
        body_md=doc.body_md,
        author_id=actor.account_id,
        created_at=now,
        updated_at=now,
    )
    return doc, version


def _mention_anchor(body: str, handle: str) -> dict[str, Any]:
    """Locate the first exact `@handle` in `body` and return its excerpt, 0-based line,
    character offset and nearest preceding heading."""
    from slate.service.comments import MENTION_RE  # noqa: PLC0415

    target = handle.lower()
    lines = (body or "").splitlines()
    offset = 0
    heading: str | None = None
    for idx, ln in enumerate(lines):
        found = _heading(ln)
        if found:
            heading = found[1]
        for m in MENTION_RE.finditer(ln):
            if m.group(1).lower() == target:
                return {
                    "excerpt": " ".join(ln.split())[:200],
                    "line": idx,
                    "offset": offset + m.start(),
                    "heading": heading,
                }
        offset += len(ln) + 1
    return {"excerpt": "", "line": 0, "offset": 0, "heading": None}


def _record_mentions(session: Session, cx: Change, doc: Doc, before: str, after: str) -> None:
    """`doc.mentioned` for the handles `after` @mentions that `before` did not."""
    old = set(mentions_in(session, before))
    added = guests.reachable_handles(
        session, cx.actor.account_id, [h for h in mentions_in(session, after) if h not in old]
    )
    if not added:
        return
    anchors = {h: _mention_anchor(after, h) for h in added}
    excerpts = {h: anchors[h]["excerpt"] for h in added}
    excerpt = excerpts[added[0]]
    cx.record(
        "doc.mentioned",
        subject_id=doc.id,
        after={
            "doc_id": doc.id,
            "title": doc.title,
            "mentions": added,
            "excerpt": excerpt,
            "excerpts": excerpts,
            "anchors": anchors,
        },
    )
    from slate.service import turns  # noqa: PLC0415 (turns reads this module)

    turns.on_doc_mentioned(
        cx, session, doc, added, excerpt=excerpt, excerpts=excerpts, anchors=anchors
    )


def ask_again(
    session: Session,
    actor: Actor,
    doc_id: str,
    handle: str,
    *,
    note: str | None = None,
) -> dict[str, Any]:
    """Explicitly re-ask a handle already mentioned in a doc body without editing the text."""
    from slate.service import turns  # noqa: PLC0415
    from slate.service.comments import MENTION_RE  # noqa: PLC0415
    from slate.service.items import resolve_account  # noqa: PLC0415

    doc = get_doc(session, doc_id)
    caller = access.current(session)
    if caller is not None and caller.doc_level(access.doc_place(session, doc)) < access.COMMENT:
        raise Forbidden("comment access required")
    wanted = (handle or "").strip().lstrip("@").lower()
    if not wanted:
        raise Invalid("handle is required")
    target = resolve_account(session, wanted)
    guests.refuse(session, actor.account_id, target)
    present = {m.lower() for m in MENTION_RE.findall(doc.body_md or "")}
    if target.handle.lower() not in present:
        raise Invalid(f"@{target.handle} is not mentioned in this doc")
    anchor = _mention_anchor(doc.body_md or "", target.handle)
    custom = (note or "").strip()
    excerpt = (custom[:200] if custom else anchor["excerpt"]) or doc.title[:200]
    excerpts = {target.handle: excerpt}
    anchors = {target.handle: anchor}
    with apply_change(session, actor) as cx:
        cx.record(
            "doc.mentioned",
            subject_id=doc.id,
            after={
                "doc_id": doc.id,
                "title": doc.title,
                "mentions": [target.handle],
                "excerpt": excerpt,
                "excerpts": excerpts,
                "anchors": anchors,
                "asked": target.handle,
                "ask_again": True,
            },
        )
        turns.on_doc_mentioned(
            cx, session, doc, [target.handle], excerpt=excerpt, excerpts=excerpts, anchors=anchors
        )
    return {"doc_id": doc.id, "handle": target.handle, "excerpt": excerpt, "anchor": anchor}


def _insert(
    session: Session, cx: Change, doc: Doc, version: DocVersion, covers: Sequence[Any]
) -> Doc:
    cx.create(doc, "doc.created", covers=[version, *covers])
    session.add(version)
    return doc


@one_change
def create_doc(
    session: Session,
    actor: Actor,
    *,
    title: str | None = None,
    body_md: str | None = None,
    icon: str | None = None,
    parent_id: str | None = None,
    list_id: str | None = None,
    section_id: str | None = None,
    template: str | None = None,
    before_id: str | None = None,
    kind: str = "page",
    tags: Sequence[str] | None = None,
) -> Doc:
    """One page. Under `parent_id` it is a subpage (no location of its own); otherwise it sits
    in `list_id`, `section_id` or the workspace. `template` fills title, icon and body that
    the caller did not give. It goes last among its siblings, or before `before_id`.
    `kind = file` makes a file doc, empty until `add_revision`; its body is the description."""

    if kind not in KINDS:
        raise Invalid(f"kind must be one of {', '.join(KINDS)}")
    if kind != "page" and template not in (None, "blank"):
        raise Invalid(f"a {kind} takes no template")
    tpl = TEMPLATES.get(template or "blank")
    if tpl is None:
        raise Invalid(f"unknown template '{template}'; one of {', '.join(TEMPLATES)}")
    docs = all_docs(session)
    by_id = {d.id: d for d in docs}
    if parent_id is not None:
        parent = by_id.get(parent_id)
        if parent is None:
            raise Invalid(f"parent doc {parent_id} does not exist")
        if list_id is not None or section_id is not None:
            raise Invalid("a subpage lives where its top page lives; give parent_id or a place")
        if depth(by_id, parent) >= MAX_DEPTH:
            raise Invalid(f"pages nest {MAX_DEPTH} deep at most")
        sec, lst = None, None
    else:
        sec, lst = place(session, list_id, section_id)
    group = siblings(docs, parent_id, sec, lst)
    doc, version = _new_doc(
        actor,
        kind=kind,
        title=_title(title if title is not None else tpl["title"]),
        icon=_icon(icon if icon is not None else tpl["icon"]),
        body_md=_body(body_md if body_md is not None else tpl["body_md"]),
        parent_id=parent_id,
        section_id=sec,
        list_id=lst,
        position=len(group),
    )
    if kind == "file":
        account = session.get(Account, actor.account_id)
        date_order = (account.prefs_json or {}).get("date_order") if account else None
        dated = doc_files.created_from_name(doc.title, date_order=date_order)
        if dated is not None:
            doc.created_at = dated  # the date in the name is the file's date
    at = next((n for n, d in enumerate(group) if d.id == before_id), len(group))
    with apply_change(session, actor) as cx:
        moved = renumber([*group[:at], doc, *group[at:]])
        _insert(session, cx, doc, version, [m for m in moved if m is not doc])
        _record_mentions(session, cx, doc, "", doc.body_md)
        sync_links(cx, doc)
        if tags:
            session.flush()  # the doc row exists before its tags point at it
            _set_tags(cx, doc, tags)
    return doc


UPDATABLE = {
    "title",
    "icon",
    "body_md",
    "append_md",
    "replace_section",
    "base_revision",
    "new_version",
    "note",
    "tags",
}


def update_doc(session: Session, actor: Actor, doc_id: str, changes: Mapping[str, Any]) -> Doc:
    """Change a page's title, icon or body.

    `body_md` replaces the body; `replace_section` `{heading, body_md}` rewrites what sits under
    one heading (adding it when missing); `append_md` adds a paragraph at the end.
    `base_revision`: the revision the caller edited; a mismatch is a 409 and nothing changes.
    `new_version: true` (or a `note`) closes the current page-history version, named by `note`.
    """

    unknown = set(changes) - UPDATABLE
    if unknown:
        raise Invalid(f"cannot update {sorted(unknown)}")
    get_doc(session, doc_id)
    spec = changes.get("replace_section")
    heading = str(spec.get("heading") or "").strip() if spec else ""
    if spec and not heading:
        raise Invalid("replace_section needs a heading")
    note = str(changes.get("note") or "").strip()[:200] or None
    seal = bool(changes.get("new_version")) or note is not None
    tag_names = changes.get("tags")

    with apply_change(session, actor) as cx:
        # The check and the new body are worked out from the doc as it stands under the write
        # lock, so a save that committed since this request began is never overwritten unseen:
        # a stale `base_revision` is a 409 and two `append_md` calls both land.
        doc = fresh_doc(session, doc_id)
        latest = _version(session, doc)
        base = changes.get("base_revision")
        if base is not None and base != doc.revision:
            raise Conflict(
                f"doc changed since revision {base} (now {doc.revision}); reload it and reapply "
                "your edit"
            )
        wanted: dict[str, Any] = {}
        if changes.get("title") is not None:
            wanted["title"] = _title(changes["title"])
        if "icon" in changes:
            wanted["icon"] = _icon(changes["icon"])
        body = doc.body_md
        touched = False
        if changes.get("body_md") is not None:
            body, touched = _body(changes["body_md"]), True
        if spec:
            body, touched = replace_section(body, heading, str(spec.get("body_md") or "")), True
        if changes.get("append_md"):
            body, touched = _append(body, str(changes["append_md"])), True
        if touched:
            wanted["body_md"] = _body(body)
        diffs = {k: v for k, v in wanted.items() if getattr(doc, k) != v}
        if not diffs and not seal:
            if tag_names is not None:
                _set_tags(cx, doc, list(tag_names))
            return doc
        if tag_names is not None:
            _set_tags(cx, doc, list(tag_names))
        befores = {k: getattr(doc, k) for k in diffs}
        before_version = doc.version_no
        for k, v in diffs.items():
            setattr(doc, k, v)
        covers: list[Any] = [doc]
        if "title" in diffs or "body_md" in diffs or seal:
            if "title" in diffs or "body_md" in diffs:
                doc.revision += 1
            v = _checkpoint(session, cx, doc, latest, new=False)
            if seal:
                # Close this sitting: the next save starts a fresh version.
                v.note = note or v.note or "Saved version"
            covers.append(v)
        doc.updated_by = actor.account_id
        doc.updated_at = utcnow()
        for k in diffs:
            body = k == "body_md"
            cx.record(
                "doc.updated",
                subject_id=doc.id,
                field=k,
                before=body_ref(befores[k], before_version) if body else befores[k],
                after=body_ref(diffs[k], doc.version_no) if body else diffs[k],
                covers=covers,
            )
        if "body_md" in diffs:
            _record_mentions(session, cx, doc, befores["body_md"], diffs["body_md"])
        sync_links(cx, doc)
        if not diffs:
            cx.record(
                "doc.updated",
                subject_id=doc.id,
                field="version_no",
                after={"version_no": doc.version_no, "note": covers[-1].note},
                covers=covers,
            )
    return doc


def restore_version(session: Session, actor: Actor, doc_id: str, version_no: int) -> Doc:
    """Put an older version's title and body back. Nothing is lost: the restore is itself a
    new version, and the text it replaced stays in the one before."""

    doc = get_doc(session, doc_id)
    old = get_version(session, doc_id, version_no)
    latest = _version(session, doc)
    before = {"title": doc.title, **body_ref(doc.body_md, doc.version_no)}
    with apply_change(session, actor) as cx:
        doc.title, doc.body_md = old.title, old.body_md
        doc.revision += 1
        doc.updated_by = actor.account_id
        doc.updated_at = utcnow()
        v = _checkpoint(session, cx, doc, latest, new=True, note=f"Restored version {version_no}")
        cx.record(
            "doc.version_restored",
            subject_id=doc.id,
            before=before,
            after={
                "title": doc.title,
                **body_ref(doc.body_md, doc.version_no),
                "restored_from": version_no,
            },
            covers=[doc, v],
        )
        sync_links(cx, doc)
    return doc


def duplicate_doc(
    session: Session,
    actor: Actor,
    doc_id: str,
    *,
    title: str | None = None,
    subpages: bool = True,
) -> Doc:
    """Copy a page right after the original, with its subpages unless `subpages` is false.
    Each copy starts its own history at version 1. Only the copied docs are read, and a copied
    file keeps its revision's extracted text and tables (the bytes are the same), so nothing is
    parsed while the write lock is held."""

    src = get_doc(session, doc_id)
    access.check_object(session, src)  # asked again by the change; here before the copying work
    docs = all_docs(session)
    group = siblings(docs, src.parent_id, src.section_id, src.list_id)
    at = next(n for n, d in enumerate(group) if d.id == src.id) + 1

    # The docs to copy: the source and, with `subpages`, its live subtree (each doc once).
    kids_of: dict[str, list[Doc]] = {}
    for d in docs:
        if d.parent_id and d.archived_at is None:
            kids_of.setdefault(d.parent_id, []).append(d)
    copied: dict[str, Doc] = {src.id: src}
    stack = [src.id] if subpages else []
    while stack:
        for child in kids_of.get(stack.pop(), []):
            if child.id not in copied:
                copied[child.id] = child
                stack.append(child.id)
    if len(copied) > MAX_COPIED_DOCS:
        raise Invalid(
            f"this page has {len(copied) - 1} documents under it; at most {MAX_COPIED_DOCS} are "
            "copied at once, so duplicate a smaller part or leave the subpages out"
        )
    current = doc_files.current_revisions(session, list(copied.values()))
    size = sum(f.size for f in current.values())
    if size > MAX_COPIED_BYTES:
        raise Invalid(
            f"the files to copy add up to {size // 2**20} MB; at most {MAX_COPIED_BYTES // 2**20} "
            "MB are copied at once"
        )
    attachments_svc.check_storage(session, actor.account_id, size)
    full = {d_id: session.get(Doc, d_id) for d_id in copied}
    for d in full.values():
        d.body_md  # noqa: B018 - load bodies before the change (no queries inside it)

    if current:  # bytes, text and tables of the copied revisions, in one query, before the change
        session.scalars(
            select(DocFile)
            .options(undefer(DocFile.data), undefer(DocFile.text), undefer(DocFile.tables_json))
            .where(DocFile.id.in_([f.id for f in current.values()]))
        ).all()

    def clone(s: Doc, parent_id: str | None, name: str, position: int) -> tuple[Doc, DocVersion]:
        return _new_doc(
            actor,
            kind=s.kind,
            title=_title(name),
            icon=s.icon,
            body_md=s.body_md,
            parent_id=parent_id,
            section_id=s.section_id if parent_id is None else None,
            list_id=s.list_id if parent_id is None else None,
            position=position,
        )

    copy, version = clone(src, src.parent_id, title or f"{src.title} (copy)", at)

    def copy_revision(cx: Change, from_id: str, to: Doc) -> list[DocFile]:
        f = current.get(from_id)
        if f is None:
            return []
        rev = doc_files.revision_row(
            cx.session,
            cx.actor,
            to.id,
            f.filename,
            f.data,
            f.content_type,
            1,
            f"Copied from {src.title}"[:200],
            extracted=(f.text, f.tables_json),
        )
        session.add(rev)
        return [rev]

    with apply_change(session, actor) as cx:
        moved = renumber([*group[:at], copy, *group[at:]])
        _insert(session, cx, copy, version, [m for m in moved if m is not copy])
        for rev in copy_revision(cx, src.id, copy):
            cx.record(
                "doc.revision_added",
                subject_id=copy.id,
                after=doc_files.revision_out(rev),
                covers=[rev],
            )
        if subpages:
            stack = [(src.id, copy.id)]
            while stack:
                from_id, to_id = stack.pop()
                kids = tree_order(kids_of.get(from_id, []))
                for n, child in enumerate(kids):
                    dup, dv = clone(full[child.id], to_id, child.title, n)
                    _insert(session, cx, dup, dv, [])
                    for rev in copy_revision(cx, child.id, dup):
                        cx.record(
                            "doc.revision_added",
                            subject_id=dup.id,
                            after=doc_files.revision_out(rev),
                            covers=[rev],
                        )
                    stack.append((child.id, dup.id))
        sync_links(cx, copy)
        for made in list(session.new):
            if isinstance(made, Doc):
                sync_links(cx, made)
    return copy


def create_task(
    session: Session,
    actor: Actor,
    doc_id: str,
    *,
    title: str,
    list_id: str | None = None,
    replace: str | None = None,
    occurrence: int = 0,
    base_revision: int | None = None,
    **fields: Any,
) -> tuple[Item, Doc]:
    """File one task from a doc (ClickUp's "create task from selection"), in one change.

    The task goes to `list_id`, else the doc's list; its description ends with a link back to
    the page. With `replace`, that text (its `occurrence`-th appearance, counting from 0)
    becomes the task's `[[task:<id>]]` embed; without it the embed is added at the end.
    Exactly one item is created (AGENTS.md rule 1).
    """
    from slate.service import items as items_svc

    doc = get_doc(session, doc_id)
    target = list_id or root_of(session, doc).list_id
    if target is None:
        raise Invalid("list_id is required: this doc is not in a list")
    desc = str(fields.pop("body_md", "") or "").strip()

    with apply_change(session, actor) as cx:
        # Checked against the doc as it stands under the write lock (see `update_doc`).
        doc = fresh_doc(session, doc_id)
        latest = _version(session, doc)
        if base_revision is not None and base_revision != doc.revision:
            raise Conflict(
                f"doc changed since revision {base_revision} (now {doc.revision}); reload it first"
            )
        body = doc.body_md
        at = -1
        if replace:
            for _ in range(occurrence + 1):
                at = body.find(replace, at + 1)
                if at < 0:
                    raise Invalid("the selected text is not in the doc (it may have changed)")
        link = f"From doc [[doc:{doc.id}]] (rev {doc.revision}, v{doc.version_no})"
        parts: list[str] = []
        if desc:
            parts.append(desc)
        selected = (replace or "").strip()
        if selected and selected not in desc:
            quote = "\n".join(f"> {line}" if line else ">" for line in selected.splitlines())
            parts.append(quote)
        parts.append(link)
        task_body = "\n\n".join(parts)
        item = items_svc.create_item(
            session,
            actor,
            list_id=target,
            title=title,
            body_md=task_body,
            **fields,
        )
        embed = f"[[task:{item.id}]]"
        new_body = (
            body[:at] + embed + body[at + len(replace) :] if replace else _append(body, embed)
        )
        before_version = doc.version_no
        doc.body_md = _body(new_body)
        doc.revision += 1
        doc.updated_by = actor.account_id
        doc.updated_at = utcnow()
        v = _checkpoint(session, cx, doc, latest, new=False)
        cx.record(
            "doc.updated",
            subject_id=doc.id,
            field="body_md",
            before=body_ref(body, before_version),
            after=body_ref(doc.body_md, doc.version_no),
            covers=[doc, v],
        )
        sync_links(cx, doc)
    return item, doc


# --- Document tree ---


MAX_DEPTH = 8  # a top page is depth 1
KINDS = ("page", "file", "folder")


def get_doc(session: Session, doc_id: str) -> Doc:
    doc = session.get(Doc, doc_id)
    if doc is None:
        raise NotFound(f"doc {doc_id} not found")
    return doc


def fresh_doc(session: Session, doc_id: str) -> Doc:
    """The doc as the database has it now, body included, overwriting this session's copy.
    Read it first thing inside `apply_change` (nothing is dirty yet, so nothing flushes) when a
    check or an edit depends on the current text: the copy loaded before the write lock may
    be stale by the time the lock is held."""
    doc = session.scalar(
        select(Doc)
        .options(undefer(Doc.body_md))
        .where(Doc.id == doc_id)
        .execution_options(populate_existing=True)
    )
    if doc is None:
        raise NotFound(f"doc {doc_id} not found")
    return doc


def all_docs(session: Session, *, fresh: bool = False) -> list[Doc]:
    """Every doc without bodies: enough to walk the tree. `fresh` overwrites rows this session
    already holds with what the database has now (for a check made under the write lock)."""
    stmt = select(Doc)
    if fresh:
        stmt = stmt.execution_options(populate_existing=True)
    return list(
        session.scalars(
            stmt.options(
                load_only(
                    Doc.id,
                    Doc.kind,
                    Doc.pinned_revision_no,
                    Doc.pinned_note,
                    Doc.top_pinned_at,
                    Doc.top_pinned_by,
                    Doc.title,
                    Doc.icon,
                    Doc.parent_id,
                    Doc.section_id,
                    Doc.list_id,
                    Doc.position,
                    Doc.revision,
                    Doc.version_no,
                    Doc.created_by,
                    Doc.created_at,
                    Doc.updated_by,
                    Doc.updated_at,
                    Doc.archived_at,
                )
            ).order_by(Doc.position, Doc.created_at)
        )
    )


def ancestors(by_id: Mapping[str, Doc], doc: Doc) -> list[Doc]:
    """Parent first, top page last. Stops on a broken link rather than looping."""
    out: list[Doc] = []
    seen = {doc.id}
    cur = by_id.get(doc.parent_id) if doc.parent_id else None
    while cur is not None and cur.id not in seen:
        out.append(cur)
        seen.add(cur.id)
        cur = by_id.get(cur.parent_id) if cur.parent_id else None
    return out


def top_of(by_id: Mapping[str, Doc], doc: Doc) -> Doc:
    """The top page above `doc` (itself when it is one): the doc that carries the location."""
    chain = ancestors(by_id, doc)
    return chain[-1] if chain else doc


def root_of(session: Session, doc: Doc) -> Doc:
    cur = doc
    seen = {doc.id}
    while cur.parent_id and cur.parent_id not in seen:
        seen.add(cur.parent_id)
        cur = get_doc(session, cur.parent_id)
    return cur


def _descendants(docs: Sequence[Doc], doc_id: str) -> list[Doc]:
    children: dict[str, list[Doc]] = {}
    for d in docs:
        if d.parent_id:
            children.setdefault(d.parent_id, []).append(d)
    out: list[Doc] = []
    seen = {doc_id}
    stack = list(children.get(doc_id, []))
    while stack:
        d = stack.pop()
        if d.id in seen:  # a broken tree (a parent cycle) must not walk forever
            continue
        seen.add(d.id)
        out.append(d)
        stack.extend(children.get(d.id, []))
    return out


def tree_order(docs: Sequence[Doc]) -> list[Doc]:
    """Depth-first, siblings by position; docs whose parent is not in the set start a branch."""
    ids = {d.id for d in docs}
    children: dict[str | None, list[Doc]] = {}
    for d in docs:
        key = d.parent_id if d.parent_id in ids else None
        children.setdefault(key, []).append(d)
    for group in children.values():
        group.sort(key=lambda d: (d.position, d.created_at, d.id))
    out: list[Doc] = []
    seen: set[str] = set()

    def walk(key: str | None) -> None:
        for d in children.get(key, []):
            if d.id in seen:
                continue
            seen.add(d.id)
            out.append(d)
            walk(d.id)

    walk(None)
    return out


def _hidden_places(session: Session) -> tuple[set[str], set[str]]:
    lists = set(session.scalars(select(List.id).where(List.archived_at.is_not(None))))
    sections = set(session.scalars(select(Section.id).where(Section.archived_at.is_not(None))))
    return lists, sections


def live(session: Session, docs: Sequence[Doc], by_id: Mapping[str, Doc]) -> list[Doc]:
    """The docs a listing shows: not archived, under no archived page, and not in an archived
    list or section."""
    dead_lists, dead_sections = _hidden_places(session)

    def visible(d: Doc) -> bool:
        chain = ancestors(by_id, d)
        if d.archived_at is not None or any(a.archived_at is not None for a in chain):
            return False
        t = chain[-1] if chain else d
        return t.list_id not in dead_lists and t.section_id not in dead_sections

    return [d for d in docs if visible(d)]


def depth(by_id: Mapping[str, Doc], doc: Doc) -> int:
    return 1 + len(ancestors(by_id, doc))


def height(docs: Sequence[Doc], doc_id: str) -> int:
    """Levels in the subtree rooted at doc_id, counting itself."""
    children: dict[str, list[str]] = {}
    for d in docs:
        if d.parent_id:
            children.setdefault(d.parent_id, []).append(d.id)

    def h(i: str, seen: frozenset[str]) -> int:
        kids = [k for k in children.get(i, []) if k not in seen]
        return 1 + max((h(k, seen | {k}) for k in kids), default=0)

    return h(doc_id, frozenset({doc_id}))


def siblings(
    docs: Sequence[Doc],
    parent_id: str | None,
    section_id: str | None,
    list_id: str | None,
    exclude: str | None = None,
) -> list[Doc]:
    if parent_id is not None:
        group = [d for d in docs if d.parent_id == parent_id]
    else:
        group = [
            d
            for d in docs
            if d.parent_id is None
            and d.list_id == list_id
            and (list_id is not None or d.section_id == section_id)
        ]
    group = [d for d in group if d.id != exclude]
    group.sort(key=lambda d: (d.position, d.created_at, d.id))
    return group


def renumber(ordered: Sequence[Doc]) -> list[Doc]:
    """Give siblings positions 0..n in order; returns the rows whose position changed (for the
    caller's event to cover)."""
    changed = []
    for n, d in enumerate(ordered):
        if d.position != n:
            d.position = n
            changed.append(d)
    return changed


def place(
    session: Session, list_id: str | None, section_id: str | None
) -> tuple[str | None, str | None]:
    """A top page's (section_id, list_id); a list fixes its section."""
    if list_id is not None:
        lst = get_list(session, list_id)
        if section_id is not None and section_id != lst.section_id:
            raise Invalid("that list is in another section")
        return lst.section_id, lst.id
    if section_id is not None:
        return get_section(session, section_id).id, None
    return None, None


def _place_of(doc: Doc) -> dict[str, Any]:
    return {
        "parent_id": doc.parent_id,
        "section_id": doc.section_id,
        "list_id": doc.list_id,
        "position": doc.position,
    }


# --- writes ---------------------------------------------------------------------------------


def move_doc(session: Session, actor: Actor, doc_id: str, to: Mapping[str, Any]) -> Doc:
    """Move a page (with its subpages) under another page (`parent_id`), or to the top level of
    a list, a section or the workspace (`list_id` / `section_id` / neither); before
    `before_id` among its new siblings, or last."""
    unknown = set(to) - {"parent_id", "list_id", "section_id", "before_id"}
    if unknown:
        raise Invalid(f"move does not take {sorted(unknown)}")
    access.check_object(session, get_doc(session, doc_id))  # edit where it is now, too

    parent_id = to.get("parent_id")
    if parent_id is not None:
        if to.get("list_id") is not None or to.get("section_id") is not None:
            raise Invalid("a subpage lives where its top page lives; give parent_id or a place")
        sec, lst = None, None
    else:
        sec, lst = place(session, to.get("list_id"), to.get("section_id"))
    with apply_change(session, actor) as cx:
        # The tree is read and checked under the write lock (nothing is dirty yet, so the read
        # flushes nothing): a move that committed since this request began is seen, so two
        # moves at once cannot make a page its own ancestor or nest past MAX_DEPTH.
        docs = all_docs(session, fresh=True)
        by_id = {d.id: d for d in docs}
        doc = by_id[doc_id]
        if parent_id is not None:
            parent = by_id.get(parent_id)
            if parent is None:
                raise Invalid(f"parent doc {parent_id} does not exist")
            if parent_id == doc.id or doc in ancestors(by_id, parent):
                raise Invalid("a page cannot move under itself or one of its subpages")
            if depth(by_id, parent) + height(docs, doc.id) > MAX_DEPTH:
                raise Invalid(f"pages nest {MAX_DEPTH} deep at most")
        before = _place_of(doc)
        group = siblings(docs, parent_id, sec, lst, exclude=doc.id)
        before_id = to.get("before_id")
        at = next((n for n, d in enumerate(group) if d.id == before_id), len(group))
        doc.parent_id, doc.section_id, doc.list_id = parent_id, sec, lst
        changed = renumber([*group[:at], doc, *group[at:]])
        if _place_of(doc) != before or changed:
            cx.record(
                "doc.moved",
                subject_id=doc.id,
                before=before,
                after=_place_of(doc),
                covers=[doc, *changed],
            )
    return doc


def archive_doc(session: Session, actor: Actor, doc_id: str) -> Doc:
    """Hide a page and everything under it (unarchive brings them back)."""
    doc = get_doc(session, doc_id)
    with apply_change(session, actor) as cx:
        cx.set(doc, "archived_at", doc.archived_at or utcnow(), "doc.archived")
    return doc


def unarchive_doc(session: Session, actor: Actor, doc_id: str) -> Doc:
    doc = get_doc(session, doc_id)
    with apply_change(session, actor) as cx:
        cx.set(doc, "archived_at", None, "doc.unarchived")
    return doc


@one_change
def delete_doc(session: Session, actor: Actor, doc_id: str) -> list[str]:
    """Delete an archived page and its subpages for good (their versions and files go too;
    the events stay). Returns the deleted ids, subpages first."""
    doc = get_doc(session, doc_id)
    if doc.archived_at is None:
        raise Invalid("archive the doc first; only an archived doc can be deleted for good")
    docs = all_docs(session)
    doomed = [*reversed(_descendants(docs, doc.id)), doc]
    rows = {d.id: session.get(Doc, d.id) for d in doomed}
    for d in rows.values():
        d.body_md  # noqa: B018 - load the deferred body for the snapshot before the change
    with apply_change(session, actor) as cx:
        for d in doomed:
            cx.delete(rows[d.id], "doc.deleted")
            session.flush()  # subpages first: parent_id does not cascade
            session.execute(delete(DocLink).where(DocLink.doc_id == d.id))
    return [d.id for d in doomed]


# --- Listings and drawers ---


def list_docs(
    session: Session,
    *,
    q: str | None = None,
    list_id: str | None = None,
    section_id: str | None = None,
    parent_id: str | None = None,
    workspace: bool = False,
    archived: bool = False,
    embeds: str | None = None,
    limit: int | None = None,
    kind: str | None = None,
    tag: str | None = None,
) -> list[Doc]:
    """Docs in tree order (siblings by position). Filters AND together. `kind` keeps pages or
    files; `tag` (a name or id) keeps docs carrying it.

    `list_id` / `section_id`: top pages there and everything under them. `workspace`: only
    pages not in any list or section. `parent_id`: direct subpages. `archived`: the archived
    pages themselves (not their subpages); otherwise archived pages, their subpages, and pages
    in archived lists or sections are hidden. `q`: case-insensitive substring of title or body.
    `embeds`: pages that embed or link that task or doc id.
    """
    docs = all_docs(session)
    by_id = {d.id: d for d in docs}

    if archived:
        pool = [d for d in docs if d.archived_at is not None]
    else:
        pool = live(session, docs, by_id)
    if list_id is not None:
        pool = [d for d in pool if top_of(by_id, d).list_id == list_id]
    if section_id is not None:
        pool = [d for d in pool if top_of(by_id, d).section_id == section_id]
    if workspace:
        pool = [
            d
            for d in pool
            if top_of(by_id, d).section_id is None and top_of(by_id, d).list_id is None
        ]
    if parent_id is not None:
        pool = [d for d in pool if d.parent_id == parent_id]
    if kind is not None:
        if kind not in KINDS:
            raise Invalid(f"kind must be one of {', '.join(KINDS)}")
        pool = [d for d in pool if d.kind == kind]
    if tag is not None:
        tag_row = tags_svc.get_tag(session, tag)
        tagged = set(session.scalars(select(DocTag.doc_id).where(DocTag.tag_id == tag_row.id)))
        pool = [d for d in pool if d.id in tagged]
    if q or embeds:
        base = select(Doc.id)
        if embeds:
            base = base.where(
                Doc.id.in_(
                    select(DocLink.doc_id).where(
                        DocLink.target_id == embeds, DocLink.target_kind.in_(("task", "doc"))
                    )
                )
            )
        stmt = base
        if q:
            # A file matches on its current revision's name and text, the ones a hit quotes.
            newest = (
                select(DocFile.doc_id, func.max(DocFile.revision_no).label("no"))
                .where(DocFile.revision_no.is_not(None))
                .group_by(DocFile.doc_id)
                .subquery()
            )
            named = (
                select(DocFile.doc_id)
                .join(
                    newest,
                    and_(DocFile.doc_id == newest.c.doc_id, DocFile.revision_no == newest.c.no),
                )
                .where(
                    or_(contains(DocFile.filename, q), contains(DocFile.text, q)),
                )
                .scalar_subquery()
            )
            stmt = stmt.where(
                or_(fts_match("docs", "docs_fts", (Doc.title, Doc.body_md), q), Doc.id.in_(named))
            )
        hits = set(session.scalars(stmt))
        matched = [d for d in pool if d.id in hits]
        if not matched and q and fts_query(q) is not None:
            fb_hits = set(session.scalars(base.where(contains_all((Doc.title, Doc.body_md), q))))
            matched = [d for d in pool if d.id in fb_hits]
        pool = matched
    ordered = tree_order(pool)
    if q:
        ordered.sort(key=lambda d: 0 if text_matches_all(d.title, q) else 1)
    return ordered[:limit] if limit else ordered


def in_scope(
    session: Session,
    *,
    list_id: str | None = None,
    section_id: str | None = None,
    include_archived: bool = True,
) -> list[Doc]:
    """Pages for an export: everything under top pages in the list or section (every page when
    neither is given), archived ones too unless `include_archived` is false."""
    docs = all_docs(session)
    by_id = {d.id: d for d in docs}

    def keep(d: Doc) -> bool:
        if list_id is not None and top_of(by_id, d).list_id != list_id:
            return False
        if section_id is not None and top_of(by_id, d).section_id != section_id:
            return False
        if include_archived:
            return True
        return d.archived_at is None and all(a.archived_at is None for a in ancestors(by_id, d))

    return tree_order([d for d in docs if keep(d)])


def snippet(body: str, q: str, width: int = 80) -> str | None:
    low = body.lower()
    at = low.find(q.lower())
    span = len(q)
    if at < 0:
        positions = [(pos, len(term)) for term in q.split() if (pos := low.find(term.lower())) >= 0]
        if not positions:
            return None
        at, span = min(positions, key=lambda pair: pair[0])
    start = max(0, at - width // 2)
    end = min(len(body), at + span + width // 2)
    text = " ".join(body[start:end].split())
    return ("…" if start else "") + text + ("…" if end < len(body) else "")


def doc_ref(d: Doc) -> dict[str, Any]:
    """A doc named in another payload: id, title, icon and kind."""
    return {"id": d.id, "title": d.title, "icon": d.icon, "kind": d.kind}


def kind_counts(docs: Sequence[Doc], threads: Mapping[str, tuple[int, int]]) -> dict[str, int]:
    """Documents (not folders), files and folders among `docs`, and their open review threads
    (`threads` is `doc_threads.counts` for them)."""
    return {
        "docs": sum(1 for d in docs if d.kind != "folder"),
        "files": sum(1 for d in docs if d.kind == "file"),
        "folders": sum(1 for d in docs if d.kind == "folder"),
        "open_threads": sum(threads.get(d.id, (0, 0))[1] for d in docs),
    }


def doc_summary(doc: Doc, current: DocFile | None = None) -> dict[str, Any]:
    """The index row. `current` is a file doc's newest revision (see `current_revisions`)."""
    return {
        "id": doc.id,
        "kind": doc.kind,
        "file": doc_files.revision_out(current) if current is not None else None,
        "pinned": (
            {
                "revision_no": doc.pinned_revision_no,
                "note": doc.pinned_note,
                "file_id": getattr(current, "pinned_file_id", None),
            }
            if doc.pinned_revision_no is not None
            else None
        ),
        "pinned_to_top": (
            {"at": doc.top_pinned_at, "by": doc.top_pinned_by}
            if doc.top_pinned_at is not None
            else None
        ),
        "title": doc.title,
        "icon": doc.icon,
        "parent_id": doc.parent_id,
        "section_id": doc.section_id,
        "list_id": doc.list_id,
        "position": doc.position,
        "revision": doc.revision,
        "version_no": doc.version_no,
        "created_by": doc.created_by,
        "created_at": doc.created_at,
        "updated_by": doc.updated_by,
        "updated_at": doc.updated_at,
        "archived_at": doc.archived_at,
    }


def tags_of(session: Session, doc_ids: Sequence[str]) -> dict[str, list[str]]:
    """{doc_id: sorted tag names} for the given docs (one query)."""
    out: dict[str, list[str]] = {d: [] for d in doc_ids}
    if doc_ids:
        for doc_id, name in session.execute(
            select(DocTag.doc_id, Tag.name)
            .join(Tag, Tag.id == DocTag.tag_id)
            .where(DocTag.doc_id.in_(doc_ids))
            .order_by(Tag.name)
        ):
            out[doc_id].append(name)
    return out


def _visible_editors(session: Session, rows: list[dict[str, Any]]) -> None:
    """For a guest, when a workspace agent was the last to save a doc, show the last visible
    editor from page history (or `created_by` if visible) instead of blanking to null and
    rendering `edited by Someone`."""
    hidden, _ = access.hidden_agents(session)
    if not hidden:
        return
    need = [r["id"] for r in rows if r.get("updated_by") in hidden]
    if not need:
        return
    latest: dict[str, str] = {}
    for doc_id, author_id in session.execute(
        select(DocVersion.doc_id, DocVersion.author_id)
        .where(DocVersion.doc_id.in_(need), DocVersion.author_id.not_in(hidden))
        .order_by(DocVersion.doc_id, DocVersion.version_no.desc())
    ):
        latest.setdefault(doc_id, author_id)
    for r in rows:
        if r.get("updated_by") in hidden:
            created = r.get("created_by")
            r["updated_by"] = latest.get(r["id"]) or (created if created not in hidden else None)


def _with_counts(session: Session, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Add `comment_count`, `open_threads` (open review threads) and `tags` to summary rows."""
    from slate.service.doc_threads import counts

    ids = [r["id"] for r in rows]
    found = counts(session, ids)
    tags = tags_of(session, ids)
    for r in rows:
        r["comment_count"], r["open_threads"] = found.get(r["id"], (0, 0))
        r["tags"] = tags.get(r["id"], [])
    _visible_editors(session, rows)
    return access.scrub(session, rows)  # a guest's copy names no workspace agent


def _set_tags(cx: Change, doc: Doc, names: Sequence[str]) -> None:
    """Replace the doc's tags; unknown names are created. One `doc.updated` (field `tags`)."""
    session = cx.session
    wanted = {t.id: t.name for t in tags_svc.ensure_tags(session, cx.actor, names)}
    rows = list(session.scalars(select(DocTag).where(DocTag.doc_id == doc.id)))
    current = {r.tag_id for r in rows}
    if current == set(wanted):
        return
    current_names = dict(session.execute(select(Tag.id, Tag.name).where(Tag.id.in_(current))).all())
    removed = [r for r in rows if r.tag_id not in wanted]
    added = [DocTag(doc_id=doc.id, tag_id=t) for t in wanted if t not in current]
    for r in removed:
        session.delete(r)
    for r in added:
        session.add(r)
    cx.record(
        "doc.updated",
        subject_id=doc.id,
        field="tags",
        before=sorted(current_names.values()),
        after=sorted(wanted.values()),
        covers=[*removed, *added],
    )


def _texts(session: Session, key: Any, column: Any, ids: list[str]) -> Iterator[Any]:
    """`(id, whole text)` a few at a time, so a search never holds every page in memory."""
    for n in range(0, len(ids), 20):
        yield from session.execute(select(key, column).where(key.in_(ids[n : n + 20])))


def summaries(session: Session, docs: Sequence[Doc], q: str | None = None) -> list[dict[str, Any]]:
    current = doc_files.current_revisions(session, docs)
    out = _with_counts(session, [doc_summary(d, current.get(d.id)) for d in docs])
    if q and docs:
        by_id = {row["id"]: row for row in out}
        for doc_id, body in _texts(session, Doc.id, Doc.body_md, list(by_id)):
            by_id[doc_id]["snippet"] = snippet(body, q)
        # A file: the hit is in its current revision's extracted text, read for those alone.
        need = {
            current[row["id"]].id: row
            for row in out
            if row["snippet"] is None and getattr(current.get(row["id"]), "has_text", False)
        }
        if need:
            for file_id, text in _texts(session, DocFile.id, DocFile.text, list(need)):
                need[file_id]["snippet"] = snippet(text or "", q)
    return out


# --- drawers: a list of documents -------------------------------------------------------------


def pin_to_top(session: Session, actor: Actor, doc_id: str) -> Doc:
    """Pin a document (file, page or folder) to the top of its drawer or folder listing. Shared
    by everyone who sees the drawer; a second pin sits under the first. One `doc.pinned_to_top`;
    pinning what is pinned changes nothing."""
    doc = get_doc(session, doc_id)
    if doc.top_pinned_at is not None:
        return doc
    with apply_change(session, actor) as cx:
        doc.top_pinned_at = utcnow()
        doc.top_pinned_by = actor.account_id
        cx.record(
            "doc.pinned_to_top",
            subject_id=doc.id,
            field="top_pinned_at",
            before=None,
            after={"at": doc.top_pinned_at, "by": doc.top_pinned_by},
            covers=[doc],
        )
    return doc


def unpin_from_top(session: Session, actor: Actor, doc_id: str) -> Doc:
    doc = get_doc(session, doc_id)
    if doc.top_pinned_at is None:
        return doc
    before = {"at": doc.top_pinned_at, "by": doc.top_pinned_by}
    with apply_change(session, actor) as cx:
        doc.top_pinned_at = None
        doc.top_pinned_by = None
        cx.record(
            "doc.unpinned_from_top",
            subject_id=doc.id,
            field="top_pinned_at",
            before=before,
            after=None,
            covers=[doc],
        )
    return doc


def pinned_first(docs: Sequence[Doc]) -> list[Doc]:
    """Pinned entries first (oldest pin first), then the rest in the order given."""
    pinned = sorted(
        (d for d in docs if d.top_pinned_at is not None), key=lambda d: (d.top_pinned_at, d.id)
    )
    return pinned + [d for d in docs if d.top_pinned_at is None]


def drawer_listing(session: Session, list_id: str, folder_id: str | None = None) -> dict[str, Any]:
    """What a drawer shows: the entries at its top (or inside `folder_id`), pinned ones first,
    then tree order, each a summary plus `children_count`; the folder and its path; counts for
    the whole drawer."""
    from slate.service.doc_threads import counts as thread_counts

    lst = get_list(session, list_id)
    if lst.kind != "drawer":
        raise Invalid(f"'{lst.name}' is a task list, not a drawer")
    docs = list_docs(session, list_id=lst.id)
    by_id = {d.id: d for d in docs}
    folder = None
    path: list[Doc] = []
    if folder_id is not None:
        folder = by_id.get(folder_id)
        if folder is None or folder.kind != "folder":
            raise Invalid("that folder is not in this drawer")
        path = list(reversed(ancestors(by_id, folder))) + [folder]
    entries = pinned_first(tree_order([d for d in docs if d.parent_id == folder_id]))
    kids: dict[str, int] = {}
    for d in docs:
        if d.parent_id is not None:
            kids[d.parent_id] = kids.get(d.parent_id, 0) + 1
    rows = summaries(session, entries)
    for row in rows:
        row["children_count"] = kids.get(row["id"], 0)
    threads = thread_counts(session, [d.id for d in docs])
    return {
        "list": lst,
        "folder": summaries(session, [folder])[0] if folder is not None else None,
        "path": [doc_ref(d) for d in path],
        "entries": rows,
        "counts": kind_counts(docs, threads),
    }


def to_drawer(session: Session, actor: Actor, doc_id: str) -> List:
    """Turn a top-level page into a drawer of the same name in its section: a new drawer list,
    the page's subpages moved to the drawer's top (in order), then the page itself (its text is
    kept). A subpage, or a page in no section, is refused."""
    from slate.service import lists as lists_svc

    doc = get_doc(session, doc_id)
    if doc.parent_id is not None:
        raise Invalid("a subpage cannot become a drawer; use its top page")
    if doc.kind == "folder":
        raise Invalid("a folder cannot become a drawer")
    section_id = doc.section_id
    if section_id is None and doc.list_id is not None:
        section_id = get_list(session, doc.list_id).section_id
    if section_id is None:
        raise Invalid("a workspace page has no section to hold a drawer; move it first")
    if doc.list_id is not None and get_list(session, doc.list_id).private:
        raise Invalid(
            "this page is in a private list, and the new drawer would show it to everyone in the "
            "section; move it to a list they may see first"
        )
    docs = all_docs(session)
    children = tree_order([d for d in docs if d.parent_id == doc.id and d.archived_at is None])

    with apply_change(session, actor):  # one change: a refused move leaves no empty drawer
        drawer = lists_svc.create_list(
            session, actor, section_id=section_id, name=doc.title, kind="drawer"
        )
        move_doc(session, actor, doc.id, {"list_id": drawer.id})
        for child in children:
            move_doc(session, actor, child.id, {"list_id": drawer.id})
    return drawer


# --- Links and full document views ---


def sync_links(cx: Change, doc: Doc) -> None:
    """Make `doc_links` say exactly which tasks and pages this page embeds. The table is an
    index of the body, kept in the change that saves it: the body's own event is the record,
    so the rows have none (`core.BOOKKEEPING_MODELS`). No-op when the set is unchanged, and
    for a folder (folders have no body to embed in)."""
    session = cx.session
    with session.no_autoflush:
        rows = list(session.scalars(select(DocLink).where(DocLink.doc_id == doc.id)))
    wanted = (
        {(kind, ref) for kind, ref in EMBED_RE.findall(doc.body_md)}
        if doc.kind != "folder"
        else set()
    )
    have = {(r.target_kind, r.target_id) for r in rows}
    if have == wanted:
        return
    removed = [r for r in rows if (r.target_kind, r.target_id) not in wanted]
    added = [
        DocLink(doc_id=doc.id, target_kind=kind, target_id=ref)
        for kind, ref in sorted(wanted)
        if (kind, ref) not in have
    ]
    for r in removed:
        session.delete(r)
    for r in added:
        session.add(r)


def backlinks(session: Session, doc_id: str, docs: list[Doc] | None = None) -> list[dict[str, Any]]:
    """Live pages that embed this one, as refs. One indexed lookup; a page in an archived list
    or section, or under an archived page, is left out, the same as a listing would. `docs` is
    the tree the caller already loaded, so a page read walks it once."""
    ids = set(
        session.scalars(
            select(DocLink.doc_id).where(DocLink.target_kind == "doc", DocLink.target_id == doc_id)
        )
    )
    if not ids:
        return []
    if docs is None:
        docs = all_docs(session)
    by_id = {d.id: d for d in docs}
    with session.no_autoflush:
        hidden_lists = set(session.scalars(select(List.id).where(List.archived_at.is_not(None))))
        hidden_sections = set(
            session.scalars(select(Section.id).where(Section.archived_at.is_not(None)))
        )
    out = []
    for d in docs:
        if d.id not in ids:
            continue
        chain = ancestors(by_id, d)
        if d.archived_at is not None or any(a.archived_at is not None for a in chain):
            continue
        top = chain[-1] if chain else d
        if top.list_id in hidden_lists or top.section_id in hidden_sections:
            continue
        out.append(doc_ref(d))
    return access.scrub(session, out)


def doc_out(session: Session, doc: Doc) -> dict[str, Any]:
    """The whole page: body, path, outline, embedded tasks (as item views), linked pages,
    pages that link here, uploaded files and the agent turns open on it."""
    from slate.service import items as items_svc
    from slate.service import turns  # turns reads pages through this module

    docs = all_docs(session)
    by_id = {d.id: d for d in docs}
    refs = embeds_in(doc.body_md)
    tasks = list(
        session.scalars(select(Item).where(Item.id.in_(refs["tasks"]), Item.trashed_at.is_(None)))
    )
    found = {t.id for t in tasks}
    order = {ref: n for n, ref in enumerate(refs["tasks"])}
    tasks.sort(key=lambda i: order[i.id])
    linked = [by_id[ref] for ref in refs["docs"] if ref in by_id]
    rows = doc_files.file_rows(session, DocFile.doc_id == doc.id, order_by=DocFile.created_at)
    files = [f for f in rows if f.revision_no is None]
    revisions = sorted((f for f in rows if f.revision_no is not None), key=lambda f: -f.revision_no)
    kids = [
        d for d in tree_order([d for d in docs if d.parent_id == doc.id]) if d.archived_at is None
    ]
    kid_current = doc_files.current_revisions(session, kids)
    current = revisions[0] if revisions else None
    if current is not None and doc.pinned_revision_no is not None:
        current.pinned_file_id = next(  # type: ignore[attr-defined]
            (f.id for f in revisions if f.revision_no == doc.pinned_revision_no), None
        )
    out = _with_counts(session, [doc_summary(doc, current)])[0]
    out.update(
        body_md=doc.body_md,
        path=[
            {"id": a.id, "title": a.title, "icon": a.icon} for a in reversed(ancestors(by_id, doc))
        ],
        children=_with_counts(session, [doc_summary(d, kid_current.get(d.id)) for d in kids]),
        outline=outline(doc.body_md),
        facts=parse_facts(doc.body_md),
        tasks=items_svc.views(session, tasks),
        missing_tasks=[ref for ref in refs["tasks"] if ref not in found],
        docs=[doc_ref(d) for d in linked],
        backlinks=[
            {"id": d["id"], "title": d["title"], "icon": d["icon"]}
            for d in backlinks(session, doc.id, docs)
        ],
        files=[doc_files.file_out(f) for f in files],
        revisions=[doc_files.revision_out(f) for f in revisions],
        words=len(doc.body_md.split()),
        agent_turns=turns.doc_turns(session, doc.id),
    )
    return access.scrub(session, out)


# --- Project document hub ---


def section_documents(session: Session, section_id: str, me: str | None) -> dict[str, Any]:
    """`me` is the viewer's account id (what `needs_you` is about)."""
    from slate.service import doc_threads

    get_section(session, section_id)
    caller = access.current(session)
    if caller is not None and caller.section_level(section_id) == 0:
        raise NotFound("section not found")
    docs = list_docs(session, section_id=section_id)
    ids = [d.id for d in docs]
    by_id = {d.id: d for d in docs}
    drawers = [
        lst for lst in lists_svc.list_lists(session, section_id=section_id) if lst.kind == "drawer"
    ]
    counts = doc_threads.counts(session, ids) if ids else {}

    needs: list[dict[str, Any]] = []
    if me is not None and ids:
        touched = (
            set(
                session.scalars(
                    select(DocComment.doc_id).where(
                        DocComment.doc_id.in_(ids), DocComment.author_id == me
                    )
                )
            )
            | {d.id for d in docs if d.updated_by == me or d.created_by == me}
            | set(
                session.scalars(
                    select(Event.subject_id).where(
                        Event.subject_id.in_(ids),
                        Event.actor_id == me,
                        Event.type.in_(
                            ("doc.updated", "doc.revision_added", "doc.version_restored")
                        ),
                    )
                )
            )
        )
        roots = session.scalars(
            select(DocComment)
            .where(
                DocComment.doc_id.in_(ids),
                DocComment.parent_id.is_(None),
                DocComment.resolved_at.is_(None),
                or_(
                    DocComment.assignee_id == me,
                    (DocComment.surface == "review") & (DocComment.author_id != me),
                ),
            )
            .order_by(DocComment.created_at)
        )
        for c in roots:
            if c.assignee_id == me:
                kind = "ask"
            elif c.surface == "review" and c.doc_id in touched:
                kind = "thread"
            else:
                continue
            doc = by_id[c.doc_id]
            needs.append(
                {
                    "kind": kind,
                    "doc": doc_ref(doc),
                    "list_id": top_of(by_id, doc).list_id,
                    "comment": doc_threads.views(session, doc, [c])[0],
                    "url": f"/#/docs/{doc.id}?comment={c.id}",
                }
            )

    out_drawers = []
    for lst in drawers:
        mine = [d for d in docs if top_of(by_id, d).list_id == lst.id]
        out_drawers.append(
            {
                "list": lst,
                "counts": kind_counts(mine, counts),
                "needs_you": sum(1 for n in needs if n["list_id"] == lst.id),
            }
        )
    pages = [d for d in docs if d.parent_id is None and d.list_id is None and d.kind != "folder"]
    return {
        "drawers": out_drawers,
        "pages": summaries(session, pages),
        "needs_you": needs,
        "counts": {k: v for k, v in kind_counts(docs, counts).items() if k != "folders"},
    }
