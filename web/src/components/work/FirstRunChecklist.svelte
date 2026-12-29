<script lang="ts">
  // Dismissible first-run onboarding checklist shown on fresh workspaces.
  import { board } from '../../lib/store.svelte';
  import { withStorage } from '../../lib/storage';

  const DISMISS_KEY = 'slate.onboarding.dismissed';
  let dismissed = $state(withStorage((s) => s.getItem(DISMISS_KEY) === '1') ?? false);

  const totalItems = $derived(board.plainItems.length);
  const accountList = $derived(Object.values(board.accounts));
  const hasRealTask = $derived(
    board.plainItems.some(
      (i) =>
        i.title !== 'Welcome to Slate' &&
        i.title !== 'Add your first real task' &&
        i.title !== 'Connect an agent or invite a teammate',
    ),
  );
  const hasTeammate = $derived(accountList.filter((a) => a.kind === 'person').length > 1);
  const hasAgent = $derived(accountList.some((a) => a.kind === 'agent'));
  const allDone = $derived(hasRealTask && hasTeammate && hasAgent);
  const visible = $derived(!board.partial && !dismissed && !allDone && board.me?.account.role !== 'guest' && totalItems <= 12);

  function dismiss() {
    dismissed = true;
    withStorage((s) => s.setItem(DISMISS_KEY, '1'));
  }
</script>

{#if visible}
  <section class="onboarding-card" aria-label="Getting started checklist" data-testid="first-run-checklist">
    <div class="onboarding-head">
      <div>
        <h2>Get started with Slate</h2>
        <p class="muted small">Three quick steps to set up your workspace.</p>
      </div>
      <button type="button" class="link small" onclick={dismiss}>Dismiss</button>
    </div>
    <ul class="onboarding-steps">
      <li class:done={hasRealTask}>
        <span class="check" aria-hidden="true">{hasRealTask ? '✓' : '1'}</span>
        <a href="#/everything">Add your first task</a>
      </li>
      <li class:done={hasTeammate}>
        <span class="check" aria-hidden="true">{hasTeammate ? '✓' : '2'}</span>
        <a href="#/members">Invite a teammate</a>
      </li>
      <li class:done={hasAgent}>
        <span class="check" aria-hidden="true">{hasAgent ? '✓' : '3'}</span>
        <a href="#/agents">Connect an agent</a>
      </li>
    </ul>
  </section>
{/if}

<style>
  .onboarding-card {
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 14px 16px;
    background: var(--panel);
    margin-bottom: 16px;
  }
  .onboarding-head {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
    margin-bottom: 10px;
  }
  .onboarding-head h2 {
    margin: 0;
    font-size: 14px;
  }
  .onboarding-head p {
    margin: 2px 0 0;
  }
  .onboarding-steps {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 10px 20px;
  }
  .onboarding-steps li {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
  }
  .onboarding-steps li.done a {
    text-decoration: line-through;
    color: var(--muted);
  }
  .check {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 20px;
    height: 20px;
    border-radius: 99px;
    font-size: 11px;
    font-weight: 600;
    border: 1px solid var(--line);
    color: var(--muted);
  }
  .onboarding-steps li.done .check {
    background: var(--accent-fill);
    border-color: var(--accent-fill);
    color: var(--on-accent-fill);
  }
</style>
