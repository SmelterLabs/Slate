<script lang="ts" module>
  import type { SortField, ViewColumn, ViewColumnKind } from '../lib/views';

  export type ColumnKind = ViewColumnKind;
  export type Column = ViewColumn;
</script>

<script lang="ts">
  // Table layout: a spreadsheet of the view's items, every cell editable in place, grouped like
  // the List layout, with an item count per group. Columns follow the view's Customize toggles,
  // drag-to-reorder headers, and right-edge drag-to-resize handles.
  import { ColumnController } from '../lib/columns.svelte';
  import { MORE, RowGroups } from '../lib/rowgroups.svelte';
  import { board } from '../lib/store.svelte';
  import {
    GROUP_TYPE,
    markSourceGroup,
    refusal,
    resolveColumns,
    type Group,
    type Scope,
    type ViewConfig,
  } from '../lib/views';
  import ColumnResizeHandle from './ColumnResizeHandle.svelte';
  import TableRow from './TableRow.svelte';
  import Icon from './Icon.svelte';

  let {
    groups,
    config,
    scope,
    viewKey,
  }: { groups: Group[]; config: ViewConfig; scope: Scope; viewKey: string } = $props();

  const groupRows = new RowGroups();
  const colCtrl = new ColumnController();
  export const reveal = groupRows.reveal;
  let dragOver = $state<string | null>(null);

  // Held widths and a drag in progress belong to the view they were measured in, and this component
  // outlives a switch to another Table view. Derived, so only a new key (not every config change)
  // drops them; before the DOM update, so the next view never renders with them.
  const shownView = $derived(viewKey);
  $effect.pre(() => {
    void shownView;
    return () => colCtrl.destroy();
  });
  $effect(() => {
    if (!colCtrl.resizing && (!config.column_widths || Object.keys(config.column_widths).length === 0)) {
      colCtrl.heldWidths = null;
    }
  });

  const columns: Column[] = $derived(resolveColumns(config, scope, board.lists));
  const liveWidths = $derived(colCtrl.effectiveWidths(config.column_widths));
  const titleWidth = $derived(liveWidths?.title);
  const hasCustomWidths = $derived(!!liveWidths && Object.keys(liveWidths).length > 0);
  const colSpan = $derived(columns.length + 1 + (hasCustomWidths ? 1 : 0));
  const wantsDescription = $derived(columns.some((c) => c.kind === 'description'));
  const wantsLatestComment = $derived(columns.some((c) => c.kind === 'latest_comment'));

  function currentColumnOrder(): string[] {
    return config.columns ?? columns.map((c) => c.key);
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

  // A column is as wide as its widest cell, and rows are built only as they come near the screen: a
  // row of no height under the heads holds the widest of each, so scrolling never moves a column.
  // Dates and priorities fit their column's own minimum.
  const widest = $derived.by(() => {
    const row = { title: '', list: '', status: '', assignees: 0, tags: [] as string[] };
    const longer = (a: string, b = '') => (b.length > a.length ? b : a);
    const width = (tags: string[]) => tags.join('---').length;
    for (const g of groups) {
      for (const i of g.items) {
        row.title = longer(row.title, i.title);
        row.list = longer(row.list, board.lists[i.list_id]?.name);
        row.status = longer(row.status, i.status?.name);
        row.assignees = Math.max(row.assignees, i.assignees.length);
        if (width(i.tags) > width(row.tags)) row.tags = i.tags;
      }
    }
    return row;
  });

  function sortDir(field: SortField): 'ascending' | 'descending' | 'none' {
    const first = config.sort[0];
    if (first?.field !== field) return 'none';
    return first.dir === 'asc' ? 'ascending' : 'descending';
  }

  function sortBy(field: SortField) {
    if (colCtrl.suppressClick) return;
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
</script>

<div class="table-wrap" class:col-is-resizing={!!colCtrl.resizing} class:col-is-reordering={!!colCtrl.draggingKey}>
  <table
    class="grid-table"
    class:has-col-widths={hasCustomWidths}
    aria-label="Items table"
    ondragstart={markSourceGroup}
  >
    <colgroup>
      <col style:width={titleWidth !== undefined ? `${titleWidth}px` : undefined} />
      {#each columns as c (c.key)}
        {@const colW = liveWidths?.[c.key]}
        <col style:width={colW !== undefined ? `${colW}px` : undefined} />
      {/each}
      {#if hasCustomWidths}<col class="t-fill-col" />{/if}
    </colgroup>
    <thead>
      <tr>
        <th
          class="t-title"
          class:col-resized={titleWidth !== undefined}
          data-col-head="title"
          style:--col-w={titleWidth !== undefined ? `${titleWidth}px` : undefined}
          aria-sort={sortDir('title')}
        >
          <div class="col-head-in">
            <button class="plain col-head-label" onclick={() => sortBy('title')}
              >Name{#if config.sort[0]?.field === 'title'}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
            >
          </div>
          <ColumnResizeHandle
            ctrl={colCtrl}
            col="title"
            label="Name"
            widths={config.column_widths}
            freezeSiblings
            oncommit={commitColumnWidths}
          />
        </th>
        {#each columns as c, colIndex (c.key)}
          {@const colW = liveWidths?.[c.key]}
          <th
            class="t-{c.kind} col-draggable"
            class:col-resized={colW !== undefined}
            class:col-dragging={colCtrl.draggingKey === c.key}
            class:col-drop-before={colCtrl.dropTarget?.key === c.key && colCtrl.dropTarget.position === 'before'}
            class:col-drop-after={colCtrl.dropTarget?.key === c.key && colCtrl.dropTarget.position === 'after'}
            class:col-last={colIndex === columns.length - 1 && !hasCustomWidths}
            data-col={c.key}
            data-col-head={c.key}
            style:--col-w={colW !== undefined ? `${colW}px` : undefined}
            aria-sort={c.sort ? sortDir(c.sort) : undefined}
            onpointerdown={(e) =>
              colCtrl.startReorder(e, c.key, currentColumnOrder, (next) => board.setConfig({ columns: next }))}
          >
            <div class="col-head-in">
              {#if c.sort}
                {@const s = c.sort}
                <button class="plain col-head-label" onclick={() => sortBy(s)}
                  >{c.label}{#if config.sort[0]?.field === s}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
                >
              {:else}
                <span class="col-head-label">{c.label}</span>
              {/if}
            </div>
            <ColumnResizeHandle
              ctrl={colCtrl}
              col={c}
              label={c.label}
              widths={config.column_widths}
              freezeSiblings
              oncommit={commitColumnWidths}
            />
          </th>
        {/each}
        {#if hasCustomWidths}<th class="t-fill" aria-hidden="true"></th>{/if}
      </tr>
      <tr class="t-size" aria-hidden="true">
        <td
          class="t-title"
          class:col-resized={titleWidth !== undefined}
          style:--col-w={titleWidth !== undefined ? `${titleWidth}px` : undefined}
        >
          {#if titleWidth === undefined}
            <div class="t-title-in"><span class="t-title-text" data-text={widest.title}></span></div>
          {/if}
        </td>
        {#each columns as c (c.key)}
          {@const colW = liveWidths?.[c.key]}
          <td
            class="t-cell t-{c.kind}"
            class:col-resized={colW !== undefined}
            style:--col-w={colW !== undefined ? `${colW}px` : undefined}
          >
            {#if colW === undefined}
              <div>
                {#if c.kind === 'list'}<span data-text={widest.list}></span>
                {:else if c.kind === 'status'}<span class="status-pill" data-text={widest.status}></span>
                {:else if c.kind === 'assignees' && widest.assignees}
                  <span class="avatars">{#each { length: widest.assignees }}<span class="avatar"></span>{/each}</span>
                {:else if c.kind === 'tags'}{#each widest.tags as t (t)}<span class="tag-pill" data-text={t}></span>{/each}{/if}
              </div>
            {/if}
          </td>
        {/each}
        {#if hasCustomWidths}<td class="t-fill"></td>{/if}
      </tr>
    </thead>
    {#each groups as g, index (g.key)}
      {@const limit = groupRows.limit(g.key)}
      {@const count = groupRows.near.count(g.key, index, limit)}
      <tbody data-group={g.key}>
        {#if config.group_by !== 'none' || g.key === 'later'}
          {@const folded = groupRows.isFolded(g.key)}
          <tr class="t-group">
            <th colspan={colSpan}>
              <button
                class="group-head"
                class:over={dragOver === g.key}
                class:hot={g.hot && g.items.length > 0}
                aria-expanded={!folded}
                onclick={() => groupRows.toggle(g.key)}
                ondragover={(e) => {
                  // A group that can't take it still accepts, so the drop can say why.
                  e.preventDefault();
                  dragOver = g.key;
                }}
                ondragleave={() => (dragOver = null)}
                ondrop={(e) => onDrop(e, g)}
              >
                <span class="caret"><Icon name={folded ? 'chevronRight' : 'down'} size={12} /></span>
                {#if g.color}<span class="dot" style:background={g.color}></span>{/if}
                <span>{g.title}</span>
                {#if g.hint && g.hint !== g.title}<span class="muted small">{g.hint}</span>{/if}
                <span class="count">{g.pending ? '…' : g.items.length}</span>
              </button>
            </th>
          </tr>
        {/if}
        {#if !groupRows.isFolded(g.key)}
          {#each g.items.slice(0, count) as item (item.id)}
            <TableRow {item} {columns} columnWidths={liveWidths} hasFiller={hasCustomWidths} />
          {/each}
          {#if count < limit}
            <tr
              data-rest
              aria-hidden="true"
              style:height="{Math.max(0, Math.min(limit, g.items.length) - count) * groupRows.rowHeight}px"
              {@attach groupRows.rest(g.key, count, g.items.length, limit)}
            ></tr>
          {:else if g.items.length > limit}
            <tr>
              <td colspan={colSpan}>
                <button class="link small more" onclick={() => groupRows.more(g.key)}
                  >Show {Math.min(MORE, g.items.length - limit)} more{g.pending ? '' : ` of ${g.items.length - limit}`}</button
                >
              </td>
            </tr>
          {/if}
          {#if g.items.length && !g.pending}
            <tr class="t-total">
              <td class="muted small" colspan={colSpan}>{g.items.length} item{g.items.length === 1 ? '' : 's'}</td>
            </tr>
          {/if}
        {/if}
      </tbody>
    {:else}
      {#if !board.partial}<tbody><tr><td class="muted pad" colspan={colSpan}>Nothing matches this view.</td></tr></tbody>{/if}
    {/each}
  </table>
</div>
