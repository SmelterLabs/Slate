import { describe, expect, it } from 'vitest';
import {
  NO_FILTERS,
  activeFilters,
  affectsMyAccess,
  atLeast,
  auditQuery,
  auditTone,
  byDay,
  canCreateSections,
  canDecideApproval,
  canManageSection,
  canStopRun,
  changeLine,
  changesAgentRules,
  groupByRun,
  hasWriteScope,
  inviteTokenScopes,
  isPartnerOn,
  isWorkspaceAgent,
  listLevel,
  mayDirect,
  reachLabel,
  toggleDenied,
} from './permissions';
import type { AgentRules } from './permissions';
import type { AuditEntry, Me, MyAccess, SlateEvent } from './types';

const guestAccess: MyAccess = {
  all: false,
  level: 'edit',
  manage: false,
  general: false,
  sections: { s1: null },
  lists: { l1: 'comment' },
};

function me(role: 'owner' | 'member' | 'guest', access?: MyAccess): Me {
  return {
    account: { id: 'me0000000001', handle: 'me', display_name: 'Me', kind: 'person', role },
    scopes: ['write'],
    token_id: 't',
    prefs: {},
    access,
  };
}

function ev(partial: Partial<SlateEvent>): SlateEvent {
  return {
    id: '1',
    type: 'item.updated',
    item_id: null,
    subject_id: null,
    actor_id: 'x',
    source: 'api',
    field: null,
    before: null,
    after: null,
    session_ref: null,
    at: '2026-10-24T00:00:00Z',
    ...partial,
  } as SlateEvent;
}

function entry(at: string, extra: Partial<AuditEntry> = {}): AuditEntry {
  return {
    id: at,
    at,
    type: 'item.updated',
    field: null,
    before: null,
    after: null,
    source: 'ui',
    session_ref: null,
    actor: { id: 'a', handle: 'a', display_name: 'A', kind: 'person' },
    item_id: null,
    subject_id: null,
    item: null,
    summary: '',
    ...extra,
  };
}

describe('levels', () => {
  it('ranks view < comment < edit < partner', () => {
    expect(atLeast('partner', 'edit')).toBe(true);
    expect(atLeast('edit', 'partner')).toBe(false);
    expect(atLeast('edit', 'comment')).toBe(true);
    expect(atLeast('view', 'comment')).toBe(false);
    expect(atLeast(null, 'view')).toBe(false);
  });

  it('recognizes partner authority per section only', () => {
    const partnerAccess: MyAccess = {
      all: false,
      level: 'edit',
      manage: false,
      general: false,
      sections: { s1: 'partner', s2: 'edit' },
      lists: { l1: 'edit' },
    };
    const partnerMe = me('guest', partnerAccess);
    expect(isPartnerOn(partnerAccess, 's1')).toBe(true);
    expect(isPartnerOn(partnerAccess, 's2')).toBe(false);
    expect(isPartnerOn(partnerAccess, 'other')).toBe(false);
    expect(canManageSection(partnerMe, 's1')).toBe(true);
    expect(canManageSection(partnerMe, 's2')).toBe(false);
    expect(canCreateSections(partnerMe)).toBe(false);
  });

  it('reads a list level from /me access; no access info means everything', () => {
    expect(listLevel(undefined, 'l1')).toBe('edit');
    expect(listLevel(guestAccess, 'l1')).toBe('comment');
    expect(listLevel(guestAccess, 'l2')).toBeNull();
    expect(listLevel({ ...guestAccess, all: true, level: 'view' }, 'l2')).toBe('view');
  });

  it('only non-guests with unlimited editing tokens create sections', () => {
    expect(canCreateSections(me('guest', guestAccess))).toBe(false);
    expect(canCreateSections(me('member', { ...guestAccess, all: true }))).toBe(true);
    expect(canCreateSections(me('member', { ...guestAccess, limited: true }))).toBe(false);
    expect(canCreateSections(me('owner', { ...guestAccess, all: true, level: 'view' }))).toBe(false);
  });
});

