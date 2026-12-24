"""The board's tests read the server's real payloads. `web/src/lib/server-payloads.json` holds
what the API answered here, with ids replaced by names; when a field is renamed or added, this
fails until the file is written again, and then the board's tests meet the new shape."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from conftest import API
from conftest import workspace_events as _events
from test_byo_personal_agents import _pair_and_exchange, _reset_conn_attempts  # noqa: F401
from test_chat_wake import _agent, _post

PAYLOADS = Path(__file__).resolve().parents[1] / "web" / "src" / "lib" / "server-payloads.json"
AT = "2026-11-04T15:00:00Z"


def _named(value: Any, names: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {
            k: AT if k in ("at", "since") else _named(v, names)
            for k, v in value.items()
            if k not in ("id", "session_ref")
        }
    if isinstance(value, list):
        return [_named(v, names) for v in value]
    return names.get(value, value) if isinstance(value, str) else value


def _ok(r):
    assert r.status_code < 300, r.text
    return r.json()


def test_the_board_is_tested_on_what_the_server_sends(client, alex, todo):
    limited, _ = _agent(client, alex, "my-agent")  # paired, for tasks alone
    _pair_and_exchange(client, alex, limited["id"], [todo["id"]], ["tasks"])
    free, _ = _agent(client, alex, "other-agent")  # no pairing: its own runner takes it
    key = f"list:{todo['id']}"
    message = _post(client, alex, key, "@my-agent and @other-agent, any news?")
    page = _ok(
        client.post(
            f"{API}/docs",
            json={"title": "Plan", "list_id": todo["id"], "body_md": "First draft"},
            headers=alex,
        )
    )
    comment = _ok(
        client.post(
            f"{API}/docs/{page['id']}/comments",
            json={"body_md": "@my-agent and @other-agent, read this"},
            headers=alex,
        )
    )
    me = _ok(client.get(f"{API}/me", headers=alex))["account"]["id"]
    names = {
        limited["id"]: "MY_AGENT",
        free["id"]: "OTHER_AGENT",
        me: "ALEX",
        message["id"]: "MESSAGE",
        page["id"]: "PAGE",
        comment["id"]: "THREAD",
        todo["id"]: "LIST",
        key: "list:LIST",
    }
    (chat_event,) = _events(client, alex, "message.mentioned_agent")
    (doc_event,) = _events(client, alex, "doc.mentioned_agent")
    checks = _ok(client.get(f"{API}/health", headers=alex))["checks"]
    sent = {
        "message.mentioned_agent": chat_event,
        "doc.mentioned_agent": doc_event,
        "GET /docs/{id} agent_turns": _ok(client.get(f"{API}/docs/{page['id']}", headers=alex))[
            "agent_turns"
        ],
        "GET /health viewer checks": [
            c for c in checks if c["key"] in ("push_failed_24h", "push_removed_7d")
        ]
        + [c for c in checks if c["key"] == "questions_open_24h"],
    }
    text = json.dumps(_named(sent, names), indent=2, sort_keys=True) + "\n"
    held = PAYLOADS.read_text(encoding="utf-8") if PAYLOADS.exists() else ""
    assert held == text, f"write this to {PAYLOADS.name}:\n{text}"
