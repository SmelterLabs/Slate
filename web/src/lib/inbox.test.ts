import { beforeEach, describe, expect, it, vi } from 'vitest';

const { open, flash, loadFailed, get, post } = vi.hoisted(() => ({
  open: vi.fn(),
  flash: vi.fn(),
  loadFailed: vi.fn(),
  get: vi.fn(),
  post: vi.fn(),
}));
vi.mock('./store.svelte', () => ({ board: { open, flash, loadFailed } }));
vi.mock('./api', () => ({ get, post }));

import { ev } from './fixtures';
import { describeEntry, groupEntries, inbox, linkEscalations, snoozePresets, type InboxEntry } from './inbox.svelte';

const entry = (id: string, item: string | null, read = false): InboxEntry => ({
  event: ev({ id, item_id: item, at: `2026-10-23T1${id}:00:00Z` }),
  reason: 'comment',
  read,
  item_title: item ? `Item ${item}` : null,
  list_id: 'L1',
});

const escalation = (item: string | null): InboxEntry => ({
  ...entry('2', item),
  event: ev({ id: '2', item_id: item, type: 'inbox.escalated', after: { event_id: '1', reason: 'waiting', minutes: 120 } }),
  reason: 'waiting',
});
const ctx = { name: () => 'Alex', title: () => undefined, status: () => undefined, now: new Date('2026-10-23T12:30:00Z') };

describe('groupEntries', () => {
  it('groups by item in first-seen (newest) order and counts unread', () => {
    const g = groupEntries([entry('3', 'a'), entry('2', 'b', true), entry('1', 'a', true)]);
    expect(g.map((x) => [x.itemId, x.entries.length, x.unread])).toEqual([
      ['a', 2, 1],
      ['b', 1, 0],
    ]);
    expect(g[0].latest).toBe('2026-10-23T13:00:00Z');
  });

  it('keeps item-less entries apart', () => {
    const g = groupEntries([entry('1', null), entry('2', null)]);
    expect(g).toHaveLength(2);
    expect(g[0].title).toBe('A deleted item');
  });

  it('shows an escalation as the original entry and keeps its card destination', () => {
    const original = entry('1', 'a');
    const [group] = groupEntries(linkEscalations([escalation(null), original]));
    expect(group.itemId).toBe('a');
    expect(group.title).toBe('Item a');
    expect(group.entries.map((e) => e.event.id)).toEqual(['2', '1']);
    expect(describeEntry(group.entries[0], ctx)).toBe(`Still waiting: ${describeEntry(group.entries[1], ctx)}`);
  });

  it('uses the escalation’s own card and reason when the original is off the page', () => {
    const [group] = groupEntries(linkEscalations([escalation('a')]));
    expect(group).toMatchObject({ itemId: 'a', title: 'Item a', unread: 1 });
    expect(group.entries[0].originalEvent).toBeUndefined();
    expect(describeEntry(group.entries[0], ctx)).toBe('Still waiting: Waiting on you');
  });
});

describe('marking an escalated card group', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    inbox.entries = linkEscalations([escalation(null), entry('1', 'a'), entry('3', 'b')]);
    inbox.unread = 3;
  });

  it('reads the original and escalation together', async () => {
    await inbox.readItem('a');
    expect(post.mock.calls).toEqual([['/inbox/read', { event_ids: ['2', '1'] }]]);
    expect(inbox.entries.map((e) => e.read)).toEqual([true, true, false]);
    expect(inbox.unread).toBe(1);
  });

  it('clears the whole card group in one request even from a filtered tab', async () => {
    const [visible] = groupEntries([inbox.entries[0]]);
    await inbox.clearGroup(visible);
    expect(post.mock.calls).toEqual([['/inbox/clear', { event_ids: ['2', '1'] }]]);
    expect(inbox.entries.map((e) => e.event.id)).toEqual(['3']);
  });

  it('opens the original card and marks the group only once', async () => {
    const [group] = groupEntries(inbox.entries);
    inbox.open(group);
    // The app also marks entries when the task window opens.
    await inbox.readItem('a');
    expect(open.mock.calls).toEqual([['a']]);
    expect(post.mock.calls).toEqual([['/inbox/read', { event_ids: ['2', '1'] }]]);
  });

  it('marks ordinary cards by item id', async () => {
    await inbox.readItem('b');
    expect(post.mock.calls).toEqual([['/inbox/read', { item_id: 'b' }]]);
  });
});

