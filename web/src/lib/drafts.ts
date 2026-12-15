// Unsent text survives closing a card, switching views or reloading: every box you type into
// keeps what you typed in this browser until you send it, clear it or cancel. Pure storage
// helpers live here so they can be tested without Svelte; the reactive layer is drafts.svelte.ts.

export const DRAFT_PREFIX = 'slate.draft.';
export const DRAFT_FILES_PREFIX = 'slate.draft-files.';
/** A draft nobody came back to in this long is dropped. */
export const DRAFT_TTL_MS = 30 * 24 * 3600 * 1000;
/** Matches the server's 24-hour UNSENT_KEEP window for unsent chat uploads. */
export const DRAFT_FILES_TTL_MS = 24 * 3600 * 1000;
/** A runaway paste is not worth filling the browser's storage with. */
export const DRAFT_MAX_CHARS = 20_000;

export interface StoredDraft {
  t: string;
  at: number;
}

export interface DraftFile {
  id: string;
  filename: string;
  content_type: string;
  size: number;
}

export interface StoredDraftFile extends DraftFile {
  at: number;
}

/** The parts of Storage the drafts use (so tests can pass a plain map). */
export type DraftStore = Pick<Storage, 'getItem' | 'setItem' | 'removeItem' | 'key' | 'length'>;

function storage(): DraftStore | null {
  try {
    return typeof localStorage === 'undefined' ? null : localStorage;
  } catch {
    return null; // private mode or blocked storage: drafts just don't persist
  }
}

export function parseDraft(raw: string | null, now = Date.now()): string {
  if (!raw) return '';
  try {
    const d = JSON.parse(raw) as StoredDraft;
    if (typeof d?.t !== 'string' || typeof d.at !== 'number') return '';
    return now - d.at > DRAFT_TTL_MS ? '' : d.t;
  } catch {
    return ''; // damaged or unavailable draft data
  }
}

export function readDraft(key: string, store = storage(), now = Date.now()): string {
  if (!store) return '';
  try {
    return parseDraft(store.getItem(DRAFT_PREFIX + key), now);
  } catch {
    return ''; // damaged or unavailable draft data
  }
}

/** Blank text removes the draft; anything else replaces it. Returns whether one is now kept. */
export function writeDraft(key: string, text: string, store = storage(), now = Date.now()): boolean {
  if (!store) return false;
  try {
    if (!text.trim()) {
      store.removeItem(DRAFT_PREFIX + key);
      return false;
    }
    const d: StoredDraft = { t: text.slice(0, DRAFT_MAX_CHARS), at: now };
    store.setItem(DRAFT_PREFIX + key, JSON.stringify(d));
    return true;
  } catch {
    return false; // storage full: the box still works, the draft just isn't kept
  }
}

/** Every live draft key (without the prefix), dropping expired ones on the way. */
export function liveDraftKeys(store = storage(), now = Date.now()): string[] {
  if (!store) return [];
  const keys: string[] = [];
  const stale: string[] = [];
  try {
    for (let i = 0; i < store.length; i++) {
      const k = store.key(i);
      if (!k?.startsWith(DRAFT_PREFIX)) continue;
      if (parseDraft(store.getItem(k), now)) keys.push(k.slice(DRAFT_PREFIX.length));
      else stale.push(k);
    }
    for (const k of stale) store.removeItem(k);
  } catch {
    // unreadable storage: no drafts
  }
  return keys;
}

/** Draft keys, one per box. Kept in one place so the card marker can find a card's drafts. */
export const draftKey = {
  doc: (account: string, doc: string, field: string, context = '') => `doc:${JSON.stringify([account, doc, field, context])}`,
  comment: (itemId: string) => `comment:${itemId}`,
  editComment: (commentId: string) => `edit-comment:${commentId}`,
  subtask: (itemId: string) => `subtask:${itemId}`,
  checklist: (checklistId: string) => `checklist:${checklistId}`,
  handoff: (itemId: string) => `handoff:${itemId}`,
  chat: (channel: string, parentId: string | null) => `chat:${channel}:${parentId ?? ''}`,
  editMessage: (messageId: string) => `edit-msg:${messageId}`,
  newCard: (viewKey: string, groupKey: string) => `newcard:${viewKey}:${groupKey}`,
  quickAdd: () => 'quickadd',
};

