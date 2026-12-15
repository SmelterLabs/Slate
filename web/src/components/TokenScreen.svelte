<script lang="ts">
  import { board } from '../lib/store.svelte';
  import { api, ApiError } from '../lib/api';
  import { handleFrom, HANDLE_RE } from '../lib/agentkit';
  import { COOKIE_SESSION, invitationRecovery, inviteSecretFrom } from '../lib/collaboration';
  import Icon from './Icon.svelte';

  let { invitation = null }: { invitation?: string | null } = $props();

  type ScreenMode = 'checking' | 'setup' | 'backup' | 'signin';
  type BootstrapResponse = {
    account: { id: string; handle: string; display_name: string };
    token_id: string;
    scopes: string[];
    token: string;
  };

  let mode = $state<ScreenMode>('checking');
  let bootstrapped = $state<boolean | null>(null);

  // Sign-in form state
  let token = $state('');
  let showToken = $state(false);

  // First-run setup form state
  let ownerName = $state('');
  let ownerHandle = $state('');
  let ownerHandleEdited = $state(false);
  const suggestedHandle = $derived(ownerHandleEdited ? ownerHandle : handleFrom(ownerName));
  const ownerHandleValid = $derived(HANDLE_RE.test(suggestedHandle));

  // One-time admin token backup state
  let createdToken = $state('');
  let tokenCopied = $state(false);

  let error = $state('');
  let errorStatus = $state<number | null>(null);
  let busy = $state(false);

  const pastedInvite = $derived(inviteSecretFrom(token) !== null);

  $effect(() => {
    if (invitation !== null || board.token) return;
    let cancelled = false;
    mode = 'checking';
    api<{ bootstrapped: boolean }>('GET', '/bootstrap/status', undefined, null)
      .then((res) => {
        if (cancelled) return;
        bootstrapped = res.bootstrapped;
        mode = res.bootstrapped ? 'signin' : 'setup';
      })
      .catch(() => {
        if (cancelled) return;
        // Fall back safely to the standard sign-in view so returning users are never blocked.
        bootstrapped = true;
        mode = 'signin';
      });
    return () => {
      cancelled = true;
    };
  });

  async function join() {
    if (busy) return;
    busy = true;
    error = '';
    errorStatus = null;
    try {
      const result = await api<{ section_id: string }>('POST', '/invitations/accept', { secret: invitation }, null);
      localStorage.setItem('slate.token', COOKIE_SESSION); // marker only; credential is HttpOnly
      location.hash = `#/section/${result.section_id}`;
      location.reload();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
      errorStatus = e instanceof ApiError ? e.status : 0;
    } finally {
      busy = false;
    }
  }

  async function submitBootstrap(e: SubmitEvent) {
    e.preventDefault();
    if (busy || !ownerName.trim() || !ownerHandleValid) return;
    error = '';
    busy = true;
    try {
      const result = await api<BootstrapResponse>(
        'POST',
        '/bootstrap',
        { handle: suggestedHandle, display_name: ownerName.trim() },
        null,
      );
      createdToken = result.token;
      tokenCopied = false;
      bootstrapped = true;
      mode = 'backup';
    } catch (e) {
      if (e instanceof ApiError && e.status === 410) {
        bootstrapped = true;
        mode = 'signin';
        error = 'This workspace is already claimed. Sign in with an existing token or invitation link.';
      } else {
        error = e instanceof Error ? e.message : String(e);
      }
    } finally {
      busy = false;
    }
  }

  async function copyAdminToken() {
    error = '';
    try {
      await navigator.clipboard.writeText(createdToken);
      tokenCopied = true;
    } catch {
      error = 'Clipboard unavailable. Select and copy the token above.';
    }
  }

  async function enterWorkspace() {
    if (busy || !createdToken) return;
    busy = true;
    error = '';
    try {
      await board.signIn(createdToken);
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    } finally {
      busy = false;
    }
  }

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    error = '';
    busy = true;
    const pastedLink = inviteSecretFrom(token) !== null;
    try {
      await board.signIn(token.trim());
    } catch (e) {
      // A pasted invitation link fails for the invitation's reasons (used, expired, cancelled),
      // not because the token is wrong.
      if (pastedLink) {
        const status = e instanceof ApiError ? e.status : 0;
        error = `${e instanceof Error ? e.message : String(e)} ${invitationRecovery(status)}`;
      } else error = 'Slate did not accept that token. Check it and paste it again.';
    } finally {
      busy = false;
    }
  }
