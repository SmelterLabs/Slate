<script lang="ts">
  // Settings → Account: identity, personal timezone, password/email, active device sessions,
  // read-only ICS calendar feed, data export, and self-service account erasure.
  import { onMount } from 'svelte';
  import { api, get, post, put } from '../../lib/api';
  import { board } from '../../lib/store.svelte';
  import { COOKIE_SESSION } from '../../lib/collaboration';
  import { ago, shortDate } from '../../lib/format';
  import { setWorkspaceTimezone } from '../../lib/timezone';
  import type {
    Account,
    CalendarFeedCreated,
    CalendarFeedStatus,
    DeviceSession,
  } from '../../lib/types';
  import Icon from '../Icon.svelte';

  const COMMON_TIMEZONES = [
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

  const me = $derived(board.me);
  const browserTz =
    typeof Intl !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone || '' : '';

  let tzValue = $state('');
  let tzSaving = $state(false);

  let emailValue = $state('');
  let emailSaving = $state(false);

  let currentPassword = $state('');
  let newPassword = $state('');
  let pwSaving = $state(false);

  let sessions = $state<DeviceSession[]>([]);
  let sessionsBusy = $state(false);

  let feedStatus = $state<CalendarFeedStatus | null>(null);
  let feedCreated = $state<CalendarFeedCreated | null>(null);
  let feedBusy = $state(false);
  let feedCopied = $state(false);

  let confirmErase = $state(false);
  let erasing = $state(false);

  const tzOptions = $derived.by(() => {
    const set = new Set(COMMON_TIMEZONES);
    if (browserTz) set.add(browserTz);
    if (me?.account.timezone) set.add(me.account.timezone);
    return [...set];
  });

  $effect(() => {
    if (me) {
      tzValue = me.account.timezone ?? '';
      emailValue = me.account_email ?? '';
    }
  });

  async function loadExtras() {
    try {
      const [sess, feed] = await Promise.all([
        get<DeviceSession[]>('/sessions'),
        get<CalendarFeedStatus>('/me/calendar-feed'),
      ]);
      sessions = sess;
      feedStatus = feed;
    } catch {
      // Non-fatal on older servers or restricted tokens
    }
  }

  onMount(() => {
    void loadExtras();
  });

  async function saveTimezone(e: SubmitEvent) {
    e.preventDefault();
    tzSaving = true;
    try {
      const updated = await put<Account>('/me/timezone', { timezone: tzValue || null });
      if (board.me) {
        board.me = {
          ...board.me,
          account: { ...board.me.account, timezone: updated.timezone ?? null },
          timezone: updated.timezone ?? board.me.timezone,
        };
        setWorkspaceTimezone(board.me.timezone);
      }
      board.flash(updated.timezone ? `Timezone set to ${updated.timezone}` : 'Using workspace timezone');
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      tzSaving = false;
    }
  }

  async function saveEmail(e: SubmitEvent) {
    e.preventDefault();
    emailSaving = true;
    try {
      await put('/auth/email', { email: emailValue.trim() || null });
      if (board.me) {
        board.me = { ...board.me, account_email: emailValue.trim() || null };
      }
      board.flash('Sign-in email updated');
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      emailSaving = false;
    }
  }

  async function savePassword(e: SubmitEvent) {
    e.preventDefault();
    pwSaving = true;
    try {
      const payload: Record<string, string> = { new_password: newPassword };
      if (me?.has_password) payload.current_password = currentPassword;
      await put('/auth/password', payload);
      if (board.me) board.me = { ...board.me, has_password: true };
      currentPassword = '';
      newPassword = '';
      board.flash('Password updated; other browser sessions were signed out.');
      await loadExtras();
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      pwSaving = false;
    }
  }

  async function revokeSession(id: string) {
    sessionsBusy = true;
    try {
      await api('DELETE', `/sessions/${id}`);
      board.flash('Session signed out');
      await loadExtras();
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      sessionsBusy = false;
    }
  }

  async function revokeOtherSessions() {
    sessionsBusy = true;
    try {
      const res = await post<{ revoked: number }>('/sessions/revoke-all', { keep_current: true });
      board.flash(res.revoked ? `Signed out ${res.revoked} other device(s)` : 'No other active sessions');
      await loadExtras();
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      sessionsBusy = false;
    }
  }

  async function generateFeed() {
    feedBusy = true;
    feedCopied = false;
    try {
      feedCreated = await post<CalendarFeedCreated>('/me/calendar-feed');
      feedStatus = {
        active: true,
        id: feedCreated.id,
        created_at: feedCreated.created_at,
        last_used_at: null,
      };
      board.flash('Calendar feed URL generated');
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      feedBusy = false;
    }
  }

  async function revokeFeed() {
    feedBusy = true;
    try {
      await api('DELETE', '/me/calendar-feed');
      feedCreated = null;
      feedStatus = { active: false, id: null, created_at: null, last_used_at: null };
      board.flash('Calendar feed revoked');
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      feedBusy = false;
    }
  }

  async function copyFeedUrl() {
    if (!feedCreated) return;
    try {
      await navigator.clipboard.writeText(feedCreated.url);
      feedCopied = true;
    } catch {
      board.flash('Copy failed: select the URL and copy it manually');
    }
  }

  async function exportData() {
    try {
      const data = await get<unknown>('/export?format=json');
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `slate-export-${me?.account.handle ?? 'account'}.json`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    }
  }

  async function eraseAccount() {
    erasing = true;
    try {
      await api('DELETE', '/me');
      board.signOut();
      location.reload();
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      erasing = false;
    }
  }
</script>

<section class="work-page account" aria-label="Account">
  <header class="work-head">
    <div>
      <h1>Account</h1>
      <p class="muted">Your profile, timezone, sign-in security, active devices, and calendar feed.</p>
    </div>
  </header>

  {#if me}
    <dl class="who">
      <dt>Name</dt>
      <dd>{me.account.display_name}</dd>
      <dt>Handle</dt>
      <dd>@{me.account.handle}</dd>
      {#if me.account.role}
        <dt>Role</dt>
        <dd class="role">{me.account.role}</dd>
      {/if}
      {#if board.token === COOKIE_SESSION && me.session_expires_at}
        <dt>Session expires</dt>
        <dd>{shortDate(me.session_expires_at)}</dd>
      {/if}
    </dl>

    <section class="acct-block" aria-label="Personal timezone">
      <h2>Timezone</h2>
      <p class="muted small">Used for Today, daily digests, and quiet hours. Leave on workspace default to follow the server timezone.</p>
      <form class="inline-form" onsubmit={saveTimezone}>
        <select aria-label="Personal timezone" bind:value={tzValue}>
          <option value="">Workspace default ({me.timezone || 'UTC'})</option>
          {#each tzOptions as tz (tz)}
            <option value={tz}>{tz}</option>
          {/each}
        </select>
        <button class="secondary" type="submit" disabled={tzSaving}>{tzSaving ? 'Saving…' : 'Save timezone'}</button>
      </form>
    </section>

    <section class="acct-block" aria-label="Email and password">
      <h2>Sign-in credentials</h2>
      <form class="inline-form" onsubmit={saveEmail}>
        <input
          type="email"
          aria-label="Sign-in email"
          placeholder="alex@example.com"
          maxlength="254"
          bind:value={emailValue}
        />
        <button class="secondary" type="submit" disabled={emailSaving}>{emailSaving ? 'Saving…' : 'Save email'}</button>
      </form>
      <form class="stack-form" onsubmit={savePassword}>
        {#if me.has_password}
          <input
            type="password"
            aria-label="Current password"
            autocomplete="current-password"
            placeholder="Current password"
            bind:value={currentPassword}
            required
          />
        {/if}
        <div class="inline-form">
          <input
            type="password"
            aria-label="New password"
            autocomplete="new-password"
            minlength="10"
            maxlength="128"
            placeholder={me.has_password ? 'New password (min 10 chars)' : 'Set local password (min 10 chars)'}
            bind:value={newPassword}
            required
          />
          <button class="secondary" type="submit" disabled={pwSaving || newPassword.length < 10}>
            {pwSaving ? 'Saving…' : me.has_password ? 'Change password' : 'Set password'}
          </button>
        </div>
      </form>
    </section>

    <section class="acct-block" aria-label="Active browser sessions">
      <div class="block-head">
        <h2>Active devices</h2>
        {#if sessions.filter((s) => !s.current).length > 0}
          <button class="chip-btn" type="button" disabled={sessionsBusy} onclick={revokeOtherSessions}>
            Sign out other devices
          </button>
        {/if}
      </div>
      {#if sessions.length === 0}
        <p class="muted small">No active browser sessions.</p>
      {:else}
        <ul class="session-list">
          {#each sessions as s (s.id)}
            <li class="session-row">
              <div>
                <strong>{s.label || 'Browser session'}</strong>
                {#if s.current}<span class="pill">This device</span>{/if}
                <div class="muted small">
                  {s.last_used_at ? `Active ${ago(s.last_used_at, board.now)}` : `Signed in ${shortDate(s.created_at)}`}
                  {#if s.expires_at} · Expires {shortDate(s.expires_at)}{/if}
                </div>
              </div>
              {#if !s.current}
                <button class="chip-btn" type="button" disabled={sessionsBusy} onclick={() => revokeSession(s.id)}>
                  Revoke
                </button>
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    </section>

    <section class="acct-block" aria-label="Read-only ICS calendar feed">
      <h2>Calendar feed (.ics)</h2>
      <p class="muted small">Subscribe to your dated tasks in Apple Calendar, Google Calendar, or Outlook. Anyone with this URL can read your dated tasks; rotate or revoke it anytime.</p>
      {#if feedCreated}
        <div class="feed-box">
          <input aria-label="ICS calendar feed URL" readonly value={feedCreated.url} onclick={(e) => e.currentTarget.select()} />
          <button class="secondary" type="button" onclick={copyFeedUrl}>{feedCopied ? 'Copied' : 'Copy URL'}</button>
        </div>
        <p class="muted small">Shown once. Copy and paste it into your calendar app now.</p>
      {/if}
      <div class="inline-form">
        <button class="secondary" type="button" disabled={feedBusy} onclick={generateFeed}>
          {feedStatus?.active ? 'Rotate feed URL' : 'Create calendar feed URL'}
        </button>
        {#if feedStatus?.active}
          <button class="chip-btn danger" type="button" disabled={feedBusy} onclick={revokeFeed}>Revoke feed</button>
        {/if}
      </div>
    </section>

    <section class="acct-block" aria-label="Export and account actions">
      <h2>Data & sign out</h2>
      <div class="inline-form">
        <button class="secondary sign-out" type="button" onclick={() => board.logout()}>
          <Icon name="logout" size={15} /> Sign out
        </button>
        <button class="secondary" type="button" onclick={exportData}>Export my data (JSON)</button>
      </div>
      {#if me.account.role !== 'owner'}
        <div class="danger-zone">
          {#if confirmErase}
            <p class="small">This permanently anonymizes your account and revokes all tokens and sessions.</p>
            <div class="inline-form">
              <button class="chip-btn danger" type="button" disabled={erasing} onclick={eraseAccount}>
                {erasing ? 'Deleting…' : 'Confirm delete account'}
              </button>
              <button class="chip-btn" type="button" onclick={() => (confirmErase = false)}>Cancel</button>
            </div>
          {:else}
            <button class="link small danger" type="button" onclick={() => (confirmErase = true)}>
              Delete my account…
            </button>
          {/if}
        </div>
      {/if}
    </section>
  {/if}
</section>

<style>
  .account {
    display: flex;
    flex-direction: column;
    gap: 24px;
    max-width: 660px;
  }
  .who {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 8px 18px;
    margin: 0;
  }
  .who dt {
    color: var(--muted);
  }
  .who dd {
    margin: 0;
  }
  .role {
    text-transform: capitalize;
  }
  .acct-block {
    border-top: 1px solid var(--line);
    padding-top: 16px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .acct-block h2 {
    margin: 0;
    font-size: 15px;
  }
  .block-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }
  .inline-form {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  .inline-form input,
  .inline-form select {
    flex: 1;
    min-width: 220px;
  }
  .stack-form {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .session-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .session-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: 6px;
  }
  .pill {
    display: inline-block;
    margin-left: 6px;
    padding: 1px 6px;
    font-size: 11px;
    border-radius: 99px;
    background: var(--accent-soft);
    color: var(--accent-ink);
  }
  .feed-box {
    display: flex;
    gap: 8px;
  }
  .feed-box input {
    flex: 1;
    font-family: var(--mono, monospace);
    font-size: 12px;
  }
  .sign-out {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .danger-zone {
    margin-top: 8px;
  }
  .danger {
    color: var(--danger-ink);
  }
</style>
