# Slate Design System

Slate uses a **Crisp Utility** visual language: calm, fast, high-legibility surfaces where tasks, documents, and agent status stand out without visual noise.

## Aesthetic Direction

- **Mode:** Operate (daily task board, docs, and agent coordination).
- **Theme parity:** Dark mode is the default (`#16171b` canvas, `#1c1d22` panels); light mode follows the system (`#ffffff` canvas, `#f8f9fb` panels) unless overridden. Every component reads CSS custom properties from `web/src/design.css`—never raw hex values or undefined aliases.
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
| Primary Accent | `--accent` | `#8b7cf8` | `#7b68ee` |

## Typography & Spacing

- **Font stack:** `Inter var`, `Inter`, system sans (`14px` base, `1.45` line-height, `cv11`/`ss01`, `tabular-nums` on counts and timestamps).
- **Spacing scale:** 4px/8px grid (`--sp-1: 4px` through `--sp-6: 24px`).
- **Radii:** `--radius-sm: 4px`, `--radius: 8px`, `--radius-lg: 12px`, `--radius-pill: 999px`.
- **Motion:** Exponential ease-out only (`--ease` and `--ease-spring: cubic-bezier(0.16, 1, 0.3, 1)`), 120–260ms, disabled entirely under `prefers-reduced-motion: reduce`.

## Layout & Component Invariants

1. **Consistent Universal Search:** Universal Search sits in `.page-search-row` at the top-center of `<main>` across every non-kiosk desktop/tablet page, and switches to the topbar icon on phones (`<= 760px`).
2. **Mobile shell (`<= 760px`):** `.shell` is strictly single-column (`grid-template-columns: 1fr`), and `.favbar` spans `1 / -1` so content always uses the full phone width.
3. **Tablet list rows (`<= 1024px`):** Secondary columns (`.c-list`, `.c-status`, `.c-tags`, `.c-prio`) hide cleanly so `Title`, `Due`, and `Who` never clip at the right edge while the sidebar is open.
4. **Settings cards:** Every settings section uses `--panel`, `1px solid var(--line)`, and `--radius-lg`, with secondary actions styled as bordered buttons (never bare text).
5. **Single-line action buttons:** Primary and secondary action buttons (`+ New page`, `Ask <Agent>`, `Refresh`, `Test primary`) stay single-line (`white-space: nowrap`).
6. **Human words only:** UI labels use plain, distinct English—no duplicate labels in the same form and no internal keys or hashes shown as prose.
