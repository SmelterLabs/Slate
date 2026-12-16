"""`slate` command line: serve, migrate, generate agent docs and inspect automation targets."""

from __future__ import annotations

import argparse
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="slate")
    sub = parser.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve", help="run the API server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)

    sub.add_parser("migrate", help="apply database migrations")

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

        uvicorn.run("slate.app:app", host=args.host, port=args.port)
        return 0
    if args.cmd == "migrate":
        from pathlib import Path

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
    if args.cmd == "docs":
        from slate import docgen

        return docgen.main(check=args.check)
    if args.cmd == "check-targets":
        return check_targets()
    if args.cmd == "reset-owner":
        return reset_owner_cmd(args)
    return 1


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
