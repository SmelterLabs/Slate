// Workspace-wide display/input zone and date/time preferences. UTC instants and stored rule
// zones never change. Display formatters pass `undefined` as locale so dates and times follow
// the browser's language by default, with optional 12/24-hour and day/month order overrides.
import { SvelteMap } from 'svelte/reactivity';

export const DEFAULT_TIMEZONE = 'UTC';
export const DEFAULT_DUE_TIME = '17:00';
export const DEFAULT_AGENT_START_TIME = '06:00';
export type TimeFormat = 'auto' | '12h' | '24h';
export type DateOrder = 'auto' | 'mdy' | 'dmy';

const HHMM_RE = /^(?:[01]\d|2[0-3]):[0-5]\d$/;

const workspace = new SvelteMap<string, string>([
  ['timezone', DEFAULT_TIMEZONE],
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

export function workspaceTimezone(): string {
  return workspace.get('timezone')!;
}

/** Missing metadata (old servers or sign-out) and invalid IANA names fall back safely. */
export function setWorkspaceTimezone(zone?: string | null): void {
  workspace.set('timezone', safeZone(zone));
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
  default_due_time?: string | null;
  agent_start_time?: string | null;
}): void {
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
