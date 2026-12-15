# Slate Design System

Slate uses a **Crisp Utility** visual language: calm, fast, high-legibility surfaces where tasks, documents, and agent status stand out without visual noise.

## Aesthetic Direction

- **Mode:** Operate (daily task board, docs, and agent coordination).
- **Theme parity:** The default follows the system. A choice in Settings → Appearance overrides it across devices. Classic uses `#16171b` canvas and `#1c1d22` panels in dark mode, `#ffffff` canvas and `#f8f9fb` panels in light mode. Every component reads CSS custom properties from `web/src/design.css`—never raw hex values or undefined aliases.
- **Two styles:** **Classic** (these tokens) and **Quiet glass**, picked per account in Settings → Appearance. Quiet glass re-points the same tokens from its own palettes under `<html data-style="glass">` (`web/src/themes/`), so a component that uses tokens restyles itself and a raw colour stays Classic. How it is built: `docs/design-system.md`, "Quiet glass".
- **Single brand accent:** Violet (`--accent: #8b7cf8` dark / `#7b68ee` light) is reserved for primary actions (`+ Task`, `Save`, `Ask`), active navigation, and focus rings. Secondary chrome—including the top-right `Agents` button—stays on neutral surfaces (`--panel` + `--line-strong`) so the primary CTA remains unmistakable.
- **Honest status colour:** Red (`--danger` / `--overdue`), amber (`--warning`), green (`--success`), and muted grey (`--muted`) carry semantic meaning only (overdue, waiting, blocked, done, offline)—never decorative gradients.

## Core Tokens (`web/src/design.css`)

| Role | Token | Dark | Light |
|---|---|---|---|
| Canvas | `--bg` | `#16171b` | `#ffffff` |
| Panel / Card Surface | `--panel` | `#1c1d22` | `#f8f9fb` |
| Raised Popover / Modal | `--raised` | `#23252b` | `#ffffff` |
| Hairline Border | `--line` | `#2f3138` | `#e3e5e9` |
| Strong Border | `--line-strong` | `#3b3e46` | `#d0d4da` |
| Primary Text | `--text` | `#e9eaee` | `#1f2329` |
| Secondary Text | `--muted` | `#989ba5` | `#656b75` |
| Chip / Pill Surface | `--chip` | `#2c2e35` | `#f0f1f4` |
| Faint Text | `--faint` | `#8a8d97` | `#6b7079` |
| Primary Accent | `--accent` | `#8b7cf8` | `#7b68ee` |
| Accent under white text | `--accent-fill` | `#6a56e6` | `#6a56e6` |
| Label on the accent fill | `--on-accent-fill` | `#fff` | `#fff` |
| Danger under white text | `--danger-fill` | `#cf343a` | `#cf343a` |
| Agent identity | `--agent-fill` | teal to blue | teal to blue |
| Accent as text | `--accent-ink` | `#b4abff` | `#5b48d6` |
| Danger / overdue as text | `--danger-ink` | `#ff8a8a` | `#b42318` |
| Review as text | `--review-ink` | `#ffab5c` | `#954a00` |
| Today as text | `--today-ink` | `#f5b400` | `#835a00` |
| Done as text | `--done-ink` | `#3ecf8e` | `#14733d` |
| Text on a bright fill | `--on-bright` | `#1d2127` | `#1d2127` |

**Text always reads (4.5:1 or better).** A status colour is for dots, borders and tints; its `-ink` token is for text. A label on `--accent-fill` uses `--on-accent-fill` (Quiet glass's dark palette makes it dark); other white text sits only on a `-fill`. A tag or status with its own colour takes dark or white text, whichever reads better (`textOn`, `statusInk`).

## Typography & Spacing

- **Font stack:** `Inter var`, `Inter`, system sans (`14px` base, `1.45` line-height, `cv11`/`ss01`, `tabular-nums` on counts and timestamps).
- **Smallest text:** `--fs-xs`, 11px. Nothing on the board is smaller.
- **Targets:** 24px with a mouse; a small control keeps its look on a touch screen and takes a larger touch area.
- **No side stripes** on bordered boxes: a tint or a full border says it. A card's priority edge is the one exception.
- **Spacing scale:** 4px/8px grid (`--sp-1: 4px` through `--sp-6: 24px`).
- **Radii:** `--radius-sm: 4px`, `--radius: 8px`, `--radius-lg: 12px`, `--radius-pill: 999px`.
- **Motion:** Exponential ease-out only (`--ease` and `--ease-spring: cubic-bezier(0.16, 1, 0.3, 1)`), 120–260ms, disabled entirely under `prefers-reduced-motion: reduce`.

## Layout & Component Invariants

1. **Consistent Universal Search:** Universal Search sits in `.page-search-row` at the top-center of `<main>` across every non-kiosk desktop/tablet page (rendered once by `App.svelte`, not by each page), and switches to the topbar icon on phones (`<= 760px`).
2. **Mobile shell (`<= 760px`):** `.shell` is strictly single-column (`grid-template-columns: 1fr`), and `.favbar` spans `1 / -1` so content always uses the full phone width. On compact phones (`<= 400px`), `.topbar` tightens spacing and hides `.where` and the `.brand` wordmark (`web/src/chat.css`) so the logo tile, labelled agent control, and badges stay on a single row.
3. **Tablet list rows (`<= 1024px`):** Secondary columns (`.c-list`, `.c-status`, `.c-tags`, `.c-prio`) hide cleanly so `Title`, `Due`, and `Who` never clip at the right edge while the sidebar is open.
4. **Settings cards:** Every settings section uses `--panel`, `1px solid var(--line)`, and `--radius-lg`, with secondary actions styled as bordered buttons (never bare text).
5. **Single-line action buttons:** Primary and secondary action buttons (`+ New page`, `Ask <Agent>`, `Refresh`, `Test primary`) stay single-line (`white-space: nowrap`).
6. **Human words only:** UI labels use plain, distinct English—no duplicate labels in the same form and no internal keys or hashes shown as prose.
