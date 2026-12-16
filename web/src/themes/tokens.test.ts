// Design-token compliance and WCAG AA (4.5:1) contrast guards across Classic and Quiet Glass.
// Catches failing TAG_PALETTE entries, low-contrast token pairs, undefined CSS custom properties,
// and unapproved raw hex literals before merge.
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { statusInk } from '../lib/activity';
import { TAG_PALETTE, textOn } from '../lib/cards';
import { SECTION_SWATCHES, SWATCHES } from '../lib/structure';

const SRC_DIR = fileURLToPath(new URL('..', import.meta.url));
const read = (rel: string) => readFileSync(join(SRC_DIR, rel), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

const classicCss = read('design.css');
const glassDarkCss = read('themes/glass-dark.css');
const glassLightCss = read('themes/glass-light.css');

/** Custom properties declared in the first block whose selector contains `selector`. */
function block(css: string, selector: string): Record<string, string> {
  const at = css.indexOf(selector);
  if (at < 0) throw new Error(`no block for ${selector}`);
  const body = css.slice(css.indexOf('{', at) + 1, css.indexOf('\n}', at));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim().replace(/\s+/g, ' ');
  return out;
}

const classicDark = block(classicCss, ':root {');
const classicLight = block(classicCss, ":root[data-scheme='light']");

const themes = {
  'classic-dark': classicDark,
  'classic-light': { ...classicDark, ...classicLight },
  'glass-dark': { ...classicDark, ...block(glassDarkCss, "[data-scheme='dark']") },
  'glass-light': { ...classicDark, ...classicLight, ...block(glassLightCss, "[data-scheme='light']") },
} as const;

type Rgba = [number, number, number, number];

function parseColor(value: string, vars: Record<string, string>): Rgba {
  const v = value.trim();
  const ref = /^var\((--[\w-]+)\)$/.exec(v);
  if (ref) return parseColor(vars[ref[1]], vars);
  const hex = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.exec(v);
  if (hex) {
    const h = hex[1].length === 3 ? [...hex[1]].map((c) => c + c).join('') : hex[1];
    return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16)).concat(1) as Rgba;
  }
  const rgb = /^rgba?\(([^)]+)\)$/.exec(v);
  if (rgb) {
    const [r, g, b, a = '1'] = rgb[1].split(/[\s,/]+/).filter(Boolean);
    return [Number(r), Number(g), Number(b), Number(a)];
  }
  throw new Error(`not a colour: ${value}`);
}

const over = (top: Rgba, under: Rgba): Rgba => {
  const a = top[3];
  return [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a)).concat(1) as Rgba;
};

const lum = (c: Rgba) => {
  const lin = (x: number) => ((x /= 255) <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
};

const contrast = (fg: Rgba, bg: Rgba) => {
  const [a, b] = [lum(fg), lum(bg)].sort((x, y) => y - x);
  return (a + 0.05) / (b + 0.05);
};

function walkStyleFiles(dir: string): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkStyleFiles(full));
    else if (entry.name.endsWith('.css') || entry.name.endsWith('.svelte')) out.push(full);
  }
  return out.sort();
}

function extractCss(file: string, raw: string): string {
  const stripped = file.endsWith('.css')
    ? raw
    : [...raw.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)].map((m) => m[1]).join('\n');
  return stripped.replace(/\/\*[\s\S]*?\*\//g, '');
}

