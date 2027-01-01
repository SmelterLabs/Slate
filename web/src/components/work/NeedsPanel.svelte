<script lang="ts">
  // "Needs you" on My Work and the Inbox (grouped by reason), and in the bottom-right pill's
  // pop-up (rows): each card that waits on the viewer, colored by why
  // (lib/attention.ts), with the agent's note, the one action that moves it on, and "Show on
  // board", which points at the card where it sits instead of opening it.
  import { countBy, needLabel, NEEDS, type Attention, type Need, type ProjectNeed } from '../../lib/attention';
  import { replied } from '../../lib/conversation';
  import { ago, dueLabel } from '../../lib/format';
  import { board } from '../../lib/store.svelte';
  import { task } from '../../lib/task.svelte';
  import type { Item } from '../../lib/types';
  import { APPROVE_CLOSE } from '../../lib/words';
  import Icon, { type IconName } from '../Icon.svelte';

  let {
    layout = 'rows',
    items,
    assigned = [],
    showProjects = true,
    heading = 'Needs you',
    emptyText,
  }: {
    layout?: 'rows' | 'groups';
    items?: Attention[];
    assigned?: Item[];
    showProjects?: boolean;
    heading?: string;
    emptyText?: string;
  } = $props();

  const list = $derived(items ?? board.needsMe);
  const counts = $derived(countBy(list));
  const seenIds = $derived(new Set(list.map((a) => a.item.id)));
  const extraAssigned = $derived(assigned.filter((i) => !seenIds.has(i.id)));
  const LABEL = $derived(
    Object.fromEntries(NEEDS.map((n) => [n.key, needLabel(n.key, board.me?.account.display_name)])) as Record<Need, string>,
  );
  const ICON: Record<Need, IconName> = { waiting: 'hourglass', blocked: 'alert', asked: 'at', review: 'eye', finished: 'check', stalled: 'clock' };

  function when(a: Attention): string {
    return ago(a.item.agent?.at ?? a.item.updated_at, board.now);
  }
  function runStalled(e: MouseEvent, a: Attention) {
    e.stopPropagation();
    void board.runAction(a.item);
  }
  function openAction(a: Attention) {
    if (a.need === 'waiting' || a.need === 'asked') {
      const viewer = board.me?.account.id;
      const commentId =
        a.need === 'waiting' && viewer && a.item.waiting_on_account_id === viewer
          ? (a.item.ask?.comment_id ?? null)
          : null;
      task.focusAnswer(a.item.id, commentId);
    }
    void board.open(a.item.id);
  }
  const NO_NEXT = 'Project with no next step';
  const projects = $derived(showProjects ? (board.projectNeeds ?? []) : []);
  const total = $derived(list.length + extraAssigned.length + projects.length);
  const groups = $derived(
    NEEDS.map((n) => ({ ...n, label: LABEL[n.key], rows: list.filter((a) => a.need === n.key) })).filter((g) => g.rows.length),
  );
</script>

