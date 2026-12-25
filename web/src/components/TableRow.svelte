<script lang="ts">
  // One spreadsheet row of the Table layout. Cells show plain text until the row is hovered or
  // focused; then the editors mount (status and priority selects, date pickers, pickers for
  // people and tags), so a few hundred rows stay cheap.
  import { blockedTitle, dueLabel, isOpen, isOverdue, openBlockers } from '../lib/format';
  import { priorityLabel } from '../lib/priority';
  import { pointer } from '../lib/pointer.svelte';
  import { board } from '../lib/store.svelte';
  import type { Item, Priority } from '../lib/types';
  import { isClosed } from '../lib/views';
  import AgentBadge from './AgentBadge.svelte';
  import AssigneePicker from './AssigneePicker.svelte';
  import CardMenu from './CardMenu.svelte';
  import Avatars from './Avatars.svelte';
  import DatePicker from './DatePicker.svelte';
  import Icon from './Icon.svelte';
  import NeedsYou from './NeedsYou.svelte';
  import StalledBadge from './StalledBadge.svelte';
  import StandingLine from './StandingLine.svelte';
  import TagEditor from './TagEditor.svelte';
  import TagPill from './TagPill.svelte';
  import type { Column } from './TableView.svelte';

  let { item, columns }: { item: Item; columns: Column[] } = $props();

  const list = $derived(board.lists[item.list_id]);
  const closed = $derived(isClosed(item));
  const need = $derived(board.needFor(item));
  const overdue = $derived(isOverdue(item, board.now));
  const selected = $derived(board.selected.has(item.id));
  let armed = $state(pointer.noHover);
  const isArmed = $derived(armed || pointer.noHover);
  let menuOpen = $state(false);
  let editingTitle = $state(false);
  let titleDraft = $state('');

  function saveTitle() {
    if (!editingTitle) return;
    editingTitle = false;
    const t = titleDraft.trim();
    if (t && t !== item.title) void board.update(item.id, { title: t });
  }

  const save = (changes: Record<string, unknown>) => void board.update(item.id, changes);

  const INTERACTIVE = 'button, input, select, textarea, a, [role="button"], .picker-pop, .dd-panel, .menu-pop';

  function onRowClick(e: MouseEvent) {
    if (editingTitle) return;
    if ((e.target as HTMLElement | null)?.closest(INTERACTIVE)) return;
    if (e.shiftKey || board.selected.size) board.toggleSelect(item.id, e.shiftKey);
    else void board.open(item.id);
  }

  function onRowKeydown(e: KeyboardEvent) {
    if (e.target !== e.currentTarget) return;
    if (e.key === 'Enter') {
      e.preventDefault();
      void board.open(item.id);
    } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const rows = [...document.querySelectorAll<HTMLElement>('.grid-table tr.t-row')].filter((el) => el.offsetParent);
      const at = rows.indexOf(e.currentTarget as HTMLElement);
      if (at < 0) return;
      const next = rows[Math.min(rows.length - 1, Math.max(0, at + (e.key === 'ArrowDown' ? 1 : -1)))];
      next?.focus();
    }
  }
</script>

<tr
  class="t-row prio-stripe-{item.priority ?? 'none'}"
  class:closed
  class:selected
  class:needs-me={!!need}
  data-need={need ?? undefined}
  data-item={item.id}
  tabindex="0"
  draggable="true"
  onclick={onRowClick}
  onkeydown={onRowKeydown}
  onpointerdown={() => (armed = true)}
  ondragstart={(e) => {
    e.dataTransfer?.setData('text/plain', item.id);
    if (e.dataTransfer) e.dataTransfer.effectAllowed = 'move';
  }}
  oncontextmenu={(e) => {
    if ((e.target as HTMLElement).closest('input, select, textarea')) return;
    e.preventDefault();
    armed = true;
    menuOpen = true;
  }}
  onmouseenter={() => {
    armed = true;
    board.focusId = item.id;
  }}
  onmouseleave={(e) => {
    if (board.focusId === item.id && !e.currentTarget.classList.contains('kb-focus')) board.focusId = null;
  }}
  onfocusin={() => {
    armed = true;
    board.focusId = item.id;
  }}
