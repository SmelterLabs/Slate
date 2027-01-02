# Slate on a Linux host — runbook

A single-host Docker deployment: one container built from a git checkout on the host, run by
systemd **user** units of a dedicated service user, with nightly online backups. For a quick
local try-out use the root `compose.yaml` instead; this pack is for a server you keep.

Placeholders used below: service user `slate`, install dir `/opt/slate`, board address
`https://slate.example.com`. Replace them with yours.

What ends up where (`SLATE_HOME` defaults to `/opt/slate`):

| Thing | Place |
|---|---|
| Git checkout | `$SLATE_HOME/repo` |
| Database (WAL) | `$SLATE_HOME/data/slate.db` → `/data/slate.db` in the container |
| Nightly backups, 30 days | `$SLATE_HOME/backups/slate-YYYY-MM-DD.db` (not mounted into the container) |
| Last backup's outcome (the Health page reads it) | `$SLATE_HOME/data/backup-status.json` |
| Settings, mode 600, never committed | `$SLATE_HOME/.env` (template: `deploy/server/env.example`) |
| User units | `~/.config/systemd/user/slate.service`, `slate-backup.service`, `slate-backup.timer`, optional `slate-updater.service` |
| Container / compose project | `slate` / `slate` (always `docker compose -p slate`) |
| Loopback port | `127.0.0.1:18448` |
| Public address | your reverse proxy, e.g. `https://slate.example.com` |

**Another install dir.** Every script reads `SLATE_HOME` (default `/opt/slate`); `deploy.sh`
installs the units with `/opt/slate` rewritten to it. To keep an existing layout, put
`export SLATE_HOME=/srv/slate` (or wherever it lives) in the service user's `~/.profile` and
run the scripts from a login shell.

## 1. Host and service user (once)

Requirements: Linux with systemd, Docker Engine with the compose plugin (`docker compose`),
`git`, `curl`, `python3`. Node is not needed on the host; it only exists inside the image build.

```bash
sudo useradd --create-home --shell /bin/bash slate
sudo usermod -aG docker slate
sudo loginctl enable-linger slate        # user units keep running without a login session
sudo install -d -m 0750 -o slate -g slate /opt/slate
```

Everything after this runs as `slate` (`sudo -iu slate`).

## 2. Settings and first deploy

```bash
mkdir -p /opt/slate/data /opt/slate/backups
git clone https://github.com/SmelterLabs/Slate.git /opt/slate/repo
cp /opt/slate/repo/deploy/server/env.example /opt/slate/.env
chmod 600 /opt/slate/.env
key=$(python3 -c "import secrets;print(secrets.token_hex(32))")
sed -i "s|^SLATE_SECRET_KEY=.*|SLATE_SECRET_KEY=$key|" /opt/slate/.env
unset key
grep -c '^SLATE_SECRET_KEY=[0-9a-f]\{64\}$' /opt/slate/.env   # prints 1; never cat the file
```

For a private fork, clone over SSH with a **read-only** deploy key instead: make a key
(`ssh-keygen -t ed25519 -f ~/.ssh/slate-deploy -N ""`), add `~/.ssh/slate-deploy.pub` as a
read-only deploy key on the fork, give `~/.ssh/config` a `Host github.com-slate` entry
(`HostName github.com`, `User git`, `IdentityFile ~/.ssh/slate-deploy`, `IdentitiesOnly yes`),
and clone `git@github.com-slate:<you>/<fork>.git`.

Edit `/opt/slate/.env` for the rest (at least `SLATE_TIMEZONE` and `SLATE_PUBLIC_URL`).
Keep the first start local: leave `SLATE_TAILSCALE_PORT` unset and do not enable a proxy until
you have claimed the owner account. This example tracks `main`; substitute a release tag for
a stable install. The board’s channel selector does not pin the server checkout.

```bash
bash /opt/slate/repo/deploy/server/deploy.sh main
```

`deploy.sh` is idempotent. It creates the folders, fetches and checks out the ref (a first run
without a checkout clones `SLATE_REPO_URL`), installs the four user unit files, runs
`systemctl --user daemon-reload` and `enable --now slate.service slate-backup.timer` (the first
start builds the image: a few minutes), waits up to 60 s for `http://127.0.0.1:18448/healthz`
and prints the health JSON. Expected health (the values here are placeholders; yours differ):

