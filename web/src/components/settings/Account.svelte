<script lang="ts">
  // Settings → Account: who is signed in on this device, and the way out.
  import { board } from '../../lib/store.svelte';
  import { COOKIE_SESSION } from '../../lib/collaboration';
  import { shortDate } from '../../lib/format';
  import Icon from '../Icon.svelte';

  const me = $derived(board.me);
</script>

<section class="work-page account" aria-label="Account">
  <header class="work-head">
    <div>
      <h1>Account</h1>
      <p class="muted">Who is signed in on this device.</p>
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
      {#if me.timezone}
        <dt>Workspace time</dt>
        <dd>{me.timezone}</dd>
      {/if}
      {#if board.token === COOKIE_SESSION && me.session_expires_at}
        <dt>Access ends</dt>
        <dd>
          {shortDate(me.session_expires_at)}
          <span class="muted small">Ask the person who invited you for a new link before then, or they can extend it.</span>
        </dd>
      {/if}
    </dl>
  {/if}

  <div>
    <button class="secondary sign-out" onclick={() => board.logout()}><Icon name="logout" size={15} /> Sign out</button>
    <p class="muted small">Signing out forgets your sign-in on this device only.</p>
  </div>
</section>

<style>
  .account {
    display: flex;
    flex-direction: column;
    gap: 20px;
    max-width: 640px;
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
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .role {
    text-transform: capitalize;
  }
  .sign-out {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .account p {
    margin: 6px 0 0;
  }
</style>
