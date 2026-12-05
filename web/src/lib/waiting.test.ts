import { describe, expect, it } from 'vitest';
import type { Channel } from './chat';
import type { InboxEntry } from './inbox.svelte';
import { cardAndDocMentions, mentionPreview, unreadChats, waitingCounts } from './waiting';

function entry(
  reason: InboxEntry['reason'],
  opts: {
    id?: string;
    type?: string;
    read?: boolean;
    itemId?: string | null;
    title?: string | null;
    channel?: string | null;
    docId?: string | null;
    after?: Record<string, unknown>;
    originalEvent?: InboxEntry['event'];
  } = {},
): InboxEntry {
  const id = opts.id ?? Math.random().toString(36).slice(2);
  const type = opts.type ?? 'item.commented';
  const channel = opts.channel ?? (type.startsWith('message.') ? 'general' : null);
  const itemId = opts.itemId !== undefined ? opts.itemId : channel || opts.docId ? null : 'i1';
  return {
    event: {
      id,
      type,
      item_id: itemId,
      actor_id: 'a1',
      at: '2026-12-05T12:00:00Z',
      after: opts.after ?? { body_md: '@alex which colour?' },
    } as InboxEntry['event'],
    reason,
    read: opts.read ?? false,
    item_title: opts.title !== undefined ? opts.title : 'Pick the paint',
    list_id: itemId ? 'l1' : null,
    channel,
    doc_id: opts.docId ?? null,
    originalEvent: opts.originalEvent,
  };
}

function channel(
  key: string,
  unread: number,
  mentions = 0,
  kind: Channel['kind'] = key.startsWith('agent:') ? 'agent' : 'general',
  name = key === 'general' ? 'General' : 'My Agent',
): Channel {
  return { key, kind, name, list_id: null, section_id: null, position: 0, unread, mentions, last_message_id: null, last_message_at: null };
}

describe('waitingCounts', () => {
  it('counts only unread @mentions and unread chats, ignoring routine card comments and activity', () => {
    const c = waitingCounts(
      [
        entry('mention'),
        entry('comment'),
        entry('reply'),
        entry('watching'),
        entry('status'),
        entry('assigned'),
        entry('waiting'),
        entry('due'),
        entry('mention', { type: 'comment.assigned' }), // card Ask lives in Needs you
        entry('mention', { type: 'item.mentioned', read: true }),
      ],
      [],
    );
    expect(c).toEqual({ tags: 1, messages: 0 });
  });

  it('counts a chat mention once as a tag and plain unread chats (including agent DMs) as messages', () => {
    const c = waitingCounts(
      [
        entry('mention', { type: 'message.posted', channel: 'general' }),
        entry('reply', { type: 'message.posted', channel: 'general' }),
      ],
      [channel('general', 4, 1), channel('agent:A1', 2, 0)],
    );
    // 4 unread in #General (1 @mention + 3 plain) + 2 unread in agent DM = 1 tag, 5 messages.
    expect(c).toEqual({ tags: 1, messages: 5 });
  });

  it('does not double-count an escalated @mention when the original entry is still unread', () => {
    const orig = entry('mention', { id: 'ev1', itemId: 'i1' });
    const esc = entry('mention', {
      id: 'ev2',
      type: 'inbox.escalated',
      itemId: 'i1',
      after: { event_id: 'ev1', reason: 'mention' },
      originalEvent: orig.event,
    });
    expect(waitingCounts([esc, orig], [])).toEqual({ tags: 1, messages: 0 });
  });
});

describe('cardAndDocMentions', () => {
  it('returns only unread card and doc @mentions, excluding card Asks, chat rows, and routine card noise', () => {
    const groups = cardAndDocMentions([
      entry('mention', { itemId: 'i1', title: 'Paint card' }),
      entry('mention', { type: 'doc.mentioned', docId: 'd1', itemId: null, title: 'Spec doc', after: { excerpt: 'check @alex' } }),
      entry('mention', { type: 'comment.assigned', itemId: 'i2', title: 'Assigned ask' }),
      entry('mention', { type: 'message.posted', channel: 'general', title: '#General' }),
      entry('comment', { itemId: 'i3', title: 'Routine agent report' }),
      entry('watching', { itemId: 'i4', title: 'Watched card' }),
    ]);
    expect(groups.map((g) => g.title)).toEqual(['Paint card', 'Spec doc']);
  });
});

describe('unreadChats', () => {
  it('orders channels with @mentions first, then agent DMs, then other unread channels with clear labels', () => {
    const rows = unreadChats(
      [
        channel('list:L1', 3, 0, 'list', 'Todo'),
        channel('agent:A1', 1, 0, 'agent', 'My Agent'),
        channel('general', 2, 1, 'general', 'General'),
        channel('list:L2', 0, 0, 'list', 'Quiet'),
      ],
      [entry('mention', { type: 'message.posted', channel: 'general', after: { id: 'm9', parent_id: 'm1', body_md: 'hey @alex thoughts?' } })],
    );
    expect(rows.map((r) => r.channel.key)).toEqual(['general', 'agent:A1', 'list:L1']);
    expect(rows[0]).toMatchObject({ label: '#General', mentions: 1, unread: 2, thread: 'm1', preview: 'hey @alex thoughts?' });
    expect(rows[1]).toMatchObject({ label: 'My Agent', mentions: 0, unread: 1 });
    expect(rows[2]).toMatchObject({ label: '#Todo', mentions: 0, unread: 3 });
  });
});

describe('mentionPreview', () => {
  it('strips markdown formatting into a clean one-line snippet', () => {
    const ev = entry('mention', { after: { body_md: '**Hey** `@alex`   can you\ncheck this?' } }).event;
    expect(mentionPreview(ev)).toBe('Hey @alex can you check this?');
  });
});
