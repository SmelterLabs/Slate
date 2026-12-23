// Text anyone can post is rendered in time that grows with its length: a crafted message must
// not freeze or crash the tab of everyone who opens the chat, card or page that shows it.
import { describe, expect, it } from 'vitest';
import { commentFiles } from './activity';
import { headings, renderDoc, slug } from './docmd';
import { renderMarkdown } from './markdown';
import { heading, isTableSep, renderInline } from './mdcore';
import { extractTaskSources } from './task-source';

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

  it('a list, numbered or heading line may hold a line separator', () => {
    for (const mark of ['- ', '1. ', '# ']) {
      const line = mark + ' '.repeat(60_000) + 'a'.repeat(60_000) + '\u2028x';
      expect(timed(() => renderMarkdown(line))).toContain('a\u2028x');
    }
    expect(renderMarkdown('- one\u2028two')).toBe('<ul><li>one\u2028two</li></ul>');
    expect(renderMarkdown('- [x]   one')).toBe(renderMarkdown('- [x] one'));
  });

  it('a link or image whose URL is never closed is read once', () => {
    timed(() => renderInline('[a]('.repeat(50_000)));
    timed(() => renderInline('![a]('.repeat(40_000), { image: () => '' }));
    timed(() => renderDoc('![a]('.repeat(100_000), { task: () => null, doc: () => null }));
    const long = `https://a.example/${'x'.repeat(5000)}`;
    expect(renderInline(`[a](${long})`)).toContain(`href="${long}"`);
    expect(renderInline('[a](no [b](https://b.example/) c')).toContain('[a](no <a href="https://b.example/"');
    expect(renderInline('[a](https://a.example/[b](https://b.example/)')).toContain('href="https://a.example/[b](https://b.example/"');
    expect(renderInline('[]() [a]() x')).toBe('[]() [a]() x');
  });

  it('a run no word is as long as is marked, for the browser to draw plainly', () => {
    expect(renderInline('[a]('.repeat(125))).toMatch(/^<span class="unbroken">.*<\/span>$/);
    expect(renderInline('an ordinary sentence -> with an arrow. '.repeat(100))).not.toContain('unbroken');
  });

  it('a table grows with its text, not with columns times rows', () => {
    const row = (n: number, c: string) => `|${`${c}|`.repeat(n)}\n`;
    const chat = (row(60, 'a') + row(60, '--') + '|\n'.repeat(300) + '\n').repeat(20); // about 18,000 characters
    const html = timed(() => renderMarkdown(chat));
    expect(html.split('<td').length).toBeLessThan(20_000);
    // More columns than a page can show: the lines stay text.
    const wide = timed(() => renderMarkdown(row(5000, 'a') + row(5000, '--') + '|\n'.repeat(5000)));
    expect(wide).not.toContain('<table');
    // A short row is filled up to the header.
    expect(renderMarkdown('|a|b|\n|--|--|\n|1|').split('<td')).toHaveLength(3);
  });

  it('chat references in a task description are found in one pass', () => {
    const ctx = { docsById: {}, channels: [{ key: 'list:abc123', kind: 'list' as const, name: 'Quotes' }] };
    const sources = (body_md: string) => extractTaskSources({ body_md, source: null, source_chat: null }, ctx);
    expect(timed(() => sources('[[chat:'.repeat(28_000)))).toEqual([]);
    expect(timed(() => sources('From #'.repeat(33_000)))).toEqual([]);
    expect(sources('see [[chat:list:abc123?thread=m1]]').map((l) => l.threadId)).toEqual(['m1']);
    expect(sources('From #Quotes chat, posted by alex').map((l) => l.channel)).toEqual(['list:abc123']);
  });
});
