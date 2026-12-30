<script lang="ts">
  // List layout: collapsible groups of table-like rows. Click a column header to sort by it
  // (click again to flip); rows can be dragged onto a group header, and with the manual sort
  // between two rows to put them in order (lib/slots.ts).
  import { flushSync } from 'svelte';
  import { MORE, RowGroups } from '../lib/rowgroups.svelte';
  import { beforeAt, slotFor } from '../lib/slots';
  import { board } from '../lib/store.svelte';
  import {
    GROUP_TYPE,
    isManual,
    markSourceGroup,
    refusal,
    resolveColumns,
    type Group,
    type Scope,
    type SortField,
    type ViewColumn,
    type ViewConfig,
  } from '../lib/views';
  import ItemRow from './ItemRow.svelte';
  import Icon from './Icon.svelte';

  let {
    groups,
    config,
    wide,
    scope,
  }: { groups: Group[]; config: ViewConfig; wide: boolean; scope?: Scope } = $props();

  const groupRows = new RowGroups();
  export const reveal = groupRows.reveal;
  let dragOver = $state<string | null>(null);

  const effectiveScope: Scope = $derived(
    scope ?? (wide ? { kind: 'everything' } : board.selection.kind === 'list' ? board.selection : { kind: 'everything' }),
  );
  // Grouped by status, the Status column would repeat every group's name: hide it.
  const noStatus = $derived(config.group_by === 'status');
  const columns: ViewColumn[] = $derived(
    resolveColumns(config, effectiveScope, board.lists).filter((c) => !(noStatus && c.kind === 'status')),
  );
  const wantsDescription = $derived(columns.some((c) => c.kind === 'description'));
  const wantsLatestComment = $derived(columns.some((c) => c.kind === 'latest_comment'));

  $effect(() => {
    if (!wantsDescription && !wantsLatestComment) return;
    const ids = groups.flatMap((g) => g.items.map((i) => i.id));
    if (ids.length) {
      void board.ensureColumnData(ids, {
        description: wantsDescription,
        latestComment: wantsLatestComment,
      });
    }
  });

  function trackFor(col: ViewColumn): { track: string; min: number } {
    switch (col.kind) {
      case 'list':
        return { track: '120px', min: 120 };
      case 'status':
        return { track: '110px', min: 110 };
      case 'assignees':
        return { track: '78px', min: 78 };
      case 'due':
        return { track: '145px', min: 145 };
      case 'start':
        return { track: '120px', min: 120 };
      case 'priority':
        return { track: '76px', min: 76 };
      case 'tags':
        return { track: 'minmax(80px, 1fr)', min: 80 };
      case 'description':
        return { track: 'minmax(160px, 1.5fr)', min: 160 };
      case 'latest_comment':
        return { track: 'minmax(160px, 1.5fr)', min: 160 };
      case 'custom':
        if (col.field?.field_type === 'checkbox') return { track: '76px', min: 76 };
        if (col.field?.field_type === 'number') return { track: '92px', min: 92 };
        if (col.field?.field_type === 'dropdown') return { track: '116px', min: 116 };
        return { track: 'minmax(110px, 150px)', min: 110 };
    }
  }

  const colSpecs = $derived(columns.map(trackFor));
  const listCols = $derived(['minmax(220px, 3fr)', ...colSpecs.map((s) => s.track)].join(' '));
  const listMinW = $derived(
    `${220 + colSpecs.reduce((sum, s) => sum + s.min, 0) + columns.length * 8 + 24}px`,
  );

  function sortBy(field: SortField) {
    const first = config.sort[0];
    const dir = first?.field === field && first.dir === 'asc' ? 'desc' : 'asc';
    board.setConfig({ sort: [{ field, dir }, ...config.sort.filter((k) => k.field !== field)] });
  }

  function onDrop(e: DragEvent, g: Group) {
    e.preventDefault();
    dragOver = null;
    const id = e.dataTransfer?.getData('text/plain');
    if (!id) return;
    const from = e.dataTransfer?.getData(GROUP_TYPE) || undefined;
    if (g.drop) void board.applyDrop(id, g.drop, from);
    else if (g.key !== from) board.fail(refusal(g));
  }

  // Manual order: the row being dragged and the row it would land in front of.
  let dragId = $state<string | null>(null);
  let slot = $state<{ group: string; before: string | null } | null>(null);
  const manualOrder = $derived(isManual(config.sort));
  // On a list page, cards brought in from other sections keep their own list's order.
  const pageListId = $derived(board.selection.kind === 'list' ? board.selection.id : null);
  const ownRow = (id: string) => !pageListId || board.items[id]?.list_id === pageListId;

  function overRows(e: DragEvent, g: Group) {
    if ((e.target as Element).closest('.group-head')) return; // the header means the group
    if (!manualOrder || !dragId || !ownRow(dragId) || (!g.drop && !g.items.some((i) => i.id === dragId))) return;
    e.preventDefault();
    // The row can land after any row the group shows, near the screen or not.
    groupRows.near.build(g.key, groupRows.limit(g.key));
    flushSync();
    const rows = [...(e.currentTarget as HTMLElement).querySelectorAll<HTMLElement>('.row[data-item]')]
      .filter((r) => r.dataset.item !== dragId && ownRow(r.dataset.item!))
      .map((r) => {
        const b = r.getBoundingClientRect();
        return { id: r.dataset.item!, top: b.top, bottom: b.bottom };
      });
    const before = beforeAt(rows, e.clientY);
    if (slot?.group !== g.key || slot.before !== before) slot = { group: g.key, before };
  }

  async function dropInRows(e: DragEvent, g: Group) {
    const at = slot?.group === g.key ? slot : null;
    slot = null;
    if (!at || (e.target as Element).closest('.group-head')) return;
    e.preventDefault();
    const id = e.dataTransfer?.getData('text/plain');
    const item = id ? board.items[id] : null;
    if (!id || !item) return;
    const ordered = g.items.filter((i) => ownRow(i.id)).map((i) => ({ id: i.id, position: i.position }));
    if (g.drop) await board.applyDrop(id, g.drop, e.dataTransfer?.getData(GROUP_TYPE) || undefined);
    await board.reposition(slotFor(ordered, id, at.before, { id, position: item.position }));
  }