</script>

<div class="token-screen">
  {#if invitation !== null}
    <div class="token-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Join your project</h1>
      <p>Your invitation gives you guest access to edit one private project section: its work, ideas, docs and discussion.</p>
      {#if board.token}<p role="alert"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in as the invited guest. Choose Cancel to stay signed in.</p>{/if}
      {#if invitation === ''}<p role="alert">This invitation link is incomplete. Ask the person who invited you for a fresh invitation link.</p>{/if}
      {#if error}
        <p role="alert" class="error">{error}</p>
        <p>{invitationRecovery(errorStatus)}</p>
      {/if}
      <button class="primary" disabled={busy || !invitation} onclick={join}>{busy ? 'Joining…' : 'Accept invitation & sign in'}</button>
      <a class="token-cancel" href="#/home" onclick={() => location.reload()}>Cancel</a>
      <details class="token-details">
        <summary>Invitation &amp; browser details</summary>
        <p class="muted small">Only accept a link from someone you trust. This signs this browser in for 30 days. It does not verify an email address.</p>
        <p class="muted small">Invitation links are single-use and expire after seven days. Open this one in Safari or Chrome, not inside a messaging app; each device (phone, laptop, installed app) needs its own link.</p>
      </details>
    </div>
  {:else if mode === 'checking'}
    <div class="token-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Slate</h1>
      <p class="muted">Checking workspace…</p>
    </div>
  {:else if mode === 'setup'}
    <form class="token-card" onsubmit={submitBootstrap}>
      <span class="logo" aria-hidden="true">S</span>
      <h1>Set up your Slate workspace</h1>
      <p class="muted">Create the owner account to claim this workspace and generate your admin token.</p>
      <div class="token-field">
        <label for="owner-name">Your name</label>
        <input
          id="owner-name"
          type="text"
          autocomplete="name"
          maxlength="100"
          placeholder="Alex"
          bind:value={ownerName}
          required
        />
      </div>
      <div class="token-field">
        <label for="owner-handle">Handle</label>
        <input
          id="owner-handle"
          type="text"
          autocomplete="username"
          maxlength="32"
          pattern="[a-z][a-z0-9_-]+"
          placeholder="alex"
          aria-describedby="owner-handle-hint"
          value={suggestedHandle}
          oninput={(e) => {
            ownerHandle = e.currentTarget.value;
            ownerHandleEdited = true;
          }}
          required
        />
        <p id="owner-handle-hint" class="muted small field-hint">
          Auto-filled from your name. Lowercase letters, numbers, hyphens, or underscores.
        </p>
      </div>
      {#if error}<p role="alert" class="error">{error}</p>{/if}
      <button class="primary" type="submit" disabled={busy || !ownerName.trim() || !ownerHandleValid}>
        {busy ? 'Creating workspace…' : 'Create workspace'}
      </button>
      <p class="muted small token-footer">
        Already have a token or invitation?
        <button
          type="button"
          class="token-link"
          onclick={() => {
            error = '';
            mode = 'signin';
          }}
        >Sign in</button>
      </p>
    </form>
  {:else if mode === 'backup'}
    <div class="token-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Save your admin token</h1>
      <p class="muted">Your workspace is ready. Copy this token and store it somewhere safe — it is shown only once.</p>
      <div class="token-field">
        <label for="admin-token-backup">Admin token</label>
        <div class="token-backup-row">
          <input
            id="admin-token-backup"
            type="text"
            readonly
            value={createdToken}
            onclick={(e) => e.currentTarget.select()}
          />
          <button type="button" class="chip-btn token-copy" onclick={copyAdminToken}>
            <Icon name={tokenCopied ? 'check' : 'copy'} size={14} />
            {tokenCopied ? 'Copied' : 'Copy'}
          </button>
        </div>
      </div>
      {#if error}<p role="alert" class="error">{error}</p>{/if}
      <button class="primary" type="button" disabled={busy} onclick={enterWorkspace}>
        {busy ? 'Entering…' : 'Continue to workspace'}
      </button>
    </div>
  {:else}
    <form class="token-card" onsubmit={submit}>
      <span class="logo" aria-hidden="true">S</span>
      <h1>Slate</h1>
      <p class="muted">Paste your Slate token to sign in. This browser remembers it until you sign out.</p>
      <div class="token-field">
        <label for="token">Token</label>
        <div class="token-input-wrap">
          <input
            id="token"
            type={showToken ? 'text' : 'password'}
            autocomplete="off"
            placeholder="slate_… or an invitation link"
            bind:value={token}
            required
          />
          <button
            type="button"
            class="token-toggle"
            aria-label={showToken ? 'Hide value' : 'Show value'}
            aria-pressed={showToken}
            onclick={() => (showToken = !showToken)}
          >
            <Icon name={showToken ? 'eyeOff' : 'eye'} size={16} />
          </button>
        </div>
        {#if pastedInvite}
          <p class="muted small invite-detected">Invitation link detected — Sign in will accept it and sign you in as a guest.</p>
        {/if}
      </div>
      {#if error}<p role="alert" class="error">{error}</p>{/if}
      <button class="primary" type="submit" disabled={busy || !token.trim()}>
        {busy ? 'Checking…' : 'Sign in'}
      </button>
      <p class="muted small token-footer">
        Project guest? Open your invitation link or paste it above.
        {#if bootstrapped === false}
          <button
            type="button"
            class="token-link"
            onclick={() => {
              error = '';
              mode = 'setup';
            }}
          >Set up workspace</button>
        {/if}
      </p>
    </form>
  {/if}
</div>

<style>
  .token-field {
    display: grid;
    gap: 6px;
  }
  .token-field label {
    font-size: 0.875rem;
    font-weight: 500;
  }
  .field-hint {
    margin: 0;
  }
  .token-input-wrap {
    position: relative;
    display: flex;
    align-items: center;
  }
  .token-input-wrap input {
    width: 100%;
    padding-right: 40px;
    box-sizing: border-box;
  }
  .token-toggle {
    position: absolute;
    right: 6px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    padding: 0;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .token-toggle:hover {
    color: var(--text);
    background: var(--card-hover);
  }
  .token-backup-row {
    display: flex;
    gap: 8px;
    align-items: stretch;
  }
  .token-backup-row input {
    flex: 1;
    min-width: 0;
    font-family: var(--mono);
    font-size: 0.82rem;
  }
  .token-copy {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    white-space: nowrap;
  }
  .invite-detected {
    margin: 0;
    color: var(--accent);
  }
  .token-footer {
    margin: 4px 0 0;
    text-align: center;
  }
  .token-link {
    border: 0;
    padding: 0;
    margin-left: 4px;
    background: transparent;
    color: var(--text);
    font: inherit;
    font-weight: 500;
    cursor: pointer;
    text-decoration: underline;
    text-underline-offset: 2px;
  }
  .token-link:hover {
    color: var(--accent);
  }
  .token-cancel {
    text-align: center;
    font-size: 0.875rem;
  }
  .token-details {
    margin-top: 4px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
  }
  .token-details summary {
    cursor: pointer;
    font-size: 0.82rem;
    color: var(--muted);
    user-select: none;
  }
  .token-details summary:hover {
    color: var(--text);
  }
  .token-details p {
    margin: 8px 0 0;
  }
</style>
