<script lang="ts">
  // Inline recovery state for a view or panel whose initial fetch failed. Mirrors PageLoad.svelte's
  // alert semantics and EmptyState's visual language: icon badge, plain-language title, optional
  // reason, primary "Try again" button, and secondary "Reload Slate" when offline.
  import Icon from './Icon.svelte';

  let {
    title,
    reason = null,
    offline = false,
    compact = false,
    onretry,
  }: {
    title: string;
    reason?: string | null;
    offline?: boolean;
    compact?: boolean;
    onretry: () => void;
  } = $props();
</script>

<div class="load-error" class:compact role="alert">
  <span class="load-error-icon" aria-hidden="true">
    <Icon name="alert" size={compact ? 18 : 22} stroke={1.8} />
  </span>
  <div class="load-error-copy">
    <h3 class="load-error-title">{title}</h3>
    {#if reason}<p class="load-error-reason">{reason}</p>{/if}
  </div>
  <div class="load-error-actions">
    <button type="button" class="primary" onclick={onretry}>Try again</button>
    {#if offline}
      <button type="button" class="secondary" onclick={() => location.reload()}>Reload Slate</button>
    {/if}
  </div>
</div>

<style>
  .load-error {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    gap: 10px;
    padding: 48px 24px;
    max-width: 460px;
    margin: 0 auto;
    animation: fade-in var(--dur-3, 180ms) var(--ease, ease);
  }
  .load-error-icon {
    display: grid;
    place-items: center;
    width: 48px;
    height: 48px;
    border-radius: 999px;
    background: var(--chip);
    color: var(--muted);
    flex-shrink: 0;
  }
  .load-error-copy {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 6px;
  }
  .load-error-title {
    margin: 0;
    font-size: var(--fs-lg);
    font-weight: 600;
    color: var(--text);
    line-height: 1.3;
  }
  .load-error-reason {
    margin: 0;
    max-width: 400px;
    font-size: var(--fs-sm);
    color: var(--muted);
    line-height: 1.5;
  }
  .load-error-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: center;
    gap: 8px;
    margin-top: 6px;
  }

  .load-error.compact {
    padding: 18px 20px;
    gap: 8px;
    max-width: none;
    margin: 0;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: var(--radius-lg, 12px);
  }
  .load-error.compact .load-error-icon {
    width: 36px;
    height: 36px;
  }
  .load-error.compact .load-error-title {
    font-size: var(--fs-md, 14px);
  }
  .load-error.compact .load-error-actions {
    margin-top: 4px;
  }
</style>
