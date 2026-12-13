<script lang="ts">
  // Lightweight modal to create a new agent account and grant its initial list access.
  // Once created, the user lands directly on that agent's Overview & Setup checklist.
  import { onMount } from 'svelte';
  import { post, put } from '../../lib/api';
  import { handleFrom, HANDLE_RE } from '../../lib/agentkit';
  import { canManageConnections } from '../../lib/connections';
  import { trapFocus } from '../../lib/focustrap';
  import { listLevel } from '../../lib/permissions';
  import { board } from '../../lib/store.svelte';
  import type { Account } from '../../lib/types';
  import Icon from '../Icon.svelte';

  let {
    onclose,
    oncreated,
  }: {
    onclose: () => void;
    oncreated: (account: Account, listIds: string[]) => void;
  } = $props();

  let dialog: HTMLDivElement;
  let name = $state('');
  let handle = $state('');
  let handleEdited = $state(false);
  let role = $state<'guest' | 'member'>('guest');
  let selectedLists = $state<string[]>([]);
  let busy = $state(false);
  let error = $state<string | null>(null);

  const editableLists = $derived(
    board.sections.flatMap((sec) =>
      board
        .listsOf(sec.id)
        .filter((l) => listLevel(board.me?.access, l.id) === 'edit')
        .map((l) => ({ id: l.id, name: `${sec.name} › ${l.name}` })),
    ),
  );

  const suggested = $derived(handleEdited ? handle : handleFrom(name));
  const handleOk = $derived(HANDLE_RE.test(suggested));
  const canSubmit = $derived(
    !busy &&
      canManageConnections(board.me) &&
      name.trim() !== '' &&
      handleOk &&
      (role === 'member' || selectedLists.length > 0),
  );

  onMount(() => {
    dialog.querySelector<HTMLInputElement>('input')?.focus();
  });

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    busy = true;
    error = null;
    try {
      const account = await post<Account>('/accounts', {
        handle: suggested,
        display_name: name.trim(),
        kind: 'agent',
        role,
        wake: 'manual',
      });
      board.accounts[account.id] = account;
      if (role === 'guest') {
        for (const id of selectedLists) {
          await put('/shares', {
            account_id: account.id,
            scope_kind: 'list',
            scope_id: id,
            level: 'edit',
          });
        }
      }
      oncreated(account, role === 'guest' ? [...selectedLists] : editableLists.map((l) => l.id));
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }
</script>

<button class="drawer-scrim" aria-label="Close" tabindex="-1" onclick={onclose}></button>
<div
  bind:this={dialog}
  class="settings add-agent-modal"
  role="dialog"
  aria-label="Add my agent"
  aria-modal="true"
  use:trapFocus={{ onescape: onclose }}
>
  <div class="drawer-top">
    <h2 tabindex="-1">Add my agent</h2>
    <button class="icon" aria-label="Close" onclick={onclose}><Icon name="x" size={16} /></button>
  </div>

  {#if !canManageConnections(board.me)}
    <p role="status">An account manager must add agents. Your access does not allow this.</p>
  {:else}
    <form class="aa-form" aria-label="New agent" onsubmit={submit}>
      <p class="muted intro">
        Create an agent account first, then finish connecting your computer or creating an access token in its setup workspace.
      </p>

      <label class="field">
        <span>Name</span>
        <!-- svelte-ignore a11y_autofocus -->
        <input bind:value={name} placeholder="Codex Runner" maxlength="100" autofocus disabled={busy} />
      </label>

      <label class="field">
        <span>Handle <small class="muted">used for assigning and @mentions</small></span>
        <input
          value={suggested}
          oninput={(e) => {
            handle = e.currentTarget.value;
            handleEdited = true;
          }}
          placeholder="codex"
          maxlength="32"
          disabled={busy}
          aria-invalid={suggested !== '' && !handleOk}
        />
        {#if suggested !== '' && !handleOk}
          <small class="bad">2–32 characters: a lowercase letter, then letters, digits, - or _.</small>
        {/if}
      </label>

      <fieldset class="scopes" disabled={busy}>
        <legend>What it can reach</legend>
        <label class="field">
          <span>Access level</span>
          <select aria-label="Agent access level" bind:value={role}>
            <option value="guest">Selected lists only (recommended)</option>
            <option value="member">All non-private lists</option>
          </select>
        </label>

        {#if role === 'guest'}
          <p class="muted small">Choose the lists this agent can work on.</p>
          <div class="reach-lists" role="group" aria-label="Selected lists">
            {#each editableLists as l (l.id)}
              <label class="reach-list">
                <input type="checkbox" bind:group={selectedLists} value={l.id} />
                <span>{l.name}</span>
              </label>
            {/each}
          </div>
          {#if !editableLists.length}
            <p class="muted small">No editable lists available. Create a list or ask for edit access first.</p>
          {/if}
        {/if}
      </fieldset>

      {#if error}<p class="bad" role="alert">{error}</p>{/if}

      <div class="inline end">
        <button type="button" class="secondary" onclick={onclose} disabled={busy}>Cancel</button>
        <button class="primary" disabled={!canSubmit}>{busy ? 'Creating…' : 'Create agent'}</button>
      </div>
    </form>
  {/if}
</div>

<style>
  .add-agent-modal {
    width: min(520px, calc(100vw - 16px));
    overscroll-behavior: contain;
  }
  .aa-form {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .intro {
    margin: 0;
    font-size: var(--fs-sm);
  }
  .scopes {
    border: 0;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .scopes legend {
    font-size: 13px;
    font-weight: 600;
    margin-bottom: 4px;
  }
  .reach-lists {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
    gap: 4px 12px;
    max-height: 160px;
    overflow-y: auto;
    padding: 8px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
  }
  .reach-list {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: var(--fs-sm);
    min-width: 0;
  }
  .reach-list span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .bad {
    color: var(--danger-ink);
    margin: 0;
  }
  .small {
    font-size: var(--fs-sm);
    margin: 0;
  }
  .end {
    justify-content: flex-end;
  }
  .secondary {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    background: var(--panel);
    color: var(--text);
    font: inherit;
    cursor: pointer;
    white-space: nowrap;
  }
  .secondary:hover {
    background: var(--card-hover);
  }
</style>