>
  <td class="t-title">
    <div class="t-title-in">
      <input
        class="select"
        type="checkbox"
        aria-label="Select"
        checked={selected}
        onclick={(e) => {
          board.toggleSelect(item.id, e.shiftKey);
          // Let the click tick the box, then match it to the selection (a shift-range can differ).
          e.currentTarget.checked = board.selected.has(item.id);
        }}
      />
      <button
        class="check"
        class:done={closed}
        aria-label={closed ? 'Mark not done' : 'Complete'}
        onclick={() => board.toggleComplete(item.id)}><Icon name="check" size={11} /></button
      >
      {#if editingTitle}
        <!-- svelte-ignore a11y_autofocus -->
        <input
          class="t-title-edit"
          aria-label="Title"
          autofocus
          bind:value={titleDraft}
          onblur={saveTitle}
          onkeydown={(e) => {
            if (e.key === 'Enter') saveTitle();
            if (e.key === 'Escape') {
              e.stopPropagation();
              editingTitle = false;
            }
          }}
        />
      {:else}
        <div class="t-title-col">
          <div class="t-title-top">
            <button class="plain t-title-text" title="Open" onclick={() => board.open(item.id)}>{item.title}</button>
            {#if need}<NeedsYou {item} {need} />{/if}
            {#if item.blocked && isOpen(item)}<span class="blocked-badge" data-blocked title={blockedTitle(openBlockers(item, board.items))}><Icon name="alert" size={13} /></span>{/if}
            {#if item.duplicate_of?.length && !item.archived_at}<span class="badge" title="Marked as a duplicate"><Icon name="copy" size={12} /> Duplicate</span>{/if}
            {#if item.subtask_count}<span class="badge" title="Subtasks"><Icon name="subtask" size={12} /> {item.subtask_count}</span>{/if}
            {#if item.agent}<span class="agent-slot"><AgentBadge flag={item.agent} {item} /></span>{/if}
            {#if item.stalled}<StalledBadge {item} />{/if}
          </div>
          {#if item.standing}<StandingLine {item} standing={item.standing} />{/if}
        </div>
        <button
          class="icon t-rename"
          aria-label="Rename {item.title}"
          title="Rename"
          onclick={() => {
            titleDraft = item.title;
            editingTitle = true;
          }}><Icon name="edit" size={13} /></button
        >
        <span class="t-more-slot">{#if isArmed}<CardMenu {item} bind:open={menuOpen} />{/if}</span>
      {/if}
    </div>
  </td>
  {#each columns as c (c.key)}
    <td class="t-cell t-{c.kind}" data-col={c.key}>
      {#if c.kind === 'list'}
        <span class="muted">{list?.name ?? ''}</span>
      {:else if c.kind === 'status'}
        {#if isArmed && list}
          <select
            aria-label="Status"
            class="status-select"
            style:--opt={item.status?.color ?? `var(--kind-${item.status?.kind ?? 'open'})`}
            value={item.status?.id ?? ''}
            onchange={(e) => {
              const s = list.statuses.find((x) => x.id === e.currentTarget.value);
              if (s) void board.moveToStatus(item.id, s);
            }}
          >
            {#each list.statuses as s (s.id)}<option value={s.id}>{s.name}</option>{/each}
          </select>
        {:else}
          <span class="status-pill" style:--opt={item.status?.color ?? `var(--kind-${item.status?.kind ?? 'open'})`}
            >{item.status?.name ?? '—'}</span
          >
        {/if}
      {:else if c.kind === 'due' || c.kind === 'start'}
        {@const v = c.kind === 'due' ? item.due_at : item.start_at}
        {#if isArmed}
          <DatePicker
            label={c.kind === 'due' ? 'Due' : 'Start'}
            value={v}
            dateOnly={c.kind === 'due' ? item.due_date_only : undefined}
            onchange={(when) => save({ [c.kind === 'due' ? 'due_at' : 'start_at']: when })}
          />
        {:else if v}
          <span class="due" class:overdue={c.kind === 'due' && overdue}>{dueLabel(v, board.now, c.kind === 'due' ? item.due_date_only : undefined)}</span>
        {/if}
      {:else if c.kind === 'priority'}
        {#if isArmed}
          <select
            aria-label="Priority"
            class="prio-{item.priority ?? 'none'}"
            value={item.priority ?? ''}
            onchange={(e) => board.setPriority(item.id, (e.currentTarget.value || null) as Priority | null)}
          >
            <option value="">–</option>
            <option value="urgent">Urgent</option>
            <option value="high">High</option>
            <option value="normal">Normal</option>
            <option value="low">Low</option>
          </select>
        {:else}
          <span class="prio-{item.priority ?? 'none'}">{item.priority ? priorityLabel(item.priority) : ''}</span>
        {/if}
      {:else if c.kind === 'assignees'}
        {#if isArmed}
          <AssigneePicker assignees={item.assignees} onchange={(handles) => save({ assignees: handles })} />
        {:else}
          <Avatars people={item.assignees} />
        {/if}
      {:else if c.kind === 'tags'}
        {#if isArmed}
          <TagEditor tags={item.tags} onchange={(tags) => save({ tags })} />
        {:else}
          {#each item.tags as t (t)}<TagPill name={t} />{/each}
        {/if}
      {/if}
    </td>
  {/each}
</tr>
