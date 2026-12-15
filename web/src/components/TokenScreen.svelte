<script lang="ts">
  import { board } from '../lib/store.svelte';

  import { api, ApiError } from '../lib/api';
  import { COOKIE_SESSION, invitationRecovery, inviteSecretFrom } from '../lib/collaboration';
  import Icon from './Icon.svelte';

  let { invitation = null, oncancel }: { invitation?: string | null; oncancel?: () => void } = $props();
  let token = $state('');
  let showToken = $state(false);
  let error = $state('');
  let errorStatus = $state<number | null>(null);
  let busy = $state(false);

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

  function cancelInvite() {
    error = '';
    errorStatus = null;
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
      } else {
        error = signInErrorMessage(e);
      }
    } finally {
      busy = false;
    }
  }
</script>

<main class="token-screen">
  {#if invitation !== null}
    <div class="token-card">
      <span class="logo" aria-hidden="true">S</span>
      <h1>Join your project</h1>
      <p>Your invitation gives you guest access to edit one private project section: its work, ideas, docs and discussion.</p>
      {#if board.token}
        <p role="alert" class="token-callout"><strong>You are already signed in on this browser.</strong> Accepting signs that account out here and signs you in as the invited guest. Choose Cancel to stay signed in.</p>
      {/if}
      {#if invitation === ''}
        <p role="alert" class="error">This invitation link is incomplete. Ask the person who invited you for a fresh invitation link.</p>
      {/if}
      {#if error}
        <p role="alert" class="error">{error}</p>
        <p>{invitationRecovery(errorStatus)}</p>
      {/if}
      <div class="token-actions">
        <button type="button" class="primary" disabled={busy || !invitation} onclick={join}>{busy ? 'Joining…' : 'Accept invitation & sign in'}</button>
        <button type="button" class="token-secondary" onclick={cancelInvite}>Cancel</button>
      </div>
      <p class="muted small">Only accept a link from someone you trust. This signs this browser in for 30 days. It does not verify an email address.</p>
      <p class="muted small">Invitation links are single-use and expire after seven days. Open this one in Safari or Chrome, not inside a messaging app; each device (phone, laptop, installed app) needs its own link.</p>
    </div>
  {:else}
    <form class="token-card" onsubmit={submit}>
      <span class="logo" aria-hidden="true">S</span>
      <h1>Slate</h1>
      <p class="muted">Paste your Slate token once. This browser keeps it until you sign out.</p>
      <label for="token">Token</label>
      <div class="token-input-row">
        <input
          id="token"
          type={showToken ? 'text' : 'password'}
          autocomplete="off"
          spellcheck="false"
          placeholder="slate_… or an invitation link"
          aria-invalid={error ? 'true' : undefined}
          aria-describedby={error ? 'token-error' : undefined}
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
      {#if error}<p id="token-error" role="alert" class="error">{error}</p>{/if}
      <button class="primary" type="submit" disabled={busy || !token.trim()}>
        {busy ? 'Checking…' : 'Sign in'}
      </button>
      <details class="token-guest-help">
        <summary><Icon name="chevronRight" size={14} /> Signing in as a project guest?</summary>
        <p class="muted small">Project guest? Open the invitation from your project owner, or paste the whole invitation link here (the installed app has no address bar). If signed out or expired, ask them for a fresh link.</p>
      </details>
    </form>
  {/if}
</main>
