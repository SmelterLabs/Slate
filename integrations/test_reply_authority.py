"""Every bundled adapter passes a reply Slate marks `authorizes` on as the person's own words, and
quotes the same words from anyone else."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

HERE = Path(__file__).parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"authority_{name.replace('-', '_')}", HERE / name / "run_task.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _framed(name: str, reply: dict) -> str:
    module = _load(name)
    if name == "runner-example":
        return module.turn_text({"reply": reply})
    return module.quoted(reply)


@pytest.mark.parametrize("name", ["hermes", "claude-code", "codex", "runner-example"])
def test_a_reply_that_authorizes_is_not_quoted_as_information(name):
    reply = {"id": "c1", "body_md": "Yes, send it", "author_handle": "alex"}
    said = _framed(name, {**reply, "author_kind": "person", "authorizes": True})
    assert "\nYes, send it" in said and "is approved" in said and "again" in said
    assert "information" not in said
    for other in ({"author_kind": "agent"}, {"author_kind": "guest", "authorizes": False}):
        said = _framed(name, {**reply, **other})
        assert "> Yes, send it" in said and "information" in said and "is approved" not in said
