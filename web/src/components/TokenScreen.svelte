<script lang="ts">
  import { untrack } from 'svelte';
  import { board } from '../lib/store.svelte';
  import { api, ApiError, authHeaders } from '../lib/api';
  import { COOKIE_SESSION, invitationRecovery, inviteSecretFrom } from '../lib/collaboration';
  import { shortDate } from '../lib/format';
  import { supportedTimezones } from '../lib/timezone';
  import type { AuthMethods, Me } from '../lib/types';
  import Icon from './Icon.svelte';

  type InvitePreview = {
    inviter_name: string | null;
    section_name: string | null;
    role: string;
    level?: string | null;
    renews?: boolean;
    handle: string;
    display_name: string;
    self_device: boolean;
    has_password: boolean;
    session_days: number;
    session_expires_at: string | null;
  };

  let { invitation = null, oncancel }: { invitation?: string | null; oncancel?: () => void } = $props();

  // Server auth capabilities (bootstrapped, magic link, OIDC, setup secret)
  let methods = $state<AuthMethods | null>(null);
  let checking = $state(true);

  // Setup wizard fields (when !methods.bootstrapped)
  let setupSecret = $state('');
  let setupName = $state('');
  let setupHandle = $state('');
  let setupHandleTouched = $state(false);
  let setupEmail = $state('');
  let setupPassword = $state('');
  let setupShowPw = $state(false);
  let setupTimezone = $state(
    typeof Intl !== 'undefined' ? Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC' : 'UTC',
  );
  const setupZones = supportedTimezones();
  let setupSeedStarter = $state(true);

  // Password sign-in fields
  let identifier = $state('');
  let password = $state('');
  let showPassword = $state(false);

  // Magic link mode
  let magicMode = $state(false);
  let magicEmail = $state('');
  let magicSent = $state(false);
  /** The secret of an emailed link this page was opened with, until the person uses it. */
  let magicLink = $state<string | null>(null);

  // Invitation preview and optional password
  let invitePassword = $state('');
  let showInvitePw = $state(false);
  let preview = $state<InvitePreview | null>(null);
  let previewLoading = $state(false);
  let previewError = $state('');
  let previewStatus = $state<number | null>(null);
  let previewGen = 0;

  // Developer / API token fallback
  let token = $state('');
  let showToken = $state(false);
  let tokenError = $state('');

  let error = $state('');
  let errorStatus = $state<number | null>(null);
  let busy = $state(false);

  const isDeadStatus = (s: number | null) => s !== null && [400, 403, 404, 409, 410, 422].includes(s);
  const inviteDead = $derived(isDeadStatus(previewStatus) || isDeadStatus(errorStatus));

  function slug(v: string): string {
    const s = v
      .toLowerCase()
      .normalize('NFKD')
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 32);
    return /^[a-z]/.test(s) ? s : s ? `u-${s}`.slice(0, 32) : '';
  }

  $effect(() => {
    if (!setupHandleTouched) setupHandle = slug(setupName);
  });

  async function loadPreview(secret: string) {
    const gen = ++previewGen;
    previewLoading = true;
    preview = null;
    previewError = '';
    previewStatus = null;
    try {
      const data = await api<InvitePreview>('POST', '/invitations/preview', { secret }, null);
      if (gen === previewGen) preview = data;
    } catch (e) {
      if (gen !== previewGen) return;
      previewError = e instanceof Error ? e.message : String(e);
      previewStatus = e instanceof ApiError ? e.status : 0;
    } finally {
      if (gen === previewGen) previewLoading = false;
    }
  }

  let methodsLoaded = false;
  async function loadAuthMethods() {
    if (methodsLoaded) {
      checking = false;
      return;
    }
    methodsLoaded = true;
    checking = true;
    try {
      // Check for a magic-link hash (`#/magic/<secret>`) first
      const magicMatch = /^#\/magic\/([^\s?#]+)/.exec(location.hash);
      if (magicMatch) {
        // Never on its own: a link anyone can send must not sign this browser in to an account
        // its person did not choose.
        magicLink = decodeURIComponent(magicMatch[1]);
        history.replaceState(null, '', location.pathname);
      }

      const m = await api<AuthMethods>('GET', '/auth/methods', undefined, null);
      methods = m;

      // If already bootstrapped and this tab did not just sign out (e.g. returning from an OIDC
      // redirect back to `/`), silently check whether the browser holds a valid HttpOnly cookie.
      if (m.bootstrapped && !board.signedOut) {
        try {
          const res = await fetch('/api/v1/me', {
            headers: { Accept: 'application/json', ...authHeaders(COOKIE_SESSION) },
          });
          if (res.ok) {
            const me = (await res.json()) as Me;
            await board.adoptCookieSession(me);
            return;
          }
        } catch {
          // No active cookie session; show sign-in form.
        }
      }
    } catch {
      methods = {
        bootstrapped: true,
        password: true,
        magic_link: false,
        oidc: false,
        oidc_provider_name: null,
        setup_secret_required: false,
      };
    } finally {
      checking = false;
    }
  }

  // Opening a new link after a failed one clears old errors and loads its preview cleanly.
  $effect(() => {
    const secret = invitation;
    untrack(() => {
      error = '';
      errorStatus = null;
      invitePassword = '';
      showInvitePw = false;
      preview = null;
      previewError = '';
      previewStatus = null;
      if (secret === null) {
        previewGen++;
        previewLoading = false;
        void loadAuthMethods();
        return;
      }
      checking = false;
      if (secret === '') {
        previewGen++;
        previewLoading = false;
        return;
      }
      void loadPreview(secret);
    });
  });

  async function submitSetup(e: SubmitEvent) {
    e.preventDefault();
    if (busy) return;
    error = '';
    busy = true;
    try {
      const payload: Record<string, unknown> = {
        handle: setupHandle.trim(),
        display_name: setupName.trim(),
        timezone: setupTimezone.trim() || null,
        seed_starter: setupSeedStarter,
      };
      if (setupEmail.trim()) payload.email = setupEmail.trim();
      if (setupPassword) payload.password = setupPassword;
      if (setupSecret.trim()) payload.setup_secret = setupSecret.trim();
      await api('POST', '/bootstrap', payload, null);
      if (location.hash === '#/setup') history.replaceState(null, '', '#/home');
      await board.adoptCookieSession();
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }

  async function submitPasswordLogin(e: SubmitEvent) {
    e.preventDefault();
    if (busy) return;
    error = '';
    busy = true;
    try {
      await api(
        'POST',
        '/auth/login',
        { identifier: identifier.trim(), password, label: 'Browser sign-in' },
        null,
      );
      if (location.hash === '#/home' || location.hash === '#/setup') history.replaceState(null, '', location.pathname);
      await board.adoptCookieSession();
    } catch (err) {
      error = err instanceof Error ? err.message : 'Sign-in failed. Check your credentials.';
    } finally {
      busy = false;
    }
  }

  async function submitMagicLink(e: SubmitEvent) {
    e.preventDefault();
    if (busy) return;
    error = '';
    busy = true;
    try {
      await api('POST', '/auth/magic-link', { email: magicEmail.trim() }, null);
      magicSent = true;
    } catch (err) {
      error = err instanceof Error ? err.message : 'Could not send sign-in link.';
    } finally {
      busy = false;
    }
  }

  async function useMagicLink() {
    if (busy || !magicLink) return;
    error = '';
    busy = true;
    try {
      await api('POST', '/auth/magic-link/verify', { token: magicLink }, null);
      if (location.hash === '#/home' || location.hash === '#/setup') history.replaceState(null, '', location.pathname);
      await board.adoptCookieSession();
    } catch (err) {
      error = err instanceof Error ? err.message : 'Could not sign in with this link.';
      magicLink = null; // single use: fall back to the sign-in form, which shows the reason
    } finally {
      busy = false;
    }
  }

  async function join() {
    if (busy) return;
    busy = true;
    error = '';
    errorStatus = null;
    try {
      const body: Record<string, unknown> = { secret: invitation };
      if (!preview?.self_device && !preview?.has_password && invitePassword) body.password = invitePassword;
      const result = await api<{ section_id?: string | null }>('POST', '/invitations/accept', body, null);
      localStorage.setItem('slate.token', COOKIE_SESSION); // marker only; credential is HttpOnly
      location.hash = result.section_id ? `#/section/${result.section_id}` : '#/home';
      location.reload();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
      errorStatus = e instanceof ApiError ? e.status : 0;
    } finally {
      busy = false;
    }
  }

  function cancelInvite() {
    error = '';
    errorStatus = null;
    previewError = '';
    previewStatus = null;
    oncancel?.();
  }

  function signInErrorMessage(e: unknown): string {
    const status = e instanceof ApiError ? e.status : 0;
    if (status === 401 || status === 403) {
      return 'Slate did not accept that token. Check it and paste it again.';
    }
    if (status === 0) {
      if (typeof navigator !== 'undefined' && navigator.onLine === false) {
        return 'You appear to be offline. Reconnect to the network and try again.';
      }
      return 'Could not reach Slate. Check your connection and try again.';
    }
    if (status >= 500) {
      return `Slate returned a server error (${status}). Wait a moment and try again.`;
    }
    return e instanceof Error && e.message ? e.message : 'Sign-in failed. Try again.';
  }

  async function submitToken(e: SubmitEvent) {
    e.preventDefault();
    tokenError = '';
    busy = true;
    const pastedLink = inviteSecretFrom(token) !== null;
    try {
      await board.signIn(token.trim());
    } catch (e) {
      if (pastedLink) {
        const status = e instanceof ApiError ? e.status : 0;
        tokenError = `${e instanceof Error ? e.message : String(e)} ${invitationRecovery(status)}`;
      } else {
        tokenError = signInErrorMessage(e);
      }
    } finally {
      busy = false;
    }
  }
</script>

<main class="token-screen">
  {#if invitation !== null}
    <div class="token-card" data-testid="invite-card">
      <span class="logo" aria-hidden="true">S</span>
      {#if invitation === ''}
        <h1>Invitation link incomplete</h1>
        {#if board.token}
          <p role="alert" class="token-callout"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in with the invited account.</p>
        {/if}
        <p role="alert" class="error">This invitation link is incomplete. Ask the person who invited you for a fresh link.</p>
        <div class="token-actions">
          <button type="button" class="primary" disabled>Accept invitation & sign in</button>
          <button type="button" class="token-secondary" onclick={cancelInvite}>{board.token ? 'Cancel' : 'Already joined? Sign in'}</button>
        </div>
      {:else if previewLoading}
        <h1>Checking your invitation…</h1>
        {#if board.token}
          <p role="alert" class="token-callout"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in with the invited account.</p>
        {/if}
        <p class="muted">One moment while we check this link.</p>
      {:else if inviteDead}
        <h1>This invitation link can't be used</h1>
        {#if board.token}
          <p role="alert" class="token-callout"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in with the invited account.</p>
        {/if}
        <p role="alert" class="error">{error || previewError || 'This invitation is invalid, expired, or already used.'}</p>
        <div class="token-actions">
          <button type="button" class="primary" onclick={cancelInvite}>Already joined? Sign in</button>
          {#if board.token}
            <button type="button" class="token-secondary" onclick={cancelInvite}>Cancel</button>
          {/if}
        </div>
        <p class="muted small">
          <strong>Adding this device without a password?</strong> On a device where you are already signed in, open <strong>Settings → Account</strong> and choose <strong>Create a link for another device</strong>, then open that link here.
        </p>
        <p class="muted small">{invitationRecovery(errorStatus ?? previewStatus)}</p>
      {:else if previewError}
        <h1>Could not check your invitation</h1>
        {#if board.token}
          <p role="alert" class="token-callout"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in with the invited account.</p>
        {/if}
        <p role="alert" class="error">{previewError}</p>
        <p>{invitationRecovery(previewStatus)}</p>
        <div class="token-actions">
          <button type="button" class="primary" onclick={() => invitation && void loadPreview(invitation)}>Try again</button>
          <button type="button" class="token-secondary" onclick={cancelInvite}>{board.token ? 'Cancel' : 'Already joined? Sign in'}</button>
        </div>
      {:else if preview}
        <h1>
          {#if preview.self_device}
            Sign in on this device
          {:else if preview.inviter_name && preview.section_name}
            {preview.inviter_name} invited you to {preview.section_name}
          {:else if preview.inviter_name}
            {preview.inviter_name} invited you to Slate
          {:else}
            Accept your invitation
          {/if}
        </h1>
        <p class="muted">
          {#if preview.self_device}
            This signs this browser into your account (<strong>@{preview.handle}</strong>) with the same access{#if preview.session_expires_at} until {shortDate(preview.session_expires_at)}{:else if preview.renews} (renews while you use it){/if}.
          {:else if preview.role === 'guest' && preview.level === 'partner' && preview.section_name}
            You're joining <strong>{preview.section_name}</strong> as a <strong>partner</strong> — you can view and edit tasks, comments, files, and chat, and invite guests here, without seeing anything else in this workspace. Your sign-in renews automatically while you use it.
          {:else if preview.role === 'guest' && preview.section_name}
            You'll be able to view and edit tasks, comments, files, and chat in <strong>{preview.section_name}</strong> — nothing else in this workspace. This browser stays signed in for {preview.session_days} days.
          {:else}
            You'll join this workspace as a <strong>{preview.role}</strong>. This browser stays signed in for {preview.session_days} days.
          {/if}
        </p>
        {#if board.token}
          <p role="alert" class="token-callout"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in with the invited account.</p>
        {/if}

        {#if !preview.self_device && !preview.has_password}
          <div class="invite-pw-box">
            <div class="invite-pw-head">
              <label for="invite-pw">Set a password <span class="muted">(recommended, optional)</span></label>
              <span class="invite-handle" data-testid="invite-handle">Sign-in name: <strong>@{preview.handle}</strong></span>
            </div>
            <p class="muted small">
              With a password, you can get in on your phone or another computer by yourself using <strong>@{preview.handle}</strong>. Without one, you'll need a new link for each device.
            </p>
            <input type="text" autocomplete="username" value={preview.handle} readonly hidden />
            <div class="token-input-row">
              <input
                id="invite-pw"
                type={showInvitePw ? 'text' : 'password'}
                autocomplete="new-password"
                minlength="10"
                maxlength="128"
                placeholder="At least 10 characters (optional)"
                bind:value={invitePassword}
              />
              <button
                type="button"
                class="token-toggle"
                aria-label={showInvitePw ? 'Hide password' : 'Show password'}
                onclick={() => (showInvitePw = !showInvitePw)}
              >
                <Icon name={showInvitePw ? 'eyeOff' : 'eye'} size={16} />
              </button>
            </div>
          </div>
        {:else}
          <p class="invite-handle-line" data-testid="invite-handle">
            Your sign-in name: <strong>@{preview.handle}</strong>{#if preview.has_password}{' '}· Your password works on any device.{/if}
          </p>
        {/if}

        {#if error}
          <p role="alert" class="error">{error}</p>
          <p>{invitationRecovery(errorStatus)}</p>
        {/if}
        <div class="token-actions">
          <button
            type="button"
            class="primary"
            disabled={busy || (!preview.self_device && !preview.has_password && invitePassword.length > 0 && invitePassword.length < 10)}
            onclick={join}>{busy ? 'Joining…' : preview.self_device ? 'Sign in on this device' : 'Accept invitation & sign in'}</button
          >
          <button type="button" class="token-secondary" onclick={cancelInvite}>Cancel</button>
        </div>
        <p class="muted small">
          {#if preview.self_device}
            This link works once and expires within an hour. Open it in Safari or Chrome rather than an in-app browser.
          {:else}
            This link works once and expires after 7 days. Open it in Safari or Chrome rather than an in-app browser.
          {/if}
        </p>
      {/if}
    </div>
  {:else if checking}
    <div class="token-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Slate</h1>
      <p class="muted">Checking server status…</p>
    </div>
  {:else if magicLink !== null}
    <div class="token-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Sign in to Slate</h1>
      <p class="muted">This link signs you in to the account it was emailed for. Continue only if you asked for it.</p>
      <div class="token-actions">
        <button type="button" class="primary" disabled={busy} onclick={useMagicLink}>{busy ? 'Signing in…' : 'Sign in'}</button>
        <button type="button" class="token-secondary" onclick={() => (magicLink = null)}>Cancel</button>
      </div>
    </div>
  {:else if methods && !methods.bootstrapped}
    <form class="token-card setup-card" onsubmit={submitSetup} data-testid="setup-wizard">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Set up Slate</h1>
      <p class="muted">Create the workspace owner account to claim this server.</p>

      {#if methods.setup_secret_required}
        <label for="setup-secret">Setup secret</label>
        <input
          id="setup-secret"
          type="password"
          autocomplete="off"
          placeholder="Paste the setup_… secret from server logs"
          bind:value={setupSecret}
          required
        />
      {/if}

      <label for="setup-name">Your name</label>
      <input
        id="setup-name"
        type="text"
        autocomplete="name"
        placeholder="Alex"
        maxlength="100"
        bind:value={setupName}
        required
      />

      <label for="setup-handle">Handle</label>
      <input
        id="setup-handle"
        type="text"
        autocomplete="username"
        pattern="[a-z][a-z0-9_-]{'{1,31}'}"
        placeholder="alex"
        maxlength="32"
        value={setupHandle}
        oninput={(e) => {
          setupHandleTouched = true;
          setupHandle = e.currentTarget.value;
        }}
        required
      />

      <label for="setup-email">Email (optional)</label>
      <input
        id="setup-email"
        type="email"
        autocomplete="email"
        placeholder="alex@example.com"
        maxlength="254"
        bind:value={setupEmail}
      />

      <label for="setup-password">Password (min 10 characters)</label>
      <div class="token-input-row">
        <input
          id="setup-password"
          type={setupShowPw ? 'text' : 'password'}
          autocomplete="new-password"
          minlength="10"
          maxlength="128"
          placeholder="At least 10 characters"
          bind:value={setupPassword}
          required
        />
        <button
          type="button"
          class="token-toggle"
          aria-label={setupShowPw ? 'Hide password' : 'Show password'}
          onclick={() => (setupShowPw = !setupShowPw)}
        >
          <Icon name={setupShowPw ? 'eyeOff' : 'eye'} size={16} />
        </button>
      </div>

      <label for="setup-tz">Workspace timezone</label>
      <input
        id="setup-tz"
        type="text"
        list="setup-tz-list"
        maxlength="64"
        bind:value={setupTimezone}
        placeholder="UTC"
      />
      <datalist id="setup-tz-list">
        {#each setupZones as z (z)}
          <option value={z}></option>
        {/each}
      </datalist>

      <label class="setup-check">
        <input type="checkbox" bind:checked={setupSeedStarter} />
        <span>Create starter workspace (1 list and 3 sample onboarding cards)</span>
      </label>

      {#if error}<p role="alert" class="error">{error}</p>{/if}

      <button class="primary" type="submit" disabled={busy || !setupName.trim() || !setupHandle.trim() || setupPassword.length < 10}>
        {busy ? 'Creating workspace…' : 'Create owner account'}
      </button>
    </form>
  {:else}
    <div class="token-card" data-testid="signin-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Sign in to Slate</h1>

      {#if methods?.oidc}
        <a class="primary oidc-btn" href="/api/v1/auth/oidc/start?redirect=true">
          Sign in with {methods.oidc_provider_name || 'SSO'}
        </a>
        <div class="auth-divider"><span>or</span></div>
      {/if}

      {#if magicMode}
        {#if magicSent}
          <p role="status" class="token-callout">If an account matches <strong>{magicEmail}</strong>, a 15-minute sign-in link has been emailed.</p>
          <button type="button" class="token-secondary" onclick={() => { magicMode = false; magicSent = false; error = ''; }}>Back to password sign-in</button>
        {:else}
          <form class="auth-form" onsubmit={submitMagicLink}>
            <label for="magic-email">Email address</label>
            <input
              id="magic-email"
              type="email"
              autocomplete="email"
              placeholder="alex@example.com"
              bind:value={magicEmail}
              required
            />
            {#if error}<p role="alert" class="error">{error}</p>{/if}
            <button class="primary" type="submit" disabled={busy || !magicEmail.trim()}>
              {busy ? 'Sending…' : 'Email me a sign-in link'}
            </button>
            <button type="button" class="token-secondary" onclick={() => { magicMode = false; error = ''; }}>
              Use password instead
            </button>
          </form>
        {/if}
      {:else}
        <form class="auth-form" onsubmit={submitPasswordLogin}>
          <label for="login-ident">Email or handle</label>
          <input
            id="login-ident"
            type="text"
            autocomplete="username"
            placeholder="alex or alex@example.com"
            bind:value={identifier}
            required
          />
          <label for="login-password">Password</label>
          <div class="token-input-row">
            <input
              id="login-password"
              type={showPassword ? 'text' : 'password'}
              autocomplete="current-password"
              bind:value={password}
              required
            />
            <button
              type="button"
              class="token-toggle"
              aria-label={showPassword ? 'Hide password' : 'Show password'}
              onclick={() => (showPassword = !showPassword)}
            >
              <Icon name={showPassword ? 'eyeOff' : 'eye'} size={16} />
            </button>
          </div>
          {#if error}<p role="alert" class="error">{error}</p>{/if}
          <button class="primary" type="submit" disabled={busy || !identifier.trim() || !password}>
            {busy ? 'Signing in…' : 'Sign in'}
          </button>
          {#if methods?.magic_link}
            <button type="button" class="token-secondary" onclick={() => { magicMode = true; error = ''; }}>
              Email me a sign-in link
            </button>
          {/if}
        </form>
      {/if}

      <details class="token-guest-help">
        <summary><Icon name="chevronRight" size={14} /> Developer / API token or invitation link</summary>
        <form class="auth-form token-fallback" onsubmit={submitToken}>
          <label for="token">API token or invitation link</label>
          <div class="token-input-row">
            <input
              id="token"
              type={showToken ? 'text' : 'password'}
              autocomplete="off"
              spellcheck="false"
              placeholder="slate_… or an invitation link"
              aria-invalid={tokenError ? 'true' : undefined}
              aria-describedby={tokenError ? 'token-error' : undefined}
              bind:value={token}
              required
            />
            <button
              type="button"
              class="token-toggle"
              aria-label={showToken ? 'Hide token' : 'Show token'}
              aria-pressed={showToken}
              onclick={() => (showToken = !showToken)}
            >
              <Icon name={showToken ? 'eyeOff' : 'eye'} size={16} />
            </button>
          </div>
          {#if tokenError}<p id="token-error" role="alert" class="error">{tokenError}</p>{/if}
          <button class="secondary" type="submit" disabled={busy || !token.trim()}>
            {busy ? 'Checking…' : 'Sign in with token'}
          </button>
        </form>
      </details>
    </div>
  {/if}
</main>

<style>
  .auth-form {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .token-fallback {
    margin-top: 10px;
  }
  .oidc-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    text-decoration: none;
    padding: 9px 14px;
    border-radius: 6px;
    font-weight: 500;
  }
  .auth-divider {
    display: flex;
    align-items: center;
    gap: 10px;
    color: var(--muted);
    font-size: 12px;
    margin: 4px 0;
  }
  .auth-divider::before,
  .auth-divider::after {
    content: '';
    flex: 1;
    height: 1px;
    background: var(--line);
  }
  .setup-check {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
    cursor: pointer;
  }
  .setup-check input {
    width: auto;
  }
  .invite-pw-box {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 12px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--bg);
  }
  .invite-pw-box p {
    margin: 0;
  }
  .invite-pw-head {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: baseline;
    gap: 6px 12px;
  }
  .invite-handle {
    font-size: 12.5px;
    color: var(--text);
  }
  .invite-handle-line {
    margin: 0;
    font-size: 13.5px;
  }
</style>
