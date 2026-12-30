<script lang="ts" module>
  export interface MenuEntry {
    label: string;
    onselect?: () => void;
    children?: MenuEntry[];
    danger?: boolean;
    disabled?: boolean;
    /** Tooltip: what the action does (lib/words.ts LEAVES for the ways off the board). */
    title?: string;
  }
</script>

<script lang="ts">
  // A small ⋯ menu: a button and a portaled popover of actions. Closes on pick, outside click or Esc.
  import { isPhoneViewport, placePopover, popover, portal } from '../lib/popover';
  import Icon from './Icon.svelte';

  let {
    label,
    entries,
    open = $bindable(false),
  }: { label: string; entries: MenuEntry[]; open?: boolean } = $props();
  let root: HTMLElement | undefined = $state();
  let trigger: HTMLButtonElement | undefined = $state();
  let panel: HTMLElement | undefined = $state();
  let pos = $state<{ top: number; left: number } | null>(null);
  let expanded = $state<string | null>(null);
  const waitingPos = $derived(open && !pos && !isPhoneViewport());

  $effect(() => {
    if (!open) expanded = null;
  });

  $effect(() => {
    if (!open || !root || !panel) {
      pos = null;
      return;
    }
    // Re-place whenever an inline submenu opens/closes or entries change so it stays in viewport.
    void expanded;
    void entries;
    pos = placePopover(root, panel, 'right');
  });

  function toggleSubmenu(entry: MenuEntry) {
    if (entry.disabled) return;
    expanded = expanded === entry.label ? null : entry.label;
  }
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
        {#if entry.children?.length}
          {@const isExpanded = expanded === entry.label}
          <div class="menu-group">
            <button
              type="button"
              role="menuitem"
              class="menu-parent"
              class:danger={entry.danger}
              disabled={entry.disabled}
              title={entry.title}
              aria-haspopup="menu"
              aria-expanded={isExpanded}
              onclick={(e) => {
                e.preventDefault();
                e.stopPropagation();
                toggleSubmenu(entry);
              }}
              onkeydown={(e) => {
                if (entry.disabled) return;
                if (e.key === 'ArrowRight') {
                  e.preventDefault();
                  e.stopPropagation();
                  if (!isExpanded) {
                    expanded = entry.label;
                  } else {
                    e.currentTarget
                      .closest('.menu-group')
                      ?.querySelector<HTMLButtonElement>('.menu-sub [role="menuitem"]:not(:disabled)')
                      ?.focus();
                  }
                } else if (e.key === 'ArrowLeft' && isExpanded) {
                  e.preventDefault();
                  e.stopPropagation();
                  expanded = null;
                } else if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  e.stopPropagation();
                  toggleSubmenu(entry);
                }
              }}
              ><span>{entry.label}</span><span class="menu-caret" class:open={isExpanded} aria-hidden="true"
                ><Icon name="chevronRight" size={12} /></span
              ></button
            >
            {#if isExpanded}
              <div class="menu-sub" role="group" aria-label={entry.label}>
                {#each entry.children as child, ci (`${ci}:${child.label}`)}
                  <button
                    type="button"
                    role="menuitem"
                    class="menu-sub-item"
                    class:danger={child.danger}
                    disabled={child.disabled}
                    title={child.title}
                    onclick={(e) => {
                      e.preventDefault();
                      e.stopPropagation();
                      open = false;
                      child.onselect?.();
                    }}
                    onkeydown={(e) => {
                      if (e.key === 'ArrowLeft') {
                        e.preventDefault();
                        e.stopPropagation();
                        const parent = e.currentTarget
                          .closest('.menu-group')
                          ?.querySelector<HTMLButtonElement>(':scope > .menu-parent');
                        expanded = null;
                        parent?.focus();
                      }
                    }}>{child.label}</button
                  >
                {/each}
              </div>
            {/if}
          </div>
        {:else}
          <button
            type="button"
            role="menuitem"
            class:danger={entry.danger}
            disabled={entry.disabled}
            title={entry.title}
            onclick={(e) => {
              e.preventDefault();
              e.stopPropagation();
              open = false;
              entry.onselect?.();
            }}>{entry.label}</button
          >
        {/if}
      {/each}
    </div>
  {/if}
</span>