{#snippet action(a: Attention)}
  {#if a.need === 'finished' || a.need === 'review'}
    <button type="button" class="nd-act" data-approve onclick={(e) => {
      e.stopPropagation();
      void board.toggleComplete(a.item.id);
    }}>{APPROVE_CLOSE}</button>
  {:else if a.need === 'asked'}
    <button type="button" class="nd-act ghost" data-need-open="reply" onclick={() => openAction(a)}>Reply →</button>
  {:else if a.need === 'waiting'}
    <button type="button" class="nd-act ghost" data-need-open="answer" onclick={() => openAction(a)}>Answer →</button>
  {:else if a.need === 'stalled'}
    {#if board.canRun(a.item)}
      <button type="button" class="nd-act" data-stalled-run onclick={(e) => runStalled(e, a)}>{board.runLabel(a.item)}</button>
    {:else}
      <button type="button" class="nd-act ghost" data-need-open="open" onclick={() => openAction(a)}>Open →</button>
    {/if}
  {:else}
    <button type="button" class="nd-act ghost" data-need-open="unblock" onclick={() => openAction(a)}>Unblock →</button>
  {/if}
{/snippet}

{#snippet row(a: Attention)}
  {@const viewer = board.me?.account.id}
  {@const ask = viewer && a.item.waiting_on_account_id === viewer ? a.item.ask : null}
  {@const questions = ask?.questions ?? []}
  {@const options = questions.length === 1 ? questions[0].options : []}
  {@const by = ask?.by_id ?? a.item.agent?.by}
  {@const who = by ? board.accountName(by) : null}
  {@const note = a.need === 'review' || a.need === 'finished'
    ? a.item.standing?.line || a.item.agent?.note
    : (a.item.ask && !ask) || replied(a.item) ? null : a.item.agent?.note}
  <div
    class="nd-row need-{a.need}"
    class:has-opts={options.length > 0}
    role="listitem"
    data-item={a.item.id}
    data-need={a.need}
  >
    <button class="nd-main" onclick={() => board.open(a.item.id)}>
      <span class="nd-top">
        <span class="nd-chip"><Icon name={ICON[a.need]} size={11} />{LABEL[a.need]}</span>
        {#if ask}
          <span class="nd-title" data-ask-question>{ask.question}</span>
        {:else}
          <span class="nd-title">{a.item.title}</span>
        {/if}
      </span>
      <span class="nd-meta">
        {#if ask}
          {#if who}<Icon name="robot" size={11} /><b>{who}</b><span class="nd-note">{a.item.title}</span>{:else}<span>{a.item.title}</span>{/if}
        {:else if who}<Icon name="robot" size={11} /><b>{who}</b>{#if note}<span class="nd-note">{note}</span>{/if}{:else}<span
            >{board.lists[a.item.list_id]?.name ?? ''}</span
          >{/if}
      </span>
    </button>
    <span class="nd-when">{when(a)}</span>
    <button
      class="nd-show"
      title="Show on board"
      aria-label="Show on board: {a.item.title}"
      data-show-on-board
      onclick={() => board.showOnBoard(a.item.id)}
      ><Icon name="board" size={15} /><span class="nd-show-text">Show on board</span></button
    >
    {#if ask && options.length}
      {@const answering = !!task.answering?.[ask.comment_id]}
      <span class="nd-opts">
        {#each options as option}
          <button class="nd-act" data-answer-option={option} disabled={answering} onclick={(e) => {
            e.stopPropagation();
            void task.answer(ask.comment_id, option);
          }}>{option}</button>
        {/each}
      </span>
    {:else}
      {@render action(a)}
    {/if}
  </div>
{/snippet}

{#snippet assignedRow(item: Item)}
  <div class="nd-row need-assigned" role="listitem" data-item={item.id} data-need="assigned">
    <button class="nd-main" onclick={() => void board.open(item.id)}>
      <span class="nd-top">
        <span class="nd-chip"><Icon name="user" size={11} />Assigned to you</span>
        <span class="nd-title">{item.title}</span>
      </span>
      <span class="nd-meta">
        <span>{board.lists[item.list_id]?.name ?? ''}</span>
        {#if item.due_at}<span class="nd-note">Due {dueLabel(item.due_at, board.now, item.due_date_only)}</span>{/if}
      </span>
    </button>
    <span class="nd-when">{ago(item.updated_at, board.now)}</span>
    <button
      class="nd-show"
      title="Show on board"
      aria-label="Show on board: {item.title}"
      data-show-on-board
      onclick={() => board.showOnBoard(item.id)}
      ><Icon name="board" size={15} /><span class="nd-show-text">Show on board</span></button
    >
    <button type="button" class="nd-act ghost" data-need-open="open" onclick={() => void board.open(item.id)}>Open →</button>
  </div>
{/snippet}

{#snippet projectRow(p: ProjectNeed)}
  <div class="nd-row need-blocked" role="listitem" data-project-need={p.section.id}>
    <a class="nd-main" href="#/section/{p.section.id}">
      <span class="nd-top">
        <span class="nd-chip"><Icon name="alert" size={11} />{NO_NEXT}</span>
        <span class="nd-title">{p.section.name}</span>
      </span>
      <span class="nd-meta">Give one open card an owner and a due date, or stop tracking this as a project.</span>
    </a>
    <button class="nd-act" data-not-project onclick={() => void board.updateSection(p.section.id, { project: false })}>Not a project</button>
  </div>
{/snippet}

{#if total}
  <section class="needs layout-{layout}" aria-label={heading} data-needs={total}>
    <header class="nd-head">
      <h2><span class="nd-pulse" aria-hidden="true"></span>{heading} <span class="nd-n">{total}</span></h2>
      {#if layout === 'rows'}
        <span class="nd-legend">
          {#each NEEDS as n (n.key)}
            {#if counts[n.key]}<span class="need-{n.key}"><i></i>{counts[n.key]} {LABEL[n.key]}</span>{/if}
          {/each}
          {#if extraAssigned.length}<span class="need-assigned"><i></i>{extraAssigned.length} Assigned to you</span>{/if}
          {#if projects.length}<span class="need-blocked"><i></i>{projects.length} {NO_NEXT}</span>{/if}
        </span>
      {/if}
    </header>

    {#if layout === 'groups'}
      {#each groups as g (g.key)}
        <div class="nd-group need-{g.key}">
          <h3><i></i>{g.label} <span>{g.rows.length}</span></h3>
          <div role="list">{#each g.rows as a (a.item.id)}{@render row(a)}{/each}</div>
        </div>
      {/each}
      {#if extraAssigned.length}
        <div class="nd-group need-assigned">
          <h3><i></i>Assigned to you <span>{extraAssigned.length}</span></h3>
          <div role="list">{#each extraAssigned as item (item.id)}{@render assignedRow(item)}{/each}</div>
        </div>
      {/if}
      {#if projects.length}
        <div class="nd-group need-blocked">
          <h3><i></i>{NO_NEXT} <span>{projects.length}</span></h3>
          <div role="list">{#each projects as p (p.section.id)}{@render projectRow(p)}{/each}</div>
        </div>
      {/if}
    {:else}
      <div role="list">
        {#each list as a (a.item.id)}{@render row(a)}{/each}
        {#each extraAssigned as item (item.id)}{@render assignedRow(item)}{/each}
        {#each projects as p (p.section.id)}{@render projectRow(p)}{/each}
      </div>
    {/if}
  </section>
{:else if emptyText}
  <section class="needs needs-empty layout-{layout}" aria-label={heading} data-needs={0}>
    <p class="nd-empty-text muted">{emptyText}</p>
  </section>
{/if}

<style>
  .needs {
    --t-waiting: var(--need-waiting);
    --t-blocked: var(--need-blocked);
    --t-asked: var(--need-asked);
    --t-review: var(--need-review);
    --t-finished: var(--need-finished);
    --t-stalled: var(--need-stalled);
    border: 1px solid var(--line);
    border-radius: 12px;
    background: var(--panel);
    padding: 12px 12px 8px;
    margin-bottom: 16px;
    container: needs / inline-size;
  }
  .need-waiting,
  .need-blocked {
    --tone: var(--t-waiting);
    --ink: var(--danger-ink);
  }
  .need-asked {
    --tone: var(--t-asked);
    --ink: var(--accent-ink);
  }
  .need-assigned {
    --tone: var(--t-asked);
    --ink: var(--accent-ink);
  }
  .needs-empty {
    padding: 10px 14px;
  }
  .nd-empty-text {
    margin: 0;
    font-size: var(--fs-sm);
  }
  .need-review {
    --tone: var(--t-review);
    --ink: var(--review-ink);
  }
  .need-finished {
    --tone: var(--t-finished);
    --ink: var(--done-ink);
  }
  .need-stalled {
    --tone: var(--t-stalled);
    --ink: var(--muted);
  }
  .nd-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    margin-bottom: 8px;
  }
  h2 {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.95rem;
    margin: 0;
  }
  .nd-n {
    font-size: 12px;
    font-weight: 700;
    padding: 1px 7px;
    border-radius: 999px;
    background: color-mix(in srgb, var(--prio-high) 22%, transparent);
    color: var(--text);
  }
  .nd-pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--prio-high);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--prio-high) 25%, transparent);
  }
  .nd-legend {
    display: flex;
    gap: 12px;
    font-size: 12px;
    color: var(--muted);
  }
  .nd-legend span {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .nd-legend i,
  .nd-group h3 i {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--tone);
  }
  .nd-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 7px 8px 7px 12px;
    margin: 0 -4px;
    border-radius: 8px;
    position: relative;
  }
  .nd-row::before {
    content: '';
    position: absolute;
    left: 2px;
    top: 8px;
    bottom: 8px;
    width: 3px;
    border-radius: 2px;
    background: var(--tone);
  }
  .nd-row:hover {
    background: var(--card-hover);
  }
  .nd-main {
    all: unset;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
    flex: 1;
  }
  .nd-top {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .nd-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex: none;
    font-size: 11px;
    font-weight: 600;
    padding: 1px 7px;
    border-radius: 999px;
    color: var(--ink);
    background: color-mix(in srgb, var(--tone) 14%, transparent);
    border: 1px solid color-mix(in srgb, var(--tone) 35%, transparent);
  }
  .nd-title {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .nd-meta {
    display: flex;
    align-items: center;
    gap: 5px;
    font-size: 12px;
    color: var(--muted);
    min-width: 0;
  }
  .nd-meta b {
    color: var(--text);
    font-weight: 600;
  }
  .nd-note {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }
  .nd-meta .nd-note::before {
    content: '· ';
  }
  .nd-when {
    flex: none;
    font-size: 12px;
    color: var(--faint);
  }
  .nd-show {
    flex: none;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    min-width: 28px;
    min-height: 28px;
    padding: 0 6px;
    border: 0;
    border-radius: 6px;
    font: inherit;
    font-size: 12px;
    color: var(--muted);
    background: none;
    cursor: pointer;
  }
  .nd-show:hover {
    color: var(--text);
    background: color-mix(in srgb, var(--tone) 16%, transparent);
  }
  .nd-show-text {
    display: none;
  }
  @container needs (min-width: 640px) {
    .nd-show-text {
      display: inline;
    }
  }
  .nd-meta .nd-when {
    margin-left: auto;
  }
  .nd-row .nd-act {
    min-width: 118px;
    text-align: center;
  }
  .nd-row.has-opts {
    flex-wrap: wrap;
    row-gap: 6px;
  }
  .nd-opts {
    display: flex;
    gap: 6px;
    flex: 1 0 100%;
    flex-wrap: wrap;
    min-width: 0;
  }
  .nd-opts .nd-act {
    min-width: 0;
    min-height: 28px;
    max-width: 100%;
    white-space: normal;
    text-align: left;
  }
  .nd-act {
    flex: none;
    font: inherit;
    font-size: 12px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 6px;
    border: 1px solid color-mix(in srgb, var(--tone) 55%, transparent);
    background: color-mix(in srgb, var(--tone) 16%, transparent);
    color: var(--text);
    cursor: pointer;
  }
  .nd-act:hover:not(:disabled) {
    background: color-mix(in srgb, var(--tone) 28%, transparent);
  }
  .nd-act:disabled {
    opacity: 0.55;
    cursor: not-allowed;
  }
  @media (pointer: coarse) {
    .nd-row .nd-act {
      min-height: 36px;
    }
  }
  @media (pointer: coarse), (max-width: 720px) {
    .nd-show {
      min-width: 44px;
      min-height: 44px;
    }
  }
  .nd-act.ghost {
    border-color: transparent;
    background: none;
    color: var(--ink);
  }
  .nd-act.ghost:hover:not(:disabled) {
    background: color-mix(in srgb, var(--tone) 14%, transparent);
  }
  /* groups */
  /* the group's heading already says why */
  .nd-group .nd-chip {
    display: none;
  }
  .nd-group + .nd-group {
    margin-top: 6px;
  }
  .nd-group h3 {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    color: var(--ink);
    margin: 6px 0 2px;
  }
  .nd-group h3 span {
    color: var(--muted);
  }
  @media (max-width: 720px) {
    .nd-legend {
      display: none;
    }
    .nd-row {
      flex-wrap: wrap;
      row-gap: 6px;
    }
    /* the first line: the card and Show on board; its action or answers go under them */
    .nd-main {
      flex-basis: calc(100% - 54px);
    }
    .nd-top {
      flex-wrap: wrap;
      row-gap: 3px;
    }
    .nd-title {
      white-space: normal;
    }
    .nd-row > .nd-when {
      display: none;
    }
    .nd-row .nd-act {
      min-width: 0;
    }
  }
</style>
