import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  agentStartTime,
  dateFormatter,
  defaultDueTime,
  filterTimezones,
  resolvedDateOrder,
  setDateOrder,
  setDisplayLocale,
  setTimeFormat,
  setWorkspaceSchedule,
  setWorkspaceTimezone,
  supportedTimezones,
  uses24Hour,
  workspaceFormatter,
  bareInstant,
  workspaceInstant,
  workspaceTimezone,
} from './timezone';
import { workspaceDay, parseQuickAdd } from './quickadd';
import { dateInput, dueLabel, shortDate } from './format';
import { chatDay } from './chat';
import { filterTimeSlots, splitWhen, timeLabel, timePresets } from './when';
import { cardDue } from './cards';
import { stamp } from './activity';
import { dayOf } from './views';
import { dueRunAt } from './pickup';

const boundary = new Date('2030-01-01T23:30:00Z');
// Each test starts in the sample zone and locale; with no zone given the board falls back to UTC.
beforeEach(() => {
  setWorkspaceTimezone('America/Chicago');
  setWorkspaceSchedule();
  setDisplayLocale('en-US');
  setTimeFormat('auto');
  setDateOrder('auto');
});
afterEach(() => {
  setWorkspaceTimezone('America/Chicago');
  setWorkspaceSchedule();
  setDisplayLocale('en-US');
  setTimeFormat('auto');
  setDateOrder('auto');
});

describe('workspace timezone', () => {
  it('changes all pre-imported formatters and natural dates at a UTC day boundary', () => {
    expect(workspaceDay(boundary)).toBe('2030-01-01');
    expect(dayOf(boundary.toISOString())).toBe('2030-01-01');
    expect(splitWhen(boundary.toISOString(), false)).toEqual({ date: '2030-01-01', time: '17:30' });
    setWorkspaceTimezone('Asia/Tokyo');
    expect(workspaceTimezone()).toBe('Asia/Tokyo');
    expect(workspaceDay(boundary)).toBe('2030-01-02');
    expect(dayOf(boundary.toISOString())).toBe('2030-01-02');
    expect(workspaceInstant('2030-01-02', 9).toISOString()).toBe('2030-01-02T00:00:00.000Z');
    expect(dateInput(boundary.toISOString())).toBe('2030-01-02');
    expect(parseQuickAdd('Call today at 9am', boundary).due).toBe('2030-01-02T00:00:00.000Z');
    expect(parseQuickAdd('Call at 8am', boundary).due).toBe('2030-01-02T23:00:00.000Z');
    expect(shortDate(boundary.toISOString(), boundary)).toBe('Jan 2');
    expect(dueLabel(boundary.toISOString(), boundary, false)).toBe('Today 8:30 AM');
    expect(splitWhen(boundary.toISOString(), false)).toEqual({ date: '2030-01-02', time: '08:30' });
    expect(cardDue(boundary.toISOString(), boundary).text).toContain('8:30 am');
    expect(stamp(boundary.toISOString(), boundary)).toBe('8:30 AM');
    expect(chatDay('2030-01-01T00:30:00Z', boundary)).toBe('Yesterday');
    setWorkspaceTimezone('America/Chicago');
    expect(workspaceDay(boundary)).toBe('2030-01-01');
    expect(dueLabel(boundary.toISOString(), boundary, false)).toBe('Today 5:30 PM');
  });

  it('compares activity years in the workspace rather than the device zone', () => {
    setWorkspaceTimezone('Asia/Tokyo');
    expect(stamp('2029-12-31T14:00:00Z', new Date('2029-12-31T23:30:00Z'))).toContain('2029');
  });

  it('caches by zone, preserving explicitly requested rule zones', () => {
    const opts = { hour: 'numeric' } as const;
    const chicago = dateFormatter('en-US', opts);
    const dynamic = workspaceFormatter('en-US', opts);
    expect(dateFormatter('en-US', opts)).toBe(chicago);
    setWorkspaceTimezone('Asia/Tokyo');
    expect(dateFormatter('en-US', opts)).not.toBe(chicago);
    expect(dynamic.format(boundary)).toBe('8 AM');
    expect(dateFormatter('en-US', opts, 'America/Chicago')).toBe(chicago);
    setWorkspaceTimezone('America/Chicago');
    expect(dateFormatter('en-US', opts)).toBe(chicago);
    expect(dynamic.format(boundary)).toBe('5 PM');
  });

  it('defaults before metadata and resets missing or invalid zones safely', () => {
    for (const zone of [undefined, '', 'Not/A_Zone']) {
      setWorkspaceTimezone('Asia/Tokyo');
      setWorkspaceTimezone(zone);
      expect(workspaceTimezone()).toBe('UTC');
      expect(workspaceDay(boundary)).toBe('2030-01-01');
    }
  });
});

