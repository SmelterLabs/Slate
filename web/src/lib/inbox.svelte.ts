// The notifications inbox on the board: entries from GET /inbox, the unread count for the nav
// badge, and read/clear. Live: any event from someone else may be news, so the inbox refetches
// (debounced) when one arrives; this account's own inbox.read / inbox.cleared (from another
// device too) refetch at once, so phone and PC always agree.

import { get, post } from './api';
import { changesReference } from './board/events';
import { chatHref } from './chat';
import { describe, type HistoryContext } from './history';
import { board } from './store.svelte';
import type { SlateEvent } from './types';

export type Reason =
  | 'chat'
  | 'mention'
  | 'reply'
  | 'assigned'
  | 'waiting'
  | 'failed'
  | 'stalled'
  | 'due'
  | 'unblocked'
  | 'nudge'
  | 'reminder'
  | 'digest'
  | 'health'
  | 'access'
  | 'comment'
  | 'status'
  | 'update'
  | 'archived'
  | 'moved'
  | 'watching';

export interface InboxEntry {
  event: SlateEvent;
  reason: Reason;
  read: boolean;
  cleared?: boolean;
  snoozed_until?: string | null;
  item_title: string | null;
  list_id: string | null;
  loudness?: number;
  /** The event an escalation refers to, when still present in the inbox. */
  originalEvent?: SlateEvent;
  /** The chat channel, for a mention or reply in chat (then there is no item). */
  channel?: string | null;
  /** The doc page, for a mention in a doc (then there is no item). */
  doc_id?: string | null;
}

/** One row on the page: an item's entries together, newest first. */
export interface InboxGroup {
  itemId: string | null;
  title: string;
  listId: string | null;
  /** A chat channel's entries group under the channel; a doc's under the page. */
  channel: string | null;
  docId: string | null;
  entries: InboxEntry[];
  unread: number;
  latest: string;
  snoozedUntil?: string | null;
}

export interface SnoozePreset {
  key: 'later' | 'tomorrow' | 'next_week';
  label: string;
  hint: string;
  until: string;
}

function formatClock(d: Date): string {
  return d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
}

/** One-click snooze presets relative to `now` (device local clock, sent as UTC ISO 8601). */
export function snoozePresets(now: Date): SnoozePreset[] {
  const later = new Date(now);
  if (now.getHours() < 17) {
    later.setHours(17, 0, 0, 0);
  } else {
    later.setTime(now.getTime() + 3 * 3_600_000);
    later.setMinutes(0, 0, 0);
  }
  const tomorrow = new Date(now.getTime() + 86_400_000);
  tomorrow.setHours(9, 0, 0, 0);
  const monday = new Date(now);
  monday.setDate(now.getDate() + ((8 - now.getDay()) % 7 || 7));
  monday.setHours(9, 0, 0, 0);
  return [
    { key: 'later', label: 'Later today', hint: formatClock(later), until: later.toISOString() },
    { key: 'tomorrow', label: 'Tomorrow morning', hint: '9:00 AM', until: tomorrow.toISOString() },
    { key: 'next_week', label: 'Next week', hint: 'Mon 9:00 AM', until: monday.toISOString() },
  ];
}

export const REASON_LABEL: Record<Reason, string> = {
  chat: 'Chat message',
  mention: 'Mentioned you',
  reply: 'Replied to you',
  assigned: 'Assigned to you',
  waiting: 'Waiting on you', // the page says "Waiting on <your first name>" (lib/words.ts)
  failed: 'Could not run',
  stalled: 'Stalled',
  due: 'Due',
  unblocked: 'Ready to start',
  nudge: 'Start your agent',
  reminder: 'Reminder',
  digest: 'Daily digest',
  health: 'Slate health',
  access: 'Project access',
  comment: 'Comment',
  status: 'Status',
  update: 'Update',
  archived: 'Archived',
  moved: 'Moved',
  watching: 'On a task you watch',
};

export function linkEscalations(entries: InboxEntry[]): InboxEntry[] {
  const byId = new Map(entries.map((e) => [e.event.id, e]));
  return entries.map((entry) => {
    if (entry.event.type !== 'inbox.escalated') return entry;
    const { event_id } = (entry.event.after ?? {}) as { event_id?: string };
    const original = event_id ? byId.get(event_id) : undefined;
    if (!original) return entry;
    return {
      ...entry,
      originalEvent: original.event,
      item_title: entry.item_title ?? original.item_title,
      list_id: entry.list_id ?? original.list_id,
      channel: entry.channel ?? original.channel,
      doc_id: entry.doc_id ?? original.doc_id,
    };
  });
}

