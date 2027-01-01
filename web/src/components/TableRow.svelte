<script lang="ts">
  // One spreadsheet row of the Table layout. Cells show plain text until the row is hovered or
  // focused; then the editors mount (status and priority selects, date pickers, pickers for
  // people and tags), so a few hundred rows stay cheap.
  import { stamp } from '../lib/activity';
  import { saveControl } from '../lib/control';
  import { blockedTitle, compactPreview, dueLabel, isOpen, isOverdue, openBlockers } from '../lib/format';
  import { hoverRow, leaveRow } from '../lib/itemrow';
  import { priorityLabel } from '../lib/priority';
  import { neighbour } from '../lib/near.svelte';
  import { pointer } from '../lib/pointer.svelte';
  import { board } from '../lib/store.svelte';
  import type { CustomField, CustomFieldValue, Item, Priority } from '../lib/types';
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

  let {
    item,
    columns,
    columnWidths,
    hasFiller = false,
  }: { item: Item; columns: Column[]; columnWidths?: Record<string, number>; hasFiller?: boolean } = $props();

  const titleWidth = $derived(columnWidths?.title);

  const list = $derived(board.lists[item.list_id]);
  const closed = $derived(isClosed(item));
  const need = $derived(board.needFor(item));
  const overdue = $derived(isOverdue(item, board.now));
  const selected = $derived(board.selected.has(item.id));
  const canEdit = $derived(board.levelOn(item.list_id) === 'edit');
  let armed = $state(pointer.noHover);
  const isArmed = $derived(armed || pointer.noHover);
  let menuOpen = $state(false);
  let editingTitle = $state(false);
  let titleDraft = $state('');
  let editingDesc = $state(false);
  let descDraft = $state('');
  let focusedCfId = $state<string | null>(null);
  let cfDrafts = $state<Record<string, string>>({});

  function saveTitle() {
    if (!editingTitle) return;
    editingTitle = false;
    const t = titleDraft.trim();
    if (t && t !== item.title) void board.update(item.id, { title: t });
  }

  function startEditDesc() {
    if (!canEdit) {
      void board.open(item.id);
      return;
    }
    descDraft = item.body_md ?? '';
    editingDesc = true;
  }

  function saveDesc() {
    if (!editingDesc) return;
    editingDesc = false;
    const prev = item.body_md ?? '';
    if (descDraft !== prev) void board.update(item.id, { body_md: descDraft });
  }

  function cfVal(fieldId: string): CustomFieldValue {
    return item.custom_fields?.[fieldId] ?? null;
  }

  function cfStr(v: CustomFieldValue): string {
    return typeof v === 'string' ? v : '';
  }

  function cfNumStr(v: CustomFieldValue): string {
    return typeof v === 'number' ? String(v) : '';
  }

  async function commitCfText(field: CustomField) {
    if (focusedCfId === field.id) focusedCfId = null;
    const raw = cfDrafts[field.id] ?? cfStr(cfVal(field.id));
    delete cfDrafts[field.id];
    const next = raw.trim() === '' ? null : raw;
    const cur = cfVal(field.id);
    const prev = typeof cur === 'string' ? cur : null;
    if (next === prev) return;
    await save({ custom_fields: { [field.id]: next } });
  }

  async function commitCfNumber(field: CustomField) {
    if (focusedCfId === field.id) focusedCfId = null;
    const raw = (cfDrafts[field.id] ?? cfNumStr(cfVal(field.id))).trim();
    delete cfDrafts[field.id];
    const cur = cfVal(field.id);
    const prev = typeof cur === 'number' ? cur : null;
    let next: number | null;
    if (raw === '') {
      next = null;
    } else {
      const parsed = Number(raw);
      if (!Number.isFinite(parsed)) return;
      next = parsed;
    }
    if (next === prev) return;
    await save({ custom_fields: { [field.id]: next } });
  }

  const save = (changes: Record<string, unknown>) => board.update(item.id, changes);

  const INTERACTIVE = 'button, input, select, textarea, a, [role="button"], .picker-pop, .dd-panel, .menu-pop';

  function onRowClick(e: MouseEvent) {
    if (editingTitle || editingDesc) return;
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
      const row = e.currentTarget;
      neighbour('.grid-table tr.t-row', (el) => el === row, e.key === 'ArrowDown' ? 1 : -1)?.focus();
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
    hoverRow(item.id);
  }}
  onmouseleave={(e) => leaveRow(item.id, e.currentTarget)}
  onfocusin={() => {
    armed = true;
    board.focusId = item.id;
  }}
