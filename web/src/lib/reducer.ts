// Applies one stream event to the in-memory board. Pure except that it mutates `data` in place
// (which behaves the same on a plain object and on a Svelte $state proxy). Returns what the
// payload could not supply: items to refetch, and whether the nav or everything needs reloading.

import type { CustomField, CustomFieldValue, Item, ItemAsk, List, SlateEvent } from './types';

export interface BoardData {
  items: Record<string, Item>;
  lists: Record<string, List>;
}

export interface Effects {
  /** Item ids to GET again: the payload did not carry enough. */
  refetch: string[];
  /** Sections or lists changed: reload the nav. */
  structure: boolean;
  /** A list's statuses were replaced: reload lists and items. */
  reload: boolean;
  /** Anything that can move the Today view or the overdue count. */
  today: boolean;
  /** A saved view was created, changed or archived: reload the views. */
  views: boolean;
  /** A tag was created, renamed, recoloured, merged or deleted. */
  tags: boolean;
  /** Someone's favorites changed: the store reloads them if they are this board's. */
  favorites: boolean;
}

// Columns an `item.updated` event may carry that map one-to-one onto `Item`.
const SCALARS = new Set([
  'title',
  'body_md',
  'priority',
  'start_at',
  'due_at',
  'due_date_only',
  'completed_at',
  'waiting_on_account_id',
  'acceptance_md',
  'recurrence_id',
  'occurrence_at',
  'external_ref',
  'position',
  'kind',
  'archived_at',
  'list_id',
  'parent_id',
  'parked_until',
  'parked_note',
]);

// Event types whose `field` / `after` are a column and its new value.
const COLUMN_CHANGES = new Set(['item.updated', 'item.archived', 'item.unarchived', 'item.moved']);

function statusOf(data: BoardData, listId: string, statusId: unknown) {
  return data.lists[listId]?.statuses.find((s) => s.id === statusId);
}

/** An `item.created` snapshot is the row's columns; tags and assignees follow as own events. */
function fromSnapshot(data: BoardData, snap: Record<string, unknown>): Item | null {
  const listId = snap.list_id as string;
  if (!data.lists[listId]) return null;
  const status = snap.status_id == null ? null : statusOf(data, listId, snap.status_id);
  if (status === undefined) return null;
  const { status_id: _, ...columns } = snap;
  return {
    ...(columns as unknown as Item),
    status: status ? { ...status } : null,
    assignees: [],
    tags: [],
    subtask_count: 0,
    blocked_by: [],
    blocking: [],
    related: [],
    blocked: false,
    comment_count: 0,
    ask: null,
    standing: null,
    stalled: false,
    later: typeof snap.later === 'boolean' ? snap.later : undefined,
    parked_until: (snap.parked_until as string | null) ?? null,
    parked_note: (snap.parked_note as string | null) ?? null,
    custom_fields: {},
  };
}

function bumpParent(data: BoardData, parentId: unknown, by: number) {
  const parent = typeof parentId === 'string' ? data.items[parentId] : undefined;
  if (parent) parent.subtask_count = Math.max(0, parent.subtask_count + by);
}