export function describeEntry(entry: InboxEntry, ctx: HistoryContext): string {
  if (entry.event.type !== 'inbox.escalated') return describe(entry.event, ctx);
  const wording = entry.originalEvent ? describe(entry.originalEvent, ctx) : REASON_LABEL[entry.reason];
  return `Still waiting: ${wording}`;
}

function cardId(entry: InboxEntry): string | null {
  return entry.event.item_id ?? entry.originalEvent?.item_id ?? null;
}

export function groupEntries(entries: InboxEntry[]): InboxGroup[] {
  const groups = new Map<string, InboxGroup>();
  for (const e of entries) {
    const channel = e.channel ?? null;
    const docId = e.doc_id ?? null;
    const itemId = cardId(e);
    const key =
      itemId ??
      (channel ? `chat:${channel}` : docId ? `doc:${docId}` : e.reason === 'health' ? 'health' : e.event.id);
    let g = groups.get(key);
    if (!g) {
      g = {
        itemId,
        title:
          e.item_title ??
          (e.event.type === 'account.digest'
            ? 'Your day'
            : e.reason === 'health'
              ? 'Slate health'
              : e.reason === 'access'
                ? 'Project access'
                : 'A deleted item'),
        listId: e.list_id,
        channel,
        docId,
        entries: [],
        unread: 0,
        latest: e.event.at,
        snoozedUntil: e.snoozed_until ?? null,
      };
      groups.set(key, g);
    }
    g.entries.push(e);
    if (!e.read) g.unread++;
    if (!g.snoozedUntil && e.snoozed_until) g.snoozedUntil = e.snoozed_until;
  }
  return [...groups.values()];
}

interface MarkResponse {
  event_ids?: string[] | null;
  through?: string | null;
  previous_cleared_through?: string | null;
  snoozed_until?: string | null;
}

class Inbox {
  entries = $state<InboxEntry[]>([]);
  snoozed = $state<InboxEntry[]>([]);
  cleared = $state<InboxEntry[]>([]);
  clearedLoaded = $state(false);
  unread = $state(0);
  loaded = $state(false);
  #timer: ReturnType<typeof setTimeout> | undefined;
  #off: (() => void) | null = null;

  /** Listen to the board's events; called once the board is running. */
  start() {
    this.#off?.();
    this.#off = board.onEvent((ev) => this.#heard(ev));
    void this.refresh();
  }

  stop() {
    this.#off?.();
    this.#off = null;
    clearTimeout(this.#timer);
  }

  #heard(ev: SlateEvent) {
    const me = board.me?.account.id;
    if (!me) return;
    const mine = ev.type.startsWith('inbox.') || ev.type === 'channel.read';
    if (mine && ev.subject_id !== me) return;
    // Reminders and digests are the system's events about this account.
    const forMe =
      ((ev.type === 'account.digest' || ev.type === 'session.expiring') && ev.subject_id === me) ||
      (ev.type === 'item.reminder' && (ev.after as { account_id?: string } | null)?.account_id === me);
    const chat = ev.type === 'message.posted' || ev.type === 'message.edited' || ev.type === 'doc.mentioned';
    if (!mine && !forMe && !changesReference(ev) && (ev.actor_id === me || (!ev.item_id && !chat))) return;
    clearTimeout(this.#timer);
    this.#timer = setTimeout(() => void this.refresh(), mine ? 50 : 600);
  }

  async refresh() {
    try {
      const [activeRaw, snoozedRaw, clearedRaw] = await Promise.all([
        get<InboxEntry[]>('/inbox?limit=200'),
        get<InboxEntry[]>('/inbox?limit=200&state=snoozed'),
        this.clearedLoaded ? get<InboxEntry[]>('/inbox?limit=200&state=cleared') : Promise.resolve(null),
      ]);
      this.entries = linkEscalations(activeRaw ?? []);
      this.snoozed = linkEscalations(snoozedRaw ?? []);
      if (clearedRaw !== null) this.cleared = linkEscalations(clearedRaw ?? []);
      this.unread = this.entries.filter((e) => !e.read).length;
      this.loaded = true;
      // Chat entries need no marking here: the server reads them with their message
      // (`channel.read` from any device brings a refresh).
    } catch (e) {
      board.loadFailed('refresh inbox', e);
    }
  }

  async loadCleared() {
    try {
      const rows = await get<InboxEntry[]>('/inbox?limit=200&state=cleared');
      this.cleared = linkEscalations(rows ?? []);
      this.clearedLoaded = true;
    } catch (e) {
      board.loadFailed('load cleared inbox', e);
    }
  }

  async #mark(path: 'read' | 'clear', body: Record<string, unknown>): Promise<MarkResponse | null> {
    // Show it at once; the inbox.* event brings the server's answer.
    const ids = new Set(body.event_ids as string[] | undefined);
    const hit = (e: InboxEntry) =>
      body.all === true || ids.has(e.event.id) || (!!body.item_id && e.event.item_id === body.item_id);
    if (path === 'clear') {
      const moved = this.entries.filter(hit).map((e) => ({ ...e, cleared: true, snoozed_until: null }));
      this.entries = this.entries.filter((e) => !hit(e));
      if (body.all !== true) {
        this.snoozed = this.snoozed.filter((e) => !hit(e));
      }
      if (this.clearedLoaded && moved.length) {
        const seen = new Set(moved.map((e) => e.event.id));
        this.cleared = [...moved, ...this.cleared.filter((e) => !seen.has(e.event.id))];
      }
    } else {
      this.entries = this.entries.map((e) => (hit(e) ? { ...e, read: true } : e));
    }
    this.unread = this.entries.filter((e) => !e.read).length;
    try {
      return (await post<MarkResponse>(`/inbox/${path}`, body)) ?? {};
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
      return null;
    }
  }

