<script lang="ts" module>
  export interface MenuEntry {
    label: string;
    onselect: () => void;
    danger?: boolean;
    disabled?: boolean;
    /** Tooltip: what the action does (lib/words.ts LEAVES for the ways off the board). */
    title?: string;
  }
</script>

<script lang="ts">
  // A small ⋯ menu: a button and a portaled popover of actions. Closes on pick, outside click or Esc.
  import { isPhoneViewport, placePopover, popover, portal } from '../lib/popover';

  let {
    label,
    entries,
    open = $bindable(false),
  }: { label: string; entries: MenuEntry[]; open?: boolean } = $props();
  let root: HTMLElement | undefined = $state();
  let trigger: HTMLButtonElement | undefined = $state();
  let panel: HTMLElement | undefined = $state();
  let pos = $state<{ top: number; left: number } | null>(null);
  const waitingPos = $derived(open && !pos && !isPhoneViewport());

  $effect(() => {
    if (!open || !root || !panel) {
      pos = null;
      return;
    }
    pos = placePopover(root, panel, 'right');
  });
</script>

<span class="menu" bind:this={root}>
  <button
    class="menu-button"
    bind:this={trigger}
    aria-label={label}
    aria-haspopup="menu"
    aria-expanded={open}
    onclick={(e) => {
      e.preventDefault();
      e.stopPropagation();
      open = !open;
    }}>⋯</button
  >
  {#if open}
    <div
      class="menu-pop floating"
      role="menu"
      bind:this={panel}
      use:portal={true}
      use:popover={{ close: () => (open = false), trigger, root, portal: true, outside: 'click' }}
      style:top={pos ? `${pos.top}px` : undefined}
      style:left={pos ? `${pos.left}px` : undefined}
      style:visibility={waitingPos ? 'hidden' : undefined}
    >
      {#each entries as entry (entry.label)}
        <button
          role="menuitem"
          class:danger={entry.danger}
          disabled={entry.disabled}
          title={entry.title}
          onclick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            open = false;
            entry.onselect();
          }}>{entry.label}</button
        >
      {/each}
    </div>
  {/if}
</span>
