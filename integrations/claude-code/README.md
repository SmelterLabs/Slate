# Claude Code headless runner adapter

`run_task.py` runs Slate tasks, chat mentions, and doc mentions through the headless Claude Code CLI (`claude -p --output-format json`). It speaks Slate Runner Adapter Contract v1 (`--capabilities`, `--probe`, `SLATE_CONTROL` stop termination) and keeps your Claude Code session per card using `--resume`.

## Quick start

With `slate-connect`:

```sh
uv tool install "git+https://github.com/SmelterLabs/Slate#subdirectory=clients/python"
slate-connect connect --url https://slate.example.com --adapter claude-code
slate-connect doctor my-agent --test
slate-connect run my-agent
```

Or in `runner.toml`:

```toml
[[agent]]
name = "my-agent"
token_file = "my-agent.token"
exec = "python claude-code/run_task.py"
parallel = 1
env = { CLAUDE_CWD = "/path/to/workspace" }
```

## Capabilities

- **Work kinds:** `task`, `chat`, `doc`
- **Resume:** per-card session via `--resume`
- **Approvals:** native-ui-only (configure `--permission-mode` via `CLAUDE_PERMISSION_MODE` if appropriate for your workspace)
- **Stop:** honors `SLATE_CONTROL` stop events by terminating the local `claude` process
- **Probe:** `--probe` runs a harmless nonce round-trip without Slate credentials

## Closing lines

End task replies with a `SLATE:` closing line (`done`, `review`, `later`, `answered`, or `ask`).
A question written only in your reply is not shown to anyone as a question.
Use `SLATE: ask alex: ...` when a person must answer or decide.

## Environment variables

| Variable | Meaning |
|---|---|
| `CLAUDE_CLI` | Executable or command (default `claude`) |
| `CLAUDE_MODEL` | Optional `--model` override |
| `CLAUDE_PERMISSION_MODE` | Optional `--permission-mode` value |
| `CLAUDE_MAX_TURNS` | Optional `--max-turns` limit |
| `CLAUDE_CWD` | Working directory for the Claude Code process (default: the agent's own folder, `SLATE_WORK_DIR`) |
| `CLAUDE_TURN_TIMEOUT` | Seconds before stopping a turn (default `900`) |
| `CLAUDE_ASK` | Optional suggested ask recipient for `/brief` |
