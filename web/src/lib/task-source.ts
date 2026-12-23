// Pure, permission-respecting extraction of originating Doc span and Chat thread back-links
// for a task. Every resolved link is gated against the viewer's own access-filtered docs index
// (`docsById`, `inDocs`) and accessible channels (`channels`) so private titles or channels
// never leak to viewers without access.
import { chatHref, isAgentChat, type Channel } from './chat';
import type { DocSummary } from './docs';
import { CHAT_TOKEN } from './markdown';
import type { Item } from './types';

export interface TaskSourceLink {
  kind: 'doc' | 'chat';
  label: string;
  href: string;
  icon?: string | null;
  quote?: string | null;
  /** Chat channel key when `kind === 'chat'`. */
  channel?: string;
  /** Chat thread root id when `kind === 'chat'`. */
  threadId?: string | null;
}

export interface TaskSourceContext {
  docsById: Record<string, Pick<DocSummary, 'id' | 'title' | 'icon'>>;
  inDocs?: Pick<DocSummary, 'id' | 'title' | 'icon'>[];
  channels: Pick<Channel, 'key' | 'kind' | 'name'>[];
}

const DOC_TOKEN_RE = /\[\[doc:([0-9A-Za-z]{12})\]\]/g;
const CHAT_HASH_RE = /#\/chat\/([A-Za-z0-9:_-]+)(?:\?thread=([0-9A-Za-z]+))?/g;
/** The name is bounded so text full of `From #` is read once; a list or section name is shorter. */
const FROM_CHAT_RE = /From #([^\n]{1,200}?) chat, posted by /;

function docHref(id: string, quote?: string | null): string {
  const q = quote?.trim();
  return q ? `#/docs/${id}?quote=${encodeURIComponent(q.slice(0, 120))}` : `#/docs/${id}`;
}

export function extractTaskSources(
  item: Pick<Item, 'body_md' | 'source' | 'source_chat'>,
  ctx: TaskSourceContext,
): TaskSourceLink[] {
  const out: TaskSourceLink[] = [];
  const seen = new Set<string>();
  const channelByKey = new Map(ctx.channels.map((c) => [c.key, c]));

  const push = (link: TaskSourceLink) => {
    if (seen.has(link.href)) return;
    seen.add(link.href);
    out.push(link);
  };

  const addDoc = (docId: string, quote?: string | null) => {
    const doc = ctx.docsById[docId] ?? ctx.inDocs?.find((d) => d.id === docId);
    if (!doc) return; // viewer does not have access to this doc
    push({
      kind: 'doc',
      label: doc.title,
      icon: doc.icon ?? '📄',
      href: docHref(doc.id, quote),
      quote: quote?.trim() || null,
    });
  };

  const addChat = (key: string, threadId?: string | null) => {
    const ch = channelByKey.get(key);
    if (!ch) return; // viewer does not have access to this channel
    const baseLabel = isAgentChat(ch.key) || ch.kind === 'agent' ? ch.name : `#${ch.name}`;
    push({
      kind: 'chat',
      label: threadId ? `${baseLabel} · thread` : baseLabel,
      href: chatHref(ch.key, threadId ?? null),
      channel: ch.key,
      threadId: threadId ?? null,
    });
  };

  // 1. Structured source metadata from the server (when present)
  if (item.source?.kind === 'doc' && item.source.doc_id) {
    addDoc(item.source.doc_id, item.source.quote);
  } else if (item.source?.kind === 'chat' && item.source.channel) {
    addChat(item.source.channel, item.source.thread_id ?? item.source.message_id ?? null);
  }
  if (item.source_chat?.channel) {
    addChat(
      item.source_chat.channel,
      item.source_chat.thread_id ?? item.source_chat.message_id ?? null,
    );
  }

  // 2. Access-filtered docs embedding this task (`GET /docs?embeds=<id>`)
  for (const d of ctx.inDocs ?? []) {
    addDoc(d.id);
  }

  // 3. Explicit doc & chat tokens/links in the task description
  const body = item.body_md ?? '';
  for (const m of body.matchAll(DOC_TOKEN_RE)) {
    addDoc(m[1]);
  }
  let foundChat = out.some((l) => l.kind === 'chat');
  for (const m of body.matchAll(CHAT_TOKEN)) {
    const before = out.length;
    addChat(m[1], m[2] ?? null);
    if (out.length > before) foundChat = true;
  }
  for (const m of body.matchAll(CHAT_HASH_RE)) {
    const before = out.length;
    addChat(m[1], m[2] ?? null);
    if (out.length > before) foundChat = true;
  }

  // 4. Fallback for legacy chat-created tasks (`From #<name> chat, posted by ...`)
  if (!foundChat) {
    const m = FROM_CHAT_RE.exec(body);
    if (m) {
      const name = m[1].trim();
      const matches = ctx.channels.filter((c) => c.name === name);
      if (matches.length === 1) {
        addChat(matches[0].key, null);
      }
    }
  }

  return out;
}
