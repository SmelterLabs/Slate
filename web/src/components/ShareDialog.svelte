<script lang="ts">
  // Share a section or list (owners/admins, and Partners on their own private section): who
  // reaches it and why, a level per direct share, add someone (admin), remove access completely
  // (with an opt-in checkbox to also remove guests a Partner invited—keep by default), and the
  // Private switch (admin only, previewing affected members and workspace agents with active work
  // before turning Private on). Opened by `board.openShare(kind, id)` from the sidebar ⋯ menu or
  // the Share button on a list or section page.
  import { onDestroy } from 'svelte';
  import { del, get, patch, put } from '../lib/api';
  import { LEVEL_LABEL, LEVELS, ROLE_LABEL, SECTION_LEVELS, isPartnerOn } from '../lib/permissions';
  import { saveControl } from '../lib/control';
  import { board } from '../lib/store.svelte';
  import type {
    AccessRow,
    Account,
    Member,
    PrivateAffectedAccount,
    PrivatePreview,
    SectionLevel,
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
  let addLevel = $state<SectionLevel>('edit');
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
    isPartner: boolean;
    otherNames: string[];
    otherCount: number;
    invitedGuestNames: string[];
  } | null>(null);
  let removeInvitedGuests = $state(false);

  // Inline confirmation when an admin shares another project/list with a guest originally
  // invited by a non-admin Partner (who saw that guest's invite link).
  let partnerGuestConfirm = $state<{
    accountId: string;
    guestName: string;
    partnerName: string;
    level: SectionLevel;
  } | null>(null);

  const isAdmin = $derived(board.canManage);
  const isPartnerView = $derived(!isAdmin && kind === 'section' && isPartnerOn(board.me?.access, id));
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
  const selectedCandidate = $derived(adding ? byId[adding] : undefined);
  const addLevels = $derived<SectionLevel[]>(
    isAdmin && kind === 'section' && isPrivate && selectedCandidate?.account.kind === 'person'
      ? SECTION_LEVELS
      : LEVELS,
  );
  $effect(() => {
    if (addLevel === 'partner' && !addLevels.includes('partner')) {
      addLevel = 'edit';
    }
  });

  async function load() {
    try {
      if (isAdmin) {
        const [r, m] = await Promise.all([
          get<AccessRow[]>(`/${kind}s/${id}/access`),
          get<Member[]>('/members'),
        ]);
        rows = r;
        members = m;
      } else {
        rows = await get<AccessRow[]>(`/${kind}s/${id}/access`);
        members = [];
      }
    } catch (e) {
      board.fail(e);
    }
  }
  $effect(() => {
    void kind;
    void id;
    void isAdmin;
    privatePreview = null;
    removing = null;
    removeInvitedGuests = false;
    partnerGuestConfirm = null;
    void load();
  });

  let timer: ReturnType<typeof setTimeout> | undefined;
  const off = board.onEvent((ev) => {
    if (
      ev.type.startsWith('share.') ||
      ev.type === 'account.role_changed' ||
      ev.field === 'private' ||
      (ev.type === 'section.participants_changed' && ev.subject_id === id)
    ) {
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

  const setLevel = (accountId: string, level: SectionLevel | null) =>
    run(() => put('/shares', { account_id: accountId, scope_kind: kind, scope_id: id, level }));

  async function add() {
    if (!adding) return;
    const candidate = byId[adding];
    if (
      candidate?.invited_by_partner &&
      candidate.role === 'guest' &&
      !rows?.some((r) => r.account_id === candidate.account.id)
    ) {
      partnerGuestConfirm = {
        accountId: candidate.account.id,
        guestName: candidate.account.display_name,
        partnerName: candidate.invited_by_name || 'a project Partner',
        level: addLevel,
      };
      return;
    }
    const who = adding;
    adding = '';
    partnerGuestConfirm = null;
    await setLevel(who, addLevel);
  }

  async function confirmPartnerGuestShare() {
    if (!partnerGuestConfirm) return;
    const { accountId, level } = partnerGuestConfirm;
    partnerGuestConfirm = null;
    adding = '';
    await setLevel(accountId, level);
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

  function rowAccount(r: AccessRow): {
    id: string;
    display_name: string;
    handle: string;
    kind: Account['kind'];
    role: Member['role'] | undefined;
  } {
    const m = byId[r.account_id];
    const a = m?.account ?? board.accounts[r.account_id];
    return {
      id: r.account_id,
      display_name: r.display_name ?? a?.display_name ?? r.account_id,
      handle: r.handle ?? a?.handle ?? '',
      kind: r.kind ?? a?.kind ?? 'person',
      role: r.role ?? m?.role ?? a?.role,
    };
  }

  function canEditRow(r: AccessRow): boolean {
    if (r.via !== 'share') return false;
    if (isAdmin) return true;
    if (!isPartnerView) return false;
    const acct = rowAccount(r);
    return (
      acct.kind === 'person' &&
      acct.role === 'guest' &&
      r.level !== 'partner' &&
      r.account_id !== board.me?.account.id
    );
  }

  function levelsForRow(r: AccessRow): SectionLevel[] {
    const acct = rowAccount(r);
    if (isAdmin && kind === 'section' && isPrivate && acct.kind === 'person') {
      return SECTION_LEVELS;
    }
    return LEVELS;
  }

  async function startRemove(r: AccessRow) {
    const acct = rowAccount(r);
    const name = acct.display_name || 'this person';
    const isPartnerRow = r.level === 'partner';
    const invitedGuestNames =
      isAdmin && kind === 'section' && isPartnerRow
        ? (rows ?? [])
            .filter(
              (x) =>
                x.via === 'share' &&
                x.account_id !== r.account_id &&
                x.level !== 'partner' &&
                (x.role ?? byId[x.account_id]?.role) === 'guest' &&
                (x.kind ?? byId[x.account_id]?.account.kind ?? 'person') === 'person' &&
                x.invited_by_id === r.account_id,
            )
            .map((x) => rowAccount(x).display_name)
        : [];
    removeInvitedGuests = false;

    if (!isAdmin || kind !== 'section' || acct.role !== 'guest') {
      removing = {
        accountId: r.account_id,
        name,
        role: acct.role,
        isPartner: isPartnerRow,
        otherNames: [],
        otherCount: 0,
        invitedGuestNames,
      };
      return;
    }
    busy = true;
    try {
      const shares = await get<Share[]>(`/shares?account_id=${r.account_id}`);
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
      removing = {
        accountId: r.account_id,
        name,
        role: acct.role,
        isPartner: isPartnerRow,
        otherNames,
        otherCount: others.length,
        invitedGuestNames,
      };
    } catch (e) {
      board.fail(e);
    } finally {
      busy = false;
    }
  }

  async function confirmRemove() {
    if (!removing) return;
    const { accountId, name } = removing;
    const alsoGuests = isAdmin && removeInvitedGuests;
    await run(async () => {
      if (kind === 'section') {
        const query = alsoGuests ? '?remove_invited_guests=true' : '';
        const res = await del<SectionRemovalResult>(`/sections/${id}/access/${accountId}${query}`);
        removing = null;
        removeInvitedGuests = false;
        inviteRefresh++;
        const extra =
          res.removed_invited_guests && res.removed_invited_guests > 0
            ? ` and ${res.removed_invited_guests} invited ${res.removed_invited_guests === 1 ? 'guest' : 'guests'}`
            : '';
        board.flash(
          res.revoked_sessions > 0
            ? `Removed ${name}${extra} and signed them out on all devices`
            : `Removed ${name}${extra} from ${target?.name ?? 'this section'}`,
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

  function why(r: AccessRow): string {
    const acct = rowAccount(r);
    if (r.via === 'role') {
      return acct.role === 'owner' || acct.role === 'admin'
        ? `${ROLE_LABEL[acct.role]}: sees everything`
        : 'Member: sees what is not private';
    }
    if (r.via === 'section') return 'From the section';
    if (r.level === 'partner') {
      return r.invited_by_name ? `Partner · no end date · invited by ${r.invited_by_name}` : 'Partner · no end date';
    }
    if (acct.kind === 'agent') return 'Shared with this agent';
    if (r.invited_by_name) {
      return acct.role === 'guest' ? `Guest · invited by ${r.invited_by_name}` : `Shared directly · by ${r.invited_by_name}`;
    }
    return 'Shared directly';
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

  {#if isAdmin}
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
  {:else if isPartnerView}
    <div class="share-private on" data-testid="partner-scope-note">
      <span class="sp-icon"><Icon name="lock" size={16} /></span>
      <span class="sp-text">
        <strong>Private project · Partner</strong>
        <span class="muted small">You can edit this project and invite or remove guests here. Only the workspace owner can change partners or privacy.</span>
      </span>
    </div>
  {/if}

  {#if isAdmin && privatePreview}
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

  {#if isAdmin}
    <form
      class="share-add"
      onsubmit={(e) => {
        e.preventDefault();
        void add();
      }}
    >
      <select
        aria-label="Person or agent to share with"
        value={adding}
        onchange={(e) => {
          adding = e.currentTarget.value;
          partnerGuestConfirm = null;
        }}
      >
        <option value="">Add a person or agent…</option>
        {#each candidates as m (m.account.id)}
          <option value={m.account.id}>{m.account.display_name} (@{m.account.handle}) · {ROLE_LABEL[m.role]}</option>
        {/each}
      </select>
      <select
        aria-label="Level"
        value={addLevel}
        onchange={(e) => {
          addLevel = e.currentTarget.value as SectionLevel;
          partnerGuestConfirm = null;
        }}
      >
        {#each addLevels as l (l)}<option value={l}>{LEVEL_LABEL[l]}</option>{/each}
      </select>
      <button class="primary" type="submit" disabled={!adding || busy}>Share</button>
    </form>
    {#if partnerGuestConfirm}
      <div class="share-private-confirm" role="alertdialog" aria-label="Confirm sharing with Partner-invited guest">
        <strong>{partnerGuestConfirm.guestName} was invited by Partner {partnerGuestConfirm.partnerName}</strong>
        <p class="muted small">
          {partnerGuestConfirm.partnerName} saw {partnerGuestConfirm.guestName}'s invite link. Only share another project with {partnerGuestConfirm.guestName} if you trust {partnerGuestConfirm.partnerName} with it too.
        </p>
        <div class="sp-keep-actions">
          <button type="button" class="primary" disabled={busy} onclick={confirmPartnerGuestShare}>Share anyway</button>
          <button type="button" class="chip-btn" disabled={busy} onclick={() => (partnerGuestConfirm = null)}>Cancel</button>
        </div>
      </div>
    {/if}
  {/if}

  <div class="share-who" role="list" aria-label="Who has access">
    {#if rows === null}
      <p class="muted small share-who-empty">Loading…</p>
    {:else}
      {#each rows as r (r.account_id)}
        {@const acct = rowAccount(r)}
        {@const editable = canEditRow(r)}
        <div class="share-row" role="listitem" data-account={acct.handle}>
          <span class="avatar" class:agent={acct.kind === 'agent'} aria-hidden="true"
            >{#if acct.kind === 'agent'}<Icon name="robot" size={13} />{:else}{initials(acct.display_name || '?')}{/if}</span
          >
          <span class="share-name">
            <span class="t">{acct.display_name}{#if acct.id === board.me?.account.id}<span class="muted">&nbsp;(you)</span>{/if}</span>
            <span class="muted small">{why(r)}</span>
          </span>
          {#if editable}
            <select aria-label="Level for {acct.display_name}" value={r.level} disabled={busy} onchange={(e) => {
                const el = e.currentTarget;
                const saved = () => rows?.find((x) => x.account_id === r.account_id)?.level ?? r.level;
                void saveControl(el, saved, () => setLevel(r.account_id, el.value as SectionLevel));
              }}>
              {#each levelsForRow(r) as l (l)}<option value={l}>{LEVEL_LABEL[l]}</option>{/each}
            </select>
            <button
              type="button"
              class="chip-btn share-remove-btn"
              aria-label="Remove {acct.display_name || 'person'}"
              disabled={busy}
              onclick={() => void startRemove(r)}>Remove</button
            >
          {:else}
            <span class="level-chip" class:partner={r.level === 'partner'}>{LEVEL_LABEL[r.level]}</span>
            <span class="share-remove-spacer"></span>
          {/if}
          {#if removing?.accountId === r.account_id}
            <div class="share-remove-confirm" role="alertdialog" aria-label="Confirm remove {removing.name}">
              <p class="small">{removePrompt(removing)}</p>
              {#if removing.invitedGuestNames.length > 0}
                <label class="share-remove-check small">
                  <input type="checkbox" bind:checked={removeInvitedGuests} disabled={busy} />
                  <span>Also remove guests {removing.name} invited ({removing.invitedGuestNames.join(', ')})</span>
                </label>
                <p class="muted small">By default, guests {removing.name} invited keep their access to {target?.name ?? 'this project'}.</p>
              {/if}
              <div class="share-remove-actions">
                <button type="button" class="chip-btn danger" disabled={busy} onclick={confirmRemove}>Confirm remove</button>
                <button type="button" class="chip-btn" disabled={busy} onclick={() => { removing = null; removeInvitedGuests = false; }}>Cancel</button>
              </div>
            </div>
          {/if}
        </div>
      {/each}
    {/if}
  </div>
  <p class="muted small">
    {#if isAdmin}
      Levels: view reads it; comment also comments and chats; edit changes tasks; Partner (private sections only) has no
      end date and can invite or remove guests in this project.
    {:else}
      Levels: view reads it; comment also comments and chats; edit changes tasks.
    {/if}
  </p>

  {#if kind === 'section'}<InvitationPanel sectionId={id} sectionName={target?.name ?? id} {isPrivate} {members} {isAdmin} refreshKey={inviteRefresh} />{/if}
</div>
