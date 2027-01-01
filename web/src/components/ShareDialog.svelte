<script lang="ts">
  // Share a section or list (owners and admins): who reaches it and why, a level per direct
  // share, add someone, remove access completely, and the Private switch (previewing affected
  // members and workspace agents with active work before turning Private on). Opened by
  // `board.openShare(kind, id)` from the sidebar ⋯ menu or the Share button on a list or section
  // page.
  import { onDestroy } from 'svelte';
  import { del, get, patch, put } from '../lib/api';
  import { LEVEL_LABEL, LEVELS, ROLE_LABEL } from '../lib/permissions';
  import { saveControl } from '../lib/control';
  import { board } from '../lib/store.svelte';
  import type {
    AccessRow,
    Account,
    Level,
    Member,
    PrivateAffectedAccount,
    PrivatePreview,
    SectionRemovalResult,
    Share,
  } from '../lib/types';
  import Icon from './Icon.svelte';
  import InvitationPanel from './InvitationPanel.svelte';
  import { trapFocus } from '../lib/focustrap';

  let { kind, id }: { kind: 'section' | 'list'; id: string } = $props();

  let rows = $state<AccessRow[] | null>(null);
  let members = $state<Member[]>([]);
  let adding = $state('');
  let addLevel = $state<Level>('edit');
  let busy = $state(false);
  let inviteRefresh = $state(0);

  // Inline Private preview state: shown when turning Private on would cut off members/agents
  // who have work (assigned, asked or watching) in this section or list.
  let privatePreview = $state<PrivatePreview | null>(null);
  let keepIds = $state<Set<string>>(new Set());

  // Inline Remove confirmation state for one row in "Who has access".
  let removing = $state<{
    accountId: string;
    name: string;
    role: Member['role'] | undefined;
    otherNames: string[];
    otherCount: number;
  } | null>(null);

  const target = $derived(
    kind === 'list' ? board.lists[id] : board.sections.find((s) => s.id === id),
  );
  const isPrivate = $derived(!!target?.private);
  const byId = $derived(Object.fromEntries(members.map((m) => [m.account.id, m])));
  const candidates = $derived(
    members.filter(
      (m) =>
        !m.account.disabled_at &&
        m.role !== 'owner' &&
        m.role !== 'admin' &&
        !rows?.some((r) => r.account_id === m.account.id && r.via === 'share'),
    ),
  );

  async function load() {
    try {
      const [r, m] = await Promise.all([
        get<AccessRow[]>(`/${kind}s/${id}/access`),
        get<Member[]>('/members'),
      ]);
      rows = r;
      members = m;
    } catch (e) {
      board.fail(e);
    }
  }
  $effect(() => {
    void kind;
    void id;
    privatePreview = null;
    removing = null;
    void load();
  });

  let timer: ReturnType<typeof setTimeout> | undefined;
  const off = board.onEvent((ev) => {
    if (ev.type.startsWith('share.') || ev.type === 'account.role_changed' || ev.field === 'private') {
      clearTimeout(timer);
      timer = setTimeout(() => void load(), 150);
    }
  });
  onDestroy(() => {
    off();
    clearTimeout(timer);
  });

  async function run(fn: () => Promise<unknown>) {
    busy = true;
    try {
      await fn();
      await load();
    } catch (e) {
      board.fail(e);
    } finally {
      busy = false;
    }
  }

  const setLevel = (accountId: string, level: Level | null) =>
    run(() => put('/shares', { account_id: accountId, scope_kind: kind, scope_id: id, level }));

  async function add() {
    if (!adding) return;
    const who = adding;
    adding = '';
    await setLevel(who, addLevel);
  }

  function applyLocalPrivate(value: boolean) {
    if (kind === 'list' && board.lists[id]) board.lists[id].private = value;
    const sec = board.sections.find((s) => s.id === id);
    if (kind === 'section' && sec) sec.private = value;
  }

  async function togglePrivate(want: boolean) {
    privatePreview = null;
    if (!want) {
      await run(async () => {
        await patch(`/${kind}s/${id}`, { private: false });
        applyLocalPrivate(false);
      });
      return;
    }
    busy = true;
    try {
      const preview = await get<PrivatePreview>(`/${kind}s/${id}/private-preview`);
      if (preview.affected.length > 0) {
        privatePreview = preview;
        keepIds = new Set(preview.affected.map((a) => a.account_id));
        return;
      }
      await patch(`/${kind}s/${id}`, { private: true });
      applyLocalPrivate(true);
      await load();
    } catch (e) {
      board.fail(e);
    } finally {
      busy = false;
    }
  }

  function toggleKeep(accountId: string) {
    const next = new Set(keepIds);
    if (next.has(accountId)) next.delete(accountId);
    else next.add(accountId);
    keepIds = next;
  }

  async function confirmPrivate() {
    const keep = [...keepIds];
    await run(async () => {
      await patch(`/${kind}s/${id}`, { private: true, keep_account_ids: keep });
      applyLocalPrivate(true);
      privatePreview = null;
    });
  }

  async function startRemove(accountId: string) {
    const m = byId[accountId];
    const a = m?.account ?? board.accounts[accountId];
    const name = a?.display_name ?? 'this person';
    if (kind !== 'section' || m?.role !== 'guest') {
      removing = { accountId, name, role: m?.role, otherNames: [], otherCount: 0 };
      return;
    }
    busy = true;
    try {
      const shares = await get<Share[]>(`/shares?account_id=${accountId}`);
      const sectionListIds = new Set(board.listsOf(id).map((l) => l.id));
      const others = shares.filter(
        (s) =>
          !(s.scope_kind === 'section' && s.scope_id === id) &&
          !(s.scope_kind === 'list' && sectionListIds.has(s.scope_id)),
      );
      const otherNames: string[] = [];
      for (const s of others) {
        const label =
          s.scope_kind === 'section'
            ? board.sections.find((sec) => sec.id === s.scope_id)?.name
            : board.lists[s.scope_id]?.name;
        if (label && !otherNames.includes(label)) otherNames.push(label);
      }
      removing = { accountId, name, role: m.role, otherNames, otherCount: others.length };
    } catch (e) {
      board.fail(e);
    } finally {
      busy = false;
    }
  }

  async function confirmRemove() {
    if (!removing) return;
    const { accountId, name } = removing;
    await run(async () => {
      if (kind === 'section') {
        const res = await del<SectionRemovalResult>(`/sections/${id}/access/${accountId}`);
        removing = null;
        inviteRefresh++;
        board.flash(
          res.revoked_sessions > 0
            ? `Removed ${name} and signed them out on all devices`
            : `Removed ${name} from ${target?.name ?? 'this section'}`,
        );
      } else {
        await put('/shares', { account_id: accountId, scope_kind: kind, scope_id: id, level: null });
        removing = null;
      }
    });
  }

  function workReason(a: PrivateAffectedAccount): string {
    const parts: string[] = [];
    if (a.assigned) parts.push(`${a.assigned} assigned`);
    if (a.asked) parts.push(`${a.asked} open ask${a.asked === 1 ? '' : 's'}`);
    if (a.watching) parts.push(`watching ${a.watching}`);
    return parts.join(' · ');
  }

  function removePrompt(rem: NonNullable<typeof removing>): string {
    const place = target?.name ?? `this ${kind}`;
    if (kind === 'list') {
      return `Remove ${rem.name} from ${place}? They will lose their direct access to this list.`;
    }
    if (rem.role === 'guest') {
      if (rem.otherCount > 0) {
        const kept =
          rem.otherNames.length > 0
            ? rem.otherNames.join(', ')
            : `${rem.otherCount} other shared ${rem.otherCount === 1 ? 'place' : 'places'}`;
        return `Remove ${rem.name} from ${place}? They will lose access to ${place} and its unused links, and keep access to ${kept}.`;
      }
      return `Remove ${rem.name} from ${place}? This ends their access, signs them out on all devices, and cancels any unused links for this section.`;
    }
    return `Remove ${rem.name} from ${place}? They will no longer see this private section.`;
  }

  function why(r: AccessRow, a: Account | undefined): string {
    const role = byId[r.account_id]?.role;
    if (r.via === 'role') return role === 'owner' || role === 'admin' ? `${ROLE_LABEL[role]}: sees everything` : 'Member: sees what is not private';
    if (r.via === 'section') return `From the section`;
    return a?.kind === 'agent' ? 'Shared with this agent' : 'Shared directly';
  }

  function initials(name: string): string {
    return name
      .split(/\s+/)
      .map((w) => w[0])
      .join('')
      .slice(0, 2)
      .toUpperCase();
  }

  const close = () => board.closeShare();
