// The zones the board shows and reads, and the date/time preferences. `workspaceTimezone()` is the
// display/input zone: the person's own when they set one, else the workspace's. A time shown,
// picked or typed is on that clock. `scheduleTimezone()` is always the workspace's own zone: a date
// with no time is a day on that calendar. UTC instants and stored rule zones never change. Display
// formatters pass `undefined` as locale so dates and times follow the browser's language by
// default, with optional 12/24-hour and day/month order overrides.
import { SvelteMap } from 'svelte/reactivity';

export const DEFAULT_TIMEZONE = 'UTC';
export const DEFAULT_DUE_TIME = '17:00';
export const DEFAULT_AGENT_START_TIME = '06:00';
export type TimeFormat = 'auto' | '12h' | '24h';
export type DateOrder = 'auto' | 'mdy' | 'dmy';

const HHMM_RE = /^(?:[01]\d|2[0-3]):[0-5]\d$/;

const workspace = new SvelteMap<string, string>([
  ['timezone', DEFAULT_TIMEZONE],
  ['scheduleTimezone', ''],
  ['defaultDueTime', DEFAULT_DUE_TIME],
  ['agentStartTime', DEFAULT_AGENT_START_TIME],
  ['timeFormat', 'auto'],
  ['dateOrder', 'auto'],
  ['locale', ''],
]);

const zones = new Map<string, string>();
const formatters = new Map<string, Intl.DateTimeFormat>();

function safeZone(zone?: string | null): string {
  if (!zone) return DEFAULT_TIMEZONE;
  const known = zones.get(zone);
  if (known) return known;
  let valid = zone;
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: zone });
  } catch {
    valid = DEFAULT_TIMEZONE; // a zone the browser does not recognize
  }
  zones.set(zone, valid);
  return valid;
}

/** The zone the board shows and reads times in: the person's own, else the workspace's. */
export function workspaceTimezone(): string {
  return workspace.get('timezone')!;
}

/** Missing metadata (old servers or sign-out) and invalid IANA names fall back safely. */
export function setWorkspaceTimezone(zone?: string | null): void {
  workspace.set('timezone', safeZone(zone));
}

/** The workspace's own zone; the display zone when the server did not name it. */
export function scheduleTimezone(): string {
  return workspace.get('scheduleTimezone') || workspaceTimezone();
}

function safeHHMM(value: string | null | undefined, fallback: string): string {
  const s = value?.trim() ?? '';
  return HHMM_RE.test(s) ? s : fallback;
}

export function defaultDueTime(): string {
  return workspace.get('defaultDueTime')!;
}

export function agentStartTime(): string {
  return workspace.get('agentStartTime')!;
}

export function parseHHMM(hhmm: string): [number, number] {
  const [h, m] = hhmm.split(':').map(Number);
  return [Number.isFinite(h) ? h : 0, Number.isFinite(m) ? m : 0];
}

export function setWorkspaceSchedule(schedule?: {
  workspace_timezone?: string | null;
  default_due_time?: string | null;
  agent_start_time?: string | null;
}): void {
  workspace.set('scheduleTimezone', schedule?.workspace_timezone ? safeZone(schedule.workspace_timezone) : '');
  workspace.set('defaultDueTime', safeHHMM(schedule?.default_due_time, DEFAULT_DUE_TIME));
  workspace.set('agentStartTime', safeHHMM(schedule?.agent_start_time, DEFAULT_AGENT_START_TIME));
}

export function asTimeFormat(value?: string | null): TimeFormat {
  return value === '12h' || value === '24h' ? value : 'auto';
}

export function timeFormat(): TimeFormat {
  return asTimeFormat(workspace.get('timeFormat'));
}

export function setTimeFormat(value?: string | null): void {
  workspace.set('timeFormat', asTimeFormat(value));
}

export function asDateOrder(value?: string | null): DateOrder {
  return value === 'mdy' || value === 'dmy' ? value : 'auto';
}

export function dateOrder(): DateOrder {
  return asDateOrder(workspace.get('dateOrder'));
}

export function setDateOrder(value?: string | null): void {
  workspace.set('dateOrder', asDateOrder(value));
}

/** Optional display locale override (empty = follow the browser's language). Used by tests. */
export function displayLocale(): string | undefined {
  return workspace.get('locale') || undefined;
}

