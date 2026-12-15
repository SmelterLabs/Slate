<script lang="ts">
  // A card's ⋯ menu (also what right-click opens): the everyday moves without opening the task.
  import { tick } from 'svelte';
  import { board } from '../lib/store.svelte';
  import { pushDismissLayer } from '../lib/popover';
  import { priorityLong } from '../lib/priority';
  import type { Item } from '../lib/types';
  import { copyText } from '../lib/clipboard';
  import { dateInput, shortDate } from '../lib/format';
  import { PRIORITIES, isClosed, quickDays } from '../lib/views';
  import { changeItemStatus, moveItemInGroup, moveItemToGroup, reorderMeta } from '../lib/reorder';
  import Dropdown from './Dropdown.svelte';
  import Icon from './Icon.svelte';
  import MovePicker from './MovePicker.svelte';
  import { LEAVES } from '../lib/words';

  let { item, open = $bindable(false) }: { item: Item; open?: boolean } = $props();

  let confirmArchive = $state(false);
  // The menu swaps its actions for the list picker; closing the menu swaps them back.
  let moving = $state(false);
  let menuEl: HTMLElement | undefined = $state();
  $effect(() => {
    if (!open) moving = false;
  });
  $effect(() => {
    if (!open || !moving) return;
    return pushDismissLayer(
      () => (moving = false),
      () => {
        void tick().then(() => {
          const btn = menuEl?.querySelector<HTMLElement>('[data-move-trigger]') ?? menuEl?.querySelector<HTMLElement>('[role="menuitem"]');
          btn?.focus({ preventScroll: true });
        });
      },
    );
  });
  const days = $derived(quickDays(board.now));
  const closed = $derived(isClosed(item));
  // The due day as YYYY-MM-DD in workspace time, so the row can show which choice is current.
  const dueDay = $derived(dateInput(item.due_at));
  const picked = $derived(!!dueDay && dueDay !== days.today && dueDay !== days.tomorrow);
  const statuses = $derived(
    [...(board.lists[item.list_id]?.statuses ?? [])].sort((a, b) => (a.position ?? 0) - (b.position ?? 0)),
  );
  const meta = $derived(reorderMeta(item.id, board.viewGroups, board.active.config, board.selection));
  const showReorder = $derived(meta.manual || !!meta.prevGroup || !!meta.nextGroup);
  let dateEl: HTMLInputElement | undefined = $state();

  // Open the browser's calendar under the button; a browser without showPicker gets focus.
  function pickDate() {
    if (!dateEl) return;
    try {
      dateEl.showPicker();
    } catch {
      dateEl.focus(); // the input still works without a native picker
    }
  }

  function run(fn: () => unknown) {
    open = false;
    confirmArchive = false;
    void fn();
  }
</script>

