"""`slate` CLI: serve, migrate, backup, restore, docs, check-targets and reset-owner."""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="slate")
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    sub.add_parser("migrate", help="apply database migrations")

    bkp = sub.add_parser("backup", help="take a verified online SQLite backup")
    bkp.add_argument(
        "output",
        nargs="?",
        help="output path (or '-' for stdout; default: <db_dir>/backups/slate-<stamp>.db)",
    )
    bkp.add_argument(
        "--no-record",
        action="store_true",
        help="do not update backup-status.json next to the live database",
    )

    rst = sub.add_parser("restore", help="verify or restore a Slate SQLite backup")
    rst.add_argument("backup", help="path to the backup .db file")
    rst.add_argument(
        "--verify",
        action="store_true",
        help="verify the backup file without modifying any target database",
    )
    rst.add_argument(
        "--target",
        help="destination database path (defaults to SLATE_DATABASE_PATH)",
    )
    rst.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing target database",
    )

    docs = sub.add_parser("docs", help="regenerate docs/agents/reference from the code")
    docs.add_argument("--check", action="store_true", help="exit 1 if the files are stale")

    sub.add_parser(
        "check-targets",
        help="list enabled automation actions pointing at a private address (exit 1 if any)",
    )

    reset = sub.add_parser(
        "reset-owner",
        help=(
            "recover workspace owner access: re-enable, reset password, or issue a 24h admin token"
        ),
    )
    reset.add_argument("--handle", default=None, help="verify the owner handle before resetting")
    reset.add_argument(
        "--password",
        action="store_true",
        help="prompt interactively for a new owner password",
    )
    reset.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the new owner password from stdin",
    )
    reset.add_argument(
        "--generate-password",
        action="store_true",
        help="generate a random recovery password and print it once",
    )
    reset.add_argument(
        "--token",
        action="store_true",
        help="issue a 24-hour admin recovery token and print it once",
    )
    reset.add_argument(
        "--revoke-sessions",
        action="store_true",
        help="revoke all existing browser sessions for the owner",
    )

    args = parser.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn

        from slate import wire

        uvicorn.run(
            "slate.app:app",
            host=args.host,
            port=args.port,
            http=wire.Protocol,
            loop="slate.wire:new_loop" if sys.platform == "win32" else "auto",
            limit_concurrency=wire.MAX_CONNECTIONS,
            timeout_graceful_shutdown=wire.STOP_SECONDS,
        )
        return 0
    if args.cmd == "migrate":
        from alembic import command
        from alembic.config import Config

        package = Path(__file__).resolve().parent
        migrations = package / "migrations"
        if not migrations.is_dir():  # editable source checkout
            migrations = package.parents[1] / "alembic"
        config = Config()
        config.set_main_option("script_location", str(migrations).replace("%", "%%"))
        command.upgrade(config, "head")
        return 0
    if args.cmd == "backup":
        return run_backup(args.output, record_status=not args.no_record)
    if args.cmd == "restore":
        return run_restore(
            Path(args.backup),
            verify_only=args.verify,
            target=Path(args.target) if args.target else None,
            force=args.force,
        )
    if args.cmd == "docs":
        from slate import docgen

        return docgen.main(check=args.check)
    if args.cmd == "check-targets":
        return check_targets()
    if args.cmd == "reset-owner":
        return reset_owner_cmd(args)
    return 1


def _verify_sqlite_backup(path: Path) -> dict[str, object]:
    """Verify a Slate SQLite backup file read-only: integrity, foreign keys, schema, SHA-256."""
    if not path.is_file():
        raise FileNotFoundError(f"backup file not found: {path}")
    con = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        integrity = con.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError(f"integrity_check failed: {integrity}")
        broken = con.execute("PRAGMA foreign_key_check").fetchall()
        if broken:
            raise RuntimeError(
                f"foreign_key_check failed ({len(broken)} violation(s)): {broken[:3]}"
            )
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "items" not in tables:
            raise RuntimeError(f"{path} is missing the items table")
        try:
            row = con.execute("SELECT version_num FROM alembic_version").fetchone()
        except sqlite3.DatabaseError:
            row = None
        if row is None or not row[0]:
            raise RuntimeError(f"{path} is missing an alembic_version revision")
        rev = str(row[0])
        items = int(con.execute("SELECT count(*) FROM items").fetchone()[0])
        events = (
            int(con.execute("SELECT count(*) FROM events").fetchone()[0])
            if "events" in tables
            else 0
        )
    finally:
        con.close()
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
            size += len(chunk)
    return {
        "revision": rev,
        "items": items,
        "events": events,
        "bytes": size,
        "sha256": digest.hexdigest(),
    }


