<script lang="ts">
  import { stamp } from '../lib/activity';
  import { compactPreview, dueLabel, isOverdue, whenDate } from '../lib/format';
  import { priorityLabel } from '../lib/priority';
  import { rowHandlers } from '../lib/itemrow';
  import { pointer } from '../lib/pointer.svelte';
  import { board } from '../lib/store.svelte';
  import { swipe } from '../lib/swipe';
  import type { Item } from '../lib/types';
  import { daysLate, isClosed, resolveColumns, type ViewColumn, type ViewConfig } from '../lib/views';
  import AgentBadge from './AgentBadge.svelte';
  import Avatars from './Avatars.svelte';
  import CardMenu from './CardMenu.svelte';
  import Icon from './Icon.svelte';
  import NeedsYou from './NeedsYou.svelte';
  import QuickActions from './QuickActions.svelte';
  import StalledBadge from './StalledBadge.svelte';
  import StandingLine from './StandingLine.svelte';
  import TagPill from './TagPill.svelte';

  let {
    item,
    config,
    columns,
    showList = false,
    noStatus = false,
    slotBefore = false,
  }: {
    item: Item;
    config: ViewConfig;
    columns?: ViewColumn[];
    showList?: boolean;
    noStatus?: boolean;
    slotBefore?: boolean;
  } = $props();

  const resolvedColumns = $derived.by(() => {
    if (columns) return columns;
    const cols = resolveColumns(
      config,
      showList ? { kind: 'everything' } : { kind: 'list', id: item.list_id },
      board.lists,
    );
    return noStatus ? cols.filter((c) => c.kind !== 'status') : cols;
  });

  const overdue = $derived(isOverdue(item, board.now));
  const late = $derived(daysLate(item, board.now));
  const closed = $derived(isClosed(item));
  const need = $derived(board.needFor(item));
  const show = $derived(new Set(config.card_fields));
  const selected = $derived(board.selected.has(item.id));
  // On a page that mixes sections: this row's section name and colour (BoardState.sectionMix).
  const section = $derived(board.sectionMix?.[board.lists[item.list_id]?.section_id ?? '']);
  // Its section's colour, worn on every page.
  const tint = $derived(board.sectionColours[board.lists[item.list_id]?.section_id ?? '']);
  // Quick actions mount on first hover or focus on desktop, and immediately on touch (hover: none).
  let armed = $state(pointer.noHover);
  const isArmed = $derived(armed || pointer.noHover);
  let menuOpen = $state(false);
</script>

<div
  class="row prio-stripe-{item.priority ?? 'none'}"
  class:closed
  class:selected
  class:needs-me={!!need}
  data-need={need ?? undefined}
  class:slot-before={slotBefore}
  class:compact={config.density === 'compact'}
  class:wide={showList}
  class:no-status={noStatus}
  class:section-tint={!!tint}
  style:--section-color={tint}
  draggable="true"
  use:swipe={{
    right: { label: closed ? 'Reopen' : 'Complete', tone: 'done', run: () => void board.toggleComplete(item.id) },
    left: closed ? undefined : { label: 'Tomorrow', tone: 'snooze', run: () => void board.snooze(item.id) },
  }}
  role="row"
  tabindex="0"
  data-item={item.id}
  {...rowHandlers(item.id, { arm: () => (armed = true), menu: () => (menuOpen = true) })}
