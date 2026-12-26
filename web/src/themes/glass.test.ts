// Quiet glass: the shape sheet holds no colour, every palette fills every colour role, nothing
// reaches the Classic style, and text stays readable on every surface it can sit on.
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { NEEDS } from '../lib/attention';
import { TAG_PALETTE } from '../lib/cards';

const read = (name: string) =>
  readFileSync(new URL(name, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
const shape = read('./glass.css');
const palettes = { dark: read('./glass-dark.css'), light: read('./glass-light.css') };
const classic = read('../design.css');

/** The custom properties declared in the first block whose selector contains `selector`. */
function block(css: string, selector: string): Record<string, string> {
  const at = css.indexOf(selector);
  if (at < 0) throw new Error(`no block for ${selector}`);
  const body = css.slice(css.indexOf('{', at) + 1, css.indexOf('\n}', at));
  const out: Record<string, string> = {};
  for (const m of body.matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[m[1]] = m[2].trim().replace(/\s+/g, ' ');
  return out;
}

// The colours each scheme draws with: Classic's tokens, then the glass palette over them.
const tokens = {
  dark: { ...block(classic, ':root {'), ...block(palettes.dark, "[data-scheme='dark']") },
  light: {
    ...block(classic, ':root {'),
    ...block(classic, ":root[data-scheme='light']"),
    ...block(palettes.light, "[data-scheme='light']"),
  },
};

type Rgba = [number, number, number, number];

function parse(value: string, vars: Record<string, string>): Rgba {
  const v = value.trim();
  const ref = /^var\((--[\w-]+)\)$/.exec(v);
  if (ref) return parse(vars[ref[1]], vars);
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
/** color-mix(in srgb, a p%, b): the channels mix as written, so does the alpha. */
const mix = (a: Rgba, p: number, b: Rgba): Rgba => [0, 1, 2, 3].map((i) => a[i] * p + b[i] * (1 - p)) as Rgba;
const lum = (c: Rgba) => {
  const lin = (x: number) => ((x /= 255) <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4);
  return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
};
const contrast = (fg: Rgba, bg: Rgba) => {
  const [a, b] = [lum(fg), lum(bg)].sort((x, y) => y - x);
  return (a + 0.05) / (b + 0.05);
};

describe('Quiet glass shape sheet', () => {
  it('writes no colour of its own', () => {
    const literal =
      /#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|:\s*(?:white|black|red|green|blue|gray|grey|silver|orange|purple|yellow)\b/i;
    expect(shape.match(literal)?.[0] ?? null).toBeNull();
  });

  it('only ever applies under the Quiet glass style', () => {
    // A selector list splits on its top-level commas, not the ones inside :is() or :not().
    const split = (list: string) => {
      const parts = [''];
      let depth = 0;
      for (const ch of list) {
        depth += ch === '(' ? 1 : ch === ')' ? -1 : 0;
        if (ch === ',' && depth === 0) parts.push('');
        else parts[parts.length - 1] += ch;
      }
      return parts;
    };
    // Rules inside an @media block count too: a selector follows a brace of either kind.
    const selectors = [...shape.matchAll(/(?:^|[{}])\s*([^{}@]+)\{/g)].flatMap((m) => split(m[1]));
    expect(selectors.length).toBeGreaterThan(20);
    for (const sel of selectors) expect(sel.trim()).toMatch(/^:root\[data-style='glass'\]/);
    for (const css of Object.values(palettes)) {
      for (const m of css.matchAll(/(?:^|})\s*([^{}@]+)\{/g))
        expect(m[1].trim()).toMatch(/^:root\[data-style='glass'\]\[data-scheme='(dark|light)'\]$/);
    }
  });

  it('uses a fixed ambient backdrop layer instead of background-attachment: fixed and defines semantic surface tokens', () => {
    expect(shape).not.toMatch(/background-attachment\s*:\s*fixed/i);
    expect(shape).toMatch(/:root\[data-style='glass'\]::before\s*\{[\s\S]*?position:\s*fixed;[\s\S]*?z-index:\s*-1;/);
    const rootGlass = block(shape, ":root[data-style='glass'] {");
    for (const token of ['--surface-card', '--surface-panel', '--surface-float', '--surface-float-blur', '--border-card']) {
      expect(rootGlass[token], token).toBeTruthy();
    }
  });

  it('preserves visible keyboard focus indicators on selects and text inputs (WCAG 2.4.7)', () => {
    expect(shape).toMatch(/select:focus-visible\s*\{[^}]*outline:\s*2px solid var\(--accent\)/);
    expect(shape).toMatch(/textarea,\s*\[contenteditable='true'\]\):focus-visible\s*\{[^}]*box-shadow:\s*inset 0 0 0 2px var\(--accent\)/);
    expect(shape).toMatch(/\.docs-search\):focus-within\s*\{[^}]*box-shadow:\s*inset 0 0 0 2px var\(--accent\)/);
  });

  it('shares the bundled Inter Variable font and feature settings with Classic, with design.css imported first', () => {
    const main = read('../main.ts');
    const cssImports = [...main.matchAll(/^import '\.\/([\w-]+\.css)';/gm)].map((m) => m[1]);
    expect(cssImports[0]).toBe('design.css');
    expect(classic).toContain("'Inter Variable'");
    expect(classic).not.toContain("'Inter var'");
    expect(classic).toContain("font-feature-settings: 'cv11', 'ss01'");
    expect(shape).toContain("font-feature-settings: 'cv11', 'ss01'");
  });

  it('keeps the needs-you ring in every shadow it sets on a card or row', () => {
    const rules = [...shape.matchAll(/([^{}]+)\{([^{}]*)\}/g)].filter(
      ([, sel, body]) => /\.card\.cu|\.row(?![\w-])/.test(sel) && /box-shadow:/.test(body),
    );
    expect(rules.length).toBeGreaterThan(1);
    for (const [, sel, body] of rules) expect(body, sel.trim()).toContain('var(--need-ring)');
  });

  it('applies frosted glass to every floating menu, picker and popover', () => {
    const floatRule = shape.match(/:root\[data-style='glass'\]\s+body\s+:is\(([^)]+)\)\s*\{([^}]+)\}/);
    expect(floatRule, 'floating frosted rule').not.toBeNull();
    const selectors = new Set(floatRule![1].split(',').map((s) => s.trim()));
    const body = floatRule![2];
    expect(body).toContain('background: var(--glass-float)');
    expect(body).toContain('backdrop-filter: var(--g-blur)');

    for (const sel of [
      '.menu-pop',
      '.dd-panel',
      '.datepick-pop',
      '.prio-list',
      '.status-menu',
      '.picker-pop',
      '.watch-pop',
      '.suggest',
      '.mentions',
      '.react-pop',
      '.palette',
      '.sheet',
      '.settings',
      '.picker',
      '.chat-dialog',
      '.chat-pick',
      '.chat-react-pop',
      '.nb-pop',
      '.slash-menu',
      '.doc-linkform',
      '.doc-newtask',
      '.icon-grid',
      '.doc-bubble',
      '.bulk-bar',
      '.chat-panel',
      '.upd-modal',
      '.ai-receipt',
      '.ptr',
    ]) {
      expect(selectors.has(sel), `missing floating selector ${sel}`).toBe(true);
    }
  });

  it('paints the task window frost on .tw::before so nested popovers keep backdrop-filter in Chromium', () => {
    const tw = shape.match(/:root\[data-style='glass'\]\s+\.tw\s*\{([^}]+)\}/);
    const before = shape.match(/:root\[data-style='glass'\]\s+\.tw::before\s*\{([^}]+)\}/);
    expect(tw, '.tw rule').not.toBeNull();
    expect(before, '.tw::before rule').not.toBeNull();
    expect(tw![1]).toContain('isolation: isolate');
    expect(tw![1]).not.toContain('backdrop-filter');
    expect(before![1]).toContain('background: var(--glass-window)');
    expect(before![1]).toContain('backdrop-filter: var(--g-window-blur)');
  });
});