```json
{"ok": true, "version": "0.2.0", "rev": "42", "commits_ahead": 0, "commit": "abc1234", "db": "ok", "scheduler_last_tick_age_s": 12.3, "board": "/assets/index-<hash>.js", "min_runner_protocol": 3}
```

`scheduler_last_tick_age_s` should stay under ~2× `SLATE_SCHEDULER_INTERVAL_SECONDS` (60 s).
`board` names the board bundle being
served; open boards reload when it changes.

Back up the secret key now: losing it invalidates saved AI credentials, automation signing secrets and Web Push keys. Store it
in your secrets manager, piping
`grep '^SLATE_SECRET_KEY=' /opt/slate/.env | cut -d= -f2` straight into its store command;
never echo it.

## 3. Accounts (first run only)

Before setting up remote access, claim the server on loopback. Bootstrap works only while there are no non-system accounts (afterwards it returns 410 Gone). It asks for
the one-time setup secret Slate prints to its log on the first start (or `SLATE_BOOTSTRAP_SECRET`,
when set), because a request from the host reaches the container from outside. Request
body: `{"handle": "...", "display_name": "...", "setup_secret": "..."}`. Response:
`{"account": {...}, "token_id": "...", "scopes": ["admin"], "token": "slate_..."}`. The
`token` appears in this response and never again; capture it straight into a mode-600 file,
do not print it.

```bash
umask 077
SETUP=$(docker logs slate 2>&1 | grep -o 'setup_[A-Za-z0-9_-]*' | tail -1)
curl -fsS -X POST http://127.0.0.1:18448/api/v1/bootstrap \
  -H 'Content-Type: application/json' -H "X-Slate-Setup-Secret: $SETUP" \
  -d '{"handle": "alex", "display_name": "Alex"}' > ~/slate-bootstrap.json
python3 -c "import json,os;d=json.load(open(os.path.expanduser('~/slate-bootstrap.json')));print(d['account']['id'], d['scopes'])"
ADMIN=$(python3 -c "import json,os;print(json.load(open(os.path.expanduser('~/slate-bootstrap.json')))['token'])")
```

Then an agent account, for example `my-agent` (body `{"handle", "display_name", "kind": "person"|"agent"}`),
and its token (body `{"scopes": [...], "label": "..."}`, scopes from `read`, `write`, `admin`):

```bash
AGENT_ID=$(curl -fsS -X POST http://127.0.0.1:18448/api/v1/accounts \
  -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' \
  -d '{"handle": "my-agent", "display_name": "My Agent", "kind": "agent"}' \
  | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
curl -fsS -X POST "http://127.0.0.1:18448/api/v1/accounts/$AGENT_ID/tokens" \
  -H "Authorization: Bearer $ADMIN" -H 'Content-Type: application/json' \
  -d '{"scopes": ["read", "write"], "label": "my-agent"}' > ~/slate-agent-token.json
unset ADMIN
```

Move both tokens into your secrets manager, then
`shred -u ~/slate-bootstrap.json ~/slate-agent-token.json`. Hand each token to its owner
privately, never in a repo or a chat log.

## 4. Put it behind https

The container listens on loopback only. Put a TLS-terminating reverse proxy in front of
`http://127.0.0.1:18448` and point `SLATE_PUBLIC_URL` at the address it serves. Any proxy
works; with Caddy, for example:

```
slate.example.com {
    reverse_proxy 127.0.0.1:18448
}
```

The proxy must pass `X-Forwarded-Proto` and `X-Forwarded-For`. `compose.yml` trusts them from
loopback and Docker's bridge networks (`172.16.0.0/12` and `192.168.0.0/16`) only, and takes the right-most address no
trusted hop added, so a client cannot choose the address the rate limits see. Caddy sets the
header itself; with nginx use `proxy_set_header X-Forwarded-For $remote_addr;`. Do not append with
`$proxy_add_x_forwarded_for` when people reach the proxy from an address in those networks (a
home or office LAN): their own address then counts as a hop, and an entry they wrote is taken
instead. A proxy that reaches the
container from another network needs its subnet added to `SLATE_FORWARDED_ALLOW_IPS` in
`.env` (`docker network inspect slate_default` shows the compose network's subnet; never
use `*`, which trusts every entry a client sends). Server-sent events (`/api/v1/events/stream`) must not be
buffered: with nginx, set `proxy_buffering off;` for that location.

