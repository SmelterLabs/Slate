from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

# Tests always run against an in-memory database; set before slate.settings is imported.
os.environ.setdefault("SLATE_DATABASE_PATH", ":memory:")
os.environ.setdefault("SLATE_SCHEDULER_ENABLED", "false")
os.environ.setdefault("SLATE_AUTOMATIONS_ENABLED", "false")
os.environ.setdefault("SLATE_PUSH_ENABLED", "false")
os.environ.setdefault("SLATE_UPDATE_CHECK_ENABLED", "false")
# One fixed sample zone with daylight saving, so date rules are tested across a clock change.
os.environ.setdefault("SLATE_TIMEZONE", "America/Chicago")
# Tests hammer the API far faster than any agent; the rate-limit tests turn limits back on.
os.environ.setdefault("SLATE_RATE_LIMIT_ENABLED", "false")
# A fixed test-only key (32 bytes, hex) for automation signing and Web Push.
os.environ.setdefault("SLATE_SECRET_KEY", "00" * 16 + "11" * 16)
# Receivers in tests are on example.com names behind a mock transport; private targets stay
# off (the default) so tests/test_security_regressions.py can check the refusal.
os.environ.setdefault("SLATE_PUSH_ENDPOINT_HOSTS", '["push.example.com"]')

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from measure import STARTS  # noqa: E402
from slate import dates, models  # noqa: E402, F401
from slate import db as slate_db  # noqa: E402
from slate.api import accounts as accounts_api  # noqa: E402
from slate.api import feeds as feeds_api  # noqa: E402
from slate.app import create_app  # noqa: E402
from slate.db import Base, SessionLocal, engine, make_engine  # noqa: E402
from slate.service import aiadd, doc_files, fanout, item_cache, updates  # noqa: E402
from slate.service.bus import bus  # noqa: E402

item_cache.VERIFY = True  # every cached GET /items is checked against a fresh build
doc_files.READ_SECONDS = STARTS  # a file's reader is a new process; its own test sets a limit


@pytest.fixture(autouse=True)
def fresh_schema():
    dates.reset_workspace_defaults()
    Base.metadata.create_all(engine)
    item_cache.cache.clear()
    fanout.recent.clear()  # the last test's events
    updates.clear_cache()
    aiadd.reset_rate_limits()
    accounts_api.bootstrap_attempts.clients.clear()
    feeds_api._reads.clients.clear()
    feeds_api._invalid_reads.clients.clear()
    bus.stopping = False  # a test that stopped a server does not stop the next one
    yield
    dates.reset_workspace_defaults()
    # lists.default_status_id <-> statuses.list_id is circular, so drop with FKs off.
    with engine.connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=OFF")
        Base.metadata.drop_all(conn)
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        conn.commit()


# What every name resolves to in tests (a public address, so the send-time target check
# passes; nothing ever connects to it: receivers are mock transports or local listeners).
PUBLIC_TEST_ADDRESS = "93.184.215.14"


@pytest.fixture(autouse=True)
def no_dns(monkeypatch):
    """Outbound senders resolve a target's name once (outbound._lookup); tests never
    ask a real resolver. An IP literal resolves to itself; a test that needs another answer
    patches `outbound._lookup` itself."""
    import ipaddress

    from slate import outbound

    def lookup(host: str) -> list[str]:
        try:
            return [str(ipaddress.ip_address(host))]
        except ValueError:
            return [PUBLIC_TEST_ADDRESS]

    monkeypatch.setattr(outbound, "_lookup", lookup)


ROOT = Path(__file__).resolve().parents[1]


def raw_write(sql, params: dict | None = None) -> None:  # noqa: ANN001
    """Write a row behind the service layer, as an older version or another process left it.
    `sql` is a string or a Core statement.

    It goes through the engine, not a session: every session write is checked by the change
    guard (slate.service.core), raw SQL included."""
    from sqlalchemy import text

    with engine.begin() as conn:
        conn.execute(text(sql) if isinstance(sql, str) else sql, params or {})


@pytest.fixture
def git_checkout() -> Path:
    """The repository root; skips the test where it is not a Git checkout (a source archive)."""
    found = shutil.which("git") and subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"], cwd=ROOT, capture_output=True, text=True
    )
    if not found or found.returncode != 0 or found.stdout.strip() != "true":
        pytest.skip("not a git checkout")
    return ROOT


def item_events(client, h, item_id, type_=None, field=None) -> list[dict]:
    """An item's events over REST, optionally only one type and field."""
    rows = client.get(f"{API}/items/{item_id}/events", headers=h).json()
    return [
        e
        for e in rows
        if (type_ is None or e["type"] == type_) and (field is None or e["field"] == field)
    ]


def workspace_events(client, h, type_) -> list[dict]:
    """The last 50 workspace events of one type over REST."""
    r = client.get(f"{API}/events", params={"type": type_, "limit": 50}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["events"]


def confirm_email(client, headers) -> None:
    """Confirm the caller's `email_to` with the code Slate mails to it."""
    from slate.models import Account
    from slate.service import email

    handle = client.get(f"{API}/me", headers=headers).json()["account"]["handle"]
    mailed: list[str] = []
    with SessionLocal() as session:
        account = session.query(Account).filter_by(handle=handle).one()
        assert email.confirmation(
            account, lambda _to, _subject, text, _html: mailed.append(text)
        ) is (None)
    code = next(word for word in mailed[0].split() if word.isdigit() and len(word) == 6)
    r = client.post(f"{API}/email/confirm", json={"code": code}, headers=headers)
    assert r.status_code == 200, r.text


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def file_database(tmp_path, monkeypatch):
    """Requests use a file database, as in production; yields its engine. For a test whose
    requests overlap: in memory they share one connection, so one request closing its session
    rolls back what another has not committed yet. Name it before `client`. The `db` fixture
    stays on the in-memory database."""
    file_engine = make_engine(f"sqlite+pysqlite:///{(tmp_path / 'slate.db').as_posix()}")
    Base.metadata.create_all(file_engine)
    factory = sessionmaker(bind=file_engine, expire_on_commit=False)
    monkeypatch.setattr(slate_db, "SessionLocal", factory)
    yield file_engine
    file_engine.dispose()


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app())


API = "/api/v1"


@pytest.fixture
def alex(client) -> dict[str, str]:
    """Auth headers for `alex`, the bootstrapped admin."""
    r = client.post(
        f"{API}/bootstrap", json={"handle": "alex", "display_name": "Alex", "seed_starter": False}
    )
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def make_account(client, alex):
    """make_account(handle, scopes) -> (account json, auth headers)."""

    def make(handle: str = "agent", scopes: tuple[str, ...] = ("write",), kind: str = "agent"):
        acct = client.post(
            f"{API}/accounts",
            json={"handle": handle, "display_name": handle.title(), "kind": kind},
            headers=alex,
        ).json()
        tok = client.post(
            f"{API}/accounts/{acct['id']}/tokens", json={"scopes": list(scopes)}, headers=alex
        ).json()
        return acct, {"Authorization": f"Bearer {tok['token']}"}

    return make


@pytest.fixture
def todo(client, alex) -> dict:
    """A `Personal` section with a `Todo` list (default statuses). Returns the list json."""
    section = client.post(
        f"{API}/sections", json={"name": "Personal", "audience": "personal"}, headers=alex
    ).json()
    r = client.post(
        f"{API}/lists", json={"section_id": section["id"], "name": "Todo"}, headers=alex
    )
    assert r.status_code == 201, r.text
    return r.json()
