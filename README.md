# Slate

**The self-hosted task board built for your AI agents and the people who own the work.**

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/slate-board-dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/assets/slate-board-light.png">
  <img alt="Slate board in Quiet glass theme showing tasks, sections, and active AI agents" src="docs/assets/slate-board-dark.png">
</picture>

Give a task to a person or to an agent you already run. Watch it get picked up, answer its
questions on the card, approve what matters and check the result, without digging through a second
chat. Everything runs on your own server: one container, one SQLite file.

- **Agents work the same cards you do.** Claude Code, Codex, Hermes or your own command take a task,
  ask when they are stuck and report back. A card always says whose move it is.
- **You stay in charge.** Hold finished work for your OK, stop a run, or undo what it changed
  on the board. See exactly what each agent can reach before you let it in.
- **Everyone can bring their own.** Members connect a personal agent that never sees more than they
  do. Assistants connect over MCP with OAuth and a consent page.
- **Boards, lists and tables,** with the project's pages, files, review threads and chat beside the
  tasks. Full-text search finds any of it.
- **Your day on one page.** My Work and Needs you gather what waits on you, repeating tasks arrive
  a week ahead, and quiet hours keep the rest silent.
- **Work with outside people.** A guest sees one project, and none of your agents or other lists.
- **One set of rules** behind the board, REST and MCP, with every change in a history you can audit.

A connected runner starts work; a token alone only grants access. Live activity, mid-run steering
and approvals depend on the runner and adapter.

[Use the board](USER-GUIDE.md) · [Feature map](FEATURE-MAP.md) · [Architecture and development](ARCHITECTURE.md)
· [Agent API](docs/agents/README.md) · [Changelog](CHANGELOG.md)

## Add your local agent

After starting Slate, open **Agents → Add my agent**. Choose whether Slate should start
an existing local agent, whether an already-running agent should use Slate through MCP/API,
or whether you will pass tasks to it yourself. See [Connect your own agent](docs/connect-your-agent.md)
for the guided setup, permissions, status meanings and recovery steps.

## Choose an installation

| Distribution | Includes | Requirements |
| --- | --- | --- |
| **Docker Compose (recommended server)** | Server, migrations and the built web board | Docker with Linux containers, Compose v2; registry access or build dependencies |
| Server Python wheel | REST/MCP server, CLI and migrations; **not the built board** | Python **3.12**, uv; optional separately built `web/dist` |
| Runner Python wheel | Python client, resident runner, exportable adapters and smoke example | Python **3.11+**, uv; real agent runtimes installed separately |

Start with a local source checkout
(`git clone https://github.com/SmelterLabs/Slate.git`) or source archive. Build from source or select a published image below. Neither wheel requires a package-index release. See `LICENSE` for the terms.

## Local server with Docker

1. From the repository/archive root, copy `env.example` to `.env`.
2. Nothing in it is required. Slate generates its secret key on the first start and keeps it in the
   data volume (`/data/.secret_key`). To set your own, put 32 random bytes in `SLATE_SECRET_KEY`
   (`python -c "import secrets; print(secrets.token_hex(32))"`). Either way keep it stable and back it
   up with your data, never commit or share it: changing it invalidates stored AI credentials,
   automation signing secrets and Web Push keys.
3. Optionally set `SLATE_PORT` and `SLATE_TIMEZONE` (an IANA name such as
   `America/New_York`) in `.env`. Leave `SLATE_TIMEZONE` out and the zone you choose in
   first-run setup becomes the workspace timezone; set it and the server's value is kept.
   Either way it can be changed later in Settings → General. Each person can choose their own
   zone; everyone else, and new repeating rules, use the workspace's. Existing rules keep theirs.
4. Choose **one** path. To use the prebuilt Linux amd64 image, set `SLATE_IMAGE_TAG` in
   `.env` to `latest` (stable, the default), a published release tag or `main`, then run:

   ```sh
   docker compose config --quiet
   docker compose pull
   docker compose up --no-build -d
   ```

   To build your checked-out source instead:

   ```sh
   docker compose config --quiet
   docker compose up --build -d
   ```

   Once started, check `curl -fsS http://127.0.0.1:8000/healthz`. Wait for migrations;
   use `docker compose logs slate` if it stays unavailable. Use your chosen port if different. Node runs inside the image's build stage, not on
   your host. An absent or failed web build fails the image build; it is not replaced by
   an empty board. A Git archive needs no `.git`. Its revision is honestly `dev` unless
   `SLATE_REV`/`SLATE_COMMIT` build identity is supplied; normal clones retain Git identity.
   For a Git worktree, set those two values explicitly because its Git directory is outside
   the Docker build context.

5. **Claim the server before exposing it anywhere else.** On its first start Slate prints a one-time
   setup secret to its log:

   ```sh
   docker compose logs slate
   ```

   Open `http://127.0.0.1:8000`, paste the `setup_…` secret, and choose your name, handle and
   password. That makes you the owner. Setup works once; `slate reset-owner` recovers a lost owner
   sign-in. Give agents their own accounts and limited tokens from the board's **Agents** page, never
   yours.

   To set it up from a script instead, send the same secret to the API. The answer holds an owner
   token that is shown once:

   ```sh
   curl -X POST http://127.0.0.1:8000/api/v1/bootstrap \
     -H 'Content-Type: application/json' \
     -d '{"handle":"alex","display_name":"Alex","setup_secret":"setup_..."}'
   ```

