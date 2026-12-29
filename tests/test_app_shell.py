"""The application shell: the lifespan, which engines it starts, the API docs page and the
public health summary."""

from __future__ import annotations

import asyncio
import gc
import inspect
import json
import os
import re
import subprocess
import sys
import threading
import weakref

import anyio
from fastapi.testclient import TestClient

from measure import ARRIVES, STARTS, until
from slate import app as app_module
from slate import engine, mailer
from slate.app import create_app
from slate.settings import settings


def test_lifespan_is_the_context_manager_and_warm_up_is_a_plain_function():
    assert not hasattr(app_module._warm_items, "__wrapped__")
    assert app_module._warm_items() is None  # a thread target that runs and returns
    assert hasattr(app_module.lifespan, "__wrapped__")
    assert inspect.isasyncgenfunction(app_module.lifespan.__wrapped__)


def test_email_runs_on_smtp_settings_alone(monkeypatch):
    """Push off must not switch email off, and Health must name the real reason."""
    from slate import monitor

    started: list[str] = []
    monkeypatch.setattr(settings, "push_enabled", False)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_from", "slate@example.com")

    async def track_email(name, step, *, poll_seconds, start=None):
        if name == "email":
            started.append(name)

    monkeypatch.setattr(engine, "run", track_email)
    assert mailer.enabled()
    with TestClient(create_app()):
        pass
    assert started == ["email"]

    monkeypatch.setattr(settings, "smtp_host", "")
    with TestClient(create_app()):
        reason = monitor.task_states()["email"]["detail"]
    assert "SLATE_SMTP_HOST" in reason and "PUSH" not in reason


def test_api_docs_page_pins_its_script_and_sets_a_policy(client):
    r = client.get("/docs")
    assert r.status_code == 200
    html = r.text
    scripts = re.findall(r"<script[^>]*src=\"([^\"]+)\"[^>]*>", html)
    assert scripts and all("@5." in s and s.count(".") >= 3 for s in scripts), scripts
    for tag in re.findall(r"<(?:script|link)[^>]*(?:src|href)=\"https://[^>]*>", html):
        if "favicon" in tag:
            continue
        assert 'integrity="sha384-' in tag and 'crossorigin="anonymous"' in tag, tag
    csp = r.headers["content-security-policy"]
    assert "script-src" in csp and "'unsafe-inline'" not in csp.split("script-src")[1].split(";")[0]
    assert "frame-ancestors 'none'" in csp and "connect-src 'self'" in csp
    assert client.get("/redoc").status_code == 404
    assert client.get("/openapi.json").status_code == 200


def test_public_health_summary_is_cached_briefly(client, monkeypatch):
    from slate.service import health

    calls = {"n": 0}
    real = health.summary

    def counted(session):
        calls["n"] += 1
        return real(session)

    monkeypatch.setattr(health, "summary", counted)
    for _ in range(5):
        assert client.get("/health").status_code in (200, 503)
    assert calls["n"] == 1


def test_an_app_nobody_uses_is_freed():
    """The suite builds an app per test. Kept ones slowed garbage collection until a pause ran
    past the time limits of whichever test it hit (a route function that captured its app)."""
    built = weakref.ref(create_app())
    gc.collect()
    assert built() is None


SERVE_AND_COUNT = """
import gc, json, time
from fastapi.testclient import TestClient
from slate import app, models
from slate.db import Base, engine

Base.metadata.create_all(engine)
app.FREEZE_AGAIN = (0.5,)
with TestClient(app.app) as client:
    at_start = gc.get_freeze_count()
    client.get("/healthz")
    deadline = time.monotonic() + 60
    while gc.get_freeze_count() <= at_start and time.monotonic() < deadline:
        time.sleep(0.05)
    again = gc.get_freeze_count()
    gc.collect()
    print(json.dumps([at_start, again, len(gc.get_objects())]))
"""


def test_a_server_keeps_its_own_objects_out_of_full_collections(tmp_path):
    """A full collection stops every request while it walks each object it knows, and the server's
    own (routes, models, compiled statements) are there for good. A process of its own: a freeze
    cannot be taken back for part of the heap."""
    env = os.environ | {"SLATE_DATABASE_PATH": str(tmp_path / "slate.db")}
    run = subprocess.run(
        [sys.executable, "-c", SERVE_AND_COUNT],
        env=env,
        capture_output=True,
        text=True,
        timeout=STARTS,
    )
    assert run.returncode == 0, run.stderr
    at_start, again, walked = json.loads(run.stdout.splitlines()[-1])
    assert at_start > 100_000  # frozen before the first request
    assert again > at_start  # and what the first requests added
    assert walked < at_start / 10


def test_a_test_run_freezes_nothing():
    """A frozen app would never be freed, and the suite builds one per test."""
    before = gc.get_freeze_count()
    with TestClient(create_app()):
        pass
    assert gc.get_freeze_count() == before


class _Heap:
    """Stands in for `gc`: what the server asked of it."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def collect(self) -> None:
        self.asked.append("collect")

    def freeze(self) -> None:
        self.asked.append("freeze")


def test_the_later_freeze_waits_for_running_requests(monkeypatch):
    heap = _Heap()
    monkeypatch.setattr(app_module, "gc", heap)
    monkeypatch.setattr(app_module, "FREEZE_AGAIN", (0,))
    monkeypatch.setattr(app_module, "QUIET_WITHIN", STARTS)

    async def scenario():
        started, finish = threading.Event(), threading.Event()

        def request():
            started.set()
            finish.wait(ARRIVES)

        running = asyncio.create_task(anyio.to_thread.run_sync(request))
        await until(started.is_set, "the request")
        task = asyncio.create_task(app_module._freeze_again())
        for _ in range(20):
            await asyncio.sleep(0.01)
        assert heap.asked == []
        finish.set()
        await running
        await asyncio.wait_for(task, ARRIVES)

    asyncio.run(scenario())
    assert heap.asked == ["collect", "freeze"]


def test_a_server_that_is_never_quiet_freezes_anyway(monkeypatch):
    heap = _Heap()
    monkeypatch.setattr(app_module, "gc", heap)
    monkeypatch.setattr(app_module, "FREEZE_AGAIN", (0, 0))
    monkeypatch.setattr(app_module, "QUIET_WITHIN", 0.05)

    async def scenario():
        finish = threading.Event()
        running = asyncio.create_task(anyio.to_thread.run_sync(finish.wait, ARRIVES))
        await until(
            lambda: anyio.to_thread.current_default_thread_limiter().borrowed_tokens, "the request"
        )
        await asyncio.wait_for(app_module._freeze_again(), ARRIVES)
        finish.set()
        await running

    asyncio.run(scenario())
    assert heap.asked == ["collect", "freeze"] * 2
