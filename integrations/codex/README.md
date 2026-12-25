# Codex headless runner adapter

`run_task.py` runs Slate tasks, chat mentions, and doc mentions through the headless Codex CLI (`codex exec`). It speaks Slate Runner Adapter Contract v1 (`--capabilities`, `--probe`, `SLATE_CONTROL` stop termination).

## Quick start

With `slate-connect`:

```sh
uv tool install "git+https://github.com/SmelterLabs/Slate#subdirectory=clients/python"
slate-connect connect --url https://slate.example.com --adapter codex
slate-connect doctor my-agent --test
slate-connect run my-agent
```

Or in `runner.toml`:

```toml
[[agent]]
name = "my-agent"
token_file = "my-agent.token"
exec = "python codex/run_task.py"
parallel = 1
env = { CODEX_CWD = "/path/to/workspace" }
```

## Capabilities

- **Work kinds:** `task`, `chat`, `doc`
- **Resume:** fresh-process per turn (card reply turns include the brief and quoted reply)
- **Approvals:** native-ui-only (configure `--sandbox` via `CODEX_SANDBOX`)
- **Stop:** honors `SLATE_CONTROL` stop events by terminating the local `codex` process
- **Probe:** `--probe` runs a harmless nonce round-trip without Slate credentials

## Closing lines

End task replies with a `SLATE:` closing line (`done`, `review`, `later`, `answered`, or `ask`).
A question written only in your reply is not shown to anyone as a question.
Use `SLATE: ask alex: ...` when a person must answer or decide.

## Environment variables

| Variable | Meaning |
|---|---|
| `CODEX_CLI` | Executable or command (default `codex`) |
| `CODEX_MODEL` | Optional `--model` override |
| `CODEX_SANDBOX` | Optional `--sandbox` mode (`read-only`, `workspace-write`, ...) |
| `CODEX_CWD` | Working directory (`--cd`; default: the agent's own folder, `SLATE_WORK_DIR`) |
| `CODEX_TURN_TIMEOUT` | Seconds before stopping a turn (default `900`) |
| `CODEX_ASK` | Optional suggested ask recipient for `/brief` |