export function applyEvent(data: BoardData, ev: SlateEvent): Effects {
  const fx: Effects = {
    refetch: [],
    structure: false,
    reload: false,
    today: false,
    views: false,
    tags: false,
    favorites: false,
  };
  const kind = ev.type.split('.')[0];

  if (kind === 'tag') {
    fx.tags = true;
    // A card carries its tags by name.
    if (ev.type === 'tag.updated' && ev.field === 'name') {
      const old = ev.before as string;
      for (const item of Object.values(data.items)) if (item.tags.includes(old)) fx.refetch.push(item.id);
    }
    return fx;
  }
  if (kind === 'view') {
    fx.views = true;
    return fx;
  }
  if (kind === 'favorite') {
    fx.favorites = true;
    return fx;
  }
  if (kind === 'section' || kind === 'list') {
    // A list field change rides on the event: patch the row the board already holds.
    if (ev.type === 'list.updated' && ev.subject_id && ev.field) {
      const l = data.lists[ev.subject_id];
      const FIELDS = ['note_md', 'default_assignee_id', 'default_tags', 'reference'];
      if (l && FIELDS.includes(ev.field)) (l as unknown as Record<string, unknown>)[ev.field] = ev.after;
      if (ev.field === 'reference') {
        for (const item of Object.values(data.items)) {
          if (item.list_id === ev.subject_id && (item.start_at || item.due_at)) fx.refetch.push(item.id);
        }
      }
    }
    if (
      (ev.type === 'list.custom_field_created' || ev.type === 'list.custom_field_updated') &&
      ev.subject_id &&
      ev.after &&
      typeof ev.after === 'object'
    ) {
      const field = ev.after as CustomField;
      const l = data.lists[ev.subject_id];
      if (l && field.id) {
        const next = [...(l.custom_fields ?? []).filter((f) => f.id !== field.id), field].sort(
          (a, b) => a.position - b.position,
        );
        l.custom_fields = next;
      }
    }
    if (ev.type === 'list.custom_field_reordered' && ev.subject_id && Array.isArray(ev.after)) {
      const l = data.lists[ev.subject_id];
      if (l?.custom_fields) {
        const byId = new Map(l.custom_fields.map((f) => [f.id, f]));
        const ordered: CustomField[] = [];
        for (const id of ev.after as string[]) {
          const f = byId.get(id);
          if (f) {
            ordered.push({ ...f, position: ordered.length });
            byId.delete(id);
          }
        }
        for (const rest of byId.values()) ordered.push({ ...rest, position: ordered.length });
        l.custom_fields = ordered;
      }
    }
    if (ev.type === 'list.custom_field_deleted' && ev.subject_id) {
      const removedId = (ev.before as { id?: string } | null)?.id;
      if (removedId) {
        const l = data.lists[ev.subject_id];
        if (l?.custom_fields) {
          l.custom_fields = l.custom_fields.filter((f) => f.id !== removedId);
        }
        for (const item of Object.values(data.items)) {
          if (item.list_id === ev.subject_id && item.custom_fields && removedId in item.custom_fields) {
            const next = { ...item.custom_fields };
            delete next[removedId];
            item.custom_fields = next;
          }
        }
      }
    }
    fx.structure = true;
    // New statuses, or restored lists whose items the default load left out: reload all.
    fx.reload = ev.type === 'list.statuses_changed' || ev.type.endsWith('.unarchived');
    fx.today = true;
    return fx;
  }
  if (
    (ev.type === 'comment.assigned' ||
      ev.type === 'comment.answered' ||
      ev.type === 'comment.resolved' ||
      ev.type === 'comment.edited' ||
      ev.type === 'comment.deleted') &&
    ev.item_id
  ) {
    // Open Asks, comment count, and latest comment snippet live on or beside the item row.
    const target = data.items[ev.item_id];
    if (target) {
      if (ev.type === 'comment.edited' || ev.type === 'comment.deleted') {
        delete target.latest_comment;
      }
      fx.refetch.push(ev.item_id);
    }
    return fx;
  }
  if (kind === 'checklist' && ev.item_id) {
    // Checklist progress lives on the item row (checklist_done / checklist_total).
    if (data.items[ev.item_id]) fx.refetch.push(ev.item_id);
    return fx;
  }
  if (kind !== 'item' || !ev.item_id) {
    // recurrence.spawned carries the new item's id; its item.created usually came first.
    if (kind === 'recurrence' && ev.item_id && !data.items[ev.item_id]) fx.refetch.push(ev.item_id);
    return fx;
  }

  const id = ev.item_id;
  const it = data.items[id];
  fx.today = true;

  switch (ev.type) {
    case 'item.created': {
      if (it) break;
      const built =
        ev.after && typeof ev.after === 'object'
          ? fromSnapshot(data, ev.after as Record<string, unknown>)
          : null;
      if (built) {
        data.items[id] = built;
        bumpParent(data, built.parent_id, 1);
      }
      // A row snapshot normally lacks the server's caller-specific Later flag.
      if (built?.later === undefined) fx.refetch.push(id);
      break;
    }
    case 'item.trashed': // after = {trashed_at, archived_at}: hidden like an archived item
    case 'item.restored': {
      const after = (ev.after ?? {}) as { trashed_at?: string | null; archived_at?: string | null };
      if (it) {
        it.trashed_at = after.trashed_at ?? null;
        it.archived_at = after.archived_at ?? null;
      } else if (ev.type === 'item.restored') {
        fx.refetch.push(id);
      }
      break;
    }
    case 'item.purged':
    case 'item.deleted': {
      if (it) {
        delete data.items[id];
        bumpParent(data, it.parent_id, -1);
      } else {
        // Already gone (a replayed event) or never held: the parent's count is not ours to
        // guess at, so ask the server for it when the parent is on the board.
        const parent = (ev.before as { parent_id?: string } | null)?.parent_id;
        if (parent && data.items[parent]) fx.refetch.push(parent);
      }
      break;
    }
    case 'item.status_changed': {
      const status = it ? statusOf(data, it.list_id, ev.after) : undefined;
      if (it && status) {
        it.status = { ...status };
        const hadStalled = !!it.stalled;
        if (status.kind === 'done' || status.kind === 'cancelled') it.stalled = false;
        if (it.standing || hadStalled) fx.refetch.push(id);
      } else {
        fx.refetch.push(id);
      }
      // Items waiting on this one hear item.blocked / item.unblocked of their own.
      break;
    }
    case 'item.linked': // blocked_by / blocking / related and the blocked flag
    case 'item.unlinked':
      fx.refetch.push(id);
      break;
    case 'item.blocked': // derived on the server when what it waits on opens or closes
    case 'item.unblocked':
      fx.today = false;
      if (it) it.blocked = ev.type === 'item.blocked';
      break;
    case 'item.due_realigned': // the same day at the workspace's new zone or default due time
      if (it && typeof ev.after === 'string') it.due_at = ev.after;
      break;
    case 'item.assigned': // payload has handles only; avatars need names and kinds
    case 'item.split': // the parent's subtask count
      fx.refetch.push(id);
      break;
    case 'item.custom_field_updated': {
      fx.today = false;
      if (!it || !ev.field) break;
      const next = { ...(it.custom_fields ?? {}) };
      if (ev.after === null || ev.after === undefined) {
        delete next[ev.field];
      } else {
        next[ev.field] = ev.after as CustomFieldValue;
      }
      it.custom_fields = next;
      break;
    }
    case 'item.commented': // the payload is the comment, not a count: a replay must not add
      fx.today = false;
      if (it) {
        delete it.latest_comment;
        fx.refetch.push(id);
      }
      break;
    case 'item.mentioned': // a comment edited to add a mention: no new comment
    case 'item.watched':
    case 'item.unwatched':
      fx.today = false;
      break;
    case 'item.reported': {
      // An agent's report: the badge is the payload; done and idle clear it.
      fx.today = false;
      if (!it) break;
      const r = (ev.after ?? {}) as Partial<ItemAsk> & {
        state?: string;
        note?: string | null;
        status?: string | null;
        progress?: number | null;
        url?: string | null;
        finished?: boolean;
        reconciliation_required?: boolean;
        clarification_requested?: boolean;
        waiting_on?: string;
        thread?: { ref?: string; url?: string | null } | null;
      };
      // A report that posts an Ask can populate the live card. Refetch for the comment's
      // timestamp, the open-Ask count, and older reports that only carry a headline.
      if (r.comment_id && r.waiting_on && r.questions && r.options && r.question) {
        it.waiting_on_account_id = r.waiting_on;
        it.ask = {
          comment_id: r.comment_id, by_id: ev.actor_id, at: ev.at,
          question: r.question, options: r.options, questions: r.questions,
        };
      }
      if (typeof r.question === 'string') fx.refetch.push(id);
      // Standing updates live from non-working reports; move_id is server-computed, so refetch.
      if (r.state !== 'working' && typeof r.status === 'string' && r.status) {
        it.standing = {
          line: r.status,
          by_id: ev.actor_id,
          at: ev.at,
          move_id: it.standing?.move_id ?? null,
        };
        if (!fx.refetch.includes(id)) fx.refetch.push(id);
      }
      // A new or changed thread rides on the report: keep the row's agent_threads current so
      // the task window's session links live on after the badge clears (done).
      if (r.thread?.ref) {
        const rest = (it.agent_threads ?? []).filter((t) => t.account_id !== ev.actor_id);
        it.agent_threads = [...rest, { account_id: ev.actor_id, ref: r.thread.ref, url: r.thread.url ?? null }];
      }
      it.agent =
        r.state === 'working' || r.state === 'blocked' || r.state === 'review' || r.state === 'failed'
          ? {
              state: r.state,
              by: ev.actor_id,
              at: ev.at,
              note: r.note ? r.note.slice(0, 280) : null,
              progress: r.progress ?? null,
              url: r.url ?? null,
              ...(r.finished ? { finished: true } : {}),
              ...(r.reconciliation_required ? { reconciliation_required: true } : {}),
            }
          : null;
      if (
        (r.state === 'failed' || r.reconciliation_required || r.clarification_requested) &&
        !fx.refetch.includes(id)
      ) {
        fx.refetch.push(id);
      }
      break;
    }
    case 'item.work_finished': {
      fx.today = false;
      if (!it) break;
      const r = (ev.after ?? {}) as { status?: string | null; outcome?: string };
      if (typeof r.status === 'string' && r.status) {
        it.standing = {
          line: r.status,
          by_id: ev.actor_id,
          at: ev.at,
          move_id: it.standing?.move_id ?? null,
        };
      }
      if (r.outcome && r.outcome !== 'answered') it.stalled = false;
      fx.refetch.push(id);
      break;
    }
    case 'item.run_requested': // Run now: the store shows "Requested…" (store.runRequested)
      fx.today = false;
      if (it && it.stalled) it.stalled = false;
      break;
    case 'item.run_failed': // the card's failed badge comes from the item view
    case 'item.retries_paused':
    case 'item.retries_resumed':
    case 'item.late_result_retained':
      fx.today = false;
      if (it) fx.refetch.push(id);
      break;
    case 'item.stalled':
      fx.today = false;
      if (it) {
        it.stalled = true;
        fx.refetch.push(id);
      }
      break;
    case 'item.unparked':
      if (it) {
        it.parked_until = null;
        it.parked_note = null;
        fx.refetch.push(id);
      }
      break;
    case 'item.due_soon': // the scheduler's notices: `field` is due_at but `after` is
    case 'item.due': // {due_at, ...}, not a new value, and nothing on the item changed
    case 'item.overdue':
      break;
    case 'item.attachment_added': // attachment_count
    case 'item.attachment_removed':
      fx.today = false;
      if (it) fx.refetch.push(id);
      break;
    default: {
      // item.updated / item.archived / item.unarchived / item.moved: one field, before ->
      // after. Any other type is refetched rather than trusted to carry a column's value.
      if (!it || !COLUMN_CHANGES.has(ev.type)) {
        fx.refetch.push(id);
      } else if (ev.field === 'tags' && Array.isArray(ev.after)) {
        it.tags = [...(ev.after as string[])];
      } else if (ev.field && SCALARS.has(ev.field)) {
        if (ev.field === 'waiting_on_account_id' && it.waiting_on_account_id !== ev.after) it.ask = null;
        (it as unknown as Record<string, unknown>)[ev.field] = ev.after;
        // A new due or start date can move the card in or out of "later": the server recomputes it.
        if (ev.field === 'due_at' || ev.field === 'start_at') fx.refetch.push(id);
        if (ev.field === 'waiting_on_account_id') {
          if (it.standing) fx.refetch.push(id);
        }
        if (ev.field === 'list_id' || ev.field === 'parent_id') fx.refetch.push(id);
      } else {
        fx.refetch.push(id);
      }
    }
  }
  return fx;
}