>
  <span class="cell c-title" role="cell">
    <input
      class="select"
      type="checkbox"
      aria-label="Select"
      checked={selected}
      onclick={(e) => {
        e.stopPropagation();
        board.toggleSelect(item.id, e.shiftKey);
        // Let the click tick the box, then match it to the selection (a shift-range can differ).
        e.currentTarget.checked = board.selected.has(item.id);
      }}
    />
    <button
      class="check"
      class:done={closed}
      aria-label={closed ? 'Mark not done' : 'Complete'}
      onclick={(e) => {
        e.stopPropagation();
        void board.toggleComplete(item.id);
      }}><Icon name="check" size={11} /></button
    >
    <span class="row-title-col">
      <span class="row-title-top">
        <span class="row-title">{item.title}</span>
        {#if need}<NeedsYou {item} {need} />{/if}
        {#if section && (section.brought || (section.color && show.has('list')))}<span
            class="pill muted-pill section-pill"
            title="Section"
            data-section-pill
            >{#if section.color}<span class="section-dot"></span>{/if}{section.name}</span
          >{/if}
        {#if board.repeats(item) && show.has('recurrence')}<span class="badge" title="Recurring"><Icon name="repeat" size={12} /></span>{/if}
        {#if item.subtask_count && show.has('subtasks')}<span class="badge" title="Subtasks"><Icon name="subtask" size={12} /> {item.subtask_count}</span>{/if}
        {#if item.agent}<span class="agent-slot"><AgentBadge flag={item.agent} {item} /></span>{/if}
        {#if item.stalled}<StalledBadge {item} />{/if}
      </span>
    {#if item.parked_until && item.parked_note}<span class="muted small" data-parked>Waiting on {item.parked_note} until {whenDate(item.parked_until, board.now)}</span>{/if}
      {#if item.standing}<StandingLine {item} standing={item.standing} />{/if}
    </span>
    {#if isArmed}<QuickActions {item} /><CardMenu {item} bind:open={menuOpen} />{/if}
  </span>
  {#each resolvedColumns as c (c.key)}
    {#if c.kind === 'list'}
      <span class="cell c-list muted" data-col={c.key} role="cell">{board.lists[item.list_id]?.name ?? ''}</span>
    {:else if c.kind === 'status'}
      <span class="cell c-status" data-col={c.key} role="cell"><span class="status-pill">{item.status?.name ?? '—'}</span></span>
    {:else if c.kind === 'due'}
      <span class="cell c-due" data-col={c.key} role="cell">
        {#if item.due_at}<span class="due" class:overdue>{dueLabel(item.due_at, board.now, item.due_date_only)}</span>{/if}
        {#if late > 0}<span class="late">{late}d</span>{/if}
      </span>
    {:else if c.kind === 'start'}
      <span class="cell c-start muted" data-col={c.key} role="cell">
        {#if item.start_at}{dueLabel(item.start_at, board.now)}{/if}
      </span>
    {:else if c.kind === 'priority'}
      <span class="cell c-prio prio-{item.priority ?? 'none'}" data-col={c.key} role="cell">{item.priority ? priorityLabel(item.priority) : ''}</span>
    {:else if c.kind === 'assignees'}
      <span class="cell c-who" data-col={c.key} role="cell">
        {#if item.assignees.length}<Avatars people={item.assignees} />{/if}
        {#if item.assigned_hidden}<span class="team-pill" data-assigned-hidden>With the team</span>{/if}
      </span>
    {:else if c.kind === 'tags'}
      <span class="cell c-tags" data-col={c.key} role="cell">{#each item.tags as t (t)}<TagPill name={t} />{/each}</span>
    {:else if c.kind === 'description'}
      {@const preview = compactPreview(item.body_md, 100)}
      <span class="cell c-description muted" data-col={c.key} role="cell" title={preview || undefined}>
        <span class="c-desc-text">
          {#if preview}
            {preview}
          {:else if item.body_md === undefined && item.has_body}
            …
          {:else}
            —
          {/if}
        </span>
      </span>
    {:else if c.kind === 'latest_comment'}
      {@const lc = item.latest_comment}
      <span class="cell c-latest_comment muted" data-col={c.key} role="cell">
        {#if lc}
          {@const who = (lc.author_id ? board.accountName(lc.author_id) : undefined) ?? lc.author_handle ?? 'Someone'}
          {@const snippet = compactPreview(lc.snippet, 90)}
          <span class="c-comment-snippet" title="{who} ({stamp(lc.created_at, board.now)}): {snippet}">
            <span class="c-comment-author">{who}:</span> {snippet}
          </span>
        {:else if item.comment_count > 0 && lc === undefined}
          …
        {:else}
          —
        {/if}
      </span>
    {:else if c.kind === 'custom' && c.field}
      {@const val = item.list_id === c.field.list_id ? (item.custom_fields?.[c.field.id] ?? null) : null}
      <span class="cell c-custom" data-col={c.key} role="cell" title={typeof val === 'string' ? val : undefined}>
        {#if c.field.field_type === 'checkbox'}
          <span class:muted={val !== true}>{val === true ? '✓' : '—'}</span>
        {:else if val !== null && val !== undefined && val !== ''}
          <span class="c-cf-val">{String(val)}</span>
        {:else}
          <span class="muted">—</span>
        {/if}
      </span>
    {/if}
  {/each}
</div>
