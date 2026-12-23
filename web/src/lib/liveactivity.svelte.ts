// What an agent is doing right now on the task it works on: the lines its run posts
// (`POST /work/{id}/activity`), shown in the small box under "is typing…". They are not events:
// the stream delivers them without an id (`item.activity`), nothing stores them, and they never
// refresh the task or its history. One list per item, for the current run only.
import { get } from './api';

export interface LiveLine {
  at: string;
  text: string;
}

export type ApprovalChoice = 'once' | 'session' | 'deny';

export interface LiveApproval {
  request_id: string;
  tool?: string | null;
  command?: string | null;
  description?: string | null;
  /** The runtime's text was too long to send whole: the card offers only Deny. */
  truncated?: boolean;
  choices: ApprovalChoice[];
  at: string;
  decided?: { choice: ApprovalChoice; by?: string | null; at: string } | null;
}

/** `text` with what a reader could not see spelled out as `‹U+202E›`: control characters (a line
 * break and a tab stay), and the invisible and direction-changing ones that can make a command read
 * as another. */
export function plainlyVisible(text: string): string {
  return text.replace(
    /[^\P{C}\n\t]|[\p{Zl}\p{Zp}\u00AD\u034F\u115F\u1160\u17B4\u17B5\u3164\uFE00-\uFE0F\uFFA0]/gu,
    (c) => `‹U+${c.codePointAt(0)!.toString(16).toUpperCase().padStart(4, '0')}›`,
  );
}

/** How far back the box scrolls (the server keeps the same number per run). */
export const LIVE_KEEP = 60;

/** `have` with `more` added, oldest first, without the lines `have` already ends with (a board
 * that loads the run's lines and hears the same ones on the stream shows each once). */
export function mergeLines(have: LiveLine[], more: LiveLine[], keep = LIVE_KEEP): LiveLine[] {
  const seen = new Set(have.map((l) => `${l.at}\n${l.text}`));
  const fresh = more.filter((l) => l && typeof l.text === 'string' && !seen.has(`${l.at}\n${l.text}`));
  if (!fresh.length) return have;
  return [...have, ...fresh].sort((a, b) => a.at.localeCompare(b.at)).slice(-keep);
}

/** The time of day a line was posted, to the second, in the viewer's locale. */
export function lineTime(at: string): string {
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit', second: '2-digit' }).replace(/\s?[AP]M$/i, '');
}

class LiveActivity {
  lines = $state<Record<string, LiveLine[]>>({});
  approvals = $state<Record<string, LiveApproval | null>>({});
  #scopeGen = 0;
  #clearGen = new Map<string, number>();
  #approvalGen = new Map<string, number>();

  /** An `item.activity` message from the stream. */
  take(ev: { item_id?: string | null; after?: unknown }) {
    if (!ev.item_id) return;
    const after = ev.after as { lines?: LiveLine[]; approval?: LiveApproval | null } | null;
    if (!after) return;
    if (Array.isArray(after.lines)) {
      this.lines[ev.item_id] = mergeLines(this.lines[ev.item_id] ?? [], after.lines);
    }
    if ('approval' in after) {
      this.#approvalGen.set(ev.item_id, (this.#approvalGen.get(ev.item_id) ?? 0) + 1);
      this.approvals[ev.item_id] = after.approval ?? null;
    }
  }

  /** A durable `item.approval_decided` event from the stream (live or replayed). */
  onApprovalDecided(
    ev: { item_id?: string | null; after?: unknown; at?: string },
    actorHandle?: string | null,
  ) {
    if (!ev.item_id) return;
    const after = ev.after as { request_id?: unknown; choice?: unknown } | null;
    if (!after || typeof after.request_id !== 'string') return;
    const choice = after.choice;
    if (choice !== 'once' && choice !== 'session' && choice !== 'deny') return;
    const current = this.approvals[ev.item_id];
    if (!current || current.request_id !== after.request_id) return;
    this.#approvalGen.set(ev.item_id, (this.#approvalGen.get(ev.item_id) ?? 0) + 1);
    this.approvals[ev.item_id] = {
      ...current,
      decided: {
        choice,
        by: actorHandle ?? current.decided?.by ?? null,
        at: ev.at ?? current.decided?.at ?? '',
      },
    };
  }

  /** The current run's lines and any pending approval so far, for a task opened mid-run. */
  async load(itemId: string) {
    const scopeGen = this.#scopeGen;
    const clearGen = this.#clearGen.get(itemId) ?? 0;
    const approvalGen = this.#approvalGen.get(itemId) ?? 0;
    try {
      const got = await get<{ lines: LiveLine[]; approval?: LiveApproval | null }>(`/work/${itemId}/activity`);
      if (scopeGen !== this.#scopeGen || clearGen !== (this.#clearGen.get(itemId) ?? 0)) return;
      this.lines[itemId] = mergeLines(this.lines[itemId] ?? [], got.lines ?? []);
      if (approvalGen === (this.#approvalGen.get(itemId) ?? 0)) {
        this.approvals[itemId] = got.approval ?? null;
      }
    } catch {
      // the box fills from the stream instead
    }
  }

  /** The run is over: the next one starts an empty box. */
  clear(itemId: string) {
    this.#clearGen.set(itemId, (this.#clearGen.get(itemId) ?? 0) + 1);
    this.#approvalGen.set(itemId, (this.#approvalGen.get(itemId) ?? 0) + 1);
    if (itemId in this.lines) delete this.lines[itemId];
    if (itemId in this.approvals) delete this.approvals[itemId];
  }

  /** Session ended: wipe cached lines and approvals and invalidate in-flight loads. */
  reset() {
    this.#scopeGen++;
    this.#clearGen.clear();
    this.#approvalGen.clear();
    this.lines = {};
    this.approvals = {};
  }
}

export const liveActivity = new LiveActivity();