  /** Open the row's destination. Chat navigation is not acknowledgement: only exposed
   * messages are read; task/doc/digest policies and explicit bulk actions are unchanged. */
  open(g: InboxGroup) {
    if (g.itemId) {
      void this.readItem(g.itemId);
      void board.open(g.itemId);
      return;
    }
    if (!g.channel) void this.readEvents(g.entries.map((e) => e.event.id));
    if (g.channel) {
      // A chat mention or reply: open the channel at the newest one's thread.
      const event = g.entries[0].originalEvent ?? g.entries[0].event;
      const after = (event.after ?? {}) as { id?: string; parent_id?: string | null };
      const thread = event.type === 'inbox.escalated' ? null : (after.parent_id ?? after.id ?? event.subject_id);
      location.hash = chatHref(g.channel, thread);
    } else if (g.docId) {
      location.hash = `#/docs/${g.docId}`;
    } else if (g.entries.some((e) => e.reason === 'health')) {
      // A background job kept failing (or works again): the Health page says what and why.
      location.hash = '#/health';
    } else if (g.entries.some((e) => e.reason === 'digest')) {
      // The daily digest has no task: My Work lists the same day.
      location.hash = '#/home';
    } else if (g.entries.some((e) => e.reason === 'access')) {
      // A guest session ending: the project it is for (the admin extends it from Share there).
      const after = (g.entries[0].event.after ?? {}) as { section_id?: string | null };
      location.hash = after.section_id ? `#/section/${after.section_id}` : '#/home';
    }
  }

