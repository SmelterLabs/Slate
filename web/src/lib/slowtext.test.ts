// Text anyone can post is rendered in time that grows with its length: a crafted message must
// not freeze or crash the tab of everyone who opens the chat, card or page that shows it.
import { describe, expect, it } from 'vitest';
import { commentFiles } from './activity';
import { headings, renderDoc, slug } from './docmd';
import { renderMarkdown } from './markdown';
import { heading, isTableSep, renderInline } from './mdcore';
import { extractTaskSources } from './task-source';
import { growsWithLength } from '../test-speed';

describe('slow text', () => {
  it('a NUL in the text cannot fake a placeholder', () => {
    const html = growsWithLength(renderInline, (n) => '[\u00000\u0000](https://a.example/)'.repeat(n), 64);
    expect(html.length).toBeLessThan(10_000);
    expect(html).not.toContain('\u0000');
    expect(renderMarkdown('x\u0000y')).toBe('<p>xy</p>');
  });

  it('a long heading line is read once and reads as before', () => {
    growsWithLength(renderMarkdown, (n) => '# ' + 'a '.repeat(n) + '\n## ' + ' '.repeat(2 * n) + 'x', 4000);
    growsWithLength(heading, (n) => '# a' + '#'.repeat(n) + 'x', 20_000);
    expect(heading('## Title ##')).toEqual([2, 'Title']);
    expect(heading('### C#')).toEqual([3, 'C']);
    expect(heading('#nospace')).toBeNull();
    expect(headings('# One\n```\n# not\n```\n## Two').map((h) => [h.level, h.text])).toEqual([
      [1, 'One'],
      [2, 'Two'],
    ]);
  });

  it('table rules, links, URLs and slugs are linear', () => {
    growsWithLength(isTableSep, (n) => '--' + ' '.repeat(n) + 'x', 20_000);
    expect(isTableSep('| --- | :--: | --: |')).toBe(true);
    expect(isTableSep('--- | x')).toBe(false);
    expect(isTableSep('|')).toBe(false);
    growsWithLength(renderInline, (n) => '['.repeat(n), 20_000);
    growsWithLength((text) => renderInline(text, { image: () => '' }), (n) => '!['.repeat(n), 20_000);
    const url = growsWithLength(renderInline, (n) => 'https://a.example/' + ')'.repeat(n), 20_000);
    expect(url).toContain('href="https://a.example/"');
    expect(renderInline('see https://a.example/x_(y).')).toContain('href="https://a.example/x_(y)"');
    growsWithLength(slug, (n) => '<'.repeat(n), 20_000);
  });

  it('a long attachment line is matched once', () => {
    const files = [{ filename: 'shot.png' }];
    growsWithLength((text) => commentFiles(text, files), (n) => '📎 a' + ' '.repeat(n) + 'x', 50_000);
    expect(commentFiles('note\n📎 shot.png', files)).toEqual({ text: 'note', files });
  });

  it('a list, numbered or heading line may hold a line separator', () => {
    for (const mark of ['- ', '1. ', '# ']) {
      const line = (n: number) => mark + ' '.repeat(n) + 'a'.repeat(n) + '\u2028x';
      expect(growsWithLength(renderMarkdown, line, 60_000)).toContain('a\u2028x');
    }
    expect(renderMarkdown('- one\u2028two')).toBe('<ul><li>one\u2028two</li></ul>');
    expect(renderMarkdown('- [x]   one')).toBe(renderMarkdown('- [x] one'));
  });

  it('a link or image whose URL is never closed is read once', () => {
    growsWithLength(renderInline, (n) => '[a]('.repeat(n), 50_000);
    growsWithLength((text) => renderInline(text, { image: () => '' }), (n) => '![a]('.repeat(n), 40_000);
    growsWithLength((text) => renderDoc(text, { task: () => null, doc: () => null }), (n) => '![a]('.repeat(n), 100_000);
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
    const chat = (n: number) => (row(60, 'a') + row(60, '--') + '|\n'.repeat(300) + '\n').repeat(n);
    const html = growsWithLength(renderMarkdown, chat, 24); // about 22,000 characters
    expect(html.split('<td').length).toBeLessThan(20_000);
    // More columns than a page can show: the lines stay text.
    const wide = growsWithLength(renderMarkdown, (n) => row(n, 'a') + row(n, '--') + '|\n'.repeat(n), 5000);
    expect(wide).not.toContain('<table');
    // A short row is filled up to the header.
    expect(renderMarkdown('|a|b|\n|--|--|\n|1|').split('<td')).toHaveLength(3);
  });

  it('chat references in a task description are found in one pass', () => {
    const ctx = { docsById: {}, channels: [{ key: 'list:abc123', kind: 'list' as const, name: 'Quotes' }] };
    const sources = (body_md: string) => extractTaskSources({ body_md, source: null, source_chat: null }, ctx);
    expect(growsWithLength(sources, (n) => '[[chat:'.repeat(n), 28_000)).toEqual([]);
    expect(growsWithLength(sources, (n) => 'From #'.repeat(n), 33_000)).toEqual([]);
    expect(sources('see [[chat:list:abc123?thread=m1]]').map((l) => l.threadId)).toEqual(['m1']);
    expect(sources('From #Quotes chat, posted by alex').map((l) => l.channel)).toEqual(['list:abc123']);
  });
});
