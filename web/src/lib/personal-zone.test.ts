// A person whose own zone differs from the workspace's: a time they pick is that moment on their
// clock and reads back the same; a date with no time is a day on the workspace's calendar.
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { cardDue } from './cards';
import { item } from './fixtures';
import { dateInput, dueLabel, isOverdue, laterTimeCame } from './format';
import { bucketOf } from './mywork';
import { auditQuery, NO_FILTERS } from './permissions';
import { dueRunAt } from './pickup';
import { parseQuickAdd } from './quickadd';
import { fromLocalInput, presets, whenText } from './reminders';
import { setWorkspaceSchedule, setWorkspaceTimezone } from './timezone';
import { revertPatch } from './undo';
import { daysLate, dueBucket, onDay } from './views';
import { asStart, joinWhen, quickPicks, splitWhen } from './when';

const WORKSPACE = 'America/Chicago';
/** 17:00 in Chicago on Wed Oct 28: what the server stores for the bare date 2026-10-28. In Tokyo
 * it is already the 29th. */
const OCT_28 = '2026-10-28T22:00:00Z';

function viewer(zone: string, workspace = WORKSPACE) {
  setWorkspaceTimezone(zone);
  setWorkspaceSchedule({ workspace_timezone: workspace });
}
beforeEach(() => viewer(WORKSPACE));
afterEach(() => {
  setWorkspaceTimezone(WORKSPACE);
  setWorkspaceSchedule();
});

describe('a picked time', () => {
  it.each([
    ['Asia/Tokyo', '2026-10-28T00:00:00.000Z'], // ahead of the workspace
    ['America/Los_Angeles', '2026-10-28T16:00:00.000Z'], // behind it
    ['Asia/Kathmandu', '2026-10-28T03:15:00.000Z'],
    [WORKSPACE, '2026-10-28T14:00:00.000Z'],
  ])('9:00 in %s is sent as that moment and reads back as 9:00', (zone, sent) => {
    viewer(zone);
    expect(joinWhen('2026-10-28', '09:00')).toBe(sent);
    expect(splitWhen(sent, false)).toEqual({ date: '2026-10-28', time: '09:00' });
  });

  it('keeps the same clock time on both sides of a clock change', () => {
    viewer('Europe/Berlin');
    expect(joinWhen('2026-10-24', '09:00')).toBe('2026-10-24T07:00:00.000Z');
    expect(joinWhen('2026-10-26', '09:00')).toBe('2026-10-26T08:00:00.000Z');
    expect(joinWhen('2026-10-25', '09:00')).toBe('2026-10-25T08:00:00.000Z');
    expect(joinWhen('2026-10-25', '01:30')).toBe('2026-10-24T23:30:00.000Z');
  });

  it.each([
    ['America/New_York', '2026-11-01', '01:30', '2026-11-01T05:30:00.000Z'],
    ['Europe/Berlin', '2026-10-25', '02:30', '2026-10-25T00:30:00.000Z'],
    ['Australia/Lord_Howe', '2026-04-05', '01:45', '2026-04-04T14:45:00.000Z'], // a half-hour change
  ])('a clock time that comes twice in %s is the first one', (zone, day, time, sent) => {
    viewer(zone);
    expect(joinWhen(day, time)).toBe(sent);
    expect(splitWhen(sent, false)).toEqual({ date: day, time });
  });

  it.each([
    ['America/New_York', '2026-03-08', '02:30', '2026-03-08T07:30:00.000Z'],
    ['Europe/Berlin', '2026-03-29', '02:30', '2026-03-29T01:30:00.000Z'],
  ])('a clock time %s skips moves on by the hour that was skipped', (zone, day, time, sent) => {
    viewer(zone);
    expect(joinWhen(day, time)).toBe(sent);
    expect(splitWhen(sent, false)).toEqual({ date: day, time: '03:30' });
  });

  it('17:00 on the person’s own clock is a time, not a date without one', () => {
    viewer('Asia/Tokyo');
    const sent = joinWhen('2026-10-28', '17:00')!;
    expect(splitWhen(sent)).toEqual({ date: '2026-10-28', time: '17:00' });
    expect(dueLabel(sent, new Date('2026-10-28T01:00:00Z'), false)).toBe('Today 5:00 PM');
  });

  it.each([
    ['Asia/Tokyo', '07:00'],
    [WORKSPACE, '17:00'],
  ])('a start time in %s at the workspace’s default due time (%s there) still reads back', (zone, time) => {
    viewer(zone);
    expect(splitWhen(asStart(joinWhen('2026-10-28', time)))).toEqual({ date: '2026-10-28', time });
    expect(asStart(joinWhen('2026-10-28', '09:00'))).toBe(joinWhen('2026-10-28', '09:00'));
    expect(asStart('2026-10-28')).toBe('2026-10-28');
    const typed = parseQuickAdd(`x start:2026-10-28 ${time}`, new Date('2026-10-20T12:00:00Z')).start;
    expect(splitWhen(typed)).toEqual({ date: '2026-10-28', time });
  });

  it('moves to another day at the same clock time', () => {
    viewer('Asia/Tokyo');
    expect(onDay('2026-10-30', '2026-10-28T00:00:00Z')).toBe('2026-10-30T00:00:00.000Z');
  });
});

