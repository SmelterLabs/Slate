<script lang="ts">
  // Where a card stands after an agent's report or finish, and whose move it is: "Your move" only
  // while the card needs the viewer (lib/attention.ts), else the other account's name. Once a reply is
  // on its way to the agent, what it asked or handed in is no longer where the card stands.
  import { isMyMove } from '../lib/attention';
  import { replied } from '../lib/conversation';
  import { board } from '../lib/store.svelte';
  import type { Item, ItemStanding } from '../lib/types';

  let { item, standing, full = false, moveOnly = false }: {
    item: Item;
    standing: ItemStanding;
    full?: boolean;
    moveOnly?: boolean;
  } = $props();

  const nameOnly = $derived(moveOnly || replied(item));
  const me = $derived(board.me?.account.id ?? '');
  const mine = $derived(isMyMove(item, me, board.needFor(item)));
  const moveLabel = $derived.by(() => {
    if (mine) return 'Your move';
    const mover = standing.move_id;
    return mover && mover !== me ? (board.accountName(mover) ?? null) : null;
  });
</script>

{#if !nameOnly || moveLabel}
  <span class="standing" class:full={full && !nameOnly} data-standing>
    {#if !nameOnly}<span class="standing-line" data-standing-line title={standing.line}>{standing.line}</span>{/if}
    {#if moveLabel}
      <span class="standing-move" class:mine data-standing-move>{moveLabel}</span>
    {/if}
  </span>
{/if}

<style>
  .standing {
    display: flex;
    align-items: baseline;
    gap: 6px;
    min-width: 0;
    max-width: 100%;
    font-size: 12px;
    line-height: 1.35;
    color: var(--muted);
  }
  .standing-line {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .standing-move {
    flex: none;
    font-size: 11px;
    font-weight: 600;
    padding: 0 6px;
    border-radius: 999px;
    border: 1px solid var(--line);
    background: color-mix(in srgb, var(--text) 5%, transparent);
    color: var(--muted);
    white-space: nowrap;
  }
  .standing-move.mine {
    border-color: color-mix(in srgb, var(--accent) 45%, transparent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--accent-ink);
  }
  .standing.full {
    align-items: center;
    justify-content: space-between;
    padding: 7px 10px;
    margin-bottom: 10px;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: color-mix(in srgb, var(--text) 3%, transparent);
  }
  .standing.full .standing-line {
    white-space: normal;
    font-size: 13px;
    color: var(--text);
  }
</style>
