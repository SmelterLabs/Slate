<script lang="ts">
  // Upper-right banner Update trigger (owners and admins only). Appears quietly only when a newer
  // build is ready on the chosen channel or while an update is running. The confirmation dialog is
  // mounted once at the App.svelte root so both mobile and desktop triggers open it reliably.
  import { board } from '../lib/store.svelte';
  import { targetSummary, updates } from '../lib/updates.svelte';
  import Icon from './Icon.svelte';

  let { mode = 'desktop' }: { mode?: 'desktop' | 'mobile' } = $props();

  const visible = $derived(
    board.canManage && Boolean(updates.status?.available || updates.isRunning),
  );
  const label = $derived.by(() => {
    if (updates.isRunning) return 'Updating…';
    const s = updates.status;
    if (!s) return 'Update available';
    if (s.channel === 'main' && typeof s.commits_behind === 'number' && s.commits_behind > 0) {
      return `Update · ${s.commits_behind} behind`;
    }
    return s.latest_version ? `Update ${s.latest_version}` : 'Update available';
  });

  const summary = $derived(targetSummary(updates.status));
</script>

{#if visible}
  <div class="upd-wrap" class:upd-mobile={mode === 'mobile'}>
    <button
      type="button"
      class={mode === 'mobile' ? 'icon upd-trigger-icon' : 'upd-pill'}
      class:running={updates.isRunning}
      title={updates.status
        ? `Slate ${updates.status.display_version} → ${summary}`
        : label}
      aria-label={label}
      onclick={() => void updates.openDialog()}
    >
      <Icon name={updates.isRunning ? 'refresh' : 'download'} size={mode === 'mobile' ? 18 : 14} />
      {#if mode === 'desktop'}<span>{label}</span>{/if}
    </button>
  </div>
{/if}

<style>
  .upd-wrap {
    position: relative;
    display: inline-flex;
    align-items: center;
  }
  .upd-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 11px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--line));
    background: color-mix(in srgb, var(--accent) 12%, var(--panel));
    color: var(--text);
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: background 120ms ease, border-color 120ms ease;
  }
  .upd-pill:hover {
    background: color-mix(in srgb, var(--accent) 20%, var(--panel));
    border-color: var(--accent);
  }
  .upd-trigger-icon {
    color: var(--accent-ink);
  }
</style>
