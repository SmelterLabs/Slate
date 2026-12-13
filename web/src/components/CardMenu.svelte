<script lang="ts">
  // Lightweight always-rendered trigger for a card or row's ⋯ menu. The full menu popover
  // (CardMenuPanel) mounts lazily only when opened, keeping initial DOM and listener count
  // minimal on large boards while staying keyboard-focusable and single-tap on touch.
  import type { Item } from '../lib/types';
  import CardMenuPanel from './CardMenuPanel.svelte';
  import Icon from './Icon.svelte';

  let { item, open = $bindable(false) }: { item: Item; open?: boolean } = $props();

  let root = $state<HTMLElement>();
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="dd" bind:this={root} onclick={(e) => e.stopPropagation()}>
  <button
    type="button"
    class="dd-btn icon card-more"
    class:on={open}
    aria-expanded={open}
    aria-label="Task actions"
    title="Task actions"
    onclick={() => (open = !open)}><Icon name="more" size={16} /></button
  >
  {#if open && root}
    <CardMenuPanel {item} anchor={root} bind:open />
  {/if}
</div>
