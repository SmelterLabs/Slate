<script lang="ts">
  import { onDestroy, tick } from 'svelte';
  import { api, get, post } from '../lib/api';
  import { describeDevice } from '../lib/collaboration';
  import { shortDate } from '../lib/format';
  import { board } from '../lib/store.svelte';
  import type { Member } from '../lib/types';

  let {
    sectionId,
    sectionName,
    isPrivate,
    members = [],
    isAdmin = true,
    refreshKey = 0,
  }: {
    sectionId: string;
    sectionName: string;
    isPrivate: boolean;
    members?: Member[];
    isAdmin?: boolean;
    refreshKey?: number;
  } = $props();

  type Invite = {
    id: string;
    account_id: string;
    level?: 'edit' | 'partner' | null;
    created_at?: string | null;
    expires_at: string;
    accepted_at: string | null;
    revoked_at: string | null;
    display_name?: string | null;
    handle?: string | null;
    invited_by_id?: string | null;
    invited_by_name?: string | null;
    /** When the browser session it issued ends (null before acceptance or for partners). */
    session_expires_at?: string | null;
    session_expired?: boolean;
    session_renews?: boolean;
    session_revoked_at?: string | null;
    session_user_agent?: string | null;
  };

  let invitations = $state<Invite[]>([]);
  let inviteLevel = $state<'edit' | 'partner'>('edit');
  let handle = $state('');
  let handleTouched = $state(false);
  let name = $state('');
  let email = $state('');

  function slugify(v: string): string {
    const s = v
      .toLowerCase()
      .normalize('NFKD')
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 32);
    return /^[a-z]/.test(s) ? s : s ? `g-${s}`.slice(0, 32) : '';
  }

  $effect(() => {
    if (!handleTouched) handle = slugify(name);
  });
  $effect(() => {
    if (!isAdmin && inviteLevel !== 'edit') inviteLevel = 'edit';
  });
  let sendEmail = $state(false);
  let link = $state('');
  /** Who the shown link is for: the new guest/partner, or an existing row's guest (another device). */
  let linkFor = $state('');
  let linkInput = $state<HTMLInputElement | null>(null);
  let busy = $state(false);
  let error = $state('');
  let copied = $state(false);
  let copyHint = $state('');
  let confirmingRevokeId = $state<string | null>(null);
  let generation = 0;

  const membersById = $derived(Object.fromEntries(members.map((m) => [m.account.id, m.account])));

  async function load() {
    const gen = ++generation;
    try {
      const rows = await get<Invite[]>(`/invitations?section_id=${sectionId}`);
      if (gen === generation) invitations = rows;
    } catch (e) {
      if (gen === generation) error = String(e);
    }
  }
  $effect(() => {
    void sectionId;
    void refreshKey;
    link = '';
    copyHint = '';
    confirmingRevokeId = null;
    void load();
  });
  let lastSection = '';
  $effect(() => {
    if (sectionId !== lastSection) {
      lastSection = sectionId;
      name = '';
      handle = '';
      handleTouched = false;
      email = '';
      inviteLevel = 'edit';
    }
  });
  const off = board.onEvent((ev) => {
    if (
      ev.type.startsWith('invitation.') ||
      ev.type === 'session.extended' ||
      ev.type === 'token.revoked' ||
      ev.type === 'share.revoked' ||
      ev.type === 'share.changed' ||
      (ev.type === 'section.participants_changed' && ev.subject_id === sectionId)
    ) {
      void load();
    }
  });
  onDestroy(() => {
    generation++;
    off();
  });

  function show(secret: string, who: string) {
    link = `${location.origin}${location.pathname}#/invite?secret=${encodeURIComponent(secret)}`;
    linkFor = who;
    copied = false;
    copyHint = '';
  }
  async function issue() {
    if (busy) return;
    busy = true;
    error = '';
    link = '';
    copyHint = '';
    try {
      const chosenLevel = isAdmin ? inviteLevel : 'edit';
      const payload: Record<string, unknown> = {
        section_id: sectionId,
        handle,
        display_name: name,
        role: 'guest',
        level: chosenLevel,
      };
      if (email.trim()) {
        payload.email = email.trim();
        payload.send_email = sendEmail;
      }
      const result = await post<{ secret: string }>('/invitations', payload);
      show(result.secret, name);
      name = '';
      handle = '';
      handleTouched = false;
      email = '';
      await load();
    } catch (e) {
      error = String(e);
    } finally {
      busy = false;
    }
  }
  async function revoke(id: string) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      await api('DELETE', `/invitations/${id}`);
      link = '';
      confirmingRevokeId = null;
      await load();
    } catch (e) {
      error = String(e);
    } finally {
      busy = false;
    }
  }
  async function extend(id: string) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      const row = await post<Invite>(`/invitations/${id}/extend`);
      board.flash(`Access now ends ${row.session_expires_at ? shortDate(row.session_expires_at) : 'later'}`);
      await load();
    } catch (e) {
      error = String(e);
    } finally {
      busy = false;
    }
  }
  async function reissue(invitation: Invite) {
    if (busy) return;
    busy = true;
    error = '';
    link = '';
    copyHint = '';
    confirmingRevokeId = null;
    try {
      const result = await post<{ secret: string }>(`/invitations/${invitation.id}/reissue`);
      show(result.secret, guestName(invitation));
      await tick();
      linkInput?.focus();
      linkInput?.select();
      try {
        if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
        await navigator.clipboard.writeText(link);
        copied = true;
      } catch {
        copied = false;
        copyHint = 'Could not copy automatically. Select and copy the link above.';
      }
      await load();
    } catch (e) {
      error = String(e);
    } finally {
      busy = false;
    }
  }
  async function copy() {
    try {
      if (!navigator.clipboard?.writeText) throw new Error('clipboard unavailable');
      await navigator.clipboard.writeText(link);
      copied = true;
      copyHint = '';
    } catch {
      copied = false;
      copyHint = 'Clipboard unavailable. Select and copy the link above.';
    }
  }

  function guestName(invitation: Invite): string {
    return (
      invitation.display_name ||
      membersById[invitation.account_id]?.display_name ||
      board.accounts[invitation.account_id]?.display_name ||
      (invitation.handle ? `@${invitation.handle}` : 'Guest')
    );
  }

  function deviceOrDate(invitation: Invite): string {
    if (invitation.accepted_at) {
      const device = describeDevice(invitation.session_user_agent);
      return device ? `${device} · ${shortDate(invitation.accepted_at)}` : `Accepted ${shortDate(invitation.accepted_at)}`;
    }
    if (invitation.created_at) return `Sent ${shortDate(invitation.created_at)}`;
    return `Expires ${shortDate(invitation.expires_at)}`;
  }

  function status(invitation: Invite): string {
    if (invitation.revoked_at) return 'Cancelled';
    if (invitation.accepted_at) {
      if (invitation.session_revoked_at) return 'Signed out';
      if (invitation.session_expired) return 'Access ended';
      if (invitation.session_renews) return 'Active · no end date';
      if (invitation.session_expires_at && new Date(invitation.session_expires_at) < new Date()) return 'Access ended';
      return invitation.session_expires_at ? `Access ends ${shortDate(invitation.session_expires_at)}` : 'Accepted';
    }
    return new Date(invitation.expires_at) < new Date() ? 'Expired' : 'Pending';
  }

  const whoLabel = $derived(isAdmin && inviteLevel === 'partner' ? 'Partner' : 'Guest');
  const live = (invitation: Invite) => !!invitation.accepted_at && !invitation.revoked_at && !invitation.session_revoked_at;
  const needsExtend = (invitation: Invite) => live(invitation) && (!invitation.session_renews || !!invitation.session_expired);
  const pending = (invitation: Invite) =>
    !invitation.accepted_at && !invitation.revoked_at && new Date(invitation.expires_at) >= new Date();
