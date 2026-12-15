// Design-token compliance and WCAG AA (4.5:1) contrast guards across Classic and Quiet Glass.
// Catches failing TAG_PALETTE entries, low-contrast token pairs, undefined CSS custom properties,
// and unapproved raw hex literals before merge.
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { TAG_PALETTE, textOn } from '../lib/cards';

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
const classicLightMedia = block(classicCss, ":root:not([data-theme='dark'])");
const classicLightAttr = block(classicCss, ":root[data-theme='light']");

const themes = {
  'classic-dark': classicDark,
  'classic-light': { ...classicDark, ...classicLightAttr },
  'glass-dark': { ...classicDark, ...block(glassDarkCss, "[data-scheme='dark']") },
  'glass-light': { ...classicDark, ...classicLightAttr, ...block(glassLightCss, "[data-scheme='light']") },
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
  it('keeps both Classic Light blocks in design.css identical', () => {
    expect(classicLightMedia).toEqual(classicLightAttr);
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

  it('zero references to removed undefined aliases (--ok, --warn, --ink-2, --surface-2, --shadow)', () => {
    const forbidden = /var\(\s*(--(?:ok|warn|ink-2|surface-2|shadow))(?![\w-])/g;
    const hits: string[] = [];
    for (const full of walkStyleFiles(SRC_DIR)) {
      const rel = relative(SRC_DIR, full).replace(/\\/g, '/');
      const css = extractCss(full, readFileSync(full, 'utf8'));
      for (const m of css.matchAll(forbidden)) hits.push(`${rel}: ${m[1]}`);
    }
    expect(hits).toEqual([]);
  });

  it('no text color rule uses non--ink accent or status tokens', () => {
    const forbidden = /(?<![\w-])color\s*:\s*var\(\s*(--(?:accent|danger|overdue|success|warning|h-ok|h-warn|h-fail))(?![\w-])/g;
    const hits: string[] = [];
    for (const full of walkStyleFiles(SRC_DIR)) {
      const rel = relative(SRC_DIR, full).replace(/\\/g, '/');
      const css = extractCss(full, readFileSync(full, 'utf8'));
      for (const m of css.matchAll(forbidden)) hits.push(`${rel}: color: var(${m[1]})`);
    }
    expect(hits).toEqual([]);
  });
});

describe('Raw hex literal guard', () => {
  // Files whose purpose is inherently fixed-colour previews or dark media chrome.
  const ALLOWLISTED_FILES = new Set([
    'components/settings/Appearance.svelte', // theme miniature preview swatches
    'components/task/MediaViewer.svelte', // dark media viewer overlay
  ]);

  // Existing out-of-scope raw hex literals (white-on-fill declarations, data/space swatches,
  // PDF viewer backdrop, and dynamic swatch darkening). Any new raw hex outside this exact
  // count per file fails the test.
  const ALLOWLISTED_COUNTS: Record<string, number> = {
    'app.css': 19,
    'board.css': 4,
    'chat.css': 4,
    'components/ArchivePage.svelte': 1,
    'components/agents/AgentManage.svelte': 1,
    'components/docs/DocsHub.svelte': 1,
    'components/task/ActivityPanel.svelte': 1,
    'components/task/StatusPicker.svelte': 1,
    'docs.css': 8,
    'members.css': 1,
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