describe('quick add', () => {
  const now = new Date('2026-10-22T20:00:00Z'); // Thu 15:00 in Chicago, Fri 05:00 in Tokyo
  it('reads a typed time on the person’s clock, for due and start', () => {
    viewer('Asia/Tokyo');
    expect(parseQuickAdd('Call today 4pm', now).due).toBe('2026-10-23T07:00:00.000Z');
    expect(parseQuickAdd('Call start:tomorrow 9am', now).start).toBe('2026-10-24T00:00:00.000Z');
    expect(parseQuickAdd('Standup every day 9am', now)).toMatchObject({ due: '2026-10-23T00:00:00.000Z', rrule: 'FREQ=DAILY' });
    expect(parseQuickAdd('Call tomorrow', now).due).toBe('2026-10-24');
  });

  it('counts "in 1 hour" from now, even through a repeated hour', () => {
    viewer('America/New_York');
    expect(parseQuickAdd('Call in 1 hour', new Date('2026-11-01T05:30:20Z')).due).toBe('2026-11-01T06:30:00.000Z');
  });
});

describe('reminders and the audit log', () => {
  const now = new Date('2026-10-28T01:00:00Z'); // Wed 10:00 in Tokyo, Tue 20:00 in Chicago
  it('a custom time and the one-click times are on the person’s clock, whatever the device says', () => {
    viewer('Asia/Tokyo');
    expect(fromLocalInput('2026-10-28T18:00')).toBe('2026-10-28T09:00:00.000Z');
    const at = Object.fromEntries(presets(now).map((p) => [p.key, p.body.at]));
    expect(at.eve).toBe('2026-10-28T09:00:00.000Z');
    expect(at.tom).toBe('2026-10-29T00:00:00.000Z');
    expect(at.mon).toBe('2026-11-02T00:00:00.000Z');
  });

  it('a fixed reminder always shows its time', () => {
    viewer('Asia/Tokyo');
    const text = (iso: string) => whenText({ remind_at: iso, before_minutes: null, at: null }, now);
    expect(text('2026-10-28T08:00:00Z')).toBe('Today 5:00 PM');
    expect(text(OCT_28)).toBe('Tomorrow 7:00 AM');
    expect(text('2026-11-02T00:00:00Z')).toBe('Nov 2 9:00 AM');
  });

  it('a day in the audit log is the person’s day', () => {
    viewer('Asia/Tokyo');
    const q = new URLSearchParams(auditQuery({ ...NO_FILTERS, since: '2026-10-28', until: '2026-10-28' }).slice(1));
    expect(q.get('since')).toBe('2026-10-27T15:00:00.000Z');
    expect(q.get('until')).toBe('2026-10-28T15:00:00.000Z');
  });
});

describe('a date with no time', () => {
  const tokyoOn = (day: string) => new Date(`${day}T03:00:00Z`); // noon in Tokyo
  const card = item({ due_at: OCT_28, due_date_only: true });

  it('is sent as the bare date', () => {
    viewer('Asia/Tokyo');
    expect(joinWhen('2026-10-28', '')).toBe('2026-10-28');
  });

  it.each(['Asia/Tokyo', 'America/Los_Angeles', 'Pacific/Kiritimati', 'Pacific/Honolulu'])('keeps its day in %s', (zone) => {
    viewer(zone);
    expect(splitWhen(OCT_28, true)).toEqual({ date: '2026-10-28', time: '' });
    expect(splitWhen(OCT_28)).toEqual({ date: '2026-10-28', time: '' }); // a start date has no flag
    expect(dateInput(OCT_28, true)).toBe('2026-10-28');
    expect(cardDue(OCT_28, new Date('2026-10-20T12:00:00Z'), false, true).text).toBe('Oct 28');
    expect(quickPicks(new Date('2026-10-20T12:00:00Z'), OCT_28, true)[3]).toEqual({ label: '+1 week', date: '2026-11-04' });
    expect(revertPatch(card, { due_at: null })).toEqual({ due_at: '2026-10-28' });
  });

  it('is today, then late, by the day it names', () => {
    viewer('Asia/Tokyo');
    expect(cardDue(OCT_28, tokyoOn('2026-10-28'), false, true)).toEqual({ text: 'Today', tone: 'today' });
    expect(dueLabel(OCT_28, tokyoOn('2026-10-27'), true)).toBe('Tomorrow');
    expect(bucketOf(card, tokyoOn('2026-10-28'))).toBe('today');
    expect(dueBucket(card, '2026-10-28', 7)).toBe('today');
    expect(isOverdue(card, tokyoOn('2026-10-28'))).toBe(false);
    expect(isOverdue(card, tokyoOn('2026-10-29'))).toBe(true);
    expect(daysLate(card, tokyoOn('2026-10-30'))).toBe(2);
    expect(laterTimeCame({ later: true, start_at: OCT_28, due_at: null }, tokyoOn('2026-10-28'), 14)).toBe(true);
  });

  it('starts an agent at the workspace’s start time that day', () => {
    viewer('Asia/Tokyo');
    expect(dueRunAt(card)).toBe(Date.parse('2026-10-28T11:00:00Z')); // 06:00 in Chicago
  });

  it('a stored bare day (a parked card) is that day in every zone', () => {
    for (const zone of ['Asia/Tokyo', WORKSPACE, 'Pacific/Honolulu', 'Pacific/Kiritimati']) {
      viewer(zone);
      expect(dateInput('2026-10-28')).toBe('2026-10-28');
    }
  });
});
