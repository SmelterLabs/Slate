<script lang="ts">
  // Subtasks as ClickUp shows them: a small table with a completion circle, status, assignees,
  // due date and priority, a progress count, and an inline row to add one (one POST each).
  import { statusColor } from '../../lib/activity';
  import { priorityLong } from '../../lib/priority';
  import { draftKey } from '../../lib/drafts';
  import { persisted } from '../../lib/drafts.svelte';
  import { dueLabel, isOverdue } from '../../lib/format';
  import { parseQuickAdd } from '../../lib/quickadd';
  import { board } from '../../lib/store.svelte';
  import type { ItemDetail } from '../../lib/types';
  import Avatars from '../Avatars.svelte';
  import Icon from '../Icon.svelte';

  let { item, adding = $bindable(false), canAdd = true }: { item: ItemDetail; adding?: boolean; canAdd?: boolean } = $props();

  const draft = persisted(() => draftKey.subtask(item.id));
  let input = $state<HTMLInputElement>();
  const subs = $derived(item.subtasks);
  const closed = $derived(subs.filter((s) => s.status?.kind === 'done' || s.status?.kind === 'cancelled').length);
  let hideClosed = $state(false);
  const shown = $derived(hideClosed ? subs.filter((s) => s.status?.kind !== 'done' && s.status?.kind !== 'cancelled') : subs);

  $effect(() => {
    if (adding) queueMicrotask(() => input?.focus());
  });

  const parseSubtask = (line: string) =>
    parseQuickAdd(line, board.now, board.me?.account.handle, { allowList: false, allowRepeat: false });
  const parsed = $derived(parseSubtask(draft.value));

  async function add(e: SubmitEvent) {
    e.preventDefault();
    const t = draft.value.trim();
    if (!t) return;
    draft.value = '';
    const q = parseSubtask(t);
    await board.addSubtask(item.id, q.title ? q : t);
    input?.focus();
  }

  async function onPaste(e: ClipboardEvent) {
    const text = e.clipboardData?.getData('text/plain');
    if (!text) return;
    const lines = text
      .split(/\r?\n/)
      .map((l) => l.replace(/^\s*(?:[-*•]\s*(?:\[[ xX]?\]\s*)?|\d+[.)]\s+)/, '').trim())
      .filter(Boolean);
    if (lines.length <= 1) return;
    e.preventDefault();
    for (const line of lines) {
      const q = parseSubtask(line);
      await board.addSubtask(item.id, q.title ? q : line, { refresh: false });
    }
    await board.refreshDetail();
    input?.focus();
  }
</script>

{#if subs.length || adding || draft.value}
  <section class="block" aria-label="Subtasks">
    <header>
      <h3><Icon name="subtask" size={16} /> Subtasks</h3>
      {#if subs.length}
        <span class="progress" title="{closed} of {subs.length} closed">
          <span class="bar"><span style="width: {(100 * closed) / subs.length}%"></span></span>
          {closed}/{subs.length}
        </span>
        {#if closed}
          <button class="link small" onclick={() => (hideClosed = !hideClosed)}>{hideClosed ? 'Show closed' : 'Hide closed'}</button>
        {/if}
      {/if}
    </header>
    <ul class="rows">
      {#each shown as sub (sub.id)}
        {@const done = sub.status?.kind === 'done'}
        <li class:done>
          <button
            class="circle"
            class:on={done}
            aria-label={done ? `Reopen ${sub.title}` : `Complete ${sub.title}`}
            onclick={() => board.toggleComplete(sub.id).then(() => board.refreshDetail())}
            ><Icon name="check" size={11} /></button
          >
          <span class="sdot" style="background: {statusColor(sub.status)}" title={sub.status?.name}></span>
          <button class="title" onclick={() => board.open(sub.id)}>{sub.title}</button>
          {#if sub.subtask_count}<span class="nested" title="{sub.subtask_count} subtasks of its own (open it)"><Icon name="subtask" size={11} /> {sub.subtask_count}</span>{/if}
          <span class="meta">
            <Avatars people={sub.assignees} />
            {#if sub.due_at}
              <span class="due" class:overdue={isOverdue(sub, board.now)}>{dueLabel(sub.due_at, board.now, sub.due_date_only)}</span>
            {/if}
            {#if sub.priority}
              <span class="flag" style="color: var(--prio-{sub.priority}-ink)" title="{priorityLong(sub.priority)}"
                ><Icon name="flag" size={13} /></span
              >
            {/if}
          </span>
        </li>
      {/each}
    </ul>
    {#if canAdd}
    <form onsubmit={add} class="add">
      <Icon name="plus" size={14} />
      <input
        bind:this={input}
        aria-label="Add subtask"
        placeholder="Add a subtask… (supports #tag, @handle, due dates, or multi-line paste)"
        bind:value={draft.value}
        onpaste={onPaste}
        onblur={() => !draft.value && (adding = false)}
        onkeydown={(e) => {
          if (e.key === 'Escape') {
            e.stopPropagation();
            draft.value = '';
            input?.blur();
          }
        }}
      />
    </form>
    {#if parsed.priority || parsed.tags.length || parsed.assignees.length || parsed.due || parsed.start}
      <div class="sub-preview" aria-live="polite">
        {#if parsed.priority}<span class="chip prio-{parsed.priority}">{priorityLong(parsed.priority)}</span>{/if}
        {#each parsed.tags as t (t)}<span class="chip">#{t}</span>{/each}
        {#each parsed.assignees as a (a)}<span class="chip">@{a}</span>{/each}
        {#if parsed.due}<span class="chip">due {parsed.due.replace('T', ' ')}</span>{/if}
        {#if parsed.start}<span class="chip">starts {parsed.start.replace('T', ' ')}</span>{/if}
      </div>
    {/if}
    {/if}
  </section>
{/if}

<style>
  .rows {
    list-style: none;
    margin: 0;
    padding: 0;
    border: 1px solid var(--line);
    border-radius: 8px;
    overflow: hidden;
  }
  .rows:empty {
    display: none;
  }
  li {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 10px;
    border-top: 1px solid var(--line);
    font-size: 13.5px;
  }
  li:first-child {
    border-top: 0;
  }
  li:hover {
    background: var(--card-hover);
  }
  .nested {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    color: var(--muted);
    font-size: 12px;
  }
  li.done .title {
    color: var(--muted);
    text-decoration: line-through;
  }
  .circle {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    border: 1.5px solid var(--muted);
    background: none;
    padding: 0;
    color: transparent;
    display: inline-grid;
    place-items: center;
    flex: none;
  }
  .circle:hover {
    border-color: var(--kind-done);
    color: var(--done-ink);
  }
  .circle.on {
    background: var(--kind-done);
    border-color: var(--kind-done);
    color: var(--on-bright);
  }
  .sdot {
    width: 8px;
    height: 8px;
    border-radius: 2px;
    flex: none;
  }
  .title {
    flex: 1;
    min-width: 0;
    text-align: left;
    border: 0;
    background: none;
    padding: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .title:hover {
    color: var(--accent-ink);
  }
  .meta {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    color: var(--muted);
    font-size: 12px;
  }
  .due.overdue {
    color: var(--danger-ink);
  }
  .flag {
    display: inline-flex;
  }
  .add {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 6px;
    color: var(--muted);
    padding-left: 10px;
  }
  .add input {
    flex: 1;
    border: 0;
    background: none;
    padding: 6px 0;
  }
  .add input:focus {
    outline: none;
  }
</style>
