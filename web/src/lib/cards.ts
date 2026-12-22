// What a board card says and how it is coloured: the due label in ClickUp's words, the colour of
// a tag pill, and whether a column is folded. Pure.

import { workspaceDay } from './quickadd';
import { defaultDueTime, workspaceFormatter } from './timezone';
import type { Tag } from './types';
import { addDays } from './when';

export type DueTone = 'overdue' | 'today' | 'soon' | 'later' | 'done';

const time = workspaceFormatter(undefined, { hour: 'numeric', minute: '2-digit' });
const hm24 = workspaceFormatter('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
const weekdayFmt = workspaceFormatter(undefined, { weekday: 'short' });
const monthDay = workspaceFormatter(undefined, { month: 'short', day: 'numeric' });
const monthDayYear = workspaceFormatter(undefined, {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
});

/** "4:00 pm" / "16:00", or '' for 17:00 when date-only status is unknown (Slate's stand-in for "no time"). */
function clock(d: Date, dateOnly?: boolean): string {
  if (dateOnly === true) return '';
  if (dateOnly !== false && hm24.format(d) === defaultDueTime()) return '';
  return time.format(d).replace(' AM', ' am').replace(' PM', ' pm');
}

/**
 * The due pill on a card, as ClickUp writes it: "Today, 4:00 pm", "Tomorrow", "Sun, 4:00 am"
 * within the week, "Nov 1" later, "Yesterday" / "4 days ago" just past, "Aug 2 · 82d late" long past
 * ("Aug 2" once closed). Date-only cards stay "Today" until midnight.
 */
export function cardDue(
  iso: string,
  now: Date,
  closed = false,
  dateOnly?: boolean,
): { text: string; tone: DueTone } {
  const d = new Date(iso);
  const day = workspaceDay(d);
  const today = workspaceDay(now);
  const t = clock(d, dateOnly);
  const withTime = (s: string) => (t ? `${s}, ${t}` : s);
  const tone = (open: DueTone): DueTone => (closed ? 'done' : open);
  if (day === today) {
    const past = !dateOnly && d.getTime() < now.getTime();
    return { text: withTime('Today'), tone: tone(past ? 'overdue' : 'today') };
  }
  if (day < today) {
    const days = Math.round(
      (Date.parse(`${today}T12:00:00Z`) - Date.parse(`${day}T12:00:00Z`)) / 86_400_000,
    );
    // Past a week the date alone hides the age, so open items say how late they are.
    const old = closed ? sameYear(d, now) : `${sameYear(d, now)} · ${days}d late`;
    const text = days === 1 ? 'Yesterday' : days < 7 ? `${days} days ago` : old;
    return { text, tone: tone('overdue') };
  }
  if (day === addDays(today, 1)) return { text: withTime('Tomorrow'), tone: tone('soon') };
  if (day <= addDays(today, 6)) return { text: withTime(weekdayFmt.format(d)), tone: tone('soon') };
  return { text: sameYear(d, now), tone: tone('later') };
}

function sameYear(d: Date, now: Date): string {
  return (workspaceDay(d).slice(0, 4) === workspaceDay(now).slice(0, 4) ? monthDay : monthDayYear).format(d);
}

/** Start dates read like due dates but never turn red. */
export function cardStart(iso: string, now: Date): string {
  return cardDue(iso, now, true).text;
}

// ClickUp's tag palette: saturated pills with white or dark text.
export const TAG_PALETTE = [
  '#1f9d55', // green
  '#e8590c', // orange
  '#f2c200', // yellow
  '#7048e8', // violet
  '#0b7a8c', // teal
  '#d6336c', // pink
  '#1971c2', // blue
  '#2b2f36', // near-black
  '#8f6820', // ochre
  '#5f3dc4', // indigo
  '#2f9e44', // leaf
  '#c92a2a', // red
];

function hash(s: string): number {
  let h = 0;
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) | 0;
  return Math.abs(h);
}

const CSS_COLOR = /^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$|^[a-z]{3,20}$/i;

function expandHex(color: string): string | null {
  const s = color.trim();
  const short = /^#?([0-9a-f]{3})[0-9a-f]?$/i.exec(s);
  if (short) return `#${short[1][0]}${short[1][0]}${short[1][1]}${short[1][1]}${short[1][2]}${short[1][2]}`;
  const full = /^#?([0-9a-f]{6})(?:[0-9a-f]{2})?$/i.exec(s);
  return full ? `#${full[1]}` : null;
}

function isValidCssColor(color: string): boolean {
  const s = color.trim();
  if (!CSS_COLOR.test(s)) return false;
  if (s.startsWith('#')) return true;
  return typeof CSS === 'undefined' || !CSS.supports || CSS.supports('color', s);
}

/** Dark text on light backgrounds, white on dark (WCAG relative luminance). */
export function textOn(hex: string): string {
  const full = expandHex(hex);
  if (!full) return '#fff';
  const n = parseInt(full.slice(1), 16);
  const lin = (c: number) => {
    const v = c / 255;
    return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  };
  const L = 0.2126 * lin((n >> 16) & 255) + 0.7152 * lin((n >> 8) & 255) + 0.0722 * lin(n & 255);
  return L > 0.2 ? '#1d2127' : '#fff'; // where dark and white text read equally well
}

/** A tag's pill colours: its own colour when it has one, else a stable pick from the palette. */
export function tagColor(name: string, tags: Record<string, Tag>): { bg: string; fg: string } {
  const own = tags[name]?.color;
  const bg = own && isValidCssColor(own) ? own.trim() : TAG_PALETTE[hash(name) % TAG_PALETTE.length];
  return { bg, fg: textOn(bg) };
}

// --- column collapse (the per-view choices live in the account prefs, board.collapsedFor) ----

/** Whether a column shows as a thin strip: the viewer's choice, else empty columns collapse. */
export function isCollapsed(
  key: string,
  count: number,
  manual: Record<string, boolean>,
  collapseEmpty: boolean,
): boolean {
  if (key in manual) return manual[key];
  if (key === 'later') return true;
  return collapseEmpty && count === 0;
}