export function setDisplayLocale(locale?: string | null): void {
  workspace.set('locale', locale?.trim() || '');
}

/** Apply saved date/time preferences from `/me` or `account.prefs_changed`. */
export function applyDateTimePrefs(prefs?: { time_format?: string | null; date_order?: string | null }): void {
  setTimeFormat(prefs?.time_format);
  setDateOrder(prefs?.date_order);
}

/** Whether display times currently use a 24-hour clock (explicit pref, else browser locale). */
export function uses24Hour(): boolean {
  const pref = timeFormat();
  if (pref === '24h') return true;
  if (pref === '12h') return false;
  const hc = new Intl.DateTimeFormat(displayLocale(), { hour: 'numeric' }).resolvedOptions().hourCycle;
  return hc === 'h23' || hc === 'h24';
}

/** Effective day/month order for numeric slash dates (explicit pref, else browser locale). */
export function resolvedDateOrder(): 'mdy' | 'dmy' {
  const pref = dateOrder();
  if (pref === 'mdy' || pref === 'dmy') return pref;
  const parts = new Intl.DateTimeFormat(displayLocale(), {
    timeZone: 'UTC',
    month: 'numeric',
    day: 'numeric',
  }).formatToParts(new Date(Date.UTC(2026, 0, 22, 12)));
  const dayIdx = parts.findIndex((p) => p.type === 'day');
  const monthIdx = parts.findIndex((p) => p.type === 'month');
  return dayIdx >= 0 && monthIdx >= 0 && dayIdx < monthIdx ? 'dmy' : 'mdy';
}

/** Cache by locale, zone and options: a workspace or preference change cannot reuse a stale formatter. */
export function dateFormatter(
  locale: string | undefined,
  options: Intl.DateTimeFormatOptions,
  zone = workspaceTimezone(),
): Intl.DateTimeFormat {
  const timeZone = safeZone(zone);
  const resolvedLocale = locale === undefined ? displayLocale() : locale;
  const opts: Intl.DateTimeFormatOptions = { ...options, timeZone };
  if (
    locale === undefined &&
    ('hour' in options || 'timeStyle' in options) &&
    options.hourCycle === undefined &&
    options.hour12 === undefined
  ) {
    const tf = timeFormat();
    if (tf === '12h') opts.hourCycle = 'h12';
    else if (tf === '24h') opts.hourCycle = 'h23';
  }
  const key = JSON.stringify([resolvedLocale ?? '', opts]);
  let formatter = formatters.get(key);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat(resolvedLocale, opts);
    formatters.set(key, formatter);
  }
  return formatter;
}

/** Safe to hold at module scope: resolve the reactive workspace zone and prefs on every use. */
export function workspaceFormatter(locale: string | undefined, options: Intl.DateTimeFormatOptions) {
  return {
    format: (at: Date | number) => dateFormatter(locale, options).format(at),
    formatToParts: (at: Date | number) => dateFormatter(locale, options).formatToParts(at),
  };
}

/** The calendar date of an instant in a zone, as YYYY-MM-DD: en-CA's own order, with the year
 * padded, since a year before 1000 comes out shorter and would neither parse nor sort. */
export function workspaceDate(at: Date, zone = workspaceTimezone()): string {
  return dateFormatter('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit' }, zone).format(at).padStart(10, '0');
}

// --- wall clocks and instants ---------------------------------------------------------------------

const DAY_MS = 86_400_000;

/** A wall-clock reading as if it were UTC, in ms (`Date.UTC` reads years 0 to 99 as 19xx). */
function wallMs(y: number, mo: number, d: number, h: number, mi: number, s = 0): number {
  return new Date(Date.UTC(2000, mo - 1, d, h, mi, s)).setUTCFullYear(y);
}