>
  <td
    class="t-title"
    class:col-resized={titleWidth !== undefined}
    style:--col-w={titleWidth !== undefined ? `${titleWidth}px` : undefined}
  >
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
    {@const colW = columnWidths?.[c.key]}
    <td
      class="t-cell t-{c.kind}"
      class:col-resized={colW !== undefined}
      style:--col-w={colW !== undefined ? `${colW}px` : undefined}
      data-col={c.key}
    >
      <div class="t-cell-in">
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
            float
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
        {#if item.assigned_hidden}<span class="team-pill" data-assigned-hidden>With the team</span>{/if}
        {#if isArmed}
          <AssigneePicker assignees={item.assignees} onchange={(handles) => save({ assignees: handles })} />
        {:else if item.assignees.length}
          <Avatars people={item.assignees} />
        {/if}
      {:else if c.kind === 'tags'}
        {#if isArmed}
          <TagEditor float tags={item.tags} onchange={(tags) => save({ tags })} />
        {:else}
          {#each item.tags as t (t)}<TagPill name={t} />{/each}
        {/if}
      {:else if c.kind === 'description'}
        {@const preview = compactPreview(item.body_md, 140)}
        {#if editingDesc}
          <!-- svelte-ignore a11y_autofocus -->
          <input
            type="text"
            class="t-desc-edit"
            aria-label="Description"
            autofocus
            bind:value={descDraft}
            onblur={saveDesc}
            onkeydown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                saveDesc();
              }
              if (e.key === 'Escape') {
                e.stopPropagation();
                editingDesc = false;
              }
            }}
          />
        {:else if canEdit}
          <button
            type="button"
            class="plain t-desc-btn"
            aria-label="Edit description"
            title={preview || 'Add description'}
            onclick={startEditDesc}
          >
            {#if preview}
              {preview}
            {:else if item.body_md === undefined && item.has_body}
              <span class="muted">…</span>
            {:else}
              <span class="muted">—</span>
            {/if}
          </button>
        {:else}
          <span class="t-desc-text" title={preview || undefined}>{preview || '—'}</span>
        {/if}
      {:else if c.kind === 'latest_comment'}
        {@const lc = item.latest_comment}
        {#if lc}
          {@const who = (lc.author_id ? board.accountName(lc.author_id) : undefined) ?? lc.author_handle ?? 'Someone'}
          {@const snippet = compactPreview(lc.snippet, 120)}
          <button
            type="button"
            class="plain t-comment-btn"
            title="{who} ({stamp(lc.created_at, board.now)}): {snippet}"
            onclick={() => void board.open(item.id)}
          >
            <span class="t-comment-author">{who}:</span>
            <span class="t-comment-body">{snippet}</span>
          </button>
        {:else if item.comment_count > 0 && lc === undefined}
          <span class="muted">…</span>
        {:else}
          <span class="muted">—</span>
        {/if}
      {:else if c.kind === 'custom' && c.field}
        {@const field = c.field}
        {@const val = cfVal(field.id)}
        {@const ownList = item.list_id === field.list_id}
        {#if !ownList}
          <span class="muted">—</span>
        {:else if field.field_type === 'checkbox'}
          <label class="t-cf-check">
            <input
              type="checkbox"
              aria-label={field.name}
              disabled={!canEdit}
              checked={val === true}
              onchange={(e) => {
                const el = e.currentTarget;
                const next = el.checked;
                const saved = () => cfVal(field.id) === true;
                void saveControl(el, saved, () => save({ custom_fields: { [field.id]: next } }));
              }}
            />
          </label>
        {:else if field.field_type === 'dropdown'}
          {#if isArmed && canEdit}
            <select
              class="t-cf-input"
              aria-label={field.name}
              value={cfStr(val)}
              onchange={(e) => {
                const el = e.currentTarget;
                const next = el.value || null;
                const saved = () => cfStr(cfVal(field.id));
                void saveControl(el, saved, () => save({ custom_fields: { [field.id]: next } }));
              }}
            >
              <option value="">—</option>
              {#each field.options ?? [] as opt (opt)}
                <option value={opt}>{opt}</option>
              {/each}
            </select>
          {:else}
            <span class={cfStr(val) ? 't-cf-val' : 'muted'}>{cfStr(val) || '—'}</span>
          {/if}
        {:else if field.field_type === 'number'}
          {#if isArmed && canEdit}
            <input
              type="number"
              step="any"
              class="t-cf-input"
              aria-label={field.name}
              placeholder="—"
              value={focusedCfId === field.id ? (cfDrafts[field.id] ?? '') : cfNumStr(val)}
              onfocus={() => {
                focusedCfId = field.id;
                cfDrafts[field.id] = cfNumStr(val);
              }}
              oninput={(e) => (cfDrafts[field.id] = e.currentTarget.value)}
              onblur={() => void commitCfNumber(field)}
              onkeydown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.currentTarget.blur();
                }
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  focusedCfId = null;
                  delete cfDrafts[field.id];
                  e.currentTarget.blur();
                }
              }}
            />
          {:else}
            <span class={cfNumStr(val) ? 't-cf-val' : 'muted'}>{cfNumStr(val) || '—'}</span>
          {/if}
        {:else if field.field_type === 'text'}
          {#if isArmed && canEdit}
            <input
              type="text"
              class="t-cf-input"
              aria-label={field.name}
              placeholder="—"
              maxlength="2000"
              value={focusedCfId === field.id ? (cfDrafts[field.id] ?? '') : cfStr(val)}
              onfocus={() => {
                focusedCfId = field.id;
                cfDrafts[field.id] = cfStr(val);
              }}
              oninput={(e) => (cfDrafts[field.id] = e.currentTarget.value)}
              onblur={() => void commitCfText(field)}
              onkeydown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.currentTarget.blur();
                }
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  focusedCfId = null;
                  delete cfDrafts[field.id];
                  e.currentTarget.blur();
                }
              }}
            />
          {:else}
            <span class={cfStr(val) ? 't-cf-val' : 'muted'} title={cfStr(val) || undefined}>{cfStr(val) || '—'}</span>
          {/if}
        {/if}
      {/if}
      </div>
    </td>
  {/each}
  {#if hasFiller}<td class="t-fill" aria-hidden="true"></td>{/if}
</tr>