/** The card-level drafts a board card shows its marker for (a comment, a subtask, a hand-off). */
export function itemDraftKeys(itemId: string): string[] {
  return [draftKey.comment(itemId), draftKey.subtask(itemId), draftKey.handoff(itemId)];
}

function parseDraftFiles(raw: string | null, now = Date.now()): { files: StoredDraftFile[]; pruned: boolean } {
  if (!raw) return { files: [], pruned: false };
  try {
    const arr = JSON.parse(raw);
    if (!Array.isArray(arr)) return { files: [], pruned: true };
    const out: StoredDraftFile[] = [];
    let pruned = false;
    for (const item of arr) {
      if (
        !item ||
        typeof item.id !== 'string' ||
        typeof item.filename !== 'string' ||
        typeof item.content_type !== 'string' ||
        typeof item.size !== 'number' ||
        typeof item.at !== 'number'
      ) {
        pruned = true;
        continue;
      }
      if (now - item.at > DRAFT_FILES_TTL_MS) {
        pruned = true;
        continue;
      }
      out.push({
        id: item.id,
        filename: item.filename,
        content_type: item.content_type,
        size: item.size,
        at: item.at,
      });
    }
    return { files: out, pruned };
  } catch {
    return { files: [], pruned: true };
  }
}

export function readDraftFiles(boxKey: string, store = storage(), now = Date.now()): DraftFile[] {
  if (!store) return [];
  try {
    const { files, pruned } = parseDraftFiles(store.getItem(DRAFT_FILES_PREFIX + boxKey), now);
    if (pruned) {
      if (files.length) store.setItem(DRAFT_FILES_PREFIX + boxKey, JSON.stringify(files));
      else store.removeItem(DRAFT_FILES_PREFIX + boxKey);
    }
    return files.map(({ id, filename, content_type, size }) => ({ id, filename, content_type, size }));
  } catch {
    return [];
  }
}

/** Persist staged chat attachments for a composer boxKey, preserving original upload timestamps. */
export function writeDraftFiles(boxKey: string, files: DraftFile[], store = storage(), now = Date.now()): boolean {
  if (!store) return false;
  try {
    if (!files.length) {
      store.removeItem(DRAFT_FILES_PREFIX + boxKey);
      return false;
    }
    const existing = parseDraftFiles(store.getItem(DRAFT_FILES_PREFIX + boxKey), now).files;
    const prevAt = new Map(existing.map((f) => [f.id, f.at]));
    const next: StoredDraftFile[] = files.map((f) => ({
      id: f.id,
      filename: f.filename,
      content_type: f.content_type,
      size: f.size,
      at: prevAt.get(f.id) ?? now,
    }));
    store.setItem(DRAFT_FILES_PREFIX + boxKey, JSON.stringify(next));
    return true;
  } catch {
    return false;
  }
}

/** Load all live staged chat attachments from storage, pruning expired entries on the way. */
export function readAllDraftFiles(store = storage(), now = Date.now()): Record<string, DraftFile[]> {
  if (!store) return {};
  const out: Record<string, DraftFile[]> = {};
  const keys: string[] = [];
  try {
    for (let i = 0; i < store.length; i++) {
      const k = store.key(i);
      if (k?.startsWith(DRAFT_FILES_PREFIX)) keys.push(k.slice(DRAFT_FILES_PREFIX.length));
    }
    for (const boxKey of keys) {
      const files = readDraftFiles(boxKey, store, now);
      if (files.length) out[boxKey] = files;
    }
  } catch {
    // unreadable storage: no draft files
  }
  return out;
}

/** Forget every draft (sign-out): they belong to the account that wrote them, and the next
 *  person in this browser must not open them. */
export function clearDrafts(store = storage()): void {
  if (!store) return;
  try {
    const keys: string[] = [];
    for (let i = 0; i < store.length; i++) {
      const k = store.key(i);
      if (k?.startsWith(DRAFT_PREFIX) || k?.startsWith(DRAFT_FILES_PREFIX)) keys.push(k);
    }
    for (const k of keys) store.removeItem(k);
  } catch {
    // unreadable storage: nothing to clear
  }
}