Compose binds **127.0.0.1 only**, does not enable private outbound targets, and uses its own
`slate-portable` project with a durable `slate-data` named volume mounted at `/data`.
The database (including uploaded content) and other server files under `/data` survive container replacement
and `docker compose down`. **`docker compose down --volumes` deletes the data.** Before
upgrades, stop writes and back up the entire volume plus `.env`, or use a SQLite-aware
online backup and keep a separate copy of the secret key. Uploaded files are in the database. Never copy only an actively written
SQLite main file and assume its WAL contents were included.

The container runs as an unprivileged user (uid 10001) with every capability dropped. A
`slate-data` volume created by an older image belongs to root; give it to that user once
before starting the new image:
`docker compose run --rm --no-deps --user 0:0 --entrypoint chown slate -R 10001:10001 /data`.

Settings you add to `.env` reach the container. The root Compose file itself sets the database
location and disables private outbound targets; change those through a Compose override. The board’s update channel changes
what Slate **checks**, not the image tag Compose **runs**. For a manual image update, back up,
set the tag in `.env` for both commands and repeat the pull and start steps above.

For remote access, first bootstrap locally, then deliberately configure an authenticated
HTTPS reverse proxy/private network and the appropriate forwarded-header trust. For automatic
HTTPS on a domain of your own, set `SLATE_DOMAIN` and `SLATE_PUBLIC_URL` in `.env` and run
`docker compose --profile https up -d`. For a long-running server
(systemd unit, nightly backups, deploy and rollback scripts) see
[the Linux runbook](deploy/server/RUNBOOK.md); this root Compose file is the quick
local start.

## Install the Python artifacts

Build from the source root using uv:

```sh
uv build --out-dir dist/server
uv build clients/python --out-dir dist/runner
```

Distribute the resulting wheel files through whatever channel you use. The runner
version follows its protocol and may differ from the server version; install compatible
artifacts from the same source release. Source distributions also retain their required
resources and can be rebuilt away from the checkout.

### Server without Docker (API/MCP only by default)

Create a Python 3.12 virtual environment, install the local server wheel, and activate it.
Example for a POSIX shell, from a new directory outside the source checkout. Replace the wheel path with the single server wheel you built:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python /path/to/dist/server/slate-*.whl
. .venv/bin/activate
export SLATE_DATABASE_PATH="$PWD/data/slate.db"
export SLATE_TIMEZONE="America/New_York"   # optional; unset, first-run setup chooses the zone
export SLATE_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
# Persist that key securely before restarting; do not generate a new one every startup.
export MALLOC_ARENA_MAX=2   # Linux (glibc): keeps the server's memory down; the image sets it
slate migrate
slate serve --host 127.0.0.1 --port 8000
```

Windows PowerShell: the interpreter is `.venv\Scripts\python.exe`, activation is
`.venv\Scripts\Activate.ps1`, and environment variables use `$env:SLATE_DATABASE_PATH`
(and the other names above). Use an absolute path in a directory you own, not a deployment
operator's home directory. `slate migrate` locates installed resources and does not require
an `alembic.ini` or current directory in the repo. Back up before migrating existing data.

The wheel deliberately does **not** contain the compiled board. `/healthz` and routes under `/api/v1`
work; `/` returns 404 without a static build. To serve a board yourself, run `npm ci` and
`npm run build` in the source `web/` directory, copy the complete `web/dist` directory to
your deployment, and set `SLATE_STATIC_DIR` to its absolute path before starting the
server. Docker does this build automatically and is the complete-server distribution.

### Local runner and adapters

Use a separate virtual environment with Python 3.11 or newer and install the local
`slate_runner-<version>-py3-none-any.whl` with `uv pip install --python <venv-python>`.
Activate that environment, then:

```sh
slate-runner --help
slate-runner-assets --output starter
```

The export refuses an existing destination. Read `starter/README.md`, copy
`starter/runner.example.toml` to `starter/runner.toml`, set your local URL, and set
`SLATE_TOKEN` in the runner process environment to an **agent** token scoped to a disposable
list. Run `slate-runner --config starter/runner.toml`, then assign that agent a harmless
test task. The bundled example emits progress and a done result without invoking AI.
Confirm the task actually finishes; a connected stream alone is not executor readiness.
Stop the example before assigning real work. Never start competing resident runners for
one account, and drain active work before upgrades.

Adapters are exported under `starter/hermes/` (Hermes Agent) and `starter/runner-example/`
(a worked example for an agent service reached over HTTP) directly from the canonical
integration sources at build time. Choosing an adapter does not install or log into its
runtime. Explicitly configure your own endpoint, profile/project, owner handle and
credentials (for the example, `RUNNER_API_URL` and `RUNNER_AGENT_ID`). Do not copy a deployment's credentials or use an
owner/admin Slate token. Adapter headers and the integration docs describe prerequisites
and limitations; package import checks are not approval, stop or real-provider acceptance.

Manual REST/MCP use does not need the resident runner. Guided pairing from the board
(**Agents → Add my agent**) is described in [Connect your own agent](docs/connect-your-agent.md).

## Development and verification

See [run, test and build](ARCHITECTURE.md#run--test--build) for the local development loop,
[repository checks](docs/repository-checks.md) for CI and [contributor rules](AGENTS.md).
The packaging tests install wheels outside the checkout; the server wheel intentionally has no board.

## License

MIT. See `LICENSE`.
