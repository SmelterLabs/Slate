<script lang="ts">
  import { LEAVES } from '../../lib/words';
  // ClickUp's status button: a colored pill naming the status, a menu of the list's statuses,
  // an arrow to step to the next one, and a check to complete.
  import { board } from '../../lib/store.svelte';
  import type { ItemDetail, Status } from '../../lib/types';
  import { statusColor as colorOf, statusInk as inkOf } from '../../lib/activity';
  import Icon from '../Icon.svelte';

  let { item }: { item: ItemDetail } = $props();

  let open = $state(false);
  let root = $state<HTMLElement>();
  let trigger = $state<HTMLButtonElement>();
  let menu = $state<HTMLUListElement>();
  const list = $derived(board.lists[item.list_id]);
  const statuses = $derived([...(list?.statuses ?? [])].sort((a, b) => (a.position ?? 0) - (b.position ?? 0)));
  const current = $derived(statuses.find((s) => s.id === item.status?.id) ?? item.status);
  const next = $derived.by(() => {
    const i = statuses.findIndex((s) => s.id === current?.id);
    return i >= 0 && i < statuses.length - 1 ? statuses[i + 1] : undefined;
  });
  const done = $derived(current?.kind === 'done');
  const canComplete = $derived(statuses.some((s) => s.kind === 'done'));

  $effect(() => {
    if (!open || !menu) return;
    const selected = menu.querySelector<HTMLButtonElement>('li[aria-selected="true"] button.option');
    const first = menu.querySelector<HTMLButtonElement>('button.option');
    (selected ?? first ?? menu).focus({ preventScroll: true });
  });

  function pick(s: Status) {
    const returnFocus = open && !!menu?.contains(document.activeElement);
    open = false;
    if (s.id !== current?.id) void board.moveToStatus(item.id, s);
    if (returnFocus) trigger?.focus({ preventScroll: true });
  }

  function onMenuKey(e: KeyboardEvent) {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      open = false;
      trigger?.focus({ preventScroll: true });
      return;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
    const opts = [...(menu?.querySelectorAll<HTMLButtonElement>('button.option') ?? [])];
    if (!opts.length) return;
    e.preventDefault();
    e.stopPropagation();
    const i = opts.indexOf(document.activeElement as HTMLButtonElement);
    const target =
      e.key === 'Home'
        ? opts[0]
        : e.key === 'End'
          ? opts[opts.length - 1]
          : e.key === 'ArrowDown'
            ? opts[i < 0 ? 0 : (i + 1) % opts.length]
            : opts[i < 0 ? opts.length - 1 : (i - 1 + opts.length) % opts.length];
    target.focus({ preventScroll: true });
  }

  function outside(e: MouseEvent) {
    if (open && root && !root.contains(e.target as Node)) open = false;
  }
</script>

<svelte:document onmousedown={outside} />

<div class="status" bind:this={root}>
  <div class="pill" style="--c: {colorOf(current)}; --ink: {inkOf(current)}">
    <button
      class="name"
      bind:this={trigger}
      aria-label="Status: {current?.name ?? 'none'}"
      aria-haspopup="listbox"
      aria-expanded={open}
      onclick={() => (open = !open)}>{current?.name ?? 'No status'}</button
    >
    {#if next}
      <button class="step" title="Move to {next.name}" aria-label="Move to {next.name}" onclick={() => pick(next)}
        ><Icon name="chevron" size={14} /></button
      >
    {/if}
  </div>
  {#if canComplete && !item.archived_at}
    <button
      class="complete"
      class:on={done}
      aria-pressed={done}
      title={done ? 'Reopen' : `Mark complete. ${LEAVES.complete}`}
      aria-label={done ? 'Reopen' : 'Mark complete'}
      onclick={() => void board.toggleComplete(item.id)}
      ><Icon name="check" size={15} /></button
    >
  {/if}
  {#if open}
    <ul class="menu" role="listbox" tabindex="-1" aria-label="Statuses" bind:this={menu} onkeydown={onMenuKey}>
      {#each statuses as s (s.id)}
        <li role="option" aria-selected={s.id === current?.id}>
          <!-- Each option is a whole pill in its status colour, like the button it lands on. -->
          <button class="option" style="--c: {colorOf(s)}; --ink: {inkOf(s)}" onclick={() => pick(s)}>
            {s.name}
            {#if s.id === current?.id}<span class="tick"><Icon name="check" size={14} /></span>{/if}
          </button>
        </li>
      {/each}
    </ul>
  {/if}
</div>

<style>
  .status {
    position: relative;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .pill {
    display: inline-flex;
    border-radius: 6px;
    background: var(--c);
    color: var(--ink);
    overflow: hidden;
  }
  .pill button {
    background: none;
    border: 0;
    color: inherit;
    font-size: 12px;
    font-weight: 600;
    letter-spacing: 0.03em;
    text-transform: uppercase;
    padding: 5px 10px;
  }
  .pill .step {
    padding: 5px 6px;
    border-left: 1px solid color-mix(in srgb, var(--ink) 35%, transparent);
    display: inline-flex;
    align-items: center;
  }
  .pill button:hover {
    background: rgb(0 0 0 / 0.12);
  }
  .complete {
    width: 28px;
    height: 28px;
    border-radius: 6px;
    border: 1px solid var(--line);
    background: transparent;
    color: var(--muted);
    display: inline-grid;
    place-items: center;
    padding: 0;
  }
  .complete:hover {
    color: var(--done-ink);
    border-color: var(--kind-done);
  }
  .complete.on {
    background: var(--kind-done);
    border-color: var(--kind-done);
    color: var(--on-bright);
  }
  .menu {
    position: absolute;
    top: calc(100% + 4px);
    left: 0;
    z-index: 30;
    min-width: 200px;
    margin: 0;
    padding: 4px;
    list-style: none;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 8px;
    box-shadow: 0 8px 24px rgb(0 0 0 / 0.25);
  }
  .menu li + li {
    margin-top: 3px;
  }
  .menu .option {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 10px;
    border: 0;
    border-radius: 6px;
    background: var(--c);
    color: var(--ink);
    text-align: left;
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.03em;
  }
  .menu .option:hover,
  .menu .option:focus-visible {
    /* the same darkening the status button itself uses on hover */
    background: color-mix(in srgb, var(--c) 85%, #000);
  }
  .tick {
    margin-left: auto;
    display: inline-flex;
    color: inherit;
  }
</style>