describe('Quiet glass palettes', () => {
  const roles = (css: string) => new Set([...css.matchAll(/(--glass-[\w-]+)\s*:/g)].map((m) => m[1]));

  it('each fills the same set of colour roles, and every role the shape sheet reads', () => {
    const dark = roles(palettes.dark);
    expect([...roles(palettes.light)].sort()).toEqual([...dark].sort());
    for (const m of shape.matchAll(/var\((--glass-[\w-]+)\)/g)) expect(dark.has(m[1]), m[1]).toBe(true);
  });

  for (const scheme of ['dark', 'light'] as const) {
    const t = tokens[scheme];
    const c = (name: string) => parse(`var(${name})`, t);
    const bg = c('--bg');
    // The brightest the lit page gets: the ambient glows painted over a 16:10 window, sampled
    // on a grid. Each is radial-gradient(<w>% <h>% at <x>% <y>%, <colour>, transparent <stop>%),
    // its colour fading linearly to nothing at the stop; the first one listed paints on top.
    const glows = [
      ...t['--glass-ambient'].matchAll(
        /radial-gradient\((\d+)% (\d+)% at (-?\d+)% (-?\d+)%, (rgba?\([^)]+\)), transparent (\d+)%\)/g,
      ),
    ].map((m) => ({ w: +m[1] * 1.6, h: +m[2], x: +m[3] * 1.6, y: +m[4], colour: parse(m[5], t), stop: +m[6] / 100 }));
    expect(glows.length).toBeGreaterThan(0);
    let lit = bg;
    for (let gx = 0; gx <= 160; gx += 2) {
      for (let gy = 0; gy <= 100; gy += 2) {
        const spot = glows.reduceRight((under, g) => {
          const d = Math.hypot((gx - g.x) / g.w, (gy - g.y) / g.h);
          const a = g.colour[3] * Math.max(0, 1 - d / g.stop);
          return over([g.colour[0], g.colour[1], g.colour[2], a], under);
        }, bg);
        if (Math.abs(lum(spot) - lum(bg)) > Math.abs(lum(lit) - lum(bg))) lit = spot;
      }
    }
    // Every surface text can sit on: a page, then the panes and washes that rest on it.
    const stacks: [string, string[]][] = [
      ['page', []],
      ['bar on the page', ['--glass-bar']],
      ['bar on the page, hovered', ['--glass-bar-hover']],
      ['sidebar', ['--glass-panel']],
      ['sidebar, hovered row', ['--glass-panel', '--glass-wash-hover']],
      ['sidebar, selected row', ['--glass-panel', '--glass-selected']],
      ['card', ['--glass-card']],
      ['hovered card', ['--glass-card-hover']],
      ['card in a panel', ['--glass-panel', '--glass-card']],
      ['pressed wash on a card', ['--glass-card', '--glass-wash-active']],
      ['selected card', ['--glass-card', '--glass-selected']],
      ['menu', ['--glass-float']],
      ['menu over a card', ['--glass-card', '--glass-float']],
      ['menu over a selected card', ['--glass-card', '--glass-selected', '--glass-float']],
      ['menu over task window', ['--glass-window', '--glass-float']],
      ['menu, hovered item', ['--glass-float', '--glass-wash-hover']],
      ['task window', ['--glass-window']],
      ['task window over a card', ['--glass-card', '--glass-window']],
      ['task window activity', ['--glass-window', '--glass-wash']],
      ['task window region', ['--glass-window', '--glass-wash', '--glass-wash-hover']],
    ];
    const surfaces = stacks.flatMap(([name, layers]) =>
      [
        ['', bg],
        [' (lit)', lit],
      ].map(([tag, base]) => [`${name}${tag}`, layers.reduce((under, l) => over(c(l), under), base as Rgba)] as const),
    );

    it(`${scheme}: body and dimmed text reach 4.5:1 on every surface`, () => {
      for (const [where, surface] of surfaces) {
        for (const ink of ['--text', '--muted', '--accent-ink'])
          expect(contrast(c(ink), surface), `${ink} on ${where}`).toBeGreaterThanOrEqual(4.5);
      }
    });

    it(`${scheme}: the filled button's label reaches 4.5:1`, () => {
      for (const fill of ['--glass-fill', '--glass-fill-hover'])
        expect(contrast(c('--glass-on-fill'), c(fill)), fill).toBeGreaterThanOrEqual(4.5);
    });

    it(`${scheme}: status and tag tints keep their text readable`, () => {
      const card = over(c('--glass-card'), bg);
      const tinted = (hue: Rgba, p: number, base = card) => over([...hue.slice(0, 3), p] as Rgba, base);
      // The Needs you label sits on cards and rows, also selected, hovered and lit.
      for (const [where, surface] of surfaces.filter(([name]) => /^(page|card|hovered card|selected card)/.test(name)))
        for (const { key } of NEEDS)
          expect(contrast(c('--text'), tinted(c(`--need-${key}`), 0.24, surface)), `needs you ${key} on ${where}`)
            .toBeGreaterThanOrEqual(4.5);
      for (const hex of TAG_PALETTE) {
        const tag = parse(hex, t);
        const ink = mix(tag, 0.4, c('--glass-tint-text'));
        expect(contrast(ink, tinted(tag, 0.2)), `tag ${hex}`).toBeGreaterThanOrEqual(4.5);
      }
    });

    it(`${scheme}: task window stays frosted, denser than menus, readable over tinted cards, and distinct from activity`, () => {
      const floatA = c('--glass-float')[3];
      const win = c('--glass-window');
      expect(floatA).toBeGreaterThanOrEqual(scheme === 'dark' ? 0.65 : 0.75);
      expect(win[3]).toBeGreaterThan(floatA);
      expect(win[3]).toBeLessThan(0.9);

      const left = over(win, bg);
      const activity = over(c('--glass-wash'), left);
      expect(Math.abs(lum(activity) - lum(left))).toBeGreaterThan(0.004);

      const card = over(c('--glass-card'), bg);
      for (const hex of TAG_PALETTE) {
        const tintedCard = over(mix(parse(hex, t), 0.13, c('--glass-card')), bg);
        const overCard = over(win, tintedCard);
        for (const ink of ['--text', '--muted', '--accent-ink']) {
          expect(contrast(c(ink), overCard), `${ink} on task window over tinted card ${hex}`).toBeGreaterThanOrEqual(4.5);
        }
        // Also check over a lit backdrop with a tinted card behind the modal.
        const litTinted = over(mix(parse(hex, t), 0.13, c('--glass-card')), lit);
        const overLitCard = over(win, litTinted);
        for (const ink of ['--text', '--muted', '--accent-ink']) {
          expect(contrast(c(ink), overLitCard), `${ink} on task window over lit tinted card ${hex}`).toBeGreaterThanOrEqual(4.5);
        }
      }
      // Unused variable guard: verify against plain card as well.
      expect(contrast(c('--text'), over(win, card))).toBeGreaterThanOrEqual(4.5);
    });
  }
});
