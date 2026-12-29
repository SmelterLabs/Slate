"""Tests for the host-side updater helper (scripts/slate_updater.py)."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from measure import ARRIVES


def _load_updater():
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "slate_updater", root / "scripts" / "slate_updater.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_valid_ref_and_stage_parsing() -> None:
    mod = _load_updater()
    assert mod._valid_ref("main") == "main"
    assert mod._valid_ref("v0.2.0") == "v0.2.0"
    assert mod._valid_ref("--flag") is None
    assert mod._valid_ref("foo..bar") is None
    assert mod._valid_ref("main; rm -rf /") is None
    assert mod._valid_ref("") is None

    assert mod._stage_from_line("==> backing up the live database") == "backing_up"
    assert mod._stage_from_line("==> fetching origin") == "fetching"
    assert mod._stage_from_line("==> waiting up to 60 s for /healthz") == "verifying"
    assert mod._stage_from_line("==> done: Slate v0.2.0 is live") == "done"


def test_updater_http_auth_and_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_updater()
    monkeypatch.setattr(mod, "TOKEN", "test-secret-token")
    fake_deploy = tmp_path / "deploy.sh"
    fake_deploy.write_text("#!/usr/bin/env bash\necho '==> done: ok'\n", encoding="utf-8")

    class Handler(mod.UpdaterHandler):
        deploy_script = fake_deploy
        slate_home = tmp_path

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Missing auth -> 401
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/status", timeout=ARRIVES)
        assert exc_info.value.code == 401

        # Valid auth -> 200 idle
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/status",
            headers={"Authorization": "Bearer test-secret-token"},
        )
        with urllib.request.urlopen(req, timeout=ARRIVES) as resp:
            assert resp.status == 200
            data = json.loads(resp.read().decode("utf-8"))
            assert data["state"] == "idle"

        # Invalid ref -> 422
        bad = urllib.request.Request(
            f"http://127.0.0.1:{port}/update",
            data=json.dumps({"ref": "; bad"}).encode("utf-8"),
            headers={
                "Authorization": "Bearer test-secret-token",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as bad_exc:
            urllib.request.urlopen(bad, timeout=ARRIVES)
        assert bad_exc.value.code == 422
    finally:
        server.shutdown()
        server.server_close()
