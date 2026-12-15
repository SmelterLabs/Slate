<script lang="ts">
  // What an agent's "done" does (GET/PUT /settings/agent-done), on the Settings page for admins.
  import { onDestroy } from 'svelte';
  import { ApiError, get, put } from '../../lib/api';
  import { saveControl } from '../../lib/control';
  import { formatLoadError, type LoadErrorInfo } from '../../lib/loadstate';
  import { board } from '../../lib/store.svelte';
  import LoadError from '../LoadError.svelte';

  let hold = $state(false);
  let loaded = $state(false);
  let loading = $state(true);
  let loadError = $state<LoadErrorInfo | null>(null);

  async function load() {
    if (!loaded) loading = true;
    loadError = null;
    try {
      hold = (await get<{ hold: boolean }>('/settings/agent-done')).hold;
      loaded = true;
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      if (!loaded) loadError = formatLoadError(e);
      else board.loadFailed('load agent settings', e);
    } finally {
      loading = false;
    }
  }

  $effect(() => {
    void load();
  });

  const off = board.onEvent((ev) => {
    if (ev.type === 'settings.changed' && ev.field === 'agents.hold_done') void load();
  });
  onDestroy(off);
</script>

{#if loaded}
  <section class="agent-rules" aria-label="When an agent finishes a card">
    <label>
      <input
        type="checkbox"
        data-hold-done
        checked={hold}
        onchange={(e) => {
          const el = e.currentTarget;
          void saveControl(
            el,
            () => hold,
            async () => {
              hold = (await put<{ hold: boolean }>('/settings/agent-done', { hold: el.checked })).hold;
            },
          );
        }}
      />
      <strong>Keep a card open until a person OKs it</strong>
    </label>
    <span class="muted small">
      When an agent finishes a card, it stays open and shows Finished until a person presses OK, close.
      Off: the agent's done closes the card.
    </span>
  </section>
{:else if loadError}
  <LoadError
    compact
    title="Could not load agent settings"
    reason={loadError.message}
    offline={loadError.kind === 'offline'}
    onretry={() => void load()}
  />
{:else if loading}
  <p class="muted pad-row">Loading…</p>
{/if}