### Optional: expose on your tailnet instead

To keep the board reachable only from your Tailscale tailnet, skip the proxy and let
`deploy.sh` set up Tailscale Serve: run it with `SLATE_TAILSCALE_PORT=8448` (exported in
`~/.profile`, so updates keep it). It adds
`tailscale serve --bg --https=8448 http://127.0.0.1:18448` unless that port is already served,
and the board is then at the host's tailnet name on port 8448 (`tailscale serve status` prints the address). If `tailscale serve`
says permission denied, run once `sudo tailscale set --operator=slate` and re-run `deploy.sh`.

## 5. Verify

Health through your configured address:

```bash
curl -fsS https://slate.example.com/healthz
```

Board: open `https://slate.example.com/` in a browser and sign in with the admin token.

With `SLATE_TOKEN` set to the agent token, verify the account **and** the default MCP surface.
The first request should identify `my-agent`; the second should list `slate_item` on the default
configuration. `slate_account` is not one of the five default tools.

```bash
curl -fsS https://slate.example.com/api/v1/me -H "Authorization: Bearer $SLATE_TOKEN"
curl -fsS https://slate.example.com/mcp \
  -H "Authorization: Bearer $SLATE_TOKEN" -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  --data-binary '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}'
```

## 6. Day to day

**Update** to the newest `main` (or a tag): `bash /opt/slate/repo/deploy/server/deploy.sh main`
(or `... deploy.sh v0.2.0`). It refuses to run over local edits in the checkout. Migrations
run automatically at container start.

**Before a deploy that changes what outbound requests may reach** (any time
`SLATE_OUTBOUND_PRIVATE_TARGETS` is changed): `docker exec slate slate check-targets`. It lists
enabled automation actions that point at a private address (loopback, LAN, tailnet, bare
names) and exits 1 if there is any; those stop delivering unless `.env` has
`SLATE_OUTBOUND_PRIVATE_TARGETS=true`. Run it against the live container before the update,
read the list, then decide: set the flag, or move those receivers to a public https address.

**Plan for downtime.** `deploy.sh` builds before stopping the active service. If the database
exists, host `python3` runs `backup.py` to create and verify `pre-deploy-<stamp>.db` with writes
stopped, before startup and migration (pruned with nightly backups after 30 days). Check service
state if that step fails. For a large or precious database, also rehearse the migration on
a copy: copy the newest file from `/opt/slate/backups/` elsewhere and run `alembic upgrade head` against
it with `SLATE_DATABASE_PATH`. An empty test database proves nothing here: a rebuild of a table
other tables point at can pass every test and then fail on a real file. If a deploy leaves the
container restarting, `docker logs slate` shows the migration error; stop the service and use
the rollback below.

**Rollback** to an earlier ref: `bash /opt/slate/repo/deploy/server/rollback.sh <tag-or-commit>`.
This changes the running code; it does not downgrade the database. Before checkout it reads the database's migration revision;
when the ref does not have that migration it stops (see below). Otherwise it takes a
`pre-rollback-<stamp>.db` backup if the container is running, checks out the ref, rebuilds, and reports success only once
`/healthz` serves that commit. `deploy.sh` waits for its new commit the same way.

**Rollback past a migration.** Old code cannot start against a database a newer migration
changed (it would restart in a loop), so go back to the backup taken before that deploy:

```bash
systemctl --user stop slate.service
cd /opt/slate/data && mkdir aside && mv slate.db* aside/    # the current file, -wal and -shm
cp /opt/slate/backups/pre-deploy-<stamp>.db /opt/slate/data/slate.db
bash /opt/slate/repo/deploy/server/rollback.sh <tag-or-commit>
```

Writes made since that backup are only in `aside/`; keep it until you are sure.

**Logs:** `docker logs slate --since 1h` (rotated at 10 MB × 5). Unit logs:
`journalctl --user -u slate.service -u slate-backup.service`.

**Status:** `systemctl --user status slate.service`, `systemctl --user list-timers slate-backup.timer`,
`docker ps --filter name=slate`, `docker compose -p slate ps` (in `/opt/slate/repo/deploy/server` with `SLATE_HOME` set for a non-default install).

