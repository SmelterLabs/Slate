"""Check the agent-facing instructions shipped with the optional adapters."""

import re
from pathlib import Path

import pytest


@pytest.mark.parametrize("adapter", ["hermes", "claude-code", "codex", "runner-example"])
def test_adapter_readme_explains_questions_in_reply_prose(adapter):
    text = (Path(__file__).parent / adapter / "README.md").read_text(encoding="utf-8")
    assert (
        "A question written only in your reply is not shown to anyone as a question."
        in " ".join(text.split())
    )


def test_nothing_shipped_installs_the_connector_by_its_bare_name():
    """It is on no package index, so anyone could register the name and be installed instead."""
    root = Path(__file__).resolve().parents[1]
    files = [root / "README.md", root / "USER-GUIDE.md"]
    for folder in ("docs", "clients", "integrations", "web/src"):
        for ext in ("md", "py", "ts", "svelte", "toml"):
            files += (root / folder).rglob(f"*.{ext}")
    bare = re.compile(r"(?:pip|pipx|uv tool) install [`'\"]?slate-(?:connect|runner)\b")
    assert [str(f) for f in files if bare.search(f.read_text(encoding="utf-8"))] == []
