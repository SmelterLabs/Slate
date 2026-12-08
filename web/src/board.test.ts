// Board layout invariants: the board page takes the height left below the search row so its
// horizontal scrollbar stays in view rather than sitting off the bottom of .main.
import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const read = (name: string) =>
  readFileSync(new URL(name, import.meta.url), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');

const appCss = read('./app.css');
const boardCss = read('./board.css');

function ruleBody(css: string, selector: string): string {
  const at = css.indexOf(selector);
  expect(at, `missing selector ${selector}`).toBeGreaterThanOrEqual(0);
  const open = css.indexOf('{', at);
  const close = css.indexOf('}', open);
  return css.slice(open + 1, close);
}

describe('board horizontal scroll layout', () => {
  it('sizes .list-page.board-mode inside .main as a flex column so the horizontal scrollbar stays in view', () => {
    const main = ruleBody(boardCss, '.main:has(> .list-page.board-mode)');
    expect(main).toMatch(/display:\s*flex;/);
    expect(main).toMatch(/flex-direction:\s*column;/);

    const page = ruleBody(boardCss, '.main > .list-page.board-mode {');
    expect(page).toMatch(/flex:\s*1 1 0;/);
    expect(page).toMatch(/min-height:\s*0;/);
    expect(page).toMatch(/min-width:\s*0;/);
  });

  it('keeps .kanban horizontally scrollable and shrinkable in both axes', () => {
    const baseKanban = ruleBody(appCss, '.kanban {');
    expect(baseKanban).toMatch(/overflow-x:\s*auto;/);

    const boardKanban = ruleBody(boardCss, '.board-mode .kanban {');
    expect(boardKanban).toMatch(/min-height:\s*0;/);
    expect(boardKanban).toMatch(/min-width:\s*0;/);

    const cuBoard = ruleBody(boardCss, '.kanban.cu-board {');
    expect(cuBoard).toMatch(/scrollbar-width:\s*auto;/);
  });
});