</script>
<section class="invite-panel" aria-label="Guest invitations">
  <h3>{isAdmin ? 'Invite to this project' : 'Invite a project guest'}</h3>
  {#if isAdmin}
    <div class="invite-level-row" role="radiogroup" aria-label="Invitation access">
      <button
        type="button"
        role="radio"
        aria-checked={inviteLevel === 'edit'}
        class="chip-btn"
        class:active={inviteLevel === 'edit'}
        onclick={() => (inviteLevel = 'edit')}>Guest (30 days)</button
      >
      <button
        type="button"
        role="radio"
        aria-checked={inviteLevel === 'partner'}
        class="chip-btn"
        class:active={inviteLevel === 'partner'}
        onclick={() => (inviteLevel = 'partner')}>Partner (no end date)</button
      >
    </div>
  {/if}
  <p class="muted small" data-invite-summary>
    {#if isAdmin && inviteLevel === 'partner'}
      Partners can view and edit <strong>{sectionName}</strong> and invite or remove guests here — nothing else in the workspace. Access renews while used (no end date).
    {:else}
      Guests can view and edit <strong>{sectionName}</strong> only; browser access lasts 30 days (warning 3 days before).
    {/if}
  </p>
  {#if !isPrivate}<p class="small">Turn on Private above before inviting.</p>{/if}
  <form onsubmit={(e) => { e.preventDefault(); void issue(); }}>
    <label>{whoLabel} name<input aria-label="{whoLabel} name" bind:value={name} required maxlength="100" placeholder="Sam Example" /></label>
    <label>
      {whoLabel} handle
      <input
        aria-label="{whoLabel} handle"
        aria-describedby="guest-handle-hint"
        value={handle}
        oninput={(e) => {
          handleTouched = e.currentTarget.value.length > 0;
          handle = e.currentTarget.value;
        }}
        required
        pattern="[a-z][a-z0-9_-]+"
        title="2 to 32 characters: start with a lowercase letter, then use lowercase letters, numbers, hyphens, or underscores."
        minlength="2"
        maxlength="32"
        placeholder="sam-example"
      />
      <span id="guest-handle-hint" class="muted small">Sign-in name (auto-filled, editable): lowercase letters, numbers, - or _.</span>
    </label>
    <label>{whoLabel} email (optional)<input type="email" aria-label="{whoLabel} email" bind:value={email} maxlength="254" placeholder="sam@example.com" /></label>
    {#if board.me?.email && email.trim()}
      <label class="inline-check"><input type="checkbox" bind:checked={sendEmail} /> Email invitation link</label>
    {/if}
    <button class="primary" disabled={busy || !isPrivate}>Create invitation link</button>
  </form>
  {#if error}<p role="alert" class="error">{error}</p>{/if}
  {#if link}
    <p class="small">Single-use link for <strong>{linkFor}</strong> (expires in 7 days, shown once). Ask them to open it in Safari or Chrome.</p>
    <input bind:this={linkInput} aria-label="Invitation link" readonly value={link} onclick={(e) => e.currentTarget.select()} />
    <button type="button" class="chip-btn" onclick={copy}>{copied ? 'Copied' : 'Copy invitation link'}</button>
    {#if copyHint}<p class="muted small">{copyHint}</p>{/if}
  {/if}
  {#if invitations.length}
    <p class="muted small"><b>Sign out this device</b> ends one browser; use <b>Remove</b> above to end all access.</p>
  {/if}
  {#each invitations as invitation (invitation.id)}
    <div class="invite-row" data-testid="invite-row">
      <span class="small">
        {guestName(invitation)}{#if invitation.level === 'partner'}{' '}<span class="invite-badge">Partner</span>{/if}
        · {deviceOrDate(invitation)} · {status(invitation)}{#if isAdmin && invitation.invited_by_name}{' '}· invited by {invitation.invited_by_name}{/if}
      </span>
      <span class="invite-actions">
        {#if needsExtend(invitation)}<button type="button" class="chip-btn" disabled={busy} onclick={() => extend(invitation.id)}>Extend 30 days</button>{/if}
        {#if !invitation.revoked_at && (isAdmin || (!invitation.accepted_at && invitation.invited_by_id === board.me?.account.id))}<button type="button" class="chip-btn" disabled={busy} onclick={() => reissue(invitation)}>{isAdmin ? 'Copy a link for another device' : 'Copy a new link'}</button>{/if}
        {#if pending(invitation)}
          {#if confirmingRevokeId === invitation.id}
            <span class="invite-confirm">
              <button type="button" class="chip-btn danger" disabled={busy} onclick={() => revoke(invitation.id)}>Confirm cancel</button>
              <button type="button" class="chip-btn" disabled={busy} onclick={() => (confirmingRevokeId = null)}>Keep</button>
            </span>
          {:else}
            <button type="button" class="chip-btn" disabled={busy} onclick={() => (confirmingRevokeId = invitation.id)}>Cancel invitation</button>
          {/if}
        {:else if live(invitation)}
          {#if confirmingRevokeId === invitation.id}
            <span class="invite-confirm">
              <button type="button" class="chip-btn danger" disabled={busy} onclick={() => revoke(invitation.id)}>Confirm sign out</button>
              <button type="button" class="chip-btn" disabled={busy} onclick={() => (confirmingRevokeId = null)}>Keep</button>
            </span>
          {:else}
            <button
              type="button"
              class="chip-btn"
              title="Signs out only this browser session; use Remove above to end all access"
              disabled={busy}
              onclick={() => (confirmingRevokeId = invitation.id)}>Sign out this device</button
            >
          {/if}
        {/if}
      </span>
    </div>
  {/each}
</section>
<style>
  .invite-panel { border-top: 1px solid var(--line); padding-top: 16px; margin-top: 4px; }
  .invite-level-row { display: flex; flex-wrap: wrap; gap: 6px; margin: 6px 0 8px; }
  .invite-level-row .chip-btn.active {
    background: var(--accent-fill);
    color: var(--on-accent-fill);
    border-color: var(--accent-fill);
  }
  .invite-badge {
    display: inline-block;
    font-size: 11px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 999px;
    background: color-mix(in srgb, var(--accent) 16%, transparent);
    color: var(--accent-ink);
    vertical-align: middle;
  }
  form { display: grid; gap: 8px; }
  label { display: grid; gap: 4px; }
  input { width: 100%; box-sizing: border-box; }
  .invite-row { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 8px; padding: 8px 0; }
  .invite-actions { display: flex; flex-wrap: wrap; gap: 6px; }
  .invite-confirm { display: inline-flex; gap: 6px; }
  .chip-btn.danger { color: var(--danger-ink); border-color: color-mix(in srgb, var(--danger) 45%, transparent); }
</style>