  #groupTarget(g: InboxGroup, source: InboxEntry[]) {
    const matched = g.itemId ? source.filter((e) => cardId(e) === g.itemId) : g.entries;
    const list = matched.length ? matched : g.entries;
    const eventIds = list.map((e) => e.event.id);
    const body =
      g.itemId && !list.some((e) => e.event.item_id !== g.itemId)
        ? { item_id: g.itemId }
        : { event_ids: eventIds };
    return { list, eventIds, body };
  }

  #markItem(path: 'read' | 'clear', itemId: string) {
    const entries = this.entries.filter((e) => cardId(e) === itemId && (path === 'clear' || !e.read));
    if (!entries.length) return;
    // An escalation can inherit its card from the original. Mark the whole group in one request.
    const body = entries.some((e) => e.event.item_id !== itemId)
      ? { event_ids: entries.map((e) => e.event.id) }
      : { item_id: itemId };
    return this.#mark(path, body);
  }

  readItem(itemId: string) {
    return this.#markItem('read', itemId);
  }

  /** Opening a doc page reads the mentions on it. */
  readDoc(docId: string) {
    const ids = this.entries.filter((e) => e.doc_id === docId && !e.read).map((e) => e.event.id);
    if (ids.length) void this.#mark('read', { event_ids: ids });
  }

  readEvents(eventIds: string[]) {
    return this.#mark('read', { event_ids: eventIds });
  }

  readAll() {
    return this.#mark('read', { all: true });
  }

  async unreadGroup(g: InboxGroup) {
    const { eventIds, body } = this.#groupTarget(g, this.entries);
    if (!eventIds.length) return;
    const ids = new Set(eventIds);
    this.entries = this.entries.map((e) => (ids.has(e.event.id) ? { ...e, read: false } : e));
    this.unread = this.entries.filter((e) => !e.read).length;
    try {
      await post<MarkResponse>('/inbox/unread', body);
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }

  async snoozeGroup(g: InboxGroup, until: string, label: string) {
    const { list, eventIds, body } = this.#groupTarget(g, this.entries);
    if (!eventIds.length) return;
    const ids = new Set(eventIds);
    const moved = list.map((e) => ({ ...e, snoozed_until: until, cleared: false }));
    this.entries = this.entries.filter((e) => !ids.has(e.event.id));
    this.snoozed = [...moved, ...this.snoozed.filter((e) => !ids.has(e.event.id))];
    this.unread = this.entries.filter((e) => !e.read).length;
    try {
      await post<MarkResponse>('/inbox/snooze', { ...body, until });
      board.flash?.(`Snoozed '${g.title}' until ${label}`, {
        label: 'Undo',
        run: () => void this.unsnoozeEvents(eventIds),
      });
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }

  async unsnoozeGroup(g: InboxGroup) {
    const { eventIds, body } = this.#groupTarget(g, this.snoozed);
    if (!eventIds.length) return;
    const ids = new Set(eventIds);
    const restored = this.snoozed.filter((e) => ids.has(e.event.id)).map((e) => ({ ...e, snoozed_until: null }));
    this.snoozed = this.snoozed.filter((e) => !ids.has(e.event.id));
    if (restored.length) {
      this.entries = [...restored, ...this.entries.filter((e) => !ids.has(e.event.id))];
      this.unread = this.entries.filter((e) => !e.read).length;
    }
    try {
      await post<MarkResponse>('/inbox/snooze', { ...body, until: null });
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }

  async unsnoozeEvents(eventIds: string[]) {
    if (!eventIds.length) return;
    const ids = new Set(eventIds);
    const restored = this.snoozed.filter((e) => ids.has(e.event.id)).map((e) => ({ ...e, snoozed_until: null }));
    this.snoozed = this.snoozed.filter((e) => !ids.has(e.event.id));
    if (restored.length) {
      this.entries = [...restored, ...this.entries.filter((e) => !ids.has(e.event.id))];
      this.unread = this.entries.filter((e) => !e.read).length;
    }
    try {
      await post<MarkResponse>('/inbox/snooze', { event_ids: eventIds, until: null });
      void this.refresh();
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }

  async clearGroup(g: InboxGroup) {
    const fromSnoozed = this.snoozed.some((e) => g.entries.some((ge) => ge.event.id === e.event.id));
    const source = fromSnoozed ? this.snoozed : this.entries;
    const { eventIds, body } = this.#groupTarget(g, source);
    const res = fromSnoozed
      ? await this.#mark('clear', { event_ids: eventIds })
      : g.itemId
        ? await this.#markItem('clear', g.itemId)
        : await this.#mark('clear', body);
    if (res !== null && eventIds.length) {
      board.flash?.(`Cleared '${g.title}' from Inbox`, {
        label: 'Undo',
        run: () => void this.restoreEvents(eventIds),
      });
    }
    return res;
  }

  async clearAll() {
    const count = this.entries.length;
    const res = await this.#mark('clear', { all: true });
    if (res !== null) {
      const prev = res.previous_cleared_through ?? null;
      board.flash?.(`Cleared ${count} notification${count === 1 ? '' : 's'} from Inbox`, {
        label: 'Undo',
        run: () => void this.restoreCursor(prev),
      });
    }
    return res;
  }

  async restoreGroup(g: InboxGroup) {
    const { eventIds, body } = this.#groupTarget(g, this.cleared);
    if (!eventIds.length) return;
    const ids = new Set(eventIds);
    const restored = this.cleared.filter((e) => ids.has(e.event.id)).map((e) => ({ ...e, cleared: false }));
    this.cleared = this.cleared.filter((e) => !ids.has(e.event.id));
    if (restored.length) {
      this.entries = [...restored, ...this.entries.filter((e) => !ids.has(e.event.id))];
      this.unread = this.entries.filter((e) => !e.read).length;
    }
    try {
      await post<MarkResponse>('/inbox/restore', body);
      void this.refresh();
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }

  async restoreEvents(eventIds: string[]) {
    if (!eventIds.length) return;
    try {
      await post<MarkResponse>('/inbox/restore', { event_ids: eventIds });
      void this.refresh();
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }

  async restoreCursor(clearedThrough: string | null) {
    try {
      await post<MarkResponse>('/inbox/restore', { cleared_through: clearedThrough });
      void this.refresh();
    } catch (e) {
      board.flash?.(e instanceof Error ? e.message : String(e));
      void this.refresh();
    }
  }
}

export const inbox = new Inbox();
