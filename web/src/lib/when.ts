// The drawer's date pickers: a stored UTC instant <-> a date plus an optional time on the board's
// clock, and the quick picks. Pure; `now` is passed in. A picked time is sent as its instant,
// because Slate reads a time with no zone as workspace time, which may not be the person's; a date
// with no time is sent bare (docs/core.md "The date rule").

import { workspaceDay } from './quickadd';
import { clockTime, dateFormatter, isBareDate, parseHHMM, shownWhen, uses24Hour, workspaceInstant } from './timezone';

/** The default due time: a date with no time means 17:00 workspace. */
export const DEFAULT_TIME = '17:00';

/** Valid calendar years accepted by Slate's server (`src/slate/dates.py`). */
export const MIN_DATE_YEAR = 1970;
export const MAX_DATE_YEAR = 9998;
export const MIN_DATE = '1970-01-01';
export const MAX_DATE = '9998-12-31';

/** True for a complete, real YYYY-MM-DD calendar date within Slate's accepted year range.
 * Native `<input type="date">` emits `change` events for half-typed years (`0002-01-10`,
 * `0202-01-10`); this rejects them until the full year is entered. */
export function isCompleteDate(ymd: string): boolean {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd);
  if (!m) return false;
  const y = Number(m[1]);
  const mo = Number(m[2]);
  const d = Number(m[3]);
  if (y < MIN_DATE_YEAR || y > MAX_DATE_YEAR || mo < 1 || mo > 12 || d < 1 || d > 31) return false;
  const dt = new Date(Date.UTC(y, mo - 1, d));
  return dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d;
}

/** 0 = Sunday … 6 = Saturday, for a YYYY-MM-DD calendar date. */
export function weekday(ymd: string): number {
  return new Date(`${ymd}T12:00:00Z`).getUTCDay();
}

const FIRST_DAY = Date.parse('0001-01-01T12:00:00Z');
const LAST_DAY = Date.parse('9999-12-31T12:00:00Z');

/** `ymd` moved by `days`, kept within the years 1 to 9999: a saved filter can hold any number.
 * Text that is not a date stays as it is. */
export function addDays(ymd: string, days: number): string {
  const at = Date.parse(`${ymd}T12:00:00Z`) + days * 86_400_000;
  if (Number.isNaN(at)) return ymd;
  return new Date(Math.min(LAST_DAY, Math.max(FIRST_DAY, at))).toISOString().slice(0, 10);
}

/** A stored date as the board's date and time; `time` is '' for a date with no time. `dateOnly` is
 * the item's `due_date_only`, left out for start dates, which have no flag (`shownWhen`). */
export function splitWhen(iso: string | null, dateOnly?: boolean): { date: string; time: string } {
  if (!iso) return { date: '', time: '' };
  const { at, bare } = shownWhen(iso, dateOnly);
  return { date: workspaceDay(at), time: bare ? '' : clockTime(at) };
}

/** What to send: null clears, a bare date has no time, a date and time is that moment on the
 * board's clock as an instant. */
export function joinWhen(date: string, time: string): string | null {
  if (!date) return null;
  return time ? workspaceInstant(date, ...parseHHMM(time)).toISOString() : date;
}

/** What to send for a start date, given what `joinWhen` made. Start dates have no date-only flag:
 * the workspace's default due time reads as no time (`shownWhen`), so a time that falls exactly
 * there goes one second later and stays a time. */
export function asStart(when: string | null): string | null {
  if (!when || isBareDate(when) || !shownWhen(when).bare) return when;
  return new Date(Date.parse(when) + 1000).toISOString();
}

export interface QuickPick {
  label: string;
  date: string;
}

/** Today, Tomorrow, next Monday, and one week on from the current date (or from today). */
export function quickPicks(now: Date, current: string | null = null, dateOnly?: boolean): QuickPick[] {
  const today = workspaceDay(now);
  const weekday = new Date(`${today}T12:00:00Z`).getUTCDay(); // 0 = Sunday
  const toMonday = ((8 - weekday) % 7) || 7; // strictly after today
  const from = current ? splitWhen(current, dateOnly).date : today;
  return [
    { label: 'Today', date: today },
    { label: 'Tomorrow', date: addDays(today, 1) },
    { label: 'Next Mon', date: addDays(today, toMonday) },
    { label: '+1 week', date: addDays(from, 7) },
  ];
}

/** "Wed, Oct 28" (or the browser locale's equivalent) for a YYYY-MM-DD, independent of the viewer's
 * zone; '' when it is not a date. */
export function longDay(ymd: string): string {
  const at = new Date(`${ymd}T12:00:00Z`);
  if (Number.isNaN(at.getTime())) return '';
  return dateFormatter(undefined, { weekday: 'short', month: 'short', day: 'numeric' }, 'UTC').format(at);
}

/** "5:30 PM" or "17:30" for "17:30", following the display clock preference and browser locale. */
export function timeLabel(hhmm: string): string {
  const [h, m] = hhmm.split(':').map(Number);
  if (uses24Hour()) return `${pad2(h)}:${pad2(m)}`;
  return dateFormatter(
    undefined,
    { hour: 'numeric', minute: '2-digit' },
    'UTC',
  ).format(new Date(Date.UTC(2026, 0, 1, h, m)));
}

function shortTimeLabel(hhmm: string): string {
  const [h, m] = hhmm.split(':').map(Number);
  if (uses24Hour()) return `${pad2(h)}:${pad2(m)}`;
  if (m !== 0) return timeLabel(hhmm);
  return dateFormatter(undefined, { hour: 'numeric' }, 'UTC').format(
    new Date(Date.UTC(2026, 0, 1, h, 0)),
  );
}

