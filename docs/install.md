# Install and run Slate

Every way to run Slate, in detail. For a first install, follow
[Install and first steps](../README.md#install-and-first-steps) in the README; come here for the
settings, data, updates and the ways that do not use Docker.

## Choose an installation

| Distribution | Includes | Requirements |
| --- | --- | --- |
| **Docker Compose (recommended server)** | Server, migrations and the built web board | Docker with Linux containers, Compose v2; registry access or build dependencies |
| Linux host service | The same container under systemd, with nightly backups, deploy and rollback scripts | See [the Linux runbook](../deploy/server/RUNBOOK.md) |
| Server Python wheel | REST/MCP server, CLI and migrations; **not the built board** | Python **3.12**, uv; optional separately built `web/dist` |
| Runner Python wheel | Python client, resident runner, exportable adapters and smoke example | Python **3.11+**, uv; real agent runtimes installed separately |

Start with a local source checkout (`git clone https://github.com/SmelterLabs/Slate.git`) or a source
archive. Build from source or select a published image below. Neither wheel is on a package index.

## Docker Compose in detail

Run every command from the repository or archive root. `docker compose config --quiet` checks the
file and your settings without starting anything.

### Settings

No setting is required. To change one, copy `env.example` to `.env`; what you add there reaches the
container. Never commit or share `.env`.

- **`SLATE_PORT`**: the port on this computer (default 8000).
- **`SLATE_IMAGE_TAG`**: which published image to run: `latest` (the newest stable release, the
  default), a release tag such as `v0.4.0`, or `main`. The images are Linux amd64.
- **`SLATE_TIMEZONE`**: an IANA name such as `America/New_York`. Leave it out and the zone you choose in
  first-run setup becomes the workspace timezone; set it and the server's value is kept. Either way it
  can be changed later in Settings → General. Each person can choose their own zone; everyone else,
  and new repeating rules, use the workspace's. Existing rules keep theirs.
- **`SLATE_SECRET_KEY`**: Slate generates its secret key on the first start and keeps it in the data
  volume (`/data/.secret_key`). To set your own, put 32 random bytes here
  (`python -c "import secrets; print(secrets.token_hex(32))"`). Either way keep it stable and back it
  up with your data, never commit or share it: changing it invalidates stored AI credentials,
  automation signing secrets and Web Push keys.

The root Compose file itself sets the database location and disables private outbound targets; change
those through a Compose override. Every server setting is listed in
[`deploy/server/env.example`](../deploy/server/env.example).

### Run a published image

```sh
docker compose config --quiet
docker compose pull
docker compose up --no-build -d
```

### Build the image from source

```sh
docker compose config --quiet
docker compose up --build -d
```

Node runs inside the image's build stage, not on your host. An absent or failed web build fails the
image build; it is not replaced by an empty board.

**Build identity.** Normal clones retain their Git identity. A Git archive needs no `.git`: its revision
is honestly `dev` unless `SLATE_REV`/`SLATE_COMMIT` is supplied. For a Git worktree, set those two values
explicitly, because its Git directory is outside the Docker build context.

### Check that it runs

```sh
curl -fsS http://127.0.0.1:8000/healthz
```

Use your chosen port if different. The first seconds go to migrations, so wait and ask again; if it stays
unavailable, read `docker compose logs slate`.

### Claim the server

**Claim the server before exposing it anywhere else.** Until someone does, each start prints a new
setup secret to the log (`docker compose logs slate`), and only the last one works. Open the board, paste
the `setup_…` secret, and choose your name, handle and password. Setup works once;
`docker compose exec slate slate reset-owner --password` recovers a lost owner sign-in. Give agents their
own accounts and limited tokens from the board's **Agents** page, never yours.

To set it up from a script instead, send the same secret to the API. The answer holds an owner token
that is shown once:

```sh
curl -X POST http://127.0.0.1:8000/api/v1/bootstrap \
  -H 'Content-Type: application/json' \
  -d '{"handle":"alex","display_name":"Alex","setup_secret":"setup_..."}'
```

### Data and backups

Compose binds **127.0.0.1 only**, does not enable private outbound targets, and uses its own
`slate-portable` project with a durable `slate-data` named volume mounted at `/data`. The database
(including uploaded content) and other server files under `/data` survive container replacement and
`docker compose down`. **`docker compose down --volumes` deletes the data.**

Before upgrades, stop writes and back up the entire volume plus `.env`, or use a SQLite-aware online
backup and keep a separate copy of the secret key. Uploaded files are in the database. Never copy only
an actively written SQLite main file and assume its WAL contents were included.

`slate backup` takes such an online backup, and checks it, while Slate runs. It writes to
`/data/backups` in the same volume, so copy the file out:

```sh
docker compose exec slate slate backup
docker compose cp slate:/data/backups ./slate-backups
docker compose cp slate:/data/.secret_key ./slate-backups/secret_key
```

The last line is for a key Slate generated; one you set yourself is in `.env`.

### Volume ownership

The container runs as an unprivileged user (uid 10001) with every capability dropped. A `slate-data`
volume created by an older image belongs to root; give it to that user once before starting the new
image. The command adds back, for that one run, the two capabilities it needs to change owners:

```sh
docker compose run --rm --no-deps --user 0:0 --cap-add CHOWN --cap-add DAC_OVERRIDE --entrypoint chown slate -R 10001:10001 /data
```

### Update

The board's update channel changes what Slate **checks**, not the image tag Compose **runs**. For a manual
image update, back up, set the tag in `.env` for both commands, and repeat the pull and start steps
[above](#run-a-published-image). Take the new `compose.yaml` too, and read the release notes. Going back
to an older version means restoring the backup made before the update.

### Remote access

First claim the server locally, then deliberately configure an authenticated HTTPS reverse proxy or
private network and the appropriate forwarded-header trust. For automatic HTTPS on a domain of your own,
set `SLATE_DOMAIN` and `SLATE_PUBLIC_URL` in `.env` (`SLATE_PUBLIC_URL` also anchors OIDC callbacks,
OAuth discovery metadata, ICS feed URLs, and MCP `WWW-Authenticate` metadata against `Host` spoofing;
if setting `SLATE_BOOTSTRAP_SECRET` explicitly before claiming the server, use at least 24
characters, and remove it from `.env` once the server is claimed) and run:

```sh
docker compose --profile https up -d
```

For a long-running server (systemd unit, nightly backups, deploy and rollback scripts) see
[the Linux runbook](../deploy/server/RUNBOOK.md); the root Compose file is the quick local start.

## Install the Python artifacts

Build from the source root using uv:

```sh
uv build --out-dir dist/server
uv build clients/python --out-dir dist/runner
```

Distribute the resulting wheel files through whatever channel you use. The runner version follows its
protocol and may differ from the server version; install compatible artifacts from the same source
release. Source distributions also retain their required resources and can be rebuilt away from the
checkout. The packaging tests install both wheels outside the checkout.

### Server without Docker (API/MCP only by default)

Create a Python 3.12 virtual environment, install the local server wheel, and activate it. Example for a
POSIX shell, from a new directory outside the source checkout. Replace the wheel path with the single
server wheel you built:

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
`.venv\Scripts\Activate.ps1`, and environment variables use `$env:SLATE_DATABASE_PATH` (and the other
names above). Use an absolute path in a directory you own, not a deployment operator's home directory.
`slate migrate` locates installed resources and does not require an `alembic.ini` or current directory
in the repo. Back up before migrating existing data.

The wheel deliberately does **not** contain the compiled board. `/healthz` and routes under `/api/v1` work;
`/` returns 404 without a static build. To serve a board yourself, run `npm ci` and `npm run build` in the
source `web/` directory, copy the complete `web/dist` directory to your deployment, and set
`SLATE_STATIC_DIR` to its absolute path before starting the server. Docker does this build
automatically and is the complete-server distribution.

### Local runner and adapters

Most people install the runner straight from the repository and pair it from the board
([Connect your own agent](connect-your-agent.md)). Use the wheel to package it yourself, or to run it from
a config file. Create a separate virtual environment with Python 3.11 or newer and install the local
wheel from `dist/runner`, named `slate_connect-<version>-py3-none-any.whl`, with
`uv pip install --python <venv-python> <wheel>`. Activate that environment, then:

```sh
slate-runner --help
slate-runner-assets --output starter
```

The export refuses an existing destination. Read `starter/README.md`, copy
`starter/runner.example.toml` to `starter/runner.toml`, set your local URL, and set `SLATE_TOKEN` in the
runner process environment to an **agent** token scoped to a disposable list. Run
`slate-runner --config starter/runner.toml`, then assign that agent a harmless test task. The bundled
example emits progress and a done result without invoking AI. Confirm the task actually finishes; a
connected stream alone is not executor readiness. Stop the example before assigning real work. Never
start competing resident runners for one account, and drain active work before upgrades.

Adapters are exported directly from the canonical integration sources at build time, under
`starter/claude-code/` (Claude Code), `starter/codex/` (Codex), `starter/hermes/` (Hermes Agent) and
`starter/runner-example/` (a worked example for an agent service reached over HTTP). Choosing an adapter
does not install or log into its runtime. Explicitly configure your own endpoint, profile/project, owner
handle and credentials (for the example, `RUNNER_API_URL` and `RUNNER_AGENT_ID`). Do not copy a
deployment's credentials or use an owner/admin Slate token. Adapter headers and the integration docs
describe prerequisites and limitations; package import checks are not approval, stop or real-provider
acceptance.

Manual REST/MCP use does not need the resident runner. The runner's own reference is
[The runner](agents/runner.md).
