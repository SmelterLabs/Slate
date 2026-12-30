// Display helpers. Dates use the configured workspace zone (the default until /me loads).

import { workspaceDay } from './quickadd';
import { shownWhen, whenDay, workspaceFormatter } from './timezone';
import type { Item } from './types';

const short = workspaceFormatter(undefined, { month: 'short', day: 'numeric' });
const withYear = workspaceFormatter(undefined, {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
});
const timeFmt = workspaceFormatter(undefined, {
  hour: 'numeric',
  minute: '2-digit',
});

const fullStampFmt = workspaceFormatter(undefined, { dateStyle: 'medium', timeStyle: 'short' });

/** The exact moment, in the workspace timezone: the title on a relative stamp. */
export function fullStamp(iso: string): string {
  return fullStampFmt.format(new Date(iso));
}

/** "Nov 11", or "Nov 11, 2027" outside the current year. */
export function shortDate(when: string | Date, now: Date = new Date()): string {
  const d = new Date(when);
  const sameYear = workspaceDay(d).slice(0, 4) === workspaceDay(now).slice(0, 4);
  return (sameYear ? short : withYear).format(d);
}

/** `shortDate` for a due, start or parked date: one with no time names its own day (`shownWhen`). */
export function whenDate(value: string, now: Date = new Date(), dateOnly?: boolean): string {
  return shortDate(shownWhen(value, dateOnly).at, now);
}

