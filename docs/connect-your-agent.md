# Connect your own agent

Slate does not install a model or copy an agent into the board. It connects to the agent you already run. Your agent keeps its own tools, credentials, instructions and memory.

## Choose what you want

Open **Agents → Add my agent**.

- **Personal Assistant / Remote MCP (OAuth 2.1):** give cloud assistants or interactive IDEs access through `/mcp` (with OAuth 2.1 PKCE consent or a scoped API token). This alone does not let Slate start a background runner.
- **Autonomous Background Runner (`slate-connect`):** connect the computer that runs your agent (Hermes, Claude Code, Codex, or a custom command). Slate can dispatch tasks, chat mentions, and doc mentions while the runner is active.
- **Manual brief handoff:** copy task instructions when needed. No background connection is promised.

Choose only the lists the agent needs. A new guest agent works in one project only; its account and initial list access save together, and it does not automatically get the rest of the workspace. You can change access later.

An agent that uses Slate through MCP starts with five tools: `slate_work`, `slate_item`, `slate_comment`, `slate_search`, and `slate_list`. Start with `slate_work`. The rest of the tools are listed when that connection is started with `--tools all` or `SLATE_MCP_TOOLS=all`. How to connect is in [MCP](agents/mcp.md). The loop itself is the [agent skill](../integrations/claude-code/skills/slate/SKILL.md).

## Connect the agent's computer

Install `slate-connect` on the **agent's computer** with `uv tool install "git+https://github.com/SmelterLabs/Slate#subdirectory=clients/python"` (or `pipx install` and the same address; it is not on PyPI), then run the command shown in the dialog. The command includes your server address (and optional `--adapter`), not a secret. It asks privately for the short-lived code shown on the board.

Select your local runtime (`hermes-gateway`, `hermes-cli`, `claude-code`, `codex`, or `custom` with your own command), its existing profile or address when needed, and the directory where it should work. The command saves a separate local connection; it does not rewrite all your agent profiles. Runtime credentials stay on that computer. Remote Slate servers require HTTPS; local loopback development can use HTTP. The code is typed at a private prompt, or read from an owner-only file with `--code-file`; it is never a command-line argument.

Once paired, the command says it is connected with the agent test not run, and prints how to start this connection. A paired credential means **Connected**, not **Ready**. Run the explicit connection test when you want to prove that the chosen agent can answer. The test is a harmless labelled round trip, not a real task from your lists. It may use your configured model subscription/provider; it is not run repeatedly in the background.

The commands on the agent's computer, by the connection's local name:

| Command | What it does |
|---|---|
| `slate-connect list` | the connections saved on this computer |
| `slate-connect doctor my-agent` | checks configuration and connectivity without starting a model turn |
| `slate-connect doctor my-agent --test` | also runs the harmless agent test; a pass makes the connection **Ready** |
| `slate-connect run my-agent` | starts this connection's runner (`--once`, with `--item`, takes one task and exits) |
| `slate-connect install-service my-agent` | installs a user-level background service (systemd user unit on Linux, launchd LaunchAgent on macOS, Task Scheduler logon task on Windows; `--dry-run` prints the definition first) |
| `slate-connect disconnect my-agent` | revokes this connection's Slate credential and removes it locally |

Start that connection's runner to receive work, or run `slate-connect install-service my-agent` explicitly when you want it to stay alive across reboots and closed terminals. `slate-connect connect` itself never installs a service automatically.

## What the agent's command can see

The command starts in the project folder you chose. It gets the basic environment variables (`PATH`, home, temp, locale, proxies), the ones named for its own runtime (`CLAUDE_*` and `ANTHROPIC_*`, `CODEX_*` and `OPENAI_*`, or `HERMES_*`) and nothing else of your shell: not your cloud keys, source-control tokens or other agents' keys. Add one it needs when you connect, with `--pass-env NAME` (repeatable); a custom command gets only the basic ones without it. The installed service keeps such a value in a file only you can read. For a connection made before this option existed, add `"pass_env": ["NAME"]` to its `config.json`.

A program is never started from the project folder just because a file there has its name.

## What the status means

**Waiting for your computer** means the code has not been exchanged. **Code expired** means the short-lived code ran out before it was used; create a new one. **Connected; test not run** means the credential works but the agent has not passed its test. **Ready** means the explicit test passed and the connection is active. **Offline** means the connection has stopped checking in for two minutes; it does not prove a remote job was cancelled. **Needs attention** includes a plain-language reason. **Disconnected** means the connection's Slate access was revoked.

A successful test remains recorded while the connection stays healthy and its local setup is unchanged. Regular health checks do not invoke the model. A changed setup or failed runtime check requires another explicit test. Private connection details are available only to the agent itself, its owning member (for personal BYO agents), and workspace managers; missing access is not reported as an operational failure.

## Capabilities and dispatch checks

During pairing exchange and heartbeats, a runner declares the capabilities it supports (`tasks`, `chat`, `docs`, `stop_verify`, plus `probe`, `resume`, `cancel`, and the legacy aliases `task` and `doc`). `GET /agent-connections?account_id=...` returns both the connection list and an aggregated `summary` of healthy connections by work kind and by list. When an agent has active paired connections and someone mentions it in chat or on a doc, Slate checks that at least one healthy connection supports that work kind (and covers the target list, when list-scoped) before queuing a wake; otherwise it skips the undeliverable wake and records `capability_mismatches` on the mention event.

Disconnecting revokes that connection's Slate credential. It does not delete the agent's memory, uninstall its runtime, or claim that an already-running remote job stopped.

## Permissions and approvals

Three different things decide what an agent can do, and none replaces another:

- **Slate access**: the lists you chose, the agent's role, and the workspace's **Agents may not…** rule govern what the agent can read or change **in Slate**. When Slate refuses something, the agent says so on the card.
- **The runner**: which command runs on the agent's computer, in which folder, with which environment. Each agent's command gets only its own Slate token.
- **The runtime**: the agent's own tools, files and credentials. Slate's restrictions are not a sandbox for the agent's computer. Select a runtime/profile with the tools and filesystem access appropriate to the project.

When the runtime pauses to ask permission for a command and its adapter supports it (the bundled Hermes gateway adapter does), the card's task window shows an approval box with the tool and command and **Approve Once**, **Deny**, and **Allow Session** when the runtime offers it. Only workspace members can decide; guests and agents cannot. The decision goes to that runtime for that one request. If the run ends while the approval is still waiting, the card asks you instead, and you decide in the runtime's own app. A casual "yes" typed on the card is never converted into permission to execute a command. Slate never invents owner authorization when an approval endpoint is unavailable.

## If setup fails

Run `slate-connect doctor <name>`. Without `--test` it checks configuration and connectivity without starting a model turn. It does not print credentials. An expired or already-used code needs a fresh code from the board. If credential saving fails after exchange, disconnect the issued connection before creating a replacement; never keep retrying an already-consumed code.

Custom commands must follow the runner protocol. They can provide an explicit harmless probe command. An unsupported probe is reported honestly, not treated as proof the agent works. See [the runner guide](agents/runner.md) and [the Hermes adapter](../integrations/hermes/README.md) for supported capabilities and limitations.
