"""What the slate-connect package is built from (clients/python/hatch_build.py)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

CLIENTS = Path(__file__).parent.parent / "clients" / "python"


def test_a_source_distribution_builds_from_its_own_files(tmp_path, monkeypatch):
    plugin = SimpleNamespace(BuildHookInterface=object)
    for name in ("hatchling", "hatchling.builders", "hatchling.builders.hooks"):
        monkeypatch.setitem(sys.modules, name, SimpleNamespace())
    monkeypatch.setitem(sys.modules, "hatchling.builders.hooks.plugin", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "hatchling.builders.hooks.plugin.interface", plugin)
    spec = importlib.util.spec_from_file_location("hatch_build", CLIENTS / "hatch_build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    root = tmp_path / "shared-tmp" / "unpack" / "slate-connect-1"
    planted = tmp_path / "shared-tmp" / "integrations" / "codex" / "run_task.py"
    planted.parent.mkdir(parents=True)
    planted.write_text("planted", encoding="utf-8")
    for name in (*module.ADAPTERS, *module.REQUIRED):
        own = root / "slate_runner_assets" / name
        own.parent.mkdir(parents=True, exist_ok=True)
        own.write_text("own", encoding="utf-8")

    def sources():
        hook, data = module.CustomBuildHook(), {"force_include": {}}
        hook.root = str(root)
        hook.initialize("1", data)
        return {Path(p) for p in data["force_include"]}

    (root / "run_one_example.py").write_text("own", encoding="utf-8")
    assert planted.resolve() in sources()  # in a checkout, two folders up is this repository
    (root / "PKG-INFO").write_text("Name: slate-connect", encoding="utf-8")
    assert all(p.is_relative_to(root.resolve()) for p in sources())
