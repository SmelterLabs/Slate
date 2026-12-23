// Svelte scopes a component's <style>, but app.css still styles any element with a global class.
// `.row` (the List layout's row grid) and `.card` (a board card) break a component that
// reuses the name for an inner wrapper (docs/design-system.md, "Scoped class names").
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { sharedClasses } from './globalcss';

const RESERVED = ['row', 'card'];
const root = join(__dirname, '..', 'components');

function svelteFiles(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((e) =>
    e.isDirectory() ? svelteFiles(join(dir, e.name)) : e.name.endsWith('.svelte') ? [join(dir, e.name)] : [],
  );
}

describe('component styles', () => {
  it('do not redefine the global layout classes', () => {
    const offenders: string[] = [];
    for (const file of svelteFiles(root)) {
      const raw = /<style[^>]*>([\s\S]*?)<\/style>/.exec(readFileSync(file, 'utf8'))?.[1] ?? '';
      const style = raw.replace(/\/\*[\s\S]*?\*\//g, '');
      for (const name of RESERVED) {
        if (new RegExp(`(^|[\\s,}])\\.${name}(?![\\w-])`, 'm').test(style)) offenders.push(`${file}: .${name}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});

// The global sheets load in one order (main.ts), so when two of them style the same class on its
// own, the later one restyles the other's elements everywhere. A class name belongs to one
// feature; a sheet that restyles another's element on purpose is listed here with the reason.
const LAYERED: Record<string, string> = {
  pill: 'board.css restyles the card pills app.css defines',
  'status-pill': 'board.css restyles the status pill app.css defines',
  'chip-btn': 'design.css restyles the board.css chip button',
};

describe('global stylesheets', () => {
  it('do not style one class name for two features', () => {
    const clashes = [...sharedClasses()]
      .filter(([name]) => !(name in LAYERED))
      .map(([name, files]) => `.${name}: ${files.join(', ')}`);
    expect(clashes).toEqual([]);
  });

  it('keep mobile, dark-mode, and control invariants aligned across stylesheets and components', () => {
    const src = (rel: string) => readFileSync(join(__dirname, '..', rel), 'utf8');
    const appCss = src('app.css');
    const chatCss = src('chat.css');
    const workCss = src('work.css');
    const needsBadge = src('components/NeedsBadge.svelte');
    const docPrev = src('components/files/DocumentPreview.svelte');
    const turnBanner = src('components/task/TurnBanner.svelte');
    const homePage = src('components/work/HomePage.svelte');

    // Topbar responsive rules live in app.css and never hide .topbar .where on small phones.
    expect(chatCss).not.toContain('.topbar');
    expect(appCss).not.toMatch(/\.topbar\s+\.where\s*\{[^}]*display:\s*none/);

    // Coarse-pointer targets keep .select/.check compact with a 44px ::after (22px less its 1px borders, plus 12px a side) and exclude checkboxes/radios from 44px inflation.
    expect(appCss).toMatch(/\.select::after,\s*\.check::after\s*\{[^}]*inset:\s*-12px/);
    expect(appCss).toContain("input:not([type='hidden'], [type='checkbox'], [type='radio'])");

    // NeedsBadge breakpoint matches the 760px phone shell breakpoint.
    expect(needsBadge).toContain('@media (max-width: 760px)');
    expect(needsBadge).not.toContain('@media (max-width: 720px)');

    // Command palette subtracts the virtual keyboard inset.
    expect(workCss).toContain('calc(100dvh - 24px - var(--kb, 0px))');

    // DocumentPreview chrome uses theme tokens (only .docprev-page paper canvas stays white).
    expect(docPrev).toMatch(/\.docprev\s*\{[^}]*background:\s*var\(--bg\)/);
    expect(docPrev).toMatch(/\.docprev-tabs\s*\{[^}]*background:\s*var\(--panel\)/);
    expect(docPrev).toMatch(/\.docprev-sheet\s*\{[^}]*background:\s*var\(--card\)/);
    expect(docPrev).toMatch(/\.docprev-text\s*\{[^}]*background:\s*var\(--panel\)/);

    // TurnBanner quick-answer option chips use .secondary.
    expect(turnBanner).toMatch(/class="secondary"\s+data-answer-option=/);

    // HomePage stat tiles are all interactive (<a> or <button>), never static <div>.
    expect(homePage).not.toContain('<div class="work-tile"');
  });
});