**Restart / stop:** `systemctl --user reload slate.service` (rebuild + recreate if changed) /
`systemctl --user stop slate.service` (compose down). Requests already open get 10 s to finish; then a slow
download or upload is cut off and Slate stops. Docker ends the container after 20 s in any case.

**Backup now:** `systemctl --user start slate-backup.service`, then
`journalctl --user -u slate-backup.service -n 5`. Backups use SQLite's online backup API from
inside the container (never a file copy of the live WAL database). The container checks the
copy (integrity check, a migration revision and the `items` table, so a missing or empty
database is an error, never an "ok" backup) and streams it out; `backup.sh` checks its SHA-256
on arrival, renames it into `/opt/slate/backups/` (mode 700, files 600) and prunes anything
older than 30 days. The container never mounts that folder, so neither the app nor a mistake
in `data/` can reach the backups. The timer fires at 03:30 in the zone named on the
`OnCalendar` line of `slate-backup.timer`; edit that line for your zone.

**A missing or failing backup shows on the Health page.** Every run records its outcome in
`data/backup-status.json`; the Health page's Backups line warns when no backup has been recorded
yet (`backup-status.json` is missing), fails when the last run failed or the last good backup is
more than 36 hours old, and `GET /health` then answers 503, so an uptime monitor on `/health`
hears about it.

**CLI backup and off-host targets:** for standalone or scripted backups, `slate backup [OUTPUT]`
takes a verified online SQLite backup (`PRAGMA integrity_check`, `PRAGMA foreign_key_check`,
`alembic_version`, and SHA-256) and updates `backup-status.json`; pass `-` to stream to stdout
(for piping to an encrypted off-host target). `/opt/slate/backups/` is still on the same disk as
the database — mount a separate volume there or replicate the folder off-host (encrypted), for
example:

```bash
# Verified local backup via CLI
SLATE_DATABASE_PATH=/opt/slate/data/slate.db slate backup /opt/slate/backups/slate-$(date +%F).db

# Copy backups off-host (examples: rclone, restic, or rsync over SSH)
rclone sync /opt/slate/backups remote-encrypted:slate-backups/
restic -r s3:s3.example.com/slate-backups backup /opt/slate/backups
```

## 7. Backup restore drill (monthly, and before trusting a new backup setup)

Verify the newest backup read-only with `slate restore --verify` (or `backup.py --verify`); the
live database is not touched:

```bash
latest=$(ls -1 /opt/slate/backups/slate-*.db | tail -n 1)
slate restore "$latest" --verify
# Or with host Python only:
python3 /opt/slate/repo/deploy/server/backup.py --verify "$latest"
```

To restore a verified backup into a stopped server (replacing the database and clearing stale
`-wal`/`-shm` sidecars):

```bash
systemctl --user stop slate.service
slate restore "$latest" --target /opt/slate/data/slate.db --force
systemctl --user start slate.service
```

Pass: `backup valid: ...` with the expected revision, item count, and SHA-256. A backup file is a
closed, self-contained SQLite file; only the live database needs the online backup API.

## Updates from the board

Update checks and update execution are independent. `SLATE_UPDATE_CHECK_ENABLED=false`
disables GitHub checks, not the helper. `SLATE_UPDATE_REPO` names the repository to check;
it does not change the checkout’s `origin`. Keep them aligned. Stable compares release versions;
Main compares the current commit to `main` and falls back to comparing the tip if the distance
is unavailable. A missing current commit makes the Main comparison inconclusive. Successful
checks are cached for six hours; **Check now** bypasses the cache.

For the optional helper, set a dedicated random `SLATE_UPDATER_TOKEN` and
`SLATE_UPDATER_URL=http://host.docker.internal:11436` in the service `.env`.
The [unit](slate-updater.service) assumes a Docker bridge at `172.17.0.1`. Verify that binding
and restrict access to the Compose network; keep the helper off the public proxy. `deploy.sh`
installs the unit and enables it when the token is set. Verify with
`systemctl --user status slate-updater.service`. If the unit is already running, enabling it
does not reload changed credentials. Coordinate a helper restart outside any active update.