describe('affectsMyAccess', () => {
  it('reloads on shares and role changes about me only', () => {
    const m = me('guest', guestAccess);
    expect(affectsMyAccess(ev({ type: 'share.granted', after: { account_id: 'me0000000001' } }), m)).toBe(true);
    expect(affectsMyAccess(ev({ type: 'share.revoked', before: { account_id: 'me0000000001' } }), m)).toBe(true);
    expect(affectsMyAccess(ev({ type: 'share.granted', after: { account_id: 'other' } }), m)).toBe(false);
    expect(affectsMyAccess(ev({ type: 'account.role_changed', subject_id: 'me0000000001' }), m)).toBe(true);
  });

  it('privacy changes matter only to restricted boards', () => {
    const e = ev({ type: 'list.updated', field: 'private' });
    expect(affectsMyAccess(e, me('guest', guestAccess))).toBe(true);
    expect(affectsMyAccess(e, me('owner', { ...guestAccess, all: true }))).toBe(false);
  });
});

describe('audit helpers', () => {
  it('a change line names the settings that changed and leaves ids and records to Details', () => {
    const e = (over: object) => ({ type: 'item.updated', field: 'title', before: 'a', after: 'b', ...over }) as unknown as Parameters<typeof changeLine>[0];
    expect(changeLine(e({}))).toBe('a → b');
    expect(changeLine(e({ type: 'account.prefs_changed', field: 'prefs_json', before: { theme: 'dark', lead_days: 2 }, after: { theme: 'light', lead_days: 2 } }))).toBe('theme');
    expect(changeLine(e({ field: 'waiting_on_account_id' }))).toBeNull();
    expect(changeLine(e({ field: 'body_md', before: { chars: 1 }, after: { chars: 2 } }))).toBeNull();
  });

  it('builds the query, with an inclusive end date and list over section', () => {
    const q = auditQuery({ ...NO_FILTERS, kind: 'agent', section: 's1', list: 'l1', type: 'share.', q: ' milk ' });
    const p = new URLSearchParams(q.slice(1));
    expect(p.get('actor_kind')).toBe('agent');
    expect(p.get('list_id')).toBe('l1');
    expect(p.get('section_id')).toBeNull();
    expect(p.get('type')).toBe('share.');
    expect(p.get('q')).toBe('milk');
    const d = new URLSearchParams(auditQuery({ ...NO_FILTERS, since: '2026-10-01', until: '2026-10-01' }).slice(1));
    expect(new Date(d.get('until')!).getTime() - new Date(d.get('since')!).getTime()).toBe(86_400_000);
    expect(auditQuery(NO_FILTERS)).toBe('');
    expect(activeFilters({ ...NO_FILTERS, actor: 'x', kind: 'person' })).toBe(2);
  });

  it('groups by workspace day with Today and Yesterday, even when the device is a day away', () => {
    const now = new Date('2026-10-24T06:00:00Z'); // 1 am in Chicago; the previous calendar day in UTC
    const groups = byDay(
      [
        entry('2026-10-24T03:00:00Z'), // 10 pm the day before, Chicago time
        entry('2026-10-23T18:00:00Z'),
        entry('2026-10-23T04:00:00Z'),
        entry('2026-10-20T15:00:00Z'),
      ],
      now,
    );
    expect(groups.map((g) => g.label.split(',')[0])).toEqual(['Yesterday', 'Thursday', 'Tuesday']);
    expect(groups[0].entries).toHaveLength(2);
    expect(groups).toHaveLength(3);
  });

  it('tones and change lines', () => {
    expect(auditTone('share.granted')).toBe('access');
    expect(auditTone('item.created')).toBe('create');
    expect(auditTone('item.trashed')).toBe('remove');
    expect(auditTone('item.updated')).toBe('change');
    expect(changeLine(entry('x', { field: 'title', before: 'Milk', after: 'Oat milk' }))).toBe('Milk → Oat milk');
    expect(changeLine(entry('x', { field: 'private', before: false, after: true }))).toBe('no → yes');
    expect(changeLine(entry('x'))).toBeNull();
  });

  it('labels reach', () => {
    expect(reachLabel({ all: true, sections: {}, lists: {} })).toBe('Everything');
    expect(reachLabel({ all: false, sections: {}, lists: {} })).toBe('Nothing shared yet');
    expect(reachLabel({ all: false, sections: { a: 1 }, lists: { b: 1, c: 1 } })).toBe('1 section, 2 lists');
  });

  it('groups entries by run_key while keeping standalone entries and counting reversible vs external-irreversible changes', () => {
    const agent = { id: 'ag1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' as const };
    const units = groupByRun([
      entry('2026-10-24T12:05:00Z', {
        id: 'E4',
        actor: agent,
        run_key: 'session:ag1:run-42',
        run_label: 'run-42',
        reversibility: 'external_irreversible',
        external_effects: ['webhook'],
      }),
      entry('2026-10-24T12:04:00Z', { id: 'E3', run_key: null }),
      entry('2026-10-24T12:03:00Z', {
        id: 'E2',
        actor: agent,
        run_key: 'session:ag1:run-42',
        run_label: 'run-42',
        reversibility: 'reversible',
      }),
    ]);
    expect(units).toHaveLength(2);
    expect(units[0].kind).toBe('run');
    if (units[0].kind === 'run') {
      expect(units[0].runKey).toBe('session:ag1:run-42');
      expect(units[0].entries.map((e) => e.id)).toEqual(['E4', 'E2']);
      expect(units[0].reversibleCount).toBe(1);
      expect(units[0].externalIrreversibleCount).toBe(1);
    }
    expect(units[1]).toEqual({ kind: 'entry', entry: expect.objectContaining({ id: 'E3' }) });
  });
});