describe('date and time preferences', () => {
  const sampleNow = new Date('2026-10-23T15:00:00Z'); // Fri 10:00 CDT

  it('switches between 12-hour and 24-hour across formatters, cards, and time picker', () => {
    setTimeFormat('24h');
    expect(uses24Hour()).toBe(true);
    expect(timeLabel('17:30')).toBe('17:30');
    expect(timeLabel('06:00')).toBe('06:00');
    expect(timePresets()[4]).toEqual({ hhmm: '17:00', label: '17:00', short: '17:00' });
    expect(filterTimeSlots('17:30')[0]).toEqual({ hhmm: '17:30', label: '17:30' });
    expect(dueLabel('2026-10-23T21:00:00Z', sampleNow, false)).toBe('Today 16:00');
    // Date-only 17:00 default still hides the time in 24-hour mode.
    expect(dueLabel('2026-10-23T22:00:00Z', sampleNow)).toBe('Today');
    expect(cardDue('2026-10-23T21:00:00Z', sampleNow)).toEqual({ text: 'Today, 16:00', tone: 'today' });
    expect(cardDue('2026-10-23T22:00:00Z', sampleNow)).toEqual({ text: 'Today', tone: 'today' });
    expect(stamp('2026-10-23T21:14:00Z', sampleNow)).toBe('16:14');

    setTimeFormat('12h');
    expect(uses24Hour()).toBe(false);
    expect(timeLabel('17:30')).toBe('5:30 PM');
    expect(dueLabel('2026-10-23T21:00:00Z', sampleNow, false)).toBe('Today 4:00 PM');
    expect(cardDue('2026-10-23T21:00:00Z', sampleNow)).toEqual({ text: 'Today, 4:00 pm', tone: 'today' });
  });

  it('follows the display locale in auto mode for dates, clock, and quick-add date order', () => {
    setDisplayLocale('en-GB');
    expect(resolvedDateOrder()).toBe('dmy');
    expect(shortDate('2026-11-05T18:00:00Z', sampleNow)).toBe('5 Nov');
    expect(parseQuickAdd('Pay bill 11/2', new Date('2026-01-10T15:00:00Z')).due).toBe('2026-02-11');

    setDisplayLocale('de-DE');
    expect(resolvedDateOrder()).toBe('dmy');
    expect(uses24Hour()).toBe(true);
    expect(timeLabel('17:30')).toBe('17:30');
    expect(parseQuickAdd('Pay bill 11/2', new Date('2026-01-10T15:00:00Z')).due).toBe('2026-02-11');

    setDisplayLocale('en-US');
    expect(resolvedDateOrder()).toBe('mdy');
    expect(parseQuickAdd('Pay bill 11/2', new Date('2026-01-10T15:00:00Z')).due).toBe('2026-11-02');
  });

  it('lets explicit date_order override the locale in quick add', () => {
    setDisplayLocale('en-US');
    setDateOrder('dmy');
    expect(parseQuickAdd('Renew passport 11/2', new Date('2026-01-10T15:00:00Z')).due).toBe('2026-02-11');

    setDisplayLocale('en-GB');
    setDateOrder('mdy');
    expect(parseQuickAdd('Renew passport 11/2', new Date('2026-01-10T15:00:00Z')).due).toBe('2026-11-02');
  });

  it('lists every browser-supported timezone and filters by region or city', () => {
    const zones = supportedTimezones();
    expect(zones.length).toBeGreaterThan(100);
    expect(zones).toContain('UTC');
    expect(zones).toContain('America/Sao_Paulo');
    expect(zones).toContain('Africa/Nairobi');
    expect(zones).toContain('Asia/Tokyo');

    expect(filterTimezones(zones, 'new york')).toContain('America/New_York');
    expect(filterTimezones(zones, 'nairobi')).toEqual(['Africa/Nairobi']);
    expect(filterTimezones(zones, 'sao paulo')).toContain('America/Sao_Paulo');
  });

  it('uses configured workspace default due time and agent start time', () => {
    setWorkspaceSchedule({ default_due_time: '14:30', agent_start_time: '08:15' });
    expect(defaultDueTime()).toBe('14:30');
    expect(agentStartTime()).toBe('08:15');

    // 14:30 CDT on 2026-10-23 is 19:30Z.
    expect(bareInstant('2026-10-23').toISOString()).toBe('2026-10-23T19:30:00.000Z');
    expect(splitWhen('2026-10-23T19:30:00Z')).toEqual({ date: '2026-10-23', time: '' });
    expect(dueLabel('2026-10-23T19:30:00Z', sampleNow)).toBe('Today');
    expect(cardDue('2026-10-23T19:30:00Z', sampleNow)).toEqual({ text: 'Today', tone: 'today' });

    // Date-only agent run time is 08:15 CDT = 13:15Z.
    expect(dueRunAt({ due_at: '2026-10-23T19:30:00Z', due_date_only: true })).toBe(
      Date.parse('2026-10-23T13:15:00.000Z'),
    );
  });
});
