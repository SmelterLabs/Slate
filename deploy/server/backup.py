"""Slate's online backup, run by backup.sh inside the container (`docker exec -i slate python -`)
or directly on the host against a quiesced database.

Standard library only (Python 3.8 or later), so the host's python3 can run `--revision`,
`--verify`, or `--to` too:

    python -                        copy the live database to stdout; the last stderr line is
                                    `sha256 <hex> <bytes>` so the caller can check what it got
    python - --to PATH              write a verified backup atomically to PATH and record status
    python - --verify PATH          verify a backup file (integrity, FKs, revision, items table)
    python - --revision             print the database's migration revision (empty if none)
    python - --record ok|failed MSG write backup-status.json next to the database (the Health
                                    page reads it)

The live database is `SLATE_DATABASE_PATH` (default /data/slate.db). It is opened without
create: a missing file is an error, never a new empty database that backs up as "ok".
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

STATUS = "backup-status.json"


def live_path() -> Path:
    return Path(os.environ.get("SLATE_DATABASE_PATH") or "/data/slate.db")


def _open_existing(path: Path, *, mode: str = "rw") -> sqlite3.Connection:
    if not path.is_file():
        sys.exit(f"no database at {path}")
    # mode=rw / mode=ro opens an existing file and never creates one.
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode={mode}", uri=True)


def _open_live() -> sqlite3.Connection:
    path = live_path()
    if not path.is_file():
        sys.exit(f"no database at {path} (SLATE_DATABASE_PATH)")
    return _open_existing(path, mode="rw")


def revision(con: sqlite3.Connection) -> str | None:
    try:
        row = con.execute("SELECT version_num FROM alembic_version").fetchone()
    except sqlite3.DatabaseError:
        return None
    return row[0] if row else None


def verify_connection(con: sqlite3.Connection, label: str) -> str:
    ok = con.execute("PRAGMA integrity_check").fetchone()[0]
    if ok != "ok":
        sys.exit("integrity_check failed: " + ok)
    broken = con.execute("PRAGMA foreign_key_check").fetchall()
    if broken:
        sys.exit(f"foreign_key_check failed ({len(broken)} violation(s)): {broken[:3]}")
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    rev = revision(con)
    if rev is None or "items" not in tables:
        sys.exit(f"{label} is not a migrated Slate database (no revision or no items)")
    return rev


def sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def verify_file(path: Path) -> tuple[str, str, int]:
    con = _open_existing(path, mode="ro")
    try:
        rev = verify_connection(con, str(path))
    finally:
        con.close()
    hex_digest, size = sha256_file(path)
    return rev, hex_digest, size


def backup(dest: Path | None = None) -> None:
    src = _open_live()
    tmp_dir = str(dest.parent) if dest is not None else None
    if dest is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".db", dir=tmp_dir)
    os.close(fd)
    try:
        dst = sqlite3.connect(tmp)
        try:
            with dst:
                src.backup(dst)
            rev = verify_connection(dst, str(live_path()))
        finally:
            dst.close()
            src.close()
        if dest is not None:
            hex_digest, size = sha256_file(Path(tmp))
            with contextlib.suppress(OSError):
                os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
            tmp = ""
            record("ok", f"{dest.name} {size} bytes")
            print(f"backup ok: {dest} {size} bytes rev={rev} sha256={hex_digest}")
            return
        digest = hashlib.sha256()
        size = 0
        with open(tmp, "rb") as fh:
            while chunk := fh.read(1 << 20):
                digest.update(chunk)
                size += len(chunk)
                sys.stdout.buffer.write(chunk)
        sys.stdout.buffer.flush()
        print(f"sha256 {digest.hexdigest()} {size}", file=sys.stderr)
    finally:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)


def moment(value: object) -> str | None:
    """`value` when it is a moment in ISO 8601, which is all the status file may carry on."""
    try:
        return datetime.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None


def record(outcome: str, detail: str) -> None:
    path = live_path().parent / STATUS
    # timezone.utc, not datetime.UTC: the host's python3 may be older than 3.11.
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")  # noqa: UP017
    try:
        before = dict(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        before = {}
    status = {
        "ok": outcome == "ok",
        "at": now,
        "detail": detail[:500],
        "last_ok_at": now if outcome == "ok" else moment(before.get("last_ok_at")),
    }
    # A new file under a name nobody can have planted a link at, then renamed into place.
    fd, tmp = tempfile.mkstemp(prefix=".backup-status-", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(status))
    os.replace(tmp, path)


def main(argv: list[str]) -> None:
    if argv[:1] == ["--revision"]:
        con = _open_live()
        print(revision(con) or "")
        con.close()
    elif argv[:1] == ["--verify"] and len(argv) == 2:
        rev, hex_digest, size = verify_file(Path(argv[1]))
        print(f"ok rev={rev} sha256={hex_digest} bytes={size}")
    elif argv[:1] == ["--to"] and len(argv) == 2:
        backup(Path(argv[1]))
    elif argv[:1] == ["--record"] and len(argv) >= 2 and argv[1] in ("ok", "failed"):
        record(argv[1], " ".join(argv[2:]))
    elif not argv:
        backup()
    else:
        sys.exit(
            "usage: backup.py [--to PATH | --verify PATH | --revision | --record ok|failed MESSAGE]"
        )


if __name__ == "__main__":
    main(sys.argv[1:])