/** Compact single-line plain preview of Markdown text (for Table/List Description & Latest comment cells). */
export function compactPreview(md: string | null | undefined, max = 140): string {
  if (!md) return '';
  const plain = md
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/!\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/^[#>*\-\s]+/gm, '')
    .replace(/[*_~]+/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (plain.length <= max) return plain;
  return `${plain.slice(0, max - 1).trimEnd()}…`;
}

/** Due label for a card: "Today 5:00 PM" / "Tomorrow" / "Nov 11". */
export function dueLabel(iso: string, now: Date = new Date(), dateOnly?: boolean): string {
  // The item's `due_date_only` when known; else the default due time reads as no time.
  const { at: d, bare } = shownWhen(iso, dateOnly);
  const day = workspaceDay(d);
  const today = workspaceDay(now);
  const tomorrow = workspaceDay(new Date(now.getTime() + 86_400_000));
  const time = timeFmt.format(d);
  const tail = bare ? '' : ` ${time}`;
  if (day === today) return `Today${tail}`;
  if (day === tomorrow) return `Tomorrow${tail}`;
  return shortDate(d, now);
}

/** A moment with its time whatever the day: "Today 5:00 PM", "Nov 11 9:00 AM". */
export function momentLabel(iso: string, now: Date = new Date()): string {
  const label = dueLabel(iso, now, false);
  const time = timeFmt.format(new Date(iso));
  return label.endsWith(time) ? label : `${label} ${time}`;
}

/** "just now", "2 min ago", "3 h ago", "yesterday", "Oct 3". */
export function ago(iso: string, now: Date = new Date()): string {
  const s = Math.max(0, (now.getTime() - new Date(iso).getTime()) / 1000);
  if (s < 45) return 'just now';
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`;
  if (s < 86_400) return `${Math.round(s / 3600)} h ago`;
  const days = Math.round(s / 86_400);
  if (days === 1) return 'yesterday';
  if (days < 7) return `${days} days ago`;
  return shortDate(iso, now);
}

export function isOpen(item: Item): boolean {
  return item.status?.kind !== 'done' && item.status?.kind !== 'cancelled';
}

/** The tasks `item` waits on that are still open (on the board; one the caller cannot see is
 * left out). The server's `blocked` flag is the truth; this names them. */
export function openBlockers(item: Item, items: Record<string, Item>): Item[] {
  return (item.blocked_by ?? [])
    .map((id) => items[id])
    .filter((b): b is Item => !!b && isOpen(b) && !b.archived_at);
}

/** Tooltip for a Depends on badge: the open tasks it depends on. */
export function blockedTitle(blockers: Item[]): string {
  return blockers.length ? `Depends on: ${blockers.map((b) => b.title).join(', ')}` : 'Depends on an open task';
}

export function isParked(item: Pick<Item, 'parked_until' | 'parked_note'>): boolean {
  return !!item.parked_until;
}

/** The server's default lead: a card due further out than this many days stays in Later. */
export const DEFAULT_LEAD_DAYS = 14;

/** Whether a Later card's time has come by this clock: its start day has arrived, or with no
 * start its due time less the viewer's lead days. The server decides `later`; this says when to
 * ask it. */
export function laterTimeCame(
  item: Pick<Item, 'later' | 'start_at' | 'due_at'>,
  now: Date,
  leadDays: number,
): boolean {
  if (!item.later) return false;
  if (item.start_at) return whenDay(item.start_at) <= workspaceDay(now);
  return !!item.due_at && new Date(item.due_at).getTime() - leadDays * 86_400_000 <= now.getTime();
}

export function isOverdue(item: Item, now: Date = new Date()): boolean {
  if (!isOpen(item) || item.archived_at || isParked(item) || !item.due_at) return false;
  if (item.due_date_only) return whenDay(item.due_at, true) < workspaceDay(now);
  return new Date(item.due_at) < now;
}

/** Done items leave the board at workspace midnight after they were finished. */
export function hiddenAsFinished(item: Item, now: Date = new Date()): boolean {
  if (isOpen(item)) return false;
  const when = item.completed_at ?? item.updated_at;
  return workspaceDay(new Date(when)) < workspaceDay(now);
}

/** Date-only value for an <input type="date"> from a stored due, start or parked date. */
export function dateInput(value: string | null, dateOnly?: boolean): string {
  return value ? whenDay(value, dateOnly) : '';
}

const DAY_NAMES: Record<string, string> = {
  MO: 'Monday',
  TU: 'Tuesday',
  WE: 'Wednesday',
  TH: 'Thursday',
  FR: 'Friday',
  SA: 'Saturday',
  SU: 'Sunday',
};
const UNITS: Record<string, [string, string]> = {
  DAILY: ['day', 'days'],
  WEEKLY: ['week', 'weeks'],
  MONTHLY: ['month', 'months'],
  YEARLY: ['year', 'years'],
};

function ordinal(n: number): string {
  if (n === -1) return 'last day';
  const s = ['th', 'st', 'nd', 'rd'];
  const v = n % 100;
  return n + (s[(v - 20) % 10] || s[v] || s[0]);
}

function joinWords(words: string[]): string {
  return words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words.at(-1)}`;
}

/** "FREQ=WEEKLY;INTERVAL=2;BYDAY=WE" -> "every 2 weeks on Wednesday". Falls back to the rule. */
export function describeRrule(rrule: string): string {
  const parts = Object.fromEntries(
    rrule
      .replace(/^RRULE:/i, '')
      .split(';')
      .map((p) => p.split('=') as [string, string]),
  );
  const unit = UNITS[parts.FREQ?.toUpperCase()];
  if (!unit) return rrule;
  const n = Number(parts.INTERVAL ?? 1) || 1;
  let text = n === 1 ? `every ${unit[0]}` : `every ${n} ${unit[1]}`;
  if (parts.BYDAY) {
    const days = parts.BYDAY.split(',').map((d: string) => {
      const m = /^([+-]?\d+)?([A-Z]{2})$/i.exec(d);
      if (!m) return d;
      const name = DAY_NAMES[m[2].toUpperCase()] ?? d;
      return m[1] ? `${m[1] === '-1' ? 'last' : ordinal(Number(m[1]))} ${name}` : name;
    });
    text += ` on ${joinWords(days)}`;
  } else if (parts.BYMONTHDAY) {
    text += ` on the ${joinWords(parts.BYMONTHDAY.split(',').map((d: string) => ordinal(Number(d))))}`;
  }
  return text;
}
