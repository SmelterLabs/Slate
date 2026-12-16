import { describe, expect, it } from 'vitest';
import { moreDestination } from './collaboration';
import { taskBodyFromSelection } from './docs';
import { renderMarkdown } from './markdown';
import { extractTaskSources } from './task-source';

describe('navigation promotion', () => {
  it('promotes Docs and Agents out of More while keeping Archive secondary', () => {
    expect(moreDestination('docs')).toBe(false);
    expect(moreDestination('agents')).toBe(false);
    expect(moreDestination('home')).toBe(false);
    expect(moreDestination('archive')).toBe(true);
    expect(moreDestination(null)).toBe(false);
  });
});

describe('taskBodyFromSelection', () => {
  it('preserves full multi-line and markdown selection text', () => {
    const sel = '  - [ ] Check the **pump** pressure\r\n  - Record baseline reading  \n';
    expect(taskBodyFromSelection(sel)).toBe('- [ ] Check the **pump** pressure\n  - Record baseline reading');
    expect(taskBodyFromSelection('   \n  ')).toBe('');
  });
});

describe('extractTaskSources', () => {
  const docsById = {
    Doc123456789: { id: 'Doc123456789', title: 'Launch Plan', icon: '🚀' },
  };
  const channels = [
    { key: 'list:L1', kind: 'list' as const, name: 'Todo' },
    { key: 'agent:A1', kind: 'agent' as const, name: 'My Agent' },
  ];

  it('extracts clickable doc span and chat thread back-links when viewer has access', () => {
    const docSources = extractTaskSources(
      {
        body_md: 'Follow up\n\nFrom doc [[doc:Doc123456789]]',
        source: { kind: 'doc', doc_id: 'Doc123456789', quote: 'Ship v1 checklist' },
      },
      { docsById, channels },
    );
    expect(docSources[0]).toEqual({
      kind: 'doc',
      label: 'Launch Plan',
      icon: '🚀',
      href: '#/docs/Doc123456789?quote=Ship%20v1%20checklist',
      quote: 'Ship v1 checklist',
    });

    const chatSources = extractTaskSources(
      {
        body_md: '> Please fix\n\nFrom [[chat:list:L1?thread=M99]]',
        source: null,
      },
      { docsById, channels },
    );
    expect(chatSources).toEqual([
      {
        kind: 'chat',
        label: '#Todo · thread',
        href: '#/chat/list:L1?thread=M99',
        channel: 'list:L1',
        threadId: 'M99',
      },
    ]);
  });

  it('respects viewer permissions and omits inaccessible docs or channels', () => {
    const hidden = extractTaskSources(
      {
        body_md: 'From doc [[doc:SecretDoc123]] and [[chat:section:PrivateSec?thread=M1]]',
        source: { kind: 'doc', doc_id: 'SecretDoc123', quote: 'Confidential' },
      },
      { docsById, channels },
    );
    expect(hidden).toEqual([]);
  });

  it('falls back to legacy chat origin text when channel name uniquely matches', () => {
    const legacy = extractTaskSources(
      {
        body_md: '> Check logs\n\nFrom #Todo chat, posted by alex.',
        source: null,
      },
      { docsById, channels },
    );
    expect(legacy).toEqual([
      {
        kind: 'chat',
        label: '#Todo',
        href: '#/chat/list:L1',
        channel: 'list:L1',
        threadId: null,
      },
    ]);
  });
});

describe('chat markdown ref token', () => {
  it('renders accessible chat tokens with live names and hides inaccessible ones', () => {
    const html = renderMarkdown('See [[chat:list:L1?thread=M5]] and [[chat:section:Sec999]]', {
      refs: { chat: (k) => (k === 'list:L1' ? '#Todo' : undefined) },
    });
    expect(html).toContain('<a class="chat-ref" href="#/chat/list%3AL1?thread=M5">#Todo · thread</a>');
    expect(html).toContain('<a class="chat-ref" href="#/chat/section%3ASec999">a chat</a>');
  });
});