describe('triage lifecycle: unread, snooze, restore, and undo toast', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    get.mockResolvedValue([]);
    post.mockResolvedValue({});
    inbox.entries = [entry('10', 'a', true), entry('11', 'b', false)];
    inbox.snoozed = [];
    inbox.cleared = [];
    inbox.clearedLoaded = false;
    inbox.unread = 1;
  });

  it('marks a read group unread and updates unread count', async () => {
    const [groupA] = groupEntries([inbox.entries[0]]);
    await inbox.unreadGroup(groupA);
    expect(post).toHaveBeenCalledWith('/inbox/unread', { item_id: 'a' });
    expect(inbox.entries[0].read).toBe(false);
    expect(inbox.unread).toBe(2);
  });

  it('snoozes a group, flashes an Undo toast, and unsnoozes when Undo runs', async () => {
    const [groupB] = groupEntries([inbox.entries[1]]);
    const until = '2026-12-16T17:00:00.000Z';
    await inbox.snoozeGroup(groupB, until, 'tomorrow morning (9:00 AM)');
    expect(post).toHaveBeenCalledWith('/inbox/snooze', { item_id: 'b', until });
    expect(inbox.entries.map((e) => e.event.id)).toEqual(['10']);
    expect(inbox.snoozed.map((e) => [e.event.id, e.snoozed_until])).toEqual([['11', until]]);
    expect(inbox.unread).toBe(0);
    expect(flash).toHaveBeenCalledTimes(1);
    const [msg, action] = flash.mock.calls[0];
    expect(msg).toContain("Snoozed 'Item b'");
    expect(action.label).toBe('Undo');

    action.run();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/inbox/snooze', { event_ids: ['11'], until: null }),
    );
  });

  it('clears a group with an Undo toast that restores its event ids', async () => {
    const [groupB] = groupEntries([inbox.entries[1]]);
    await inbox.clearGroup(groupB);
    expect(post).toHaveBeenCalledWith('/inbox/clear', { item_id: 'b' });
    expect(flash).toHaveBeenCalledTimes(1);
    const [msg, action] = flash.mock.calls[0];
    expect(msg).toBe("Cleared 'Item b' from Inbox");
    expect(action.label).toBe('Undo');

    action.run();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/inbox/restore', { event_ids: ['11'] }),
    );
  });

  it('clears all with an Undo toast that reverts previous_cleared_through', async () => {
    post.mockResolvedValueOnce({ through: '11', previous_cleared_through: '05' });
    await inbox.clearAll();
    expect(post).toHaveBeenCalledWith('/inbox/clear', { all: true });
    expect(inbox.entries).toEqual([]);
    expect(flash).toHaveBeenCalledTimes(1);
    const [msg, action] = flash.mock.calls[0];
    expect(msg).toBe('Cleared 2 notifications from Inbox');
    expect(action.label).toBe('Undo');

    action.run();
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/inbox/restore', { cleared_through: '05' }),
    );
  });

  it('restores a cleared group from the Cleared tab', async () => {
    inbox.cleared = [{ ...entry('9', 'c', true), cleared: true }];
    inbox.clearedLoaded = true;
    const [groupC] = groupEntries(inbox.cleared);
    await inbox.restoreGroup(groupC);
    expect(post).toHaveBeenCalledWith('/inbox/restore', { item_id: 'c' });
    expect(inbox.cleared).toEqual([]);
  });

  it('builds Later today, Tomorrow morning, and Next week snooze presets in the future', () => {
    const now = new Date('2026-12-14T10:00:00');
    const presets = snoozePresets(now);
    expect(presets.map((p) => p.label)).toEqual(['Later today', 'Tomorrow morning', 'Next week']);
    for (const p of presets) {
      expect(new Date(p.until).getTime()).toBeGreaterThan(now.getTime());
    }
  });
});