describe('TAG_PALETTE contrast', () => {
  it('all 12 default entries reach at least 4.5:1 contrast with textOn', () => {
    expect(TAG_PALETTE).toHaveLength(12);
    for (const hex of TAG_PALETTE) {
      const fg = textOn(hex);
      const ratio = contrast(parseColor(fg, {}), parseColor(hex, {}));
      expect(ratio, `TAG_PALETTE ${hex} with ${fg}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe('Classic theme token parity and contrast', () => {
  it('defines Classic Light once via :root[data-scheme="light"] without duplicated light blocks', () => {
    expect(classicCss).not.toContain(":root[data-theme='light']");
    expect(classicCss).not.toContain(":root:not([data-theme='dark'])");
    expect(Object.keys(classicLight).length).toBeGreaterThan(20);
  });

  it('declares semantic surface, border, radius, z-index, and 6-step font-size tokens', () => {
    for (const token of [
      '--surface-card',
      '--surface-panel',
      '--surface-float',
      '--surface-float-blur',
      '--border-card',
      '--radius-sm',
      '--radius-md',
      '--radius',
      '--radius-lg',
      '--radius-pill',
      '--z-sticky',
      '--z-drawer',
      '--z-modal',
      '--z-sheet',
      '--z-toast',
      '--z-pop',
      '--z-top',
      '--fs-xs',
      '--fs-sm',
      '--fs-sub',
      '--fs-md',
      '--fs-lg',
      '--fs-xl',
    ]) {
      expect(classicDark[token], token).toBeTruthy();
    }
    expect(classicDark['--radius-md']).toBe('6px');
  });

  for (const scheme of ['classic-dark', 'classic-light'] as const) {
    const t = themes[scheme];
    const c = (name: string) => parseColor(`var(${name})`, t);

    it(`${scheme}: core text and -ink tokens reach 4.5:1 on --bg, --panel, --card, and --chip`, () => {
      const surfaces = ['--bg', '--panel', '--card', '--chip'];
      const inks = ['--text', '--muted', '--accent-ink', '--danger-ink', '--review-ink', '--today-ink', '--done-ink'];
      for (const surface of surfaces) {
        for (const ink of inks) {
          expect(contrast(c(ink), c(surface)), `${scheme}: ${ink} on ${surface}`).toBeGreaterThanOrEqual(4.5);
        }
      }
    });

    it(`${scheme}: --on-accent-fill reaches 4.5:1 on --accent-fill and --accent-fill-hover`, () => {
      for (const fill of ['--accent-fill', '--accent-fill-hover']) {
        expect(contrast(c('--on-accent-fill'), c(fill)), `${scheme}: ${fill}`).toBeGreaterThanOrEqual(4.5);
      }
    });
  }
});

describe('Audited badges, diff suggestions, update notices, and settings pills', () => {
  for (const [name, t] of Object.entries(themes)) {
    const c = (tok: string) => parseColor(`var(${tok})`, t);
    const bg = c('--bg');
    const panel = over(c('--panel'), bg);
    const card = over(c('--card'), bg);
    const raised = over(c('--raised'), bg);
    const chip = over(c('--chip'), panel);
    const cardChip = over(c('--chip'), card);
    const tint = (hue: Rgba, alpha: number, base: Rgba) => over([hue[0], hue[1], hue[2], alpha], base);

    it(`${name}: all remediated components reach at least 4.5:1 contrast`, () => {
      const pairs: [string, Rgba, Rgba][] = [
        ['.audit-fresh', c('--on-accent-fill'), c('--accent-fill')],
        ['.dd-badge.open', c('--on-accent-fill'), c('--accent-fill')],
        ['.dd-count.open', c('--on-accent-fill'), c('--accent-fill')],
        ['.file-pin', c('--on-accent-fill'), c('--accent-fill')],
        ['.hub-need-kind.ask', c('--on-accent-fill'), c('--accent-fill')],
        ['.swipe-under.tone-done', c('--on-bright'), c('--kind-done')],
        ['.swipe-under.tone-snooze', c('--on-bright'), c('--warning')],
        ['.card-ask', c('--on-bright'), c('--prio-high')],
        ['.mention (--accent-ink on 14% accent tint)', c('--accent-ink'), tint(c('--accent'), 0.14, panel)],
        ['.time-opt.selected (--accent-ink on 16% accent tint)', c('--accent-ink'), tint(c('--accent'), 0.16, raised)],
        ['.hit-closed', c('--done-ink'), tint(c('--success'), 0.16, raised)],
        ['.hit-archived', c('--review-ink'), tint(c('--warning'), 0.16, raised)],
        ['.dd-suggestion del', c('--danger-ink'), chip],
        ['.dd-suggestion ins', c('--done-ink'), chip],
        ['.upd-warn', c('--review-ink'), panel],
        ['.upd-notes', c('--muted'), bg],
        ['.ai-pill.ok', c('--done-ink'), tint(c('--success'), 0.15, panel)],
        ['.ai-pill.warn', c('--review-ink'), tint(c('--warning'), 0.15, panel)],
        ['.ai-connected', c('--done-ink'), panel],
        ['.ai-test.ok', c('--done-ink'), panel],
        ['.ai-test.err', c('--danger-ink'), panel],
        ['.ai-receipt-meta.warn', c('--review-ink'), panel],
        ['.upd-err', c('--danger-ink'), panel],
        [".health-badge[data-status='ok']", c('--done-ink'), cardChip],
        [".health-badge[data-status='warn']", c('--review-ink'), cardChip],
        [".health-badge[data-status='fail']", c('--danger-ink'), cardChip],
        ['.health-error', c('--danger-ink'), card],
      ];
      for (const [label, fg, surface] of pairs) {
        expect(contrast(fg, surface), `${name} ${label}`).toBeGreaterThanOrEqual(4.5);
      }
    });
  }
});

describe('Light-mode priority pills and flag icons', () => {
  for (const name of ['classic-light', 'glass-light'] as const) {
    const t = themes[name];
    const c = (tok: string) => parseColor(`var(${tok})`, t);
    const bg = c('--bg');
    const panel = over(c('--panel'), bg);
    const modal = name === 'glass-light' ? over(c('--glass-window'), bg) : over(c('--raised'), bg);
    const tint12 = (hue: Rgba, base: Rgba) => over([hue[0], hue[1], hue[2], 0.12], base);

    it(`${name}: TaskModal priority pills reach at least 4.5:1 text contrast`, () => {
      for (const level of ['urgent', 'high', 'normal'] as const) {
        const fg = c(`--prio-${level}-ink`);
        const surface = tint12(c(`--prio-${level}`), modal);
        expect(contrast(fg, surface), `${name} --prio-${level}-ink pill`).toBeGreaterThanOrEqual(4.5);
      }
    });

    it(`${name}: PriorityPicker flag icons reach at least 3.0:1 contrast`, () => {
      for (const level of ['urgent', 'high', 'normal', 'low'] as const) {
        const fg = c(`--prio-${level}-ink`);
        expect(contrast(fg, modal), `${name} --prio-${level}-ink flag on modal`).toBeGreaterThanOrEqual(3.0);
        expect(contrast(fg, panel), `${name} --prio-${level}-ink flag on panel`).toBeGreaterThanOrEqual(3.0);
      }
    });
  }
});

describe('Status pill contrast (default kinds and custom SWATCHES)', () => {
  const KINDS = ['open', 'active', 'done', 'cancelled'] as const;

  for (const [name, t] of Object.entries(themes)) {
    it(`${name}: all default --kind-* status pills reach at least 4.5:1 with statusInk`, () => {
      for (const kind of KINDS) {
        const fg = parseColor(statusInk({ kind, color: null }), t);
        const bg = parseColor(`var(--kind-${kind})`, t);
        expect(contrast(fg, bg), `${name} --kind-${kind}`).toBeGreaterThanOrEqual(4.5);
      }
    });
  }

  it('all 8 custom SWATCHES in structure.ts reach at least 4.5:1 with statusInk', () => {
    expect(SWATCHES).toHaveLength(8);
    for (const hex of SWATCHES) {
      const fg = parseColor(statusInk({ kind: 'open', color: hex }), {});
      const bg = parseColor(hex, {});
      expect(contrast(fg, bg), `SWATCHES ${hex} with ${statusInk({ kind: 'open', color: hex })}`).toBeGreaterThanOrEqual(4.5);
    }
  });
});

describe('Section-tint card contrast (all 12 SECTION_SWATCHES at rest and hover)', () => {
  const boardCss = read('board.css');
  const glassCss = read('themes/glass.css');

  const mixSrgb = (fg: Rgba, p: number, bg: Rgba): Rgba => [
    fg[0] * p + bg[0] * (1 - p),
    fg[1] * p + bg[1] * (1 - p),
    fg[2] * p + bg[2] * (1 - p),
    fg[3] * p + bg[3] * (1 - p),
  ];

  it('keeps section-tint washes within 6-8% in board.css and glass.css', () => {
    const restMatch = /\.card\.cu\.section-tint[\s\S]*?color-mix\(in srgb,\s*var\(--section-color\)\s+(\d+)%/.exec(boardCss);
    const hoverMatch = /\.card\.cu\.section-tint:hover[\s\S]*?color-mix\(in srgb,\s*var\(--section-color\)\s+(\d+)%/.exec(boardCss);
    expect(Number(restMatch?.[1])).toBeLessThanOrEqual(8);
    expect(Number(hoverMatch?.[1])).toBeLessThanOrEqual(8);

    const glassRest = /:is\(\.card\.cu,\s*\.row\)\.section-tint\s*\{[\s\S]*?color-mix\(in srgb,\s*var\(--section-color\)\s+(\d+)%/.exec(glassCss);
    const glassHover = /:is\(\.card\.cu,\s*\.row\)\.section-tint:hover\s*\{[\s\S]*?color-mix\(in srgb,\s*var\(--section-color\)\s+(\d+)%/.exec(glassCss);
    expect(Number(glassRest?.[1])).toBeLessThanOrEqual(8);
    expect(Number(glassHover?.[1])).toBeLessThanOrEqual(8);
  });

  for (const [name, t] of Object.entries(themes)) {
    const c = (tok: string) => parseColor(`var(${tok})`, t);
    const bg = c('--bg');
    const restBase = name.startsWith('glass-') ? c('--glass-card') : c('--card');
    const hoverBase = name.startsWith('glass-') ? c('--glass-card-hover') : c('--card');

    it(`${name}: all 12 section tint presets reach >= 4.5:1 WCAG AA for --text and --muted at rest (6%) and hover (7%)`, () => {
      expect(SECTION_SWATCHES).toHaveLength(12);
      for (const [label, hex] of SECTION_SWATCHES) {
        const hue = parseColor(hex, {});
        const restSurface = over(mixSrgb(hue, 0.06, restBase), bg);
        const hoverSurface = over(mixSrgb(hue, 0.07, hoverBase), bg);
        for (const ink of ['--text', '--muted'] as const) {
          const fg = c(ink);
          expect(contrast(fg, restSurface), `${name} ${label} (${hex}) rest ${ink}`).toBeGreaterThanOrEqual(4.5);
          expect(contrast(fg, hoverSurface), `${name} ${label} (${hex}) hover ${ink}`).toBeGreaterThanOrEqual(4.5);
        }
      }
    });
  }
});

interface ParsedRule {
  selector: string;
  decls: Map<string, string>;
}

/** Extract leaf CSS declaration blocks (recursing into @media/@supports, skipping @keyframes). */
function parseCssRules(css: string): ParsedRule[] {
  const out: ParsedRule[] = [];
  let i = 0;
  const n = css.length;

  function readBlock(end: number) {
    while (i < end) {
      const open = css.indexOf('{', i);
      if (open < 0 || open >= end) break;
      const header = css.slice(i, open).trim();
      let depth = 1;
      let j = open + 1;
      while (j < end && depth > 0) {
        if (css[j] === '{') depth++;
        else if (css[j] === '}') depth--;
        j++;
      }
      const bodyStart = open + 1;
      const bodyEnd = j - 1;
      const body = css.slice(bodyStart, bodyEnd);
      if (/^@(?:keyframes|-webkit-keyframes)\b/i.test(header)) {
        i = j;
        continue;
      }
      if (header.startsWith('@') && body.includes('{')) {
        i = bodyStart;
        readBlock(bodyEnd);
        i = j;
        continue;
      }
      const decls = new Map<string, string>();
      for (const part of body.split(';')) {
        const colon = part.indexOf(':');
        if (colon < 0) continue;
        const prop = part.slice(0, colon).trim().toLowerCase();
        const val = part.slice(colon + 1).trim().replace(/\s+/g, ' ');
        if (prop) decls.set(prop, val);
      }
      for (const sel of header.split(',')) {
        const s = sel.trim();
        if (s) out.push({ selector: s, decls });
      }
      i = j;
    }
  }

  readBlock(n);
  return out;
}

const WHITE_LITERAL = /^(?:#fff|#ffffff|white)(?:\s|!|$)/i;
const EXACT_ACCENT = /^var\(\s*--accent(?:\s*,|\s*\))/i;
const NON_INK_STATUS_COLOR = /^var\(\s*(--(?:accent|danger|overdue|success|warning|h-ok|h-warn|h-fail))(?:\s*,|\s*\))/i;
const ACCENT_INK = /^var\(\s*--accent-ink(?:\s*,|\s*\))/i;
const BRIGHT_STATUS_FILL = /^var\(\s*--(?:kind-open|kind-active|kind-done|warning|success|c)(?:\s*,|\s*\))/i;

function scanCssForContrastViolations(rel: string, css: string): string[] {
  const rules = parseCssRules(css);
  const violations: string[] = [];
  const whiteBaseSelectors = new Set<string>();

  for (const { selector, decls } of rules) {
    const color = decls.get('color') ?? '';
    const bg = decls.get('background-color') ?? decls.get('background') ?? '';

    if (EXACT_ACCENT.test(bg) && ACCENT_INK.test(color)) {
      violations.push(`${rel} (${selector}): pairs --accent-ink with --accent background`);
    }
    const nonInk = color.match(NON_INK_STATUS_COLOR);
    if (nonInk) {
      violations.push(`${rel} (${selector}): sets color: var(${nonInk[1]}) instead of a -ink token`);
    }
    if (WHITE_LITERAL.test(color) && BRIGHT_STATUS_FILL.test(bg)) {
      violations.push(`${rel} (${selector}): hardcodes white text on bright status fill (${bg})`);
    }
    if (WHITE_LITERAL.test(color) && /^\.[a-zA-Z0-9_-]+$/.test(selector)) {
      whiteBaseSelectors.add(selector);
    }
  }

  for (const { selector, decls } of rules) {
    const bg = decls.get('background-color') ?? decls.get('background') ?? '';
    if (!BRIGHT_STATUS_FILL.test(bg)) continue;
    const color = decls.get('color') ?? '';
    if (color && !WHITE_LITERAL.test(color)) continue;
    for (const base of whiteBaseSelectors) {
      if (selector.startsWith(`${base}.`)) {
        violations.push(`${rel} (${selector}): inherits hardcoded white text from ${base} on bright status fill (${bg})`);
      }
    }
  }

  return violations;
}

describe('Static CSS contrast linter', () => {
  it('detects forbidden --accent-ink on --accent, non--ink text tokens, and #fff on bright status fills', () => {
    const bad = `
      .bad-badge { background: var(--accent); color: var(--accent-ink, #fff); }
      .bad-link { color: var(--accent); }
      .bad-health { color: var(--h-fail); }
      .bad-pill { background: var(--c); color: #fff; }
      .bad-swipe { color: #fff; }
      .bad-swipe.tone-done { background: var(--kind-done); }
    `;
    const hits = scanCssForContrastViolations('synthetic.css', bad);
    expect(hits).toHaveLength(5);
    expect(hits[0]).toContain('--accent-ink');
    expect(hits[1]).toContain('color: var(--accent)');
    expect(hits[2]).toContain('color: var(--h-fail)');
    expect(hits[3]).toContain('bright status fill');
    expect(hits[4]).toContain('.bad-swipe');
  });

  it('no stylesheet or Svelte <style> block has forbidden semantic contrast pairings', () => {
    const violations: string[] = [];
    for (const full of walkStyleFiles(SRC_DIR)) {
      const rel = relative(SRC_DIR, full).replace(/\\/g, '/');
      const css = extractCss(full, readFileSync(full, 'utf8'));
      violations.push(...scanCssForContrastViolations(rel, css));
    }
    expect(violations).toEqual([]);
  });
});

describe('CSS custom property integrity', () => {
  // Dynamic inline, runtime, or cross-sheet custom properties (set via element style bindings,
  // JS, or board.css card tinting).
  const DYNAMIC_PROPS = new Set([
    '--c',
    '--tag',
    '--section-color',
    '--space',
    '--lines',
    '--opt',
    '--tint',
    '--chat-panel-w',
    '--depth',
    '--kb',
    '--st',
    '--swipe',
    '--tw-activity',
    '--tw-h',
    '--tw-w',
  ]);

  const globalDefined = new Set<string>();
  for (const css of [classicCss, glassDarkCss, glassLightCss, read('themes/glass.css')]) {
    for (const m of css.matchAll(/(--[\w-]+)\s*:/g)) globalDefined.add(m[1]);
  }

  it('no stylesheet or Svelte <style> block references an undefined CSS variable', () => {
    const violations: string[] = [];
    for (const full of walkStyleFiles(SRC_DIR)) {
      const rel = relative(SRC_DIR, full).replace(/\\/g, '/');
      const raw = readFileSync(full, 'utf8');
      const css = extractCss(full, raw);

      // Properties declared locally in this file's CSS or inline style attributes.
      const localDefined = new Set<string>();
      for (const m of raw.matchAll(/(--[\w-]+)\s*:/g)) localDefined.add(m[1]);

      for (const m of css.matchAll(/var\(\s*(--[\w-]+)/g)) {
        const name = m[1];
        if (!globalDefined.has(name) && !localDefined.has(name) && !DYNAMIC_PROPS.has(name)) {
          violations.push(`${rel}: ${name}`);
        }
      }
    }
    expect(violations).toEqual([]);
  });

  it('zero references to removed undefined aliases (--ok, --warn, --ink-2, --surface-2, --shadow, --flag-*)', () => {
    const forbidden = /var\(\s*(--(?:ok|warn|ink-2|surface-2|shadow|flag-[\w-]+))(?![\w-])/g;
    const hits: string[] = [];
    for (const full of walkStyleFiles(SRC_DIR)) {
      const rel = relative(SRC_DIR, full).replace(/\\/g, '/');
      const css = extractCss(full, readFileSync(full, 'utf8'));
      for (const m of css.matchAll(forbidden)) hits.push(`${rel}: ${m[1]}`);
    }
    expect(hits).toEqual([]);
  });
});

describe('Raw hex literal guard', () => {
  // Files whose purpose is inherently fixed-colour previews or dark media chrome.
  const ALLOWLISTED_FILES = new Set([
    'components/files/DocumentPreview.svelte', // paper/spreadsheet document preview surface
    'components/settings/Appearance.svelte', // theme miniature preview swatches
    'components/task/MediaViewer.svelte', // dark media viewer overlay
  ]);

  // Existing out-of-scope raw hex literals (white-on-fill declarations, data/space swatches,
  // PDF viewer backdrop, and dynamic swatch darkening). Any new raw hex outside this exact
  // count per file fails the test.
  const ALLOWLISTED_COUNTS: Record<string, number> = {
    'app.css': 17,
    'board.css': 3,
    'chat.css': 4,
    'components/ArchivePage.svelte': 1,
    'components/agents/AgentManage.svelte': 1,
    'components/task/StatusPicker.svelte': 1,
    'docs.css': 5,
    'work.css': 1,
  };

  it('no feature stylesheet or component <style> introduces unapproved raw hex literals', () => {
    const violations: string[] = [];
    for (const full of walkStyleFiles(SRC_DIR)) {
      const rel = relative(SRC_DIR, full).replace(/\\/g, '/');
      if (rel === 'design.css' || rel.startsWith('themes/') || ALLOWLISTED_FILES.has(rel)) continue;
      const css = extractCss(full, readFileSync(full, 'utf8'));
      const matches = [...css.matchAll(/#[0-9a-fA-F]{3,8}\b/g)].map((m) => m[0]);
      const allowed = ALLOWLISTED_COUNTS[rel] ?? 0;
      if (matches.length > allowed) {
        violations.push(`${rel}: found ${matches.length} raw hexes (allowed ${allowed}): ${matches.join(', ')}`);
      }
    }
    expect(violations).toEqual([]);
  });
});
