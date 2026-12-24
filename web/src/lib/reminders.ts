// Reminders on the board: the "Remind me" presets in the task window, how a reminder reads
// ("Tomorrow 9:00 AM", "1 hour before due"), and the daily digest's one-line summary. The
// server fires them (service/reminders.py); the board only sets, lists and removes.

import { momentLabel } from "./format";
import { workspaceDay } from "./quickadd";
import { clockTime, workspaceInstant } from "./timezone";
import { addDays, joinWhen, weekday } from "./when";

export interface Reminder {
  id: string;
  item_id: string;
  item_title: string | null;
  account_id: string;
  account: string | null;
  remind_at: string | null;
  before_minutes: number | null;
  at: string | null;
  note: string | null;
  fired: boolean;
  created_by: string;
  created_at: string;
}

/** What POST /items/{id}/reminders takes. */
export interface ReminderBody {
  at?: string;
  before_minutes?: number;
  account?: string;
  note?: string;
}

export interface Preset {
  key: string;
  label: string;
  body: ReminderBody;
}

/** "at the due time", "15 min before due", "1 hour before due", "2 days before due". */
export function leadText(minutes: number): string {
  if (minutes <= 0) return "at the due time";
  const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;
  if (minutes % 10080 === 0)
    return `${plural(minutes / 10080, "week")} before due`;
  if (minutes % 1440 === 0)
    return `${plural(minutes / 1440, "day")} before due`;
  if (minutes % 60 === 0) return `${plural(minutes / 60, "hour")} before due`;
  return `${minutes} min before due`;
}

/** How a reminder reads on its chip. */
export function whenText(
  r: Pick<Reminder, "remind_at" | "before_minutes" | "at">,
  now = new Date(),
): string {
  if (r.remind_at) return momentLabel(r.remind_at, now);
  return leadText(r.before_minutes ?? 0);
}

/** The one-click fixed times, relative to now (before-due ones are BEFORE_DUE), on the board's
 * clock. */
export function presets(now: Date): Preset[] {
  const iso = (d: Date) => d.toISOString();
  const today = workspaceDay(now);
  const monday = addDays(today, (8 - weekday(today)) % 7 || 7);
  const out: Preset[] = [
    {
      key: "20m",
      label: "In 20 minutes",
      body: { at: iso(new Date(now.getTime() + 20 * 60_000)) },
    },
    {
      key: "1h",
      label: "In 1 hour",
      body: { at: iso(new Date(now.getTime() + 3_600_000)) },
    },
    {
      key: "3h",
      label: "In 3 hours",
      body: { at: iso(new Date(now.getTime() + 3 * 3_600_000)) },
    },
  ];
  if (clockTime(now) < "17:00")
    out.push({
      key: "eve",
      label: "This evening (6 PM)",
      body: { at: iso(workspaceInstant(today, 18)) },
    });
  out.push(
    {
      key: "tom",
      label: "Tomorrow morning (9 AM)",
      body: { at: iso(workspaceInstant(addDays(today, 1), 9)) },
    },
    {
      key: "mon",
      label: "Next Monday (9 AM)",
      body: { at: iso(workspaceInstant(monday, 9)) },
    },
  );
  return out;
}

/** The "Before due" toggles in the task window: any number at once, none by default. */
export const BEFORE_DUE: { minutes: number; label: string }[] = [
  { minutes: 0, label: "At due" },
  { minutes: 5, label: "5 min" },
  { minutes: 15, label: "15 min" },
  { minutes: 30, label: "30 min" },
  { minutes: 60, label: "1 hour" },
  { minutes: 120, label: "2 hours" },
  { minutes: 1440, label: "1 day" },
  { minutes: 2880, label: "2 days" },
  { minutes: 10080, label: "1 week" },
];

export type LeadUnit = "min" | "hour" | "day" | "week";
const UNIT_MINUTES: Record<LeadUnit, number> = { min: 1, hour: 60, day: 1440, week: 10080 };
/** The server's limit on a lead (service/reminders.py MAX_BEFORE_MINUTES: 60 days). */
export const MAX_LEAD_MINUTES = 60 * 24 * 60;

/** A custom "N units before due" as minutes, or null when it is not a usable lead. */
export function customLead(amount: number | string, unit: LeadUnit): number | null {
  const n = Number(amount);
  if (!Number.isInteger(n) || n < 1) return null;
  const m = n * UNIT_MINUTES[unit];
  return m <= MAX_LEAD_MINUTES ? m : null;
}

/** A `datetime-local` input's value as an ISO instant on the board's clock, or null. */
export function fromLocalInput(value: string): string | null {
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})/.exec(value);
  return m && joinWhen(m[1], m[2]);
}

export interface DigestCounts {
  overdue?: number;
  today?: number;
  waiting?: number;
}

/** "2 overdue, 1 due today, 1 waiting on you" (the digest event's `after.counts`). */
export function digestText(counts: DigestCounts | undefined): string {
  const c = counts ?? {};
  const bits = [
    c.overdue ? `${c.overdue} overdue` : "",
    c.today ? `${c.today} due today` : "",
    c.waiting ? `${c.waiting} waiting on you` : "",
  ].filter(Boolean);
  return bits.length ? bits.join(", ") : "nothing due";
}

/** Hour choices for the digest, "6 AM" … "9 PM". */
export function hourLabel(h: number): string {
  if (h === 0) return "12 AM";
  if (h === 12) return "12 PM";
  return h < 12 ? `${h} AM` : `${h - 12} PM`;
}
