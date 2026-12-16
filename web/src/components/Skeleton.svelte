<script lang="ts">
  // Lightweight skeleton loaders for the board and secondary views while data loads.
  // Pure decoration (aria-hidden); the sr-only status line announces loading to screen readers.
  export type SkeletonVariant = 'board' | 'rows' | 'task' | 'cards' | 'settings';

  let {
    variant = 'board',
    rows = 5,
  }: { variant?: SkeletonVariant; rows?: number } = $props();

  const cols = [3, 2, 4, 1];
</script>

{#if variant === 'board'}
  <div class="skeleton-page" role="status" aria-live="polite">
    <span class="sr-only">Loading…</span>
    <div class="sk-row" aria-hidden="true">
      <span class="sk" style="width: 180px; height: 22px"></span>
    </div>
    <div class="sk-row" aria-hidden="true">
      {#each [64, 52, 58, 72] as w, i (i)}<span class="sk" style="width: {w}px; height: 26px"></span>{/each}
      <span style="flex: 1"></span>
      <span class="sk" style="width: 200px; height: 26px"></span>
    </div>
    <div class="skeleton-cols" aria-hidden="true">
      {#each cols as n, c (c)}
        <div class="skeleton-col">
          <span class="sk" style="width: {60 + c * 14}px; height: 14px; margin: 2px 0 4px"></span>
          {#each Array(n) as _, i (i)}
            <div class="skeleton-card">
              <span class="sk" style="width: {88 - ((i + c) % 3) * 18}%; height: 12px"></span>
              <span class="sk" style="width: 45%; height: 10px"></span>
            </div>
          {/each}
        </div>
      {/each}
    </div>
  </div>
{:else if variant === 'task'}
  <div class="skeleton-task" role="status" aria-live="polite" data-skeleton="task">
    <span class="sr-only">Loading…</span>
    <div class="skeleton-task-main" aria-hidden="true">
      <span class="sk" style="width: 72%; height: 24px"></span>
      <div class="sk-row">
        <span class="sk" style="width: 84px; height: 26px"></span>
        <span class="sk" style="width: 96px; height: 26px"></span>
        <span class="sk" style="width: 76px; height: 26px"></span>
      </div>
      <span class="sk" style="width: 100%; height: 12px; margin-top: 8px"></span>
      <span class="sk" style="width: 92%; height: 12px"></span>
      <span class="sk" style="width: 64%; height: 12px"></span>
    </div>
    <div class="skeleton-task-side" aria-hidden="true">
      <span class="sk" style="width: 90px; height: 14px"></span>
      <div class="skeleton-card">
        <span class="sk" style="width: 55%; height: 11px"></span>
        <span class="sk" style="width: 90%; height: 10px"></span>
      </div>
      <div class="skeleton-card">
        <span class="sk" style="width: 48%; height: 11px"></span>
        <span class="sk" style="width: 82%; height: 10px"></span>
      </div>
    </div>
  </div>
{:else if variant === 'cards'}
  <div class="skeleton-cards" role="status" aria-live="polite" data-skeleton="cards">
    <span class="sr-only">Loading…</span>
    {#each Array(3) as _, i (i)}
      <div class="skeleton-card" aria-hidden="true">
        <span class="sk" style="width: {52 + (i % 3) * 14}%; height: 14px"></span>
        <span class="sk" style="width: 86%; height: 11px"></span>
        <span class="sk" style="width: 60%; height: 10px"></span>
      </div>
    {/each}
  </div>
{:else if variant === 'settings'}
  <div class="skeleton-settings" role="status" aria-live="polite" data-skeleton="settings">
    <span class="sr-only">Loading…</span>
    <div class="skeleton-card" aria-hidden="true">
      <span class="sk" style="width: 140px; height: 14px"></span>
      <span class="sk" style="width: 68%; height: 11px"></span>
      <span class="sk" style="width: 44%; height: 28px; margin-top: 4px"></span>
    </div>
    <div class="skeleton-card" aria-hidden="true">
      <span class="sk" style="width: 110px; height: 14px"></span>
      <span class="sk" style="width: 78%; height: 11px"></span>
    </div>
  </div>
{:else}
  <div class="skeleton-rows" role="status" aria-live="polite" data-skeleton="rows">
    <span class="sr-only">Loading…</span>
    {#each Array(rows) as _, i (i)}
      <div class="skeleton-row-item" aria-hidden="true">
        <span class="sk" style="width: {62 + ((i * 13) % 28)}%; height: 13px"></span>
        <span class="sk" style="width: {34 + ((i * 7) % 20)}%; height: 10px"></span>
      </div>
    {/each}
  </div>
{/if}
