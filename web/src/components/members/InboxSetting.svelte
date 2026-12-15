<script lang="ts">
  // Workspace default filing list (GET/PUT /settings/inbox), shown on the Members page for admins.
  import { onDestroy } from 'svelte';
  import { ApiError, get, put } from '../../lib/api';
  import { saveControl } from '../../lib/control';
  import { formatLoadError, type LoadErrorInfo } from '../../lib/loadstate';
  import { board } from '../../lib/store.svelte';
  import LoadError from '../LoadError.svelte';

  let inboxId = $state<string | null>(null);
  let loaded = $state(false);
  let loading = $state(true);
  let loadError = $state<LoadErrorInfo | null>(null);
  let busy = $state(false);

  const choices = $derived(
    board.sections
      .map((s) => ({
        section: s,
        lists: board.listsOf(s.id).filter((l) => !l.reference && board.levelOn(l.id) === 'edit'),
      }))
      .filter((c) => c.lists.length),
  );

  async function load() {
    if (!loaded) loading = true;
    loadError = null;
    try {
      const res = await get<{ inbox_list_id: string | null }>('/settings/inbox');
      inboxId = res.inbox_list_id;
      loaded = true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      if (!loaded) loadError = formatLoadError(e);
      else board.loadFailed('load default list', e);
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    void load();
  });

  const off = board.onEvent((ev) => {
    if (ev.type === 'settings.changed' && ev.field === 'inbox_list_id') void load();
  });
  onDestroy(off);

  async function save(next: string) {
    const value = next || null;
    busy = true;
    try {
      const res = await put<{ inbox_list_id: string | null }>('/settings/inbox', { inbox_list_id: value });
      inboxId = res.inbox_list_id;
    } catch (e) {
      board.flash(e instanceof Error ? e.message : String(e));
      await load();
    } finally {
      busy = false;
    }
  }
</script>

{#if loaded}
  <section class="agent-rules" aria-label="Default list">
    <div>
      <strong>Default list</strong>
      <span class="muted small">
        Where AI add and tasks filed with no list land when nothing more specific matches.
      </span>
    </div>
    <select
      aria-label="Default list"
      value={inboxId ?? ''}
      disabled={busy}
      onchange={(e) => {
        const el = e.currentTarget;
        void saveControl(el, () => inboxId ?? '', () => save(el.value));
      }}
    >
      <option value="">None (pick a list each time)</option>
      {#each choices as c (c.section.id)}
        <optgroup label={c.section.name}>
          {#each c.lists as l (l.id)}
            <option value={l.id}>{c.section.name} · {l.name}</option>
          {/each}
        </optgroup>
      {/each}
    </select>
  </section>
{:else if loadError}
  <LoadError
    compact
    title="Could not load default list"
    reason={loadError.message}
    offline={loadError.kind === 'offline'}
    onretry={() => void load()}
  />
{:else if loading}
  <p class="muted pad-row">Loading…</p>
{/if}
