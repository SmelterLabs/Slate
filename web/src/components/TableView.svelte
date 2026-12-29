<script lang="ts" module>
  export type ColumnKind =
    | 'list'
    | 'status'
    | 'assignees'
    | 'due'
    | 'start'
    | 'priority'
    | 'tags';

  export interface Column {
    key: string;
    kind: ColumnKind;
    label: string;
    sort: SortField | null;
  }

  import type { SortField } from '../lib/views';
</script>

<script lang="ts">
  // Table layout (ClickUp's Table view): a spreadsheet of the view's items, every cell editable
  // in place, grouped like the List layout, with an item count per group.
  // The columns follow the view's card fields ("Show").
  import { MORE, RowGroups } from '../lib/rowgroups.svelte';
  import { board } from '../lib/store.svelte';
  import { GROUP_TYPE, markSourceGroup, refusal, type Group, type Scope, type ViewConfig } from '../lib/views';
  import TableRow from './TableRow.svelte';
  import Icon from './Icon.svelte';

  let { groups, config, scope }: { groups: Group[]; config: ViewConfig; scope: Scope } = $props();

  const groupRows = new RowGroups();
  export const reveal = groupRows.reveal;
  /** About how tall a row is, for the place held for rows not built yet. */
  const ROW_HEIGHT = 41;
  let dragOver = $state<string | null>(null);

  const columns: Column[] = $derived.by(() => {
    const show = new Set<string>(config.card_fields);
    const cols: Column[] = [];
    if (scope.kind !== 'list' && show.has('list')) cols.push({ key: 'list', kind: 'list', label: 'List', sort: null });
    cols.push({ key: 'status', kind: 'status', label: 'Status', sort: null });
    if (show.has('assignees')) cols.push({ key: 'assignees', kind: 'assignees', label: 'Assignees', sort: null });
    if (show.has('due')) cols.push({ key: 'due', kind: 'due', label: 'Due date', sort: 'due' });
    if (show.has('start')) cols.push({ key: 'start', kind: 'start', label: 'Start date', sort: 'start' });
    if (show.has('priority')) cols.push({ key: 'priority', kind: 'priority', label: 'Priority', sort: 'priority' });
    if (show.has('tags')) cols.push({ key: 'tags', kind: 'tags', label: 'Tags', sort: null });
    return cols;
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

<div class="table-wrap">
  <table class="grid-table" aria-label="Items table" ondragstart={markSourceGroup}>
    <thead>
      <tr>
        <th class="t-title" aria-sort={sortDir('title')}>
          <button class="plain" onclick={() => sortBy('title')}
            >Name{#if config.sort[0]?.field === 'title'}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
          >
        </th>
        {#each columns as c (c.key)}
          <th class="t-{c.kind}" data-col={c.key} aria-sort={c.sort ? sortDir(c.sort) : undefined}>
            {#if c.sort}
              {@const s = c.sort}
              <button class="plain" onclick={() => sortBy(s)}
                >{c.label}{#if config.sort[0]?.field === s}{config.sort[0].dir === 'asc' ? ' ↑' : ' ↓'}{/if}</button
              >
            {:else}{c.label}{/if}
          </th>
        {/each}
      </tr>
      <tr class="t-size" aria-hidden="true">
        <td class="t-title"><div class="t-title-in"><span class="t-title-text" data-text={widest.title}></span></div></td>
        {#each columns as c (c.key)}
          <td class="t-cell t-{c.kind}">
            <div>
              {#if c.kind === 'list'}<span data-text={widest.list}></span>
              {:else if c.kind === 'status'}<span class="status-pill" data-text={widest.status}></span>
              {:else if c.kind === 'assignees' && widest.assignees}
                <span class="avatars">{#each { length: widest.assignees }}<span class="avatar"></span>{/each}</span>
              {:else if c.kind === 'tags'}{#each widest.tags as t (t)}<span class="tag-pill" data-text={t}></span>{/each}{/if}
            </div>
          </td>
        {/each}
      </tr>
    </thead>
    {#each groups as g, index (g.key)}
      {@const limit = groupRows.limit(g.key)}
      {@const count = groupRows.near.count(g.key, index, limit)}
      <tbody data-group={g.key}>
        {#if config.group_by !== 'none' || g.key === 'later'}
          {@const folded = groupRows.isFolded(g.key)}
          <tr class="t-group">
            <th colspan={columns.length + 1}>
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
            <TableRow {item} {columns} />
          {/each}
          {#if count < limit}
            <tr
              data-rest
              aria-hidden="true"
              style:height="{Math.max(0, Math.min(limit, g.items.length) - count) * ROW_HEIGHT}px"
              {@attach groupRows.near.rest(g.key, count, g.items.length, limit)}
            ></tr>
          {:else if g.items.length > limit}
            <tr>
              <td colspan={columns.length + 1}>
                <button class="link small more" onclick={() => groupRows.more(g.key)}
                  >Show {Math.min(MORE, g.items.length - limit)} more{g.pending ? '' : ` of ${g.items.length - limit}`}</button
                >
              </td>
            </tr>
          {/if}
          {#if g.items.length && !g.pending}
            <tr class="t-total">
              <td class="muted small" colspan={columns.length + 1}>{g.items.length} item{g.items.length === 1 ? '' : 's'}</td>
            </tr>
          {/if}
        {/if}
      </tbody>
    {:else}
      {#if !board.partial}<tbody><tr><td class="muted pad" colspan={columns.length + 1}>Nothing matches this view.</td></tr></tbody>{/if}
    {/each}
  </table>
</div>
