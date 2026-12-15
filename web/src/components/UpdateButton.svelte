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

  const mobileLabel = $derived(updates.isRunning ? 'Updating…' : 'Update');
  const summary = $derived(targetSummary(updates.status));
</script>

{#if visible}
  <div class="upd-wrap" class:upd-mobile={mode === 'mobile'}>
    <button
      type="button"
      class={mode === 'mobile' ? 'upd-trigger-icon' : 'upd-pill'}
      class:running={updates.isRunning}
      title={updates.status
        ? `Slate ${updates.status.display_version} → ${summary}`
        : label}
      aria-label={label}
      onclick={() => void updates.openDialog()}
    >
      <span class="upd-dot" class:pulsing={!updates.isRunning} aria-hidden="true"></span>
      <Icon name={updates.isRunning ? 'refresh' : 'download'} size={14} />
      <span class="upd-label">{mode === 'mobile' ? mobileLabel : label}</span>
    </button>
  </div>
{/if}

<style>
  .upd-wrap {
    position: relative;
    display: inline-flex;
    align-items: center;
  }
  .upd-pill,
  .upd-trigger-icon {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--accent-fill) 80%, var(--line));
    background: var(--accent-fill);
    color: var(--on-accent-fill);
    font-weight: 600;
    line-height: 1.2;
    cursor: pointer;
    white-space: nowrap;
    box-shadow: 0 2px 8px -2px color-mix(in srgb, var(--accent-fill) 55%, transparent);
    transition:
      background var(--dur-1, 120ms) ease,
      border-color var(--dur-1, 120ms) ease,
      box-shadow var(--dur-1, 120ms) ease;
  }
  .upd-pill {
    padding: 5px 12px 5px 10px;
    font-size: 12.5px;
  }
  .upd-trigger-icon {
    padding: 4px 9px 4px 8px;
    gap: 5px;
    font-size: 12px;
  }
  .upd-pill:hover,
  .upd-trigger-icon:hover {
    background: var(--accent-fill-hover);
    border-color: var(--accent-fill-hover);
    box-shadow: 0 3px 10px -2px color-mix(in srgb, var(--accent-fill) 65%, transparent);
  }
  .upd-pill:active,
  .upd-trigger-icon:active {
    scale: 0.98;
  }
  .upd-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: currentColor;
    flex: none;
  }
  .upd-dot.pulsing {
    animation: upd-pulse 2.4s ease-in-out infinite;
  }
  @keyframes upd-pulse {
    0%,
    100% {
      opacity: 1;
    }
    50% {
      opacity: 0.4;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .upd-dot.pulsing {
      animation: none;
    }
  }
</style>