def _moment(value: object) -> str | None:
    """`value` when it is a moment in ISO 8601, which is all the status file may carry on."""
    try:
        return datetime.fromisoformat(str(value)).isoformat()
    except ValueError:
        return None


def _write_backup_status(db_path: Path, ok: bool, detail: str) -> None:
    status_path = db_path.parent / "backup-status.json"
    now = datetime.now(UTC).isoformat(timespec="seconds")
    try:
        before = dict(json.loads(status_path.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        before = {}
    payload = {
        "ok": ok,
        "at": now,
        "detail": detail[:500],
        "last_ok_at": now if ok else _moment(before.get("last_ok_at")),
    }
    # A new file under a name nobody can have planted a link at, then renamed into place.
    fd, tmp = tempfile.mkstemp(prefix=".backup-status-", dir=status_path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(payload))
    os.replace(tmp, status_path)


def run_backup(output: str | None, *, record_status: bool = True) -> int:
    """Create a verified online SQLite backup of the configured database."""
    from slate.settings import settings

    db_path = Path(settings.database_path)
    if str(db_path) == ":memory:":
        print("cannot back up an in-memory database", file=sys.stderr)
        return 1
    if not db_path.is_file():
        msg = f"no database at {db_path}"
        print(msg, file=sys.stderr)
        if record_status and db_path.parent.is_dir():
            _write_backup_status(db_path, False, msg)
        return 1

    to_stdout = output == "-"
    if to_stdout:
        dest: Path | None = None
        tmp_dir: str | None = None
    else:
        if output:
            dest = Path(output)
        else:
            stamp = datetime.now(UTC).strftime("%Y-%m-%d-%H%M%S")
            dest = db_path.parent / "backups" / f"slate-{stamp}.db"
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = str(dest.parent)

    fd, tmp_name = tempfile.mkstemp(suffix=".db", dir=tmp_dir)
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        src = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=rw", uri=True)
        dst = sqlite3.connect(tmp_path)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        info = _verify_sqlite_backup(tmp_path)
        if to_stdout:
            with open(tmp_path, "rb") as fh:
                while chunk := fh.read(1 << 20):
                    sys.stdout.buffer.write(chunk)
            sys.stdout.buffer.flush()
            print(f"sha256 {info['sha256']} {info['bytes']}", file=sys.stderr)
            if record_status:
                _write_backup_status(db_path, True, f"stdout {info['bytes']} bytes")
        else:
            assert dest is not None
            with contextlib.suppress(OSError):
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, dest)
            tmp_path = Path()
            if record_status:
                _write_backup_status(db_path, True, f"{dest.name} {info['bytes']} bytes")
            print(
                f"backup ok: {dest} ({info['bytes']} bytes, rev={info['revision']}, "
                f"items={info['items']}, sha256={info['sha256']})"
            )
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"backup failed: {exc}", file=sys.stderr)
        if record_status and db_path.parent.is_dir():
            _write_backup_status(db_path, False, str(exc))
        return 1
    finally:
        if str(tmp_path) and tmp_path.is_file():
            tmp_path.unlink(missing_ok=True)


