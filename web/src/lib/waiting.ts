// What the top-right Messages pill (WaitingBell.svelte) shows: unread chats (agent DMs and
// channels) and unread explicit @mentions across chat, task comments and docs. Card Asks and
// waits live in the Needs you pill (lib/attention.ts); routine card comments and watching
// activity stay in the Inbox. Pure: type-only imports so Node unit tests need no DOM.

import type { Channel } from './chat';
import type { InboxEntry, InboxGroup } from './inbox.svelte';
import type { SlateEvent } from './types';

export interface Waiting {
  /** Unread explicit @mentions across chat, task comments and docs. */
  tags: number;
  /** Unread chat messages (agent DMs and channels) that are not @mentions. */
  messages: number;
}

export interface UnreadChatRow {
  channel: Channel;
  label: string;
  unread: number;
  mentions: number;
  thread: string | null;
  preview: string;
}

/** Whether `e` is an unread explicit @mention (not a card Ask, which lives in Needs you). */
export function isDirectMention(e: InboxEntry): boolean {
  if (e.read || e.reason !== 'mention') return false;
  const source = e.originalEvent ?? e.event;
  return source.type !== 'comment.assigned';
}

function escalatedTargetId(e: InboxEntry): string | null {
  if (e.event.type !== 'inbox.escalated') return null;
  return e.originalEvent?.id ?? ((e.event.after ?? {}) as { event_id?: string }).event_id ?? null;
}

/** Unread direct @mentions with escalations deduped when the original entry is still unread. */
export function unreadDirectMentions(entries: InboxEntry[]): InboxEntry[] {
  const unreadIds = new Set(entries.filter((e) => !e.read).map((e) => e.event.id));
  return entries.filter((e) => {
    if (!isDirectMention(e)) return false;
    const target = escalatedTargetId(e);
    return !target || !unreadIds.has(target);
  });
}

export function waitingCounts(entries: InboxEntry[], channels: Channel[]): Waiting {
  let tags = 0;
  let messages = 0;
  const known = new Set(channels.map((c) => c.key));
  for (const c of channels) {
    tags += c.mentions;
    messages += Math.max(0, c.unread - c.mentions);
  }
  for (const e of unreadDirectMentions(entries)) {
    if (e.channel) {
      if (!known.has(e.channel)) tags++;
    } else {
      tags++;
    }
  }
  return { tags, messages };
}

/** One clean plain-text line from a comment, doc mention or chat message event. */
export function mentionPreview(ev: SlateEvent, max = 90): string {
  const after = (ev.after ?? {}) as { body_md?: string; excerpt?: string };
  const raw = after.body_md ?? after.excerpt ?? '';
  const clean = raw
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[*_~`#>]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  return clean.length > max ? `${clean.slice(0, max - 1)}…` : clean;
}

/** Unread @mention groups on cards and docs (chat mentions ride on their channel row). */
export function cardAndDocMentions(entries: InboxEntry[]): InboxGroup[] {
  const groups = new Map<string, InboxGroup>();
  for (const e of unreadDirectMentions(entries)) {
    if (e.channel) continue;
    const docId = e.doc_id ?? null;
    const itemId = e.event.item_id ?? e.originalEvent?.item_id ?? null;
    const key = itemId ?? (docId ? `doc:${docId}` : e.event.id);
    let g = groups.get(key);
    if (!g) {
      g = {
        itemId,
        title: e.item_title ?? (docId ? 'A doc' : 'A task'),
        listId: e.list_id,
        channel: null,
        docId,
        entries: [],
        unread: 0,
        latest: e.event.at,
      };
      groups.set(key, g);
    }
    g.entries.push(e);
    g.unread++;
  }
  return [...groups.values()];
}

/** Channels with unread messages, ordered: @mentions first, then agent DMs, then channels. */
export function unreadChats(channels: Channel[], entries: InboxEntry[]): UnreadChatRow[] {
  const chatMentions = new Map<string, InboxEntry[]>();
  for (const e of unreadDirectMentions(entries)) {
    if (!e.channel) continue;
    const list = chatMentions.get(e.channel) ?? [];
    list.push(e);
    chatMentions.set(e.channel, list);
  }
  const seen = new Set<string>();
  const rows: UnreadChatRow[] = [];

  const pushRow = (c: Channel, matched: InboxEntry[] | undefined) => {
    const first = matched?.[0];
    const mentions = Math.max(c.mentions, matched?.length ?? 0);
    const unread = Math.max(c.unread, mentions);
    if (unread <= 0) return;
    const source = first ? (first.originalEvent ?? first.event) : null;
    const after = (source?.after ?? {}) as { id?: string; parent_id?: string | null };
    const mentionThread =
      first && first.event.type !== 'inbox.escalated' ? (after.parent_id ?? after.id ?? source?.subject_id ?? null) : null;
    rows.push({
      channel: c,
      label: c.kind === 'agent' ? c.name : `#${c.name}`,
      unread,
      mentions,
      thread: mentionThread ?? c.first_unread_thread_id ?? null,
      preview: source ? mentionPreview(source) : '',
    });
  };

  for (const c of channels) {
    seen.add(c.key);
    pushRow(c, chatMentions.get(c.key));
  }
  for (const [key, matched] of chatMentions) {
    if (seen.has(key)) continue;
    const isAgent = key.startsWith('agent:');
    const rawName = (matched[0].item_title ?? key).replace(/^#|^chat with /i, '');
    pushRow(
      {
        key,
        kind: isAgent ? 'agent' : key.startsWith('section:') ? 'section' : key.startsWith('list:') ? 'list' : 'general',
        name: rawName,
        list_id: null,
        section_id: null,
        position: 999,
        unread: matched.length,
        mentions: matched.length,
        last_message_id: null,
        last_message_at: null,
      },
      matched,
    );
  }

  const rank = (r: UnreadChatRow) => (r.mentions > 0 ? 0 : r.channel.kind === 'agent' ? 1 : 2);
  return rows.sort((a, b) => rank(a) - rank(b) || a.channel.position - b.channel.position);
}