</script>

<div
  class="table"
  role="table"
  aria-label="Items"
  style:--list-cols={listCols}
  style:--list-min-w={listMinW}
  ondragstart={(e) => {
    dragId = (e.target as HTMLElement).closest<HTMLElement>('[data-item]')?.dataset.item ?? null;
    markSourceGroup(e);
  }}
  ondragend={() => {
    dragId = null;
    slot = null;
  }}
>
  <div class="row head" role="row">
    <span class="cell c-title" role="columnheader">
      <button class="plain" onclick={() => sortBy('title')}
        >Title{#if config.sort[0]?.field === 'title'}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
      >
    </span>
    {#each columns as c (c.key)}
      <span class="cell c-{c.kind}" data-col={c.key} role="columnheader">
        {#if c.sort}
          {@const field = c.sort}
          <button class="plain" onclick={() => sortBy(field)}
            >{c.label}{#if config.sort[0]?.field === field}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
          >
        {:else}{c.label}{/if}
      </span>
    {/each}
  </div>
  {#each groups as g, index (g.key)}
    {@const limit = groupRows.limit(g.key)}
    {@const count = groupRows.near.count(g.key, index, limit)}
    <div
      class="list-group"
      data-group={g.key}
      role="rowgroup"
      ondragover={(e) => overRows(e, g)}
      ondragleave={(e) => {
        if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node) && slot?.group === g.key) slot = null;
      }}
      ondrop={(e) => dropInRows(e, g)}
    >
      {#if config.group_by !== 'none' || g.key === 'later'}
        <button
          class="group-head"
          class:over={dragOver === g.key}
          class:hot={g.hot && g.items.length > 0}
          aria-expanded={!groupRows.isFolded(g.key)}
          onclick={() => groupRows.toggle(g.key)}
          ondragover={(e) => {
            // A group that can't take it still accepts, so the drop can say why.
            e.preventDefault();
            dragOver = g.key;
          }}
          ondragleave={() => (dragOver = null)}
          ondrop={(e) => onDrop(e, g)}
        >
          <span class="caret"><Icon name={groupRows.isFolded(g.key) ? 'chevronRight' : 'down'} size={12} /></span>
          {#if g.color}<span class="dot" style:background={g.color}></span>{/if}
          <span>{g.key === 'later' ? `Later (${g.pending ? '…' : g.items.length})` : g.title}</span>
          {#if g.hint && g.hint !== g.title}<span class="muted small">{g.hint}</span>{/if}
          {#if g.key !== 'later'}<span class="count">{g.pending ? '…' : g.items.length}</span>{/if}
        </button>
      {/if}
      {#if !groupRows.isFolded(g.key)}
        {#each g.items.slice(0, count) as item (item.id)}
          <ItemRow {item} {config} {columns} showList={wide} slotBefore={slot?.group === g.key && slot.before === item.id} />
        {/each}
        {#if slot?.group === g.key && slot.before === null}<div class="slot-end" aria-hidden="true"></div>{/if}
        {#if count < limit}
          <div
            data-rest
            aria-hidden="true"
            style:height="{Math.max(0, Math.min(limit, g.items.length) - count) * groupRows.rowHeight}px"
            {@attach groupRows.rest(g.key, count, g.items.length, limit)}
          ></div>
        {:else if g.items.length > limit}
          <button class="link small more" onclick={() => groupRows.more(g.key)}
            >Show {Math.min(MORE, g.items.length - limit)} more{g.pending ? '' : ` of ${g.items.length - limit}`}</button
          >
        {/if}
      {/if}
    </div>
  {:else}
    {#if !board.partial}<p class="muted pad">Nothing matches this view.</p>{/if}
  {/each}
</div>
