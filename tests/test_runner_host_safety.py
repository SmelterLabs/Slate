"""What the runner and slate-connect start on the agent's own computer, with which variables, from
which folder, and who can read what they keep."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from measure import ARRIVES, HELD

CLIENTS = Path(__file__).parent.parent / "clients" / "python"
sys.path.insert(0, str(CLIENTS))

import slate_connect as connect  # noqa: E402
import slate_runner as runner_mod  # noqa: E402

WINDOWS = os.name == "nt"


def _runner(tmp_path, **kw):
    return runner_mod.Runner(
        "https://slate.example.com",
        "t",
        kw.pop("command", "x"),
        state_path=tmp_path / "state" / "a-state.json",
        log=kw.pop("log", lambda m: None),
        **kw,
    )


@pytest.mark.skipif(not WINDOWS, reason="only Windows looks in the current folder first")
def test_a_program_planted_in_the_project_never_runs(tmp_path, monkeypatch):
    """hostname.exe plays the planted program, whoami.exe the installed one."""
    system = Path(os.environ["SYSTEMROOT"]) / "System32"
    project, installed = tmp_path / "project", tmp_path / "bin"
    project.mkdir()
    installed.mkdir()
    shutil.copy(system / "hostname.exe", project / "slateprobe.exe")
    shutil.copy(system / "whoami.exe", installed / "slateprobe.exe")
    monkeypatch.setenv("PATH", str(installed) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv(runner_mod.NO_CURRENT_DIR, "")
    monkeypatch.delenv(runner_mod.NO_CURRENT_DIR)
    monkeypatch.chdir(project)

    def out(args, **kw):
        return subprocess.run(args, capture_output=True, text=True, **kw).stdout.strip()

    planted = out([str(system / "hostname.exe")])
    assert out("slateprobe", shell=True) == planted  # what Windows does by itself
    r = _runner(tmp_path, env=dict(os.environ), cwd=project)
    assert out("slateprobe", shell=True, env=r.env, cwd=r.cwd) != planted
    assert out(["slateprobe"]) != planted
    assert installed.samefile(Path(connect._find("slateprobe")).parent)


def test_a_bulk_close_runs_one_hook_at_a_time(tmp_path):
    logged = []
    r = _runner(tmp_path, log=logged.append)
    lock, seen, most = threading.Lock(), [], [0]
    running, go = [0], threading.Event()

    def hook(name, item_id, payload):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        go.wait(HELD)
        with lock:
            running[0] -= 1
            seen.append(item_id)

    r._call_hook = hook
    n = runner_mod.CLOSED_MAX + 50
    for i in range(n):
        event = {"item_id": f"card{i}", "type": "item.archived", "thread": {"ref": "s"}}
        r.on_message({"event": "closed", "data": event})
        r.on_message({"event": "closed", "data": event})  # said twice, told once
    go.set()
    deadline = time.monotonic() + ARRIVES
    while r._closing and time.monotonic() < deadline:
        time.sleep(0.01)
    assert most[0] == 1 and len(seen) == len(set(seen)) == runner_mod.CLOSED_MAX + 1
    assert seen[-1] == f"card{n - 1}" and any("skipped" in m for m in logged)
    r.on_message({"event": "closed", "data": {"item_id": "late", "thread": {"ref": "s"}}})
    while r._closing and time.monotonic() < deadline:
        time.sleep(0.01)
    assert seen[-1] == "late"


@pytest.mark.skipif(WINDOWS, reason="file modes")
def test_the_state_file_is_never_readable_by_others(tmp_path, monkeypatch):
    modes = []
    real = runner_mod.swap
    monkeypatch.setattr(
        runner_mod, "swap", lambda tmp, path: (modes.append(tmp.stat().st_mode), real(tmp, path))
    )
    old = os.umask(0)
    try:
        _runner(tmp_path).save_cursor("c1")
    finally:
        os.umask(old)
    assert [m & 0o777 for m in modes] == [0o600]
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o700


def test_a_left_over_temporary_file_does_not_stop_a_save(tmp_path):
    r = _runner(tmp_path)
    r.save_cursor("c1")
    (tmp_path / "state" / "a-state.tmp").write_text("half", encoding="utf-8")
    r.save_cursor("c2")
    assert r.cursor() == "c2"


def _config(tmp_path, extra=""):
    (tmp_path / "a.token").write_text("token-a", encoding="utf-8")
    (tmp_path / "runner.toml").write_text(
        'url = "https://slate.example.com"\n[[agent]]\nname = "my-agent"\n'
        f'token_file = "a.token"\nexec = "python go.py --key ${{SECRET_KEY}}"\n{extra}',
        encoding="utf-8",
    )
    return runner_mod.load_config(tmp_path / "runner.toml")[0]


def test_an_agent_has_a_folder_of_its_own_and_may_name_one(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "s3cret")
    agent = _config(tmp_path)
    own = Path(agent["env"]["SLATE_WORK_DIR"])
    assert own == tmp_path / "my-agent-work" and own.is_dir() and not list(own.iterdir())
    assert agent["cwd"] == tmp_path  # a script named relative to the config file still starts
    (tmp_path / "project").mkdir()
    assert _config(tmp_path, 'cwd = "project"\n')["cwd"] == tmp_path / "project"


def test_the_log_never_holds_the_filled_in_command(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SECRET_KEY", "s3cret")
    agent = _config(tmp_path)
    assert "s3cret" in agent["command"]
    monkeypatch.setattr(runner_mod.Runner, "forever", lambda self: None)
    stop = threading.Event()
    stop.set()
    runner_mod.serve([agent], stop)
    assert "s3cret" not in capsys.readouterr().err


# --- slate-connect ---------------------------------------------------------------------------


def _connection(tmp_path, monkeypatch, adapter="claude-code", **extra):
    directory = tmp_path / "connections" / "laptop"
    directory.mkdir(parents=True)
    project = tmp_path / "project"
    project.mkdir()
    config = {
        "url": "https://slate.example.com",
        "adapter": adapter,
        "cwd": str(project),
        "command": "x",
        "name": "laptop",
        **extra,
    }
    monkeypatch.setattr(connect, "_load", lambda d: (config, "t"))
    monkeypatch.setattr(connect, "_find", lambda p: None)
    return config, directory


@pytest.mark.parametrize(
    ("adapter", "its_own"),
    [("claude-code", "ANTHROPIC_API_KEY"), ("codex", "OPENAI_API_KEY"), ("custom", None)],
)
def test_an_agent_command_does_not_get_the_whole_shell(tmp_path, monkeypatch, adapter, its_own):
    for name in ("AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "v")
    config, directory = _connection(tmp_path, monkeypatch, adapter, pass_env=["GITHUB_TOKEN"])
    env = connect._environment(config, directory)
    assert "PATH" in {k.upper() for k in env} and "AWS_SECRET_ACCESS_KEY" not in env
    assert env["GITHUB_TOKEN"] == "v"
    keys = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"} & set(env)
    assert keys == ({its_own} if its_own else set())


@pytest.mark.parametrize("platform", ["linux", "macos", "windows"])
def test_the_service_starts_nothing_from_the_project_folder(tmp_path, monkeypatch, platform):
    config, directory = _connection(tmp_path, monkeypatch, pass_env=["GITHUB_TOKEN"])
    monkeypatch.setenv("GITHUB_TOKEN", "s3cret")
    spec = connect.service_spec(directory, root=directory.parent, platform=platform)
    assert "-P" in spec["content"] and config["cwd"] not in spec["content"]
    assert str(directory) in spec["content"]
    assert spec["secret_env_names"] == ["GITHUB_TOKEN"] and "s3cret" not in json.dumps(spec)
    if platform == "windows":
        assert Path(spec["commands"][0][0]).name == "schtasks.exe"
        assert "System32" in spec["commands"][0][0]


def test_pass_env_takes_a_variable_name_only(tmp_path):
    for bad in ("A=B", "SLATE_TOKEN", "slate_url"):
        with pytest.raises(connect.SetupError, match="--pass-env"):
            connect.connect_local(
                client=None,
                url="https://slate.example.com",
                code="c",
                root=tmp_path / "r",
                name="laptop",
                adapter="codex",
                command=None,
                cwd=tmp_path,
                device_name="d",
                profile=None,
                endpoint=None,
                runtime_key_env=None,
                pass_env=[bad],
            )