export interface TimeSlot {
  hhmm: string;
  label: string;
}

const pad2 = (n: number) => String(n).padStart(2, '0');

function buildStepHHMM(stepMinutes: number): string[] {
  const out: string[] = [];
  for (let mins = 0; mins < 24 * 60; mins += stepMinutes) {
    out.push(`${pad2(Math.floor(mins / 60))}:${pad2(mins % 60)}`);
  }
  return out;
}

const HALF_HOUR_HHMM = buildStepHHMM(30);
const QUARTER_HOUR_HHMM = buildStepHHMM(15);
const PRESET_HHMM = ['06:00', '09:00', '12:00', '15:00', '17:00', '20:00'] as const;

/** Reactive one-click common task times shown in the date selector. */
export function timePresets(): { hhmm: string; label: string; short: string }[] {
  return PRESET_HHMM.map((hhmm) => ({
    hhmm,
    label: timeLabel(hhmm),
    short: shortTimeLabel(hhmm),
  }));
}

/** All 48 half-hour slots across the day, formatted in the active 12/24-hour style. */
export function timeSlots(): TimeSlot[] {
  return HALF_HOUR_HHMM.map((hhmm) => ({ hhmm, label: timeLabel(hhmm) }));
}

/** One-click common task times (snapshot at import; prefer `timePresets()` in reactive UI). */
export const TIME_PRESETS: readonly { hhmm: string; label: string; short: string }[] = timePresets();

/** All 48 half-hour slots (snapshot at import; prefer `timeSlots()` / `filterTimeSlots('')`). */
export const TIME_SLOTS: readonly TimeSlot[] = timeSlots();

/** Parse a typed time string into canonical 24-hour "HH:MM", or null if invalid.
 * Accepts "6a", "6am", "6:00 AM", "09:30", "930", "930p", "14:30", "1430", "noon", "midnight",
 * and bare hours (1-7 mean PM, 8-12 mean AM/noon, 13-23 mean 24-hour). */
export function parseTimeInput(raw: string): string | null {
  const s = raw.trim().toLowerCase().replace(/\./g, '');
  if (!s) return null;
  if (s === 'noon') return '12:00';
  if (s === 'midnight') return '00:00';

  const m = /^(\d{1,4})(?::(\d{2}))?\s*([ap]m?)?$/.exec(s);
  if (!m) return null;
  const [, digits, minPart, meridiem] = m;
  let h: number;
  let min: number;
  if (minPart !== undefined) {
    if (digits.length > 2) return null;
    h = Number(digits);
    min = Number(minPart);
  } else if (digits.length >= 3) {
    h = Number(digits.slice(0, -2));
    min = Number(digits.slice(-2));
  } else {
    h = Number(digits);
    min = 0;
  }
  if (min > 59) return null;

  if (meridiem) {
    if (h < 1 || h > 12) return null;
    if (meridiem.startsWith('p')) h = h === 12 ? 12 : h + 12;
    else h = h === 12 ? 0 : h;
  } else {
    if (h > 23) return null;
    // Bare 1-7 without colon or leading zero (e.g. "2") reads as PM, matching quick add.
    if (minPart === undefined && digits.length === 1 && h >= 1 && h <= 7) h += 12;
  }
  return `${pad2(h)}:${pad2(min)}`;
}

/** Clickable time suggestions for a typed query: 48 half-hour slots when blank, else matching
 * quarter-hour slots plus the exact parsed time first when it is valid. */
export function filterTimeSlots(query: string): TimeSlot[] {
  const trimmed = query.trim();
  if (!trimmed) return timeSlots();
  const lower = trimmed.toLowerCase();
  const compact = lower.replace(/[\s:]/g, '');

  const out: TimeSlot[] = [];
  const seen = new Set<string>();
  const add = (slot: TimeSlot) => {
    if (seen.has(slot.hhmm)) return;
    seen.add(slot.hhmm);
    out.push(slot);
  };

  // Match 15-minute slots against formatted label, compact label ("930am"), and 24-hour HH:MM.
  const matched: TimeSlot[] = [];
  for (const hhmm of QUARTER_HOUR_HHMM) {
    const slot = { hhmm, label: timeLabel(hhmm) };
    const lbl = slot.label.toLowerCase();
    const lblCompact = lbl.replace(/[\s:]/g, '');
    const hhmmCompact = slot.hhmm.replace(':', '');
    if (
      lbl.startsWith(lower) ||
      lblCompact.startsWith(compact) ||
      slot.hhmm.startsWith(lower) ||
      hhmmCompact.startsWith(compact) ||
      (lower === 'noon' && slot.hhmm === '12:00') ||
      (lower === 'midnight' && slot.hhmm === '00:00')
    ) {
      matched.push(slot);
    }
  }

  const parsed = parseTimeInput(trimmed);
  // If the user typed a valid non-quarter-hour time (e.g. "9:07am"), offer it first.
  if (parsed && !matched.some((s) => s.hhmm === parsed)) {
    add({ hhmm: parsed, label: timeLabel(parsed) });
  }
  for (const slot of matched) add(slot);
  // If nothing matched as a prefix (e.g. "2p" -> 14:00), still offer the parsed time.
  if (parsed && out.length === 0) add({ hhmm: parsed, label: timeLabel(parsed) });
  return out;
}
