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
  // A small ⋯ menu: a button and a popover of actions. Closes on pick, outside click or Esc.
  import { popover } from '../lib/popover';

  let {
    label,
    entries,
    open = $bindable(false),
  }: { label: string; entries: MenuEntry[]; open?: boolean } = $props();
  let root: HTMLElement | undefined = $state();
  let trigger: HTMLButtonElement | undefined = $state();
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
    <div class="menu-pop" data-surface="float" role="menu" use:popover={{ close: () => (open = false), trigger, root, outside: 'click' }}>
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