def run_restore(
    backup_path: Path,
    *,
    verify_only: bool = False,
    target: Path | None = None,
    force: bool = False,
) -> int:
    """Verify a backup file and optionally restore it to the target database path."""
    try:
        info = _verify_sqlite_backup(backup_path)
    except Exception as exc:  # noqa: BLE001
        print(f"backup verification failed: {exc}", file=sys.stderr)
        return 1

    if verify_only:
        print(
            f"backup valid: {backup_path} ({info['bytes']} bytes, rev={info['revision']}, "
            f"items={info['items']}, events={info['events']}, sha256={info['sha256']})"
        )
        return 0

    from slate.settings import settings

    dest = target or Path(settings.database_path)
    if str(dest) == ":memory:":
        print("cannot restore into an in-memory database", file=sys.stderr)
        return 1
    if dest.exists() and not force:
        print(
            f"target database {dest} already exists; stop Slate and pass --force to overwrite it",
            file=sys.stderr,
        )
        return 1

    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(suffix=".db", dir=str(dest.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        src = sqlite3.connect(f"{backup_path.resolve().as_uri()}?mode=ro", uri=True)
        dst = sqlite3.connect(tmp_path)
        try:
            with dst:
                src.backup(dst)
        finally:
            dst.close()
            src.close()
        _verify_sqlite_backup(tmp_path)
        # Remove stale WAL/SHM sidecars before replacing the database file.
        for suffix in ("-wal", "-shm"):
            Path(f"{dest}{suffix}").unlink(missing_ok=True)
        os.replace(tmp_path, dest)
        tmp_path = Path()
        print(
            f"restored {backup_path} -> {dest} ({info['bytes']} bytes, rev={info['revision']}, "
            f"sha256={info['sha256']})"
        )
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"restore failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if str(tmp_path) and tmp_path.is_file():
            tmp_path.unlink(missing_ok=True)


def reset_owner_cmd(args: argparse.Namespace) -> int:
    """Recover workspace owner access directly from the host CLI."""
    import getpass
    import secrets

    from slate import db
    from slate.service import accounts
    from slate.service.errors import ServiceError

    new_password: str | None = None
    if args.generate_password:
        new_password = secrets.token_urlsafe(18)
    elif args.password_stdin:
        new_password = sys.stdin.readline().rstrip("\r\n")
    elif args.password:
        first = getpass.getpass("New owner password (min 10 chars): ")
        second = getpass.getpass("Confirm new owner password: ")
        if first != second:
            print("Passwords did not match.", file=sys.stderr)
            return 1
        new_password = first

    issue_token = bool(args.token or (new_password is None and not args.revoke_sessions))
    try:
        with db.SessionLocal() as session:
            result = accounts.reset_owner(
                session,
                handle=args.handle,
                new_password=new_password,
                issue_token=issue_token,
                revoke_sessions=bool(args.revoke_sessions),
            )
    except ServiceError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    owner = result["account"]
    print(f"Owner account recovered: {owner.handle} ({owner.display_name})")
    if args.generate_password and new_password:
        print(f"New password (shown once): {new_password}")
    elif new_password:
        print("Owner password updated.")
    if result["revoked_sessions"]:
        print(f"Revoked {result['revoked_sessions']} active browser session(s).")
    if result["token"]:
        print(f"24-hour admin recovery token (shown once): {result['token']}")
    return 0


def check_targets() -> int:
    """List enabled automation actions whose URL names a private address."""
    from urllib.parse import urlsplit

    from sqlalchemy import select

    from slate import db, outbound
    from slate.models import Automation
    from slate.settings import settings

    found = []
    with db.SessionLocal() as session:
        rules = (
            select(Automation).where(Automation.enabled.is_(True)).order_by(Automation.created_at)
        )
        for rule in session.scalars(rules):
            for action in rule.actions_json or []:
                url = action.get("url") if action.get("type") == "webhook" else None
                if url and outbound.is_private_host(urlsplit(url).hostname or ""):
                    found.append((rule.id, rule.name, url))
    if not found:
        print("No enabled automation points at a private address.")
        return 0
    state = "allowed" if settings.outbound_private_targets else "REFUSED"
    print(f"{len(found)} target(s) on a private address ({state} by this server's settings):")
    for rule_id, name, url in found:
        print(f"  automation {rule_id}  {name}: {url}")
    if not settings.outbound_private_targets:
        print(
            "These will not deliver. For receivers on this host or network, set "
            "SLATE_OUTBOUND_PRIVATE_TARGETS=true in .env; otherwise point them at a public https "
            "address or disable them."
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