/** How far `zone`'s clock is ahead of UTC at an instant given in whole seconds, in ms. */
function offsetAt(at: number, zone: string): number {
  const parts = dateFormatter(
    'en-US',
    { hourCycle: 'h23', year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric' },
    zone,
  ).formatToParts(at);
  const n = (type: Intl.DateTimeFormatPartTypes) => Number(parts.find((p) => p.type === type)!.value);
  return wallMs(n('year'), n('month'), n('day'), n('hour'), n('minute'), n('second')) - at;
}

/** The instant a clock in `zone` (default: the board's) shows this day and time. Where a clock
 * change repeats that time it is the first one, and where it skips it the time moves on by what
 * was skipped (2:30 becomes 3:30), as the server reads them. */
export function workspaceInstant(ymd: string, hour: number, minute = 0, zone = workspaceTimezone()): Date {
  const [y, mo, d] = ymd.split('-').map(Number);
  const wall = wallMs(y, mo, d, hour, minute);
  const before = offsetAt(wall - DAY_MS, zone);
  const after = offsetAt(wall + DAY_MS, zone);
  const early = wall - before;
  const late = wall - after;
  return new Date(offsetAt(early, zone) !== before && offsetAt(late, zone) === after ? late : early);
}

/** The time of day at an instant, as 24-hour HH:MM. */
export function clockTime(at: Date, zone = workspaceTimezone()): string {
  return dateFormatter('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }, zone).format(at);
}

// --- due and start dates --------------------------------------------------------------------------

/** Text that is a date with no time: `YYYY-MM-DD`. */
export function isBareDate(value: string): boolean {
  return /^\d{4}-\d{2}-\d{2}$/.test(value);
}

/** The instant the server stores for a date with no time: the default due time in the workspace. */
export function bareInstant(ymd: string): Date {
  return workspaceInstant(ymd, ...parseHHMM(defaultDueTime()), scheduleTimezone());
}

/** How a due or start date reads on this board. A time is its own moment. A date with no time
 * (`bare`) is a day on the workspace's calendar, the same day for everyone, so `at` is moved to
 * that day in the board's zone and every formatter here names it right. `dateOnly` is the item's
 * `due_date_only`; without it (start dates have no flag) the workspace's default due time to the
 * second reads as no time. A bare `YYYY-MM-DD` is taken as it is. */
export function shownWhen(value: string, dateOnly?: boolean): { at: Date; bare: boolean } {
  const onBoard = (ymd: string) => ({ at: workspaceInstant(ymd, ...parseHHMM(defaultDueTime())), bare: true });
  if (isBareDate(value)) return onBoard(value);
  const at = new Date(value);
  const zone = scheduleTimezone();
  const bare = dateOnly ?? (at.getTime() % 60_000 === 0 && clockTime(at, zone) === defaultDueTime());
  return bare && zone !== workspaceTimezone() ? onBoard(workspaceDate(at, zone)) : { at, bare };
}

// Item dates repeat across renders: cache the day of each.
const dayCache = new Map<string, string>();

/** The calendar day (YYYY-MM-DD) a due or start date names on this board; see `shownWhen`. */
export function whenDay(value: string, dateOnly?: boolean): string {
  const key = `${workspaceTimezone()}|${scheduleTimezone()}|${defaultDueTime()}|${dateOnly}|${value}`;
  let day = dayCache.get(key);
  if (day === undefined) {
    day = workspaceDate(shownWhen(value, dateOnly).at);
    if (dayCache.size > 50_000) dayCache.clear();
    dayCache.set(key, day);
  }
  return day;
}

const FALLBACK_TIMEZONES = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
  'America/Toronto',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Asia/Tokyo',
  'Asia/Singapore',
  'Australia/Sydney',
];

/** Every IANA time zone the browser knows (falling back to a short common list), sorted. */
export function supportedTimezones(extra: readonly (string | null | undefined)[] = []): string[] {
  let known: string[] = [];
  const intlWithSupported = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
  if (typeof intlWithSupported.supportedValuesOf === 'function') {
    try {
      known = intlWithSupported.supportedValuesOf('timeZone');
    } catch {
      known = [];
    }
  }
  const set = new Set<string>(known.length ? known : FALLBACK_TIMEZONES);
  set.add('UTC');
  for (const z of extra) {
    if (z) set.add(z);
  }
  return [...set].sort((a, b) => a.localeCompare(b));
}

/** Case-insensitive timezone search: spaces match underscores ("new york" -> "America/New_York"). */
export function filterTimezones(zones: readonly string[], query: string): string[] {
  const q = query.trim().toLowerCase().replace(/\s+/g, '_');
  if (!q) return [...zones];
  const prefix: string[] = [];
  const contains: string[] = [];
  for (const z of zones) {
    const low = z.toLowerCase();
    if (low.startsWith(q) || low.split('/').some((part) => part.startsWith(q))) {
      prefix.push(z);
    } else if (low.includes(q)) {
      contains.push(z);
    }
  }
  return [...prefix, ...contains];
}
