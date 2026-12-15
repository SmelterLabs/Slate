# Changelog

All notable changes to Slate are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.5] - 2026-12-15

### Added
- **Live SSE update detection & pre-update confirmation**: Open admin boards now detect new releases and `main` commits automatically over SSE, surface a clearer **Update** pill in the banner, show exact release distance (`vX.Y.Z+N · <sha>`) and commits behind, and present a pre-update confirmation dialog (also supported on mobile) listing release notes and active task work before restarting.
- **Generic `on_close` runner hook & configurable session links**: Runners can now trigger a clean `on_close` hook when a task closes, and the Hermes adapter supports configurable session link URLs.
- **Atomic guest setup & single-section project selector**: Streamlined guest onboarding and single-card sign-in with safe guest controls.
- **Standardized keyboard navigation & contrast checks**: Shared focus trapping, arrow-key navigation, and LIFO Escape handling across dialogs and popovers, paired with automated stylesheet and Vitest contrast-token guards.

### Changed
- **Compact board toolbar & promoted task description**: Streamlined board chrome into one compact toolbar, promoted task descriptions above a compact property strip with collapsible Details, cleaned up agent cards with Chat readiness indicators, and added inline copy feedback on the task ID button.
- **Desktop & mobile touch ergonomics**: Explicit 24px desktop / 44px touch target sizing, dedicated touch action bars, and improved mobile table column widths, row heights, and wrapping composers.
- **Faster startup & backend queries**: Parallelized frontend startup with progressive account loading, pushed task search ranking and `LIMIT` into SQL, cached `ItemCache` projections and `read_criteria` options, and optimized stalled-task checks.
- **Runner & MCP reliability**: Decoupled runner stdout reading into an async update emitter, added async local dispatch for long-polling MCP actions, fenced runner heartbeats and live activity by `run_id`, and improved control delivery and `slate-connect` transient heartbeat retries.
- **Unified hash routing**: Reconciled deep-linked task state across navigation with contextual browser tab titles.

### Fixed
- **Optimistic UI & reconnect stability**: Failed optimistic writes and agent-flag clears now roll back cleanly, search shows status feedback, live activity resyncs cleanly on SSE reconnect without load races, and inline approval cards isolate submitting state per card.
- **Runner edge cases**: Runner now reads the current due time before downgrading `later`, latches disable flags only on missing routes, clears stale reconcile cursors, and returns expired state for unexchanged pairings.
- **Board & workflow polish**: Fixed update channel command formatting, undo targeting, destructive MCP hints, recurrence error handling, and stale keyboard focus.

### Security
- **Strict guest & workspace isolation**: Enforced guest workspace-agent isolation across reads, turns, and supervision events; required edit access on both source and destination sections for list moves; enforced token limits in effective permissions, agent export deny-lists in audit CSV exports, and caller/scope checks on manual automation runs.
- **Hardened auth & outbound boundaries**: Required admin person accounts for `set_hold_done`, verified credentials before lifting the 64 KiB body limit or returning 304/cursor headers, bound ChatGPT OAuth and CLI bridge credentials to trusted origins, and validated/pinned outbound AI provider URLs.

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