<Dropdown float title="Task actions" cls="icon card-more" align="right" bind:open>
  {#snippet label()}<Icon name="more" size={16} />{/snippet}
  <div class="menu card-menu" role="menu" bind:this={menuEl}>
    {#if moving}
    <button role="menuitem" class="move-back" onclick={(e) => { e.stopPropagation(); moving = false; }}
      ><Icon name="chevronLeft" /> Move “{item.title}” to…</button
    >
    <MovePicker current={item.list_id} onpick={(id) => run(() => board.moveItem(item.id, id))} />
    {:else}
    <button role="menuitem" onclick={() => run(() => board.open(item.id))}><Icon name="open" /> Open</button>
    <button role="menuitem" title={closed ? 'Back to an open status' : LEAVES.complete} onclick={() => run(() => board.toggleComplete(item.id))}
      ><Icon name="check" /> {closed ? 'Mark not done' : 'Complete'}</button
    >
    {#if board.canRun(item)}
      <button role="menuitem" onclick={() => run(() => board.runAction(item))}
        ><Icon name="robot" /> {board.runLabel(item)}</button
      >
    {/if}
    <div class="menu-label">Due</div>
    <div class="menu-row chips due-row">
      <button class:on={dueDay === days.today} onclick={() => run(() => board.reschedule(item.id, days.today))}
        >Today</button
      >
      <button class:on={dueDay === days.tomorrow} onclick={() => run(() => board.reschedule(item.id, days.tomorrow))}
        >Tomorrow</button
      >
      <span class="menu-pick">
        <button class:on={picked} title="Pick a date" aria-label="Pick a date" onclick={pickDate}
          ><Icon name="calendar" size={13} />{picked && item.due_at ? shortDate(item.due_at, board.now) : 'Date'}</button
        >
        <input
          bind:this={dateEl}
          type="date"
          tabindex="-1"
          aria-label="Due date"
          value={dueDay}
          onchange={(e) => {
            const v = e.currentTarget.value;
            if (v) run(() => board.reschedule(item.id, v));
          }}
        />
      </span>
      {#if item.due_at}<button
          class="chip-clear"
          title="Clear due date"
          aria-label="Clear due date"
          onclick={() => run(() => board.reschedule(item.id, null))}><Icon name="x" size={13} /></button
        >{/if}
    </div>
    <div class="menu-label">Priority</div>
    <div class="menu-row chips prio-row">
      {#each PRIORITIES as p (p)}
        <button
          class="prio-flag-{p}"
          class:on={item.priority === p}
          title={priorityLong(p)}
          aria-label="Priority {priorityLong(p)}"
          onclick={() => run(() => board.setPriority(item.id, item.priority === p ? null : p))}
          ><Icon name="flag" fill /></button
        >
      {/each}
    </div>
    {#if statuses.length}
      <div class="menu-label">Status</div>
      <div class="menu-row chips status-row" role="group" aria-label="Status">
        {#each statuses as s (s.id)}
          <button
            role="menuitemradio"
            aria-checked={item.status?.id === s.id}
            class:on={item.status?.id === s.id}
            onclick={() => run(() => changeItemStatus(item.id, s))}
            ><span class="status-dot" style:background={s.color ?? `var(--kind-${s.kind})`} aria-hidden="true"></span><span
              class="status-name">{s.name}</span
            ></button
          >
        {/each}
      </div>
    {/if}
    {#if showReorder}
      <div class="menu-label">Reorder</div>
      <div class="reorder-section">
        {#if meta.manual}
          <div class="menu-row chips reorder-row">
            <button
              role="menuitem"
              disabled={!meta.canMoveUp}
              title="Move up (Alt+↑)"
              onclick={() => run(() => moveItemInGroup(item.id, -1))}
            >
              <Icon name="up" size={12} />
              <span>Move up</span>
              {#if meta.canMoveUp}<kbd class="menu-kbd">Alt ↑</kbd>{/if}
            </button>
            <button
              role="menuitem"
              disabled={!meta.canMoveDown}
              title="Move down (Alt+↓)"
              onclick={() => run(() => moveItemInGroup(item.id, 1))}
            >
              <Icon name="down" size={12} />
              <span>Move down</span>
              {#if meta.canMoveDown}<kbd class="menu-kbd">Alt ↓</kbd>{/if}
            </button>
          </div>
        {/if}
        {#if meta.prevGroup}
          {@const prev = meta.prevGroup}
          <button
            role="menuitem"
            class="reorder-group-btn"
            title="Move to {prev.title} (Alt+←)"
            onclick={() => run(() => moveItemToGroup(item.id, prev, meta.group?.key))}
          >
            <Icon name="arrowLeft" size={13} />
            <span class="reorder-group-label">Move to {prev.title}</span>
            <kbd class="menu-kbd">Alt ←</kbd>
          </button>
        {/if}
        {#if meta.nextGroup}
          {@const next = meta.nextGroup}
          <button
            role="menuitem"
            class="reorder-group-btn"
            title="Move to {next.title} (Alt+→)"
            onclick={() => run(() => moveItemToGroup(item.id, next, meta.group?.key))}
          >
            <Icon name="arrowRight" size={13} />
            <span class="reorder-group-label">Move to {next.title}</span>
            <kbd class="menu-kbd">Alt →</kbd>
          </button>
        {/if}
      </div>
      <div class="menu-sep" role="separator"></div>
    {/if}
    {#if !item.parent_id}
      <button
        role="menuitem"
        data-move-trigger
        onclick={(e) => {
          e.stopPropagation();
          moving = true;
        }}><Icon name="folder" /> Move to…</button
      >
    {/if}
    <button role="menuitem" onclick={() => run(() => board.toggleSelect(item.id))}
      ><Icon name="checklist" /> {board.selected.has(item.id) ? 'Deselect' : 'Select'}</button
    >
    <button role="menuitem" onclick={() => run(() => copyText(item.title))}
      ><Icon name="link" /> Copy title</button
    >
    <button role="menuitem" onclick={() => run(async () => (await copyText(item.id)) && board.flash('Copied'))}
      ><Icon name="link" /> Copy ID</button
    >
    <!-- Each way off the board says what it does (lib/words.ts LEAVES); the toast repeats it. -->
    {#if confirmArchive}
      <button role="menuitem" class="danger leave-confirm" onclick={() => run(() => board.archive(item.id))}
        ><Icon name="archive" /><span>Put away? <small>{LEAVES.putAway}</small></span></button
      >
    {:else}
      <button
        role="menuitem"
        class="danger"
        title={LEAVES.putAway}
        onclick={(e) => {
          e.stopPropagation();
          confirmArchive = true;
        }}><Icon name="archive" /> Put away</button
      >
    {/if}
    <button role="menuitem" class="danger" title={LEAVES.trash} onclick={() => run(() => board.trash(item.id))}
      ><Icon name="trash" /> Move to trash</button
    >
    {/if}
  </div>
</Dropdown>

<style>
  .leave-confirm {
    align-items: flex-start;
    white-space: normal;
    max-width: 260px;
  }
  .leave-confirm small {
    display: block;
    font-weight: 400;
    opacity: 0.85;
  }
</style>
