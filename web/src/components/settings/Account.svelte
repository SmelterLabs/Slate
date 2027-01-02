<script lang="ts">
  // Settings → Account: identity, personal timezone, password/email, active device sessions,
  // read-only ICS calendar feed, data export, and self-service account erasure.
  import { onMount, tick } from 'svelte';
  import { api, get, post, put } from '../../lib/api';
  import { board } from '../../lib/store.svelte';
  import { COOKIE_SESSION } from '../../lib/collaboration';
  import { ago, shortDate } from '../../lib/format';
  import {
    filterTimezones,
    supportedTimezones,
    type DateOrder,
    type TimeFormat,
  } from '../../lib/timezone';
  import type {
    Account,
    CalendarFeedCreated,
    CalendarFeedStatus,
    DeviceSession,
  } from '../../lib/types';
  import Icon from '../Icon.svelte';

  const TIME_FORMAT_OPTIONS: [TimeFormat, string][] = [
    ['auto', 'Auto'],
    ['12h', '12-hour'],
    ['24h', '24-hour'],
  ];

  const DATE_ORDER_OPTIONS: [DateOrder, string][] = [
    ['auto', 'Auto'],
    ['mdy', 'Month / Day'],
    ['dmy', 'Day / Month'],
  ];

  const me = $derived(board.me);
  const browserTz =
    typeof Intl !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone || '' : '';

  let tzValue = $state('');
  let tzQuery = $state('');
  let tzOpen = $state(false);
  let tzActive = $state(0);
  let tzSaving = $state(false);
  let tzListEl = $state<HTMLDivElement | null>(null);
  const uid = $props.id();
  const tzListId = `tz-list-${uid}`;

  let emailValue = $state('');
  let emailSaving = $state(false);

  let currentPassword = $state('');
  let newPassword = $state('');
  let revokeApiTokens = $state(false);
  let pwSaving = $state(false);

  let sessions = $state<DeviceSession[]>([]);
  let sessionsBusy = $state(false);
  let deviceLinkUrl = $state('');
  let deviceLinkExpires = $state<string | null>(null);
  let deviceLinkBusy = $state(false);
  let deviceLinkCopied = $state(false);
  let deviceLinkInput = $state<HTMLInputElement | null>(null);

  let feedStatus = $state<CalendarFeedStatus | null>(null);
  let feedCreated = $state<CalendarFeedCreated | null>(null);
  let feedBusy = $state(false);
  let feedCopied = $state(false);

  let confirmErase = $state(false);
  let erasing = $state(false);

  const allTz = $derived(supportedTimezones([browserTz, me?.account.timezone]));
  const tzWorkspaceLabel = $derived(`Workspace default (${me?.timezone || 'UTC'})`);

  interface TzOption {
    value: string;
    label: string;
    badge?: string;
  }

  const tzOptions = $derived.by<TzOption[]>(() => {
    const q = tzQuery.trim().toLowerCase();
    const out: TzOption[] = [];
    if (!q || 'workspace default'.includes(q) || (me?.timezone || 'UTC').toLowerCase().includes(q)) {
      out.push({ value: '', label: tzWorkspaceLabel });
    }
    for (const tz of filterTimezones(allTz, tzQuery)) {
      out.push({
        value: tz,
        label: tz,
        badge: tz === browserTz ? 'Browser' : undefined,
      });
    }
    return out;
  });

  $effect(() => {
    if (tzActive >= tzOptions.length) tzActive = Math.max(0, tzOptions.length - 1);
  });

  $effect(() => {
    if (me) {
      tzValue = me.account.timezone ?? '';
      tzQuery = me.account.timezone ?? '';
      emailValue = me.account_email ?? '';
    }
  });

  function pickTimezone(value: string) {
    tzValue = value;
    tzQuery = value;
    tzOpen = false;
  }

  function onTzKeydown(e: KeyboardEvent) {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (!tzOpen) {
        tzOpen = true;
        tzActive = 0;
        return;
      }
      if (tzOptions.length) {
        tzActive = (tzActive + 1) % tzOptions.length;
        tzListEl?.children[tzActive]?.scrollIntoView({ block: 'nearest' });
      }
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (!tzOpen) {
        tzOpen = true;
        tzActive = Math.max(0, tzOptions.length - 1);
        return;
      }
      if (tzOptions.length) {
        tzActive = (tzActive - 1 + tzOptions.length) % tzOptions.length;
        tzListEl?.children[tzActive]?.scrollIntoView({ block: 'nearest' });
      }
    } else if (e.key === 'Enter' && tzOpen && tzOptions[tzActive]) {
      e.preventDefault();
      pickTimezone(tzOptions[tzActive].value);
    } else if (e.key === 'Escape' && tzOpen) {
      e.preventDefault();
      tzQuery = tzValue;
      tzOpen = false;
    }
  }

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
      board.useTimezone(updated.timezone ?? null);
      board.flash(updated.timezone ? `Timezone set to ${updated.timezone}` : 'Using workspace timezone');
    } catch (err) {
      board.fail(err);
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
      board.fail(err);
    } finally {
      emailSaving = false;
    }
  }

  async function savePassword(e: SubmitEvent) {
    e.preventDefault();
    pwSaving = true;
    try {
      const payload: Record<string, string | boolean> = {
        new_password: newPassword,
        revoke_api_tokens: revokeApiTokens,
      };
      if (me?.has_password) payload.current_password = currentPassword;
      await put('/auth/password', payload);
      if (board.me) board.me = { ...board.me, has_password: true };
      const revokedApi = revokeApiTokens;
      currentPassword = '';
      newPassword = '';
      revokeApiTokens = false;
      board.flash(
        revokedApi
          ? 'Password updated; other browser sessions and API tokens were signed out.'
          : 'Password updated; other browser sessions were signed out.',
      );
      await loadExtras();
    } catch (err) {
      board.fail(err);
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
      board.fail(err);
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
      board.fail(err);
    } finally {
      sessionsBusy = false;
    }
  }

  async function createDeviceLink() {
    if (deviceLinkBusy) return;
    deviceLinkBusy = true;
    deviceLinkCopied = false;
    try {
      const res = await post<{ secret: string; expires_at: string; session_expires_at: string | null }>(
        '/me/device-link',
      );
      deviceLinkUrl = `${location.origin}${location.pathname}#/invite?secret=${encodeURIComponent(res.secret)}`;
      deviceLinkExpires = res.session_expires_at;
      await tick();
      deviceLinkInput?.focus();
      deviceLinkInput?.select();
      try {
        if (navigator.clipboard?.writeText) {
          await navigator.clipboard.writeText(deviceLinkUrl);
          deviceLinkCopied = true;
        }
      } catch {
        // User can select and copy from the input.
      }
    } catch (err) {
      board.fail(err);
    } finally {
      deviceLinkBusy = false;
    }
  }

  async function copyDeviceLink() {
    if (!deviceLinkUrl) return;
    try {
      await navigator.clipboard.writeText(deviceLinkUrl);
      deviceLinkCopied = true;
    } catch {
      board.fail('Copy failed: select the link and copy it manually');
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
      board.fail(err);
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
      board.fail(err);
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
      board.fail('Copy failed: select the URL and copy it manually');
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
      board.fail(err);
    }
  }

  async function eraseAccount() {
    erasing = true;
    try {
      await api('DELETE', '/me');
      board.signOut();
      location.reload();
    } catch (err) {
      board.fail(err);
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
      <p class="muted small">The times you see and pick are in this zone, and so are Today, daily digests and quiet hours. Leave blank for the workspace default.</p>
      <form class="inline-form" onsubmit={saveTimezone}>
        <div class="tz-combo">
          <input
            type="text"
            role="combobox"
            autocomplete="off"
            aria-label="Personal timezone"
            aria-controls={tzListId}
            aria-expanded={tzOpen}
            aria-autocomplete="list"
            placeholder={tzWorkspaceLabel}
            bind:value={tzQuery}
            onfocus={() => {
              tzOpen = true;
              tzActive = 0;
            }}
            oninput={() => {
              tzOpen = true;
              tzActive = 0;
              if (!tzQuery.trim()) tzValue = '';
            }}
            onkeydown={onTzKeydown}
            onblur={() => {
              tzOpen = false;
              if (tzQuery.trim() && allTz.includes(tzQuery.trim())) {
                tzValue = tzQuery.trim();
              } else {
                tzQuery = tzValue;
              }
            }}
          />
          {#if tzValue}
            <button
              type="button"
              class="tz-clear"
              aria-label="Use workspace default timezone"
              title="Use workspace default"
              onmousedown={(e) => e.preventDefault()}
              onclick={() => pickTimezone('')}>×</button
            >
          {/if}
          {#if tzOpen}
            <div bind:this={tzListEl} id={tzListId} class="tz-list" role="listbox" aria-label="Time zones">
              {#each tzOptions as opt, i (opt.value || '__workspace__')}
                <button
                  type="button"
                  class="tz-opt"
                  class:active={i === tzActive}
                  class:selected={opt.value === tzValue}
                  role="option"
                  aria-selected={opt.value === tzValue}
                  onmousedown={(e) => e.preventDefault()}
                  onmouseenter={() => (tzActive = i)}
                  onclick={() => pickTimezone(opt.value)}
                >
                  <span>{opt.label}</span>
                  {#if opt.badge}<span class="pill">{opt.badge}</span>{/if}
                </button>
              {:else}
                <span class="tz-empty muted small">No matching time zone</span>
              {/each}
            </div>
          {/if}
        </div>
        <button class="secondary" type="submit" disabled={tzSaving}>{tzSaving ? 'Saving…' : 'Save timezone'}</button>
      </form>
      {#if browserTz && tzValue !== browserTz}
        <div>
          <button type="button" class="chip-btn" onclick={() => pickTimezone(browserTz)}>
            Use browser timezone ({browserTz})
          </button>
        </div>
      {/if}
    </section>

    <section class="acct-block" aria-label="Date and time format">
      <h2>Date & time</h2>
      <p class="muted small">Auto follows your browser's language. Changes apply across every device you sign in on.</p>
      <div class="pref-row">
        <span class="pref-label">Clock</span>
        <div class="seg" role="group" aria-label="Clock format">
          {#each TIME_FORMAT_OPTIONS as [val, label] (val)}
            <button
              type="button"
              class:on={board.timeFormat === val}
              aria-pressed={board.timeFormat === val}
              onclick={() => board.setTimeFormat(val)}>{label}</button
            >
          {/each}
        </div>
      </div>
      <div class="pref-row">
        <span class="pref-label">Date order</span>
        <div class="seg" role="group" aria-label="Date order">
          {#each DATE_ORDER_OPTIONS as [val, label] (val)}
            <button
              type="button"
              class:on={board.dateOrder === val}
              aria-pressed={board.dateOrder === val}
              onclick={() => board.setDateOrder(val)}>{label}</button
            >
          {/each}
        </div>
      </div>
      <p class="muted small">
        Used for slash dates in Quick Add (such as 11/2) and dates read from uploaded file names. In Auto mode, ambiguous file-name dates are skipped.
      </p>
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
        <label class="pw-opt">
          <input type="checkbox" bind:checked={revokeApiTokens} />
          <span>Also sign out API and assistant tokens</span>
        </label>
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
      {#if board.token === COOKIE_SESSION}
        <div class="device-link-box" data-testid="device-link-box">
          <p class="muted small">
            Need to sign in on your phone or another computer without a password? Create a one-time link with the same access{#if me.session_expires_at} (ends {shortDate(me.session_expires_at)}){/if}.
          </p>
          <div class="inline-form">
            <button class="secondary" type="button" disabled={deviceLinkBusy} onclick={createDeviceLink}>
              {deviceLinkBusy ? 'Creating…' : 'Create a link for another device'}
            </button>
          </div>
          {#if deviceLinkUrl}
            <div class="feed-box">
              <input
                bind:this={deviceLinkInput}
                aria-label="Second-device sign-in link"
                readonly
                value={deviceLinkUrl}
                onclick={(e) => e.currentTarget.select()}
              />
              <button class="secondary" type="button" onclick={copyDeviceLink}>
                {deviceLinkCopied ? 'Copied' : 'Copy link'}
              </button>
            </div>
            <p class="muted small">
              Single-use · expires in 1 hour · shown once. Open it in Safari or Chrome on your other device{#if deviceLinkExpires} (access ends {shortDate(deviceLinkExpires)}){/if}.
            </p>
          {/if}
        </div>
      {/if}
    </section>

    <section class="acct-block" aria-label="Read-only ICS calendar feed">
      <h2>Calendar feed (.ics)</h2>
      <p class="muted small">Subscribe to your dated tasks in Apple Calendar, Google Calendar, or Outlook. Anyone with this URL can read the dated tasks you can see, not only your own; rotate or revoke it anytime.</p>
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
  .inline-form input {
    flex: 1;
    min-width: 220px;
  }
  .tz-combo {
    position: relative;
    flex: 1;
    min-width: 240px;
    display: flex;
    align-items: center;
  }
  .tz-combo input {
    width: 100%;
    padding-right: 28px;
  }
  .tz-clear {
    position: absolute;
    right: 6px;
    width: 20px;
    height: 20px;
    padding: 0;
    border: 0;
    border-radius: 4px;
    background: transparent;
    color: var(--muted);
    font-size: 14px;
    line-height: 1;
    cursor: pointer;
  }
  .tz-clear:hover {
    background: var(--chip);
    color: var(--text);
  }
  .tz-list {
    position: absolute;
    top: calc(100% + 4px);
    left: 0;
    right: 0;
    max-height: 240px;
    overflow-y: auto;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--panel);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
    padding: 4px;
    display: grid;
    gap: 1px;
    z-index: 20;
  }
  .tz-opt {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    width: 100%;
    padding: 5px 8px;
    border: 0;
    border-radius: 5px;
    background: transparent;
    color: var(--text);
    font: inherit;
    font-size: 0.88rem;
    text-align: left;
    cursor: pointer;
  }
  .tz-opt.active,
  .tz-opt:hover {
    background: var(--chip);
  }
  .tz-opt.selected {
    background: color-mix(in srgb, var(--accent) 16%, transparent);
    color: var(--accent-ink);
    font-weight: 600;
  }
  .tz-empty {
    padding: 6px 8px;
  }
  .pref-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px 14px;
  }
  .pref-label {
    min-width: 84px;
    font-size: 0.9rem;
    color: var(--muted);
  }
  .stack-form {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .pw-opt {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 0.88rem;
    color: var(--muted);
    cursor: pointer;
    user-select: none;
  }
  .pw-opt input {
    width: auto;
    margin: 0;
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
  .device-link-box {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 6px;
    padding-top: 10px;
    border-top: 1px dashed var(--line);
  }
  .device-link-box p {
    margin: 0;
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