A person with owner or admin access confirms the update, with their password when they are signed
in with an API token instead of a browser session and have one. The board shows active task leases,
not a drain of all work. The [helper](../../scripts/slate_updater.py) runs one job at a time,
calling `deploy.sh` on the host, not Docker from inside Slate. `main` resolves at fetch time;
a release tag selects that release. The board checks the job and `/healthz` during restart.
On a failure inspect **Updater log** and the user journal, then compare `/healthz` with the
target commit before retrying. There is no automatic database rollback. Without the helper,
use the host procedure in section 6, not the portable image command shown by the board.

## Optional: push notifications to your own broker

`deploy/server/slate-push.service` runs `integrations/push/bridge.py`, which posts one
account's notifications to a push-notification webhook. It is not installed by `deploy.sh`;
see `integrations/push/README.md`. It keeps its place in `~/.local/state/slate-push/`, not in
`$SLATE_HOME/data`: the container can write to `data/`, and a program on the host should not
trust a path there. When you move an installed one, copy its state file first, or it starts from
the newest alert.

## AI add (optional)

`POST /items/ai` turns plain words into a task (routing to the right list using list descriptions,
setting dates, recurrences, owners, priorities and tags).

An owner or admin can open **Settings → AI task creation** (`#/settings/ai`), turn on **Enable AI add**, choose
a provider (Claude or Codex CLI subscription, Sign in with ChatGPT OAuth, Anthropic / OpenAI /
Google Gemini API key, Ollama, or any OpenAI-compatible server), pick a model from live discovery,
and use **Test primary**. If using a backup provider, choose it and use **Test backup** too. Click **Save**. Saved API keys and OAuth tokens are encrypted at rest under
`SLATE_SECRET_KEY`.

- **Host CLI bridge for Docker (Claude / Codex subscriptions):** when Slate runs in Docker, put
  `SLATE_BRIDGE_TOKEN=<long random secret>` in `~/.config/slate-ai-bridge.env` (mode 600), install
  `deploy/server/slate-ai-bridge.service` as a user unit (it listens on the Docker bridge address,
  port `11435`; the bridge refuses to start without the token), allow port `11435` from the
  `slate_default` Docker subnet only if a host firewall is active, and in **Settings** set the
  Bridge URL to `http://host.docker.internal:11435`; give Slate the same value, either as
  `SLATE_BRIDGE_TOKEN` in its `.env` or pasted as the Bridge token (that one wins).
  The CLI runs with every tool off in an empty folder and is given no `@` (some CLIs read the file
  an `@path` names), so it only turns words into a task. Restart the unit after an update: it runs
  the script from the checkout.
- **Environment-variable defaults (`.env`):** you can still seed AI add via `SLATE_AI_API_KEY`
  (Anthropic Claude, default `claude-sonnet-5-5`) or `SLATE_AI_URL` (e.g.
  `http://host.docker.internal:11434` for local Ollama). For host Ollama behind a firewall, allow
  port `11434` from `docker network inspect slate_default --format '{{(index .IPAM.Config 0).Subnet}}'`.

Saved workspace settings take precedence over environment defaults. If the primary fails, Slate
tries a usable backup before local parsing (`X-Slate-AI-Fallback: 1`). See [routing and failure
handling](../../docs/core.md#ai-task-creation).

## Gotchas

- User units cannot order after the system `docker.service`; `slate.service` waits up to 2
  minutes for `docker info` in `ExecStartPre`. The container also has `restart: unless-stopped`,
  so Docker brings it back on its own after a reboot.
- The service user must be in the `docker` group and have lingering enabled
  (`loginctl enable-linger`), or the user units stop at logout and never start at boot.
- The image is built on the host from the checkout (`slate:local`); the build pulls base images, not a prebuilt Slate image.
- `$SLATE_HOME/data` must exist before the first `up`, or Docker creates it owned by root;
  `deploy.sh` creates it (mode 700, as are `backups/` and the `.env`'s 600).
- The container runs as the service user (`slate.service` passes its uid and gid), with every
  capability dropped and `no-new-privileges`. Images before this ran as root; the first
  `deploy.sh` after the change hands the root-owned files in `data/` to the service user, once.
- Older installs kept backups in `data/backups/`; `deploy.sh` moves them to `backups/` once.
