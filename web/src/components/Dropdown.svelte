<script lang="ts">
  // A button with a panel under it. Closes on a click outside or Escape. Clicks inside the
  // panel do not reach the card or row it sits in. `float` pins the panel to the window instead
  // of the button's box (moved under <body>), so no column, table cell or task window can clip
  // or cover it; it flips up near the bottom.
  import type { Snippet } from 'svelte';
  import { isPhoneViewport, placePopover, popover, portal } from '../lib/popover';

  let {
    label,
    children,
    title = '',
    id = undefined,
    cls = '',
    align = 'left',
    float = false,
    open = $bindable(false),
  }: {
    label: Snippet;
    children: Snippet;
    title?: string;
    id?: string;
    cls?: string;
    align?: 'left' | 'right';
    float?: boolean;
    open?: boolean;
  } = $props();

  let root = $state<HTMLElement>();
  let trigger = $state<HTMLButtonElement>();
  let panel = $state<HTMLElement>();
  let pos = $state<{ top: number; left: number } | null>(null);
  const waitingPos = $derived(float && open && !pos && !isPhoneViewport());

  $effect(() => {
    // Phones show every panel as a bottom sheet (app.css), so only wider screens float.
    if (!float || !open || !root || !panel) {
      pos = null;
      return;
    }
    pos = placePopover(root, panel, align);
  });
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
<div class="dd" bind:this={root} onclick={(e) => e.stopPropagation()}>
  <button
    type="button"
    bind:this={trigger}
    {id}
    class="dd-btn {cls}"
    class:on={open}
    aria-expanded={open}
    aria-label={title || undefined}
    {title}
    onclick={() => (open = !open)}>{@render label()}</button
  >
  {#if open}
    <div
      class="dd-panel"
      class:right={align === 'right'}
      class:floating={float}
      tabindex="-1"
      bind:this={panel}
      use:portal={float}
      use:popover={{ close: () => (open = false), trigger, root, portal: float }}
      style:top={pos ? `${pos.top}px` : undefined}
      style:left={pos ? `${pos.left}px` : undefined}
      style:visibility={waitingPos ? 'hidden' : undefined}
    >
      {@render children()}
    </div>
  {/if}
</div>
