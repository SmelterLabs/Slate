# Changelog

All notable changes to Slate are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-09

### Added
- **In-app Update button & Settings → Updates (`#/settings/updates`)**: Owners and admins get a quiet **Update** button in the upper-right banner whenever a newer build is ready, plus a **Stable releases / Main branch** channel toggle (defaulting to Stable), release notes preview, and copyable manual update command.
- **Pre-built Docker images on GHCR (`ghcr.io/smelterlabs/slate`)**: Published automatically on every release (`:vX.Y.Z`, `:latest`, `:stable`) and `main` push (`:main`) so updating takes seconds with `docker compose pull && docker compose up -d`.
- **Optional one-click host updater helper (`scripts/slate_updater.py`, `deploy/server/slate-updater.service`)**: Loopback/docker-bridge service authenticated by `SLATE_UPDATER_TOKEN` that backs up SQLite, updates, restarts, and verifies `/healthz` without mounting the Docker socket into the Slate container.
- **Quiet glass theme (light and dark)**: Translucent cards, frosted menus and dialogs, and restrained chrome under **Settings → Appearance → Style → Quiet glass**, alongside the Classic look.
- **Unified Settings page**: One Settings page (`#/settings`) organized into **You** and **Workspace** categories, replacing scattered dialogs and footer buttons.
- **Live agent run visibility & mid-run steering**: Watch what an agent is doing right now under "is typing…", send messages that reach the agent mid-run, stop a run from the task window, and inspect saved run steps under each agent answer (`N steps`).
- **Inline approval controls & session links**: Approve or deny paused agent actions directly inside card chat.
- **Hold an agent's done for a person's OK**: Optional workspace setting (**Settings → Agent rules**) that keeps agent-finished cards open until a person reviews and closes them.
- **Recurring tasks materialized a week ahead**: Repeating rules default to creating the next occurrence 7 days in advance (0 for sub-weekly rules) and immediately spawn the next card when closed early.

### Changed
- **Show cards from bar**: Starts with a toggleable chip for the list itself (`hide_own` in `also_show`) so any list page can act as a cross-section board.
- **Quieter task window**: Keeps routine run bookkeeping out of the main All view while preserving full auditability in History.
- **Horizontal scrolling on wide boards**: Keeps the horizontal scrollbar pinned inside the viewport when columns overflow.
- **Migration baseline**: Consolidated schema history into a single `0.1.0` baseline migration.

### Fixed
- Scheduled due runs now skip held or waiting cards so they do not re-trigger prematurely.
- Board pickup and standing-report status stay accurate when an agent is actively handling an Ask.
- Hermes adapter preserves both an agent's final answer and a message arriving right as the run finishes.

## [0.1.0] - 2026-11-09

### Added
- Initial public release: single-process FastAPI + SQLite task board with REST API, MCP server, live SSE board, sections, lists, documents/drawers, chat, automations, Web Push and email notifications, guest project boundaries, and agent runner protocol.
