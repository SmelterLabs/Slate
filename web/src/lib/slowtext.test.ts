// Text anyone can post is rendered in time that grows with its length: a crafted message must
// not freeze or crash the tab of everyone who opens the chat, card or page that shows it.
import { describe, expect, it } from 'vitest';
import { commentFiles } from './activity';
import { headings, slug } from './docmd';
import { renderMarkdown } from './markdown';
import { heading, isTableSep, renderInline } from './mdcore';

const FAST_MS = 500; // these inputs took from 1 s to many minutes, or threw, before

function timed<T>(fn: () => T): T {
  const t0 = performance.now();
  const out = fn();
  expect(performance.now() - t0).toBeLessThan(FAST_MS);
  return out;
}

describe('slow text', () => {
  it('a NUL in the text cannot fake a placeholder', () => {
    const faked = '[\u00000\u0000](https://a.example/)'.repeat(60);
    const html = timed(() => renderInline(faked));
    expect(html.length).toBeLessThan(10_000);
    expect(html).not.toContain('\u0000');
    expect(timed(() => renderMarkdown('x\u0000y'))).toBe('<p>xy</p>');
  });

  it('a long heading line is read once and reads as before', () => {
    timed(() => renderMarkdown('# ' + 'a '.repeat(4000) + '\n## ' + ' '.repeat(8000) + 'x'));
    timed(() => heading('# a' + '#'.repeat(20000) + 'x'));
    expect(heading('## Title ##')).toEqual([2, 'Title']);
    expect(heading('### C#')).toEqual([3, 'C']);
    expect(heading('#nospace')).toBeNull();
    expect(headings('# One\n```\n# not\n```\n## Two').map((h) => [h.level, h.text])).toEqual([
      [1, 'One'],
      [2, 'Two'],
    ]);
  });

  it('table rules, links, URLs and slugs are linear', () => {
    timed(() => isTableSep('--' + ' '.repeat(20000) + 'x'));
    expect(isTableSep('| --- | :--: | --: |')).toBe(true);
    expect(isTableSep('--- | x')).toBe(false);
    expect(isTableSep('|')).toBe(false);
    timed(() => renderInline('['.repeat(20000)));
    timed(() => renderInline('![' + 'a'.repeat(20000)));
    const url = timed(() => renderInline('https://a.example/' + ')'.repeat(20000)));
    expect(url).toContain('href="https://a.example/"');
    expect(renderInline('see https://a.example/x_(y).')).toContain('href="https://a.example/x_(y)"');
    timed(() => slug('<'.repeat(20000)));
  });

  it('a long attachment line is matched once', () => {
    const files = [{ filename: 'shot.png' }];
    timed(() => commentFiles('📎' + ' '.repeat(50000) + 'x', files));
    expect(commentFiles('note\n📎 shot.png', files)).toEqual({ text: 'note', files });
  });
});