</script>

<button class="drawer-scrim" aria-label="Close" tabindex="-1" onclick={close}></button>
<div class="settings share-dialog" role="dialog" aria-label="Share {target?.name ?? kind}" aria-modal="true" use:trapFocus={{ onescape: close }}>
  <div class="drawer-top">
    <h2><Icon name="share" size={16} /> Share {target?.name ?? ''}</h2>
    <button class="icon" aria-label="Close" onclick={close}>✕</button>
  </div>

  <label class="share-private" class:on={isPrivate}>
    <span class="sp-icon"><Icon name={isPrivate ? 'lock' : 'users'} size={16} /></span>
    <span class="sp-text">
      <strong>{isPrivate ? 'Private' : 'Everyone in the workspace'}</strong>
      <span class="muted small"
        >{isPrivate
          ? `Only owners, admins and the people below see this ${kind}.`
          : `Every member sees this ${kind}; guests only what is shared with them. Turn on Private to keep it to owners, admins and the people you add below.`}</span
      >
    </span>
    <span class="muted small" aria-hidden="true">Private</span>
    <input type="checkbox" class="switch" role="switch" aria-label="Private" checked={isPrivate} disabled={busy} onchange={(e) => {
        const el = e.currentTarget;
        void saveControl(el, () => isPrivate, () => togglePrivate(el.checked));
      }}
    />
  </label>

  {#if privatePreview}
    <div class="share-private-confirm" role="region" aria-label="Keep people and agents working here">
      <strong>Keep people and agents with work here?</strong>
      <p class="muted small">
        Turning on Private removes default access for workspace members and workspace agents unless they are shared in.
        Anyone ticked below keeps access when Private turns on:
      </p>
      <div class="sp-keep-list">
        {#each privatePreview.affected as acct (acct.account_id)}
          <label class="sp-keep-row">
            <input
              type="checkbox"
              checked={keepIds.has(acct.account_id)}
              disabled={busy}
              onchange={() => toggleKeep(acct.account_id)}
            />
            <span class="avatar" class:agent={acct.kind === 'agent'} aria-hidden="true"
              >{#if acct.kind === 'agent'}<Icon name="robot" size={13} />{:else}{initials(acct.display_name)}{/if}</span
            >
            <span class="sp-keep-info">
              <span class="t">{acct.display_name} <span class="muted">@{acct.handle} · {acct.kind === 'agent' ? 'Agent' : ROLE_LABEL[acct.role]}</span></span>
              <span class="muted small">{workReason(acct)}</span>
            </span>
          </label>
        {/each}
      </div>
      {#if privatePreview.other_losing_access > 0}
        <p class="muted small">
          {privatePreview.other_losing_access} other workspace {privatePreview.other_losing_access === 1 ? 'member or agent' : 'members or agents'} with no active work here will also lose access.
        </p>
      {/if}
      <div class="sp-keep-actions">
        <button type="button" class="primary" disabled={busy} onclick={confirmPrivate}>Make private</button>
        <button type="button" class="chip-btn" disabled={busy} onclick={() => (privatePreview = null)}>Cancel</button>
      </div>
    </div>
  {/if}

  <form
    class="share-add"
    onsubmit={(e) => {
      e.preventDefault();
      void add();
    }}
  >
    <select aria-label="Person or agent to share with" bind:value={adding}>
      <option value="">Add a person or agent…</option>
      {#each candidates as m (m.account.id)}
        <option value={m.account.id}>{m.account.display_name} (@{m.account.handle}) · {ROLE_LABEL[m.role]}</option>
      {/each}
    </select>
    <select aria-label="Level" bind:value={addLevel}>
      {#each LEVELS as l (l)}<option value={l}>{LEVEL_LABEL[l]}</option>{/each}
    </select>
    <button class="primary" type="submit" disabled={!adding || busy}>Share</button>
  </form>

  <div class="share-who" role="list" aria-label="Who has access">
    {#if rows === null}
      <p class="muted small share-who-empty">Loading…</p>
    {:else}
      {#each rows as r (r.account_id)}
        {@const m = byId[r.account_id]}
        {@const a = m?.account ?? board.accounts[r.account_id]}
        <div class="share-row" role="listitem" data-account={a?.handle}>
          <span class="avatar" class:agent={a?.kind === 'agent'} aria-hidden="true"
            >{#if a?.kind === 'agent'}<Icon name="robot" size={13} />{:else}{initials(a?.display_name ?? '?')}{/if}</span
          >
          <span class="share-name">
            <span class="t">{a?.display_name ?? r.account_id}{#if a?.id === board.me?.account.id}<span class="muted">&nbsp;(you)</span>{/if}</span>
            <span class="muted small">{why(r, a)}</span>
          </span>
          {#if r.via === 'share'}
            <select aria-label="Level for {a?.display_name}" value={r.level} disabled={busy} onchange={(e) => {
                const el = e.currentTarget;
                const saved = () => rows?.find((x) => x.account_id === r.account_id)?.level ?? r.level;
                void saveControl(el, saved, () => setLevel(r.account_id, el.value as Level));
              }}>
              {#each LEVELS as l (l)}<option value={l}>{LEVEL_LABEL[l]}</option>{/each}
            </select>
            <button
              type="button"
              class="chip-btn share-remove-btn"
              aria-label="Remove {a?.display_name ?? 'person'}"
              disabled={busy}
              onclick={() => void startRemove(r.account_id)}>Remove</button
            >
          {:else}
            <span class="level-chip">{LEVEL_LABEL[r.level]}</span>
            <span class="share-remove-spacer"></span>
          {/if}
          {#if removing?.accountId === r.account_id}
            <div class="share-remove-confirm" role="alertdialog" aria-label="Confirm remove {removing.name}">
              <p class="small">{removePrompt(removing)}</p>
              <div class="share-remove-actions">
                <button type="button" class="chip-btn danger" disabled={busy} onclick={confirmRemove}>Confirm remove</button>
                <button type="button" class="chip-btn" disabled={busy} onclick={() => (removing = null)}>Cancel</button>
              </div>
            </div>
          {/if}
        </div>
      {/each}
    {/if}
  </div>
  <p class="muted small">
    Levels: view reads it; comment also comments and chats; edit changes tasks. Agents follow the same rules, and a
    token can be narrowed further from the Agents page.
  </p>

  {#if kind === 'section'}<InvitationPanel sectionId={id} sectionName={target?.name ?? id} {isPrivate} {members} refreshKey={inviteRefresh} />{/if}
</div>