describe('agent rules', () => {
  const rules: AgentRules = {
    denied: ['share', 'delete'],
    default: true,
    actions: [
      { key: 'delete', label: 'delete for good' },
      { key: 'trash', label: 'trash' },
      { key: 'share', label: 'share' },
    ],
  };
  it('toggles a key and keeps the vocabulary order', () => {
    expect(toggleDenied(rules, 'trash', true)).toEqual(['delete', 'trash', 'share']);
    expect(toggleDenied(rules, 'delete', false)).toEqual(['share']);
    expect(toggleDenied(rules, 'share', true)).toEqual(['delete', 'share']);
  });
  it('knows which events change them', () => {
    expect(changesAgentRules({ type: 'settings.changed', field: 'agents.denied' })).toBe(true);
    expect(changesAgentRules({ type: 'settings.changed', field: 'other' })).toBe(false);
    expect(changesAgentRules({ type: 'share.granted', field: null })).toBe(false);
  });
});

describe('supervision permissions', () => {
  const workspaceAgent = { kind: 'agent' as const, role: 'member' as const, handle: 'my-agent' };
  const projectAgent = { kind: 'agent' as const, role: 'guest' as const, handle: 'other-agent' };
  const systemAgent = { kind: 'agent' as const, role: 'member' as const, handle: 'slate' };
  const person = { kind: 'person' as const, role: 'member' as const, handle: 'alex' };

  const editShare: MyAccess = { ...guestAccess, lists: { l1: 'edit', l2: 'comment', l3: 'view' } };
  const fullAccess: MyAccess = { all: true, level: 'edit', manage: true, general: true, sections: {}, lists: {} };

  function makeMe(over: {
    kind?: 'person' | 'agent';
    role?: 'owner' | 'admin' | 'member' | 'guest';
    scopes?: string[];
    access?: MyAccess;
  } = {}): Me {
    return {
      account: {
        id: 'me0000000001',
        handle: 'alex',
        display_name: 'Alex',
        kind: over.kind ?? 'person',
        role: over.role ?? 'member',
      },
      scopes: over.scopes ?? ['write'],
      token_id: 't',
      prefs: {},
      access: over.access,
    };
  }

  it('hasWriteScope requires write or admin scope and fails closed on null', () => {
    expect(hasWriteScope(null)).toBe(false);
    expect(hasWriteScope(makeMe({ scopes: [] }))).toBe(false);
    expect(hasWriteScope(makeMe({ scopes: ['read'] }))).toBe(false);
    expect(hasWriteScope(makeMe({ scopes: ['write'] }))).toBe(true);
    expect(hasWriteScope(makeMe({ scopes: ['read', 'write'] }))).toBe(true);
    expect(hasWriteScope(makeMe({ scopes: ['admin'] }))).toBe(true);
  });

  it('isWorkspaceAgent matches non-guest agents other than slate', () => {
    expect(isWorkspaceAgent(workspaceAgent)).toBe(true);
    expect(isWorkspaceAgent({ kind: 'agent', handle: 'my-agent' })).toBe(true);
    expect(isWorkspaceAgent(projectAgent)).toBe(false);
    expect(isWorkspaceAgent(systemAgent)).toBe(false);
    expect(isWorkspaceAgent(person)).toBe(false);
    expect(isWorkspaceAgent(null)).toBe(false);
    expect(isWorkspaceAgent(undefined)).toBe(false);
  });

  it('canStopRun enforces write scope, edit list level, and guest workspace-agent isolation', () => {
    expect(canStopRun(null, 'l1', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ scopes: ['read'], access: fullAccess }), 'l1', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ scopes: ['write'], access: { ...fullAccess, level: 'view' } }), 'l1', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ scopes: ['write'], access: editShare }), 'l2', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ scopes: ['write'], access: editShare }), 'l3', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ scopes: ['write'], access: editShare }), 'missing', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ scopes: ['write'], access: fullAccess }), null, workspaceAgent)).toBe(false);

    // Workspace members and admins with write/admin scope and edit level can stop workspace or project agents.
    expect(canStopRun(makeMe({ role: 'member', scopes: ['write'], access: fullAccess }), 'l1', workspaceAgent)).toBe(true);
    expect(canStopRun(makeMe({ role: 'owner', scopes: ['admin'], access: fullAccess }), 'l1', workspaceAgent)).toBe(true);
    expect(canStopRun(makeMe({ kind: 'agent', role: 'member', scopes: ['write'], access: fullAccess }), 'l1', workspaceAgent)).toBe(true);

    // Guests can stop a project guest agent on an editable shared list, never a workspace agent or unknown agent.
    expect(canStopRun(makeMe({ role: 'guest', scopes: ['write'], access: editShare }), 'l1', projectAgent)).toBe(true);
    expect(canStopRun(makeMe({ role: 'guest', scopes: ['write'], access: editShare }), 'l1', workspaceAgent)).toBe(false);
    expect(canStopRun(makeMe({ role: 'guest', scopes: ['write'], access: editShare }), 'l1', undefined)).toBe(false);
    expect(canStopRun(makeMe({ role: 'guest', scopes: ['write'], access: editShare }), 'l2', projectAgent)).toBe(false);
    expect(canStopRun(makeMe({ role: 'guest', scopes: ['read'], access: editShare }), 'l1', projectAgent)).toBe(false);
  });

  it('canDecideApproval requires write scope, edit list level, person kind, and non-guest role', () => {
    expect(canDecideApproval(null, 'l1')).toBe(false);
    expect(canDecideApproval(makeMe({ role: 'owner', scopes: ['admin'], access: fullAccess }), 'l1')).toBe(true);
    expect(canDecideApproval(makeMe({ role: 'member', scopes: ['write'], access: editShare }), 'l1')).toBe(true);
    expect(canDecideApproval(makeMe({ role: 'member', scopes: ['read'], access: fullAccess }), 'l1')).toBe(false);
    expect(canDecideApproval(makeMe({ role: 'member', scopes: ['write'], access: editShare }), 'l2')).toBe(false);
    expect(canDecideApproval(makeMe({ role: 'member', scopes: ['write'], access: editShare }), 'l3')).toBe(false);
    expect(canDecideApproval(makeMe({ role: 'guest', scopes: ['write'], access: editShare }), 'l1')).toBe(false);
    expect(canDecideApproval(makeMe({ kind: 'agent', role: 'member', scopes: ['write'], access: fullAccess }), 'l1')).toBe(false);
    expect(canDecideApproval(makeMe({ role: 'owner', scopes: ['write'], access: fullAccess }), null)).toBe(false);
  });

  it("mayDirect: a guest no workspace agent, and only its owner a member's personal agent", () => {
    const owner = makeMe({ role: 'member', scopes: ['write'], access: fullAccess });
    const shared = { kind: 'agent' as const, handle: 'my-agent', role: 'member' as const };
    const personal = { ...shared, owner_account_id: owner.account.id };
    const theirs = { ...shared, owner_account_id: 'someone-else' };
    expect([shared, personal, theirs].map((a) => mayDirect(owner, a))).toEqual([true, true, false]);
    const admin = makeMe({ role: 'admin', scopes: ['admin'], access: fullAccess });
    expect(mayDirect(admin, theirs)).toBe(false);
    const guest = makeMe({ role: 'guest', scopes: ['write'], access: editShare });
    expect([shared, { ...shared, role: 'guest' as const }].map((a) => mayDirect(guest, a))).toEqual([false, true]);
  });

  it('inviteTokenScopes grants admin scope to invited admins and owners, write-only to members and guests', () => {
    expect(inviteTokenScopes('admin')).toEqual(['write', 'admin']);
    expect(inviteTokenScopes('owner')).toEqual(['write', 'admin']);
    expect(inviteTokenScopes('member')).toEqual(['write']);
    expect(inviteTokenScopes('guest')).toEqual(['write']);
  });
});
