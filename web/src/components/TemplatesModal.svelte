<script lang="ts">
  // Templates dialog: save the current list as a template, or create a new task/list from a saved template.
  import { onMount } from 'svelte';
  import { api, get, post } from '../lib/api';
  import { board } from '../lib/store.svelte';
  import type { Template } from '../lib/types';

  let {
    listId,
    sectionId,
    listName,
    onclose,
  }: { listId: string; sectionId: string; listName: string; onclose: () => void } = $props();

  let templates = $state<Template[]>([]);
  let loading = $state(true);
  let busy = $state(false);
  let saveName = $state('');
  let saveShared = $state(false);
  let includeTasks = $state(true);
  let error = $state('');

  const isGuest = $derived(board.me?.account.role === 'guest');

  $effect(() => {
    saveName = `${listName} template`;
  });

  async function load() {
    loading = true;
    error = '';
    try {
      templates = await get<Template[]>('/templates');
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    } finally {
      loading = false;
    }
  }

  onMount(() => {
    void load();
  });

  async function saveCurrentList(e: SubmitEvent) {
    e.preventDefault();
    if (busy || !saveName.trim()) return;
    busy = true;
    error = '';
    try {
      await post<Template>(`/templates/from-list/${listId}`, {
        name: saveName.trim(),
        shared: !isGuest && saveShared,
        include_tasks: includeTasks,
      });
      board.flash(`Saved "${saveName.trim()}" template`);
      await load();
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }

  async function applyTemplate(tpl: Template) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      const payload = tpl.kind === 'task' ? { list_id: listId } : { section_id: sectionId };
      const res = await post<{ kind: string; list_id: string; item_id?: string | null }>(
        `/templates/${tpl.id}/apply`,
        payload,
      );
      board.flash(tpl.kind === 'task' ? `Created task from "${tpl.name}"` : `Created list from "${tpl.name}"`);
      if (res.kind === 'list' && res.list_id) {
        location.hash = `#/list/${res.list_id}`;
      }
      onclose();
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }

  async function removeTemplate(tpl: Template) {
    if (busy) return;
    busy = true;
    error = '';
    try {
      await api('DELETE', `/templates/${tpl.id}`);
      board.flash(`Deleted template "${tpl.name}"`);
      await load();
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }
</script>

<div class="tpl-backdrop" role="presentation" onclick={(e) => e.target === e.currentTarget && onclose()}>
  <div class="tpl-dialog" role="dialog" aria-modal="true" aria-label="Templates" data-testid="templates-modal">
    <header class="tpl-head">
      <h2>Templates</h2>
      <button type="button" class="icon" aria-label="Close" onclick={onclose}>×</button>
    </header>

    <form class="tpl-save" onsubmit={saveCurrentList}>
      <h3>Save "{listName}" as a list template</h3>
      <div class="tpl-row">
        <input aria-label="Template name" bind:value={saveName} maxlength="100" required />
        <button class="primary" type="submit" disabled={busy || !saveName.trim()}>Save list template</button>
      </div>
      <div class="tpl-checks">
        <label><input type="checkbox" bind:checked={includeTasks} /> Include active tasks</label>
        {#if !isGuest}
          <label><input type="checkbox" bind:checked={saveShared} /> Share with workspace members</label>
        {/if}
      </div>
    </form>

    {#if error}<p role="alert" class="error">{error}</p>{/if}

    <div class="tpl-list">
      <h3>New from template</h3>
      {#if loading}
        <p class="muted small">Loading templates…</p>
      {:else if templates.length === 0}
        <p class="muted small">No templates saved yet. Save this list above or use "Save as template" in any task menu.</p>
      {:else}
        {#each templates as tpl (tpl.id)}
          <div class="tpl-item">
            <div>
              <strong>{tpl.name}</strong>
              <span class="pill">{tpl.kind}</span>
              {#if tpl.shared}<span class="pill">shared</span>{/if}
            </div>
            <div class="tpl-actions">
              <button type="button" class="secondary small" disabled={busy} onclick={() => applyTemplate(tpl)}>
                {tpl.kind === 'task' ? 'New task' : 'New list'}
              </button>
              <button type="button" class="link small danger" disabled={busy} onclick={() => removeTemplate(tpl)}>
                Delete
              </button>
            </div>
          </div>
        {/each}
      {/if}
    </div>
  </div>
</div>

<style>
  .tpl-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.45);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 60;
    padding: 16px;
  }
  .tpl-dialog {
    background: var(--raised);
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 10px;
    width: min(560px, 100%);
    max-height: 85vh;
    overflow: auto;
    padding: 18px 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .tpl-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .tpl-head h2,
  h3 {
    margin: 0;
  }
  h3 {
    font-size: 13px;
    color: var(--muted);
    margin-bottom: 8px;
  }
  .tpl-save {
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .tpl-row {
    display: flex;
    gap: 8px;
  }
  .tpl-row input {
    flex: 1;
  }
  .tpl-checks {
    display: flex;
    flex-wrap: wrap;
    gap: 14px;
    font-size: 12px;
  }
  .tpl-checks label {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .tpl-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .tpl-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: 6px;
  }
  .tpl-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .pill {
    display: inline-block;
    margin-left: 6px;
    padding: 1px 6px;
    font-size: 11px;
    border-radius: 99px;
    background: var(--line);
    text-transform: capitalize;
  }
  .danger {
    color: var(--danger-ink);
  }
</style>
