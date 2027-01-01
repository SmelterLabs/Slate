<script lang="ts">
  // List layout: collapsible groups of table-like rows. Click a column header to sort by it
  // (click again to flip); rows can be dragged onto a group header, and with the manual sort
  // between two rows to put them in order (lib/slots.ts).
  import { flushSync } from 'svelte';
  import { ColumnController, defaultListTrack } from '../lib/columns.svelte';
  import { MORE, RowGroups } from '../lib/rowgroups.svelte';
  import { beforeAt, slotFor } from '../lib/slots';
  import { board } from '../lib/store.svelte';
  import {
    GROUP_TYPE,
    isManual,
    markSourceGroup,
    refusal,
    resolveColumns,
    resolveColumnWidth,
    type Group,
    type Scope,
    type SortField,
    type ViewColumn,
    type ViewConfig,
  } from '../lib/views';
  import ColumnResizeHandle from './ColumnResizeHandle.svelte';
  import ItemRow from './ItemRow.svelte';
  import Icon from './Icon.svelte';

  let {
    groups,
    config,
    wide,
    scope,
  }: { groups: Group[]; config: ViewConfig; wide: boolean; scope?: Scope } = $props();

  const groupRows = new RowGroups();
  const colCtrl = new ColumnController();
  export const reveal = groupRows.reveal;
  let dragOver = $state<string | null>(null);

  $effect(() => () => colCtrl.destroy());

  const effectiveScope: Scope = $derived(
    scope ?? (wide ? { kind: 'everything' } : board.selection.kind === 'list' ? board.selection : { kind: 'everything' }),
  );
  // Grouped by status, the Status column would repeat every group's name: hide it.
  const noStatus = $derived(config.group_by === 'status');
  const allScopeColumns: ViewColumn[] = $derived(resolveColumns(config, effectiveScope, board.lists));
  const columns: ViewColumn[] = $derived(
    allScopeColumns.filter((c) => !(noStatus && c.kind === 'status')),
  );
  const liveWidths = $derived(colCtrl.effectiveWidths(config.column_widths));
  const wantsDescription = $derived(columns.some((c) => c.kind === 'description'));
  const wantsLatestComment = $derived(columns.some((c) => c.kind === 'latest_comment'));

  function currentColumnOrder(): string[] {
    return config.columns ?? allScopeColumns.map((c) => c.key);
  }

  function commitColumnWidths(next: Record<string, number> | undefined) {
    board.setConfig({ column_widths: next });
  }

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
    const resolved = resolveColumnWidth(col, liveWidths);
    if (resolved.custom) return { track: `${resolved.width}px`, min: resolved.width };
    return defaultListTrack(col);
  }

  const titleSpec = $derived.by(() => {
    const resolved = resolveColumnWidth('title', liveWidths);
    return resolved.custom
      ? { track: `${resolved.width}px`, min: resolved.width }
      : { track: 'minmax(220px, 3fr)', min: 220 };
  });
  const colSpecs = $derived(columns.map(trackFor));
  const listCols = $derived([titleSpec.track, ...colSpecs.map((s) => s.track)].join(' '));
  const listMinW = $derived(
    `${titleSpec.min + colSpecs.reduce((sum, s) => sum + s.min, 0) + columns.length * 8 + 24}px`,
  );

  function sortBy(field: SortField) {
    if (colCtrl.suppressClick) return;
    const first = config.sort[0];
    const dir = first?.field === field && first.dir === 'asc' ? 'desc' : 'asc';
    board.setConfig({ sort: [{ field, dir }, ...config.sort.filter((k) => k.field !== field)] });
  }

  function onDrop(e: DragEvent, g: Group) {
    if (colCtrl.isColumnDrag(e)) return;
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
    if (colCtrl.isColumnDrag(e)) return;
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
    if (colCtrl.isColumnDrag(e)) return;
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
  class:col-is-resizing={!!colCtrl.resizing}
  role="table"
  aria-label="Items"
  style:--list-cols={listCols}
  style:--list-min-w={listMinW}
  ondragstart={(e) => {
    const itemId = (e.target as HTMLElement).closest<HTMLElement>('[data-item]')?.dataset.item ?? null;
    if (!itemId) return;
    dragId = itemId;
    markSourceGroup(e);
  }}
  ondragend={() => {
    dragId = null;
    slot = null;
  }}
>
  <div class="row head" role="row">
    <span class="cell c-title" data-col-head="title" role="columnheader">
      <span class="col-head-in">
        <button class="plain col-head-label" onclick={() => sortBy('title')}
          >Title{#if config.sort[0]?.field === 'title'}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
        >
      </span>
      <ColumnResizeHandle
        ctrl={colCtrl}
        col="title"
        label="Title"
        widths={config.column_widths}
        oncommit={commitColumnWidths}
      />
    </span>
    {#each columns as c, colIndex (c.key)}
      <span
        class="cell c-{c.kind} col-draggable"
        class:col-dragging={colCtrl.draggingKey === c.key}
        class:col-drop-before={colCtrl.dropTarget?.key === c.key && colCtrl.dropTarget.position === 'before'}
        class:col-drop-after={colCtrl.dropTarget?.key === c.key && colCtrl.dropTarget.position === 'after'}
        class:col-last={colIndex === columns.length - 1}
        data-col={c.key}
        data-col-head={c.key}
        role="columnheader"
        tabindex="-1"
        draggable={!colCtrl.resizing}
        ondragstart={(e) => colCtrl.onDragStart(e, c.key)}
        ondragover={(e) => colCtrl.onDragOver(e, c.key)}
        ondragleave={(e) => colCtrl.onDragLeave(e, c.key)}
        ondrop={(e) => colCtrl.onDrop(e, c.key, currentColumnOrder(), (next) => board.setConfig({ columns: next }))}
        ondragend={() => colCtrl.onDragEnd()}
      >
        <span class="col-head-in">
          {#if c.sort}
            {@const field = c.sort}
            <button class="plain col-head-label" onclick={() => sortBy(field)}
              >{c.label}{#if config.sort[0]?.field === field}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
            >
          {:else}
            <span class="col-head-label">{c.label}</span>
          {/if}
        </span>
        <ColumnResizeHandle
          ctrl={colCtrl}
          col={c}
          label={c.label}
          widths={config.column_widths}
          oncommit={commitColumnWidths}
        />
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
            if (colCtrl.isColumnDrag(e)) return;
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
