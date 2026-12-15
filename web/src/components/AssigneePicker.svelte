<script lang="ts">
  // Assignees are accounts (AGENTS.md rule 2): people first, then agents (🤖). A searchable
  // popover; ticking toggles and saves at once (one PATCH of the whole set, by handle). The
  // popover stays open for several ticks in a row and closes on a click outside or Escape.
  import { AccountPickerPopover } from '../lib/accountpicker.svelte';
  import { board } from '../lib/store.svelte';
  import type { Assignee } from '../lib/types';
  import Avatars from './Avatars.svelte';

  let {
    assignees,
    onchange,
  }: { assignees: Assignee[]; onchange: (handles: string[]) => void } = $props();

  const picker = new AccountPickerPopover(() => board.pickable);

  function toggle(handle: string) {
    const have = assignees.map((a) => a.handle);
    onchange(have.includes(handle) ? have.filter((h) => h !== handle) : [...have, handle]);
  }
</script>

<svelte:document onpointerdown={picker.outside} onkeydown={picker.onkey} />

<div class="assignee-picker" bind:this={picker.root}>
  <div class="inline wrap">
    {#each assignees as a (a.id)}
      <span class="chip">
        <Avatars people={[a]} />
        {a.display_name}
        <button class="x" aria-label="Unassign {a.handle}" onclick={() => toggle(a.handle)}>×</button>
      </span>
    {/each}
    <button class="link small" bind:this={picker.trigger} aria-expanded={picker.open} onclick={() => picker.toggle()}
      >+ assign</button
    >
  </div>
  {#if picker.open}
    <div class="picker-pop" role="group" aria-label="Assign">
      <input
        aria-label="Find someone"
        placeholder="Find a person or agent"
        bind:this={picker.search}
        bind:value={picker.q}
      />
      <ul class="picker-list">
        {#each picker.candidates as a (a.id)}
          {@const on = assignees.some((x) => x.id === a.id)}
          <li>
            <label>
              <input type="checkbox" checked={on} onchange={() => toggle(a.handle)} />
              <Avatars people={[a]} />
              <span class="ap-name">{a.display_name}</span>
              <span class="ap-meta muted small">@{a.handle}{a.kind === 'agent' ? ' · agent' : ''}</span>
            </label>
          </li>
        {:else}
          <li class="muted small">Nobody matches.</li>
        {/each}
      </ul>
    </div>
  {/if}
</div>
