<script lang="ts">
  import { tick } from 'svelte';
  import { matchList, noteHelp, parseQuickAdd } from '../lib/quickadd';
  import { priorityLabel } from '../lib/priority';
  import { draftKey } from '../lib/drafts';
  import { persisted } from '../lib/drafts.svelte';
  import { describeRrule, shortDate } from '../lib/format';
  import { trapFocus } from '../lib/focustrap';
  import { board } from '../lib/store.svelte';
  import { share } from '../lib/share.svelte';
  import type { Scope } from '../lib/views';
  import AiToggle from './AiToggle.svelte';
  import Icon from './Icon.svelte';

  // When AI add is on, a list page defaults to locking AI to that list (while keeping Auto
  // selectable); wide scopes default to Auto (Claude routes across all editable lists).
  // When AI add is off, plain quick add targets the current list or the view's remembered list.
  let { scope, viewKey }: { scope: Scope; viewKey: string } = $props();

  const draft = persisted(() => draftKey.quickAdd());
  let busy = $state(false);
  let picked = $state<string | null>(null);
  let aiPicked = $state<string | null>(null);
  let submitError = $state<string | null>(null);
  let narrow = $state(typeof window !== 'undefined' && !!window.matchMedia?.('(max-width: 760px)').matches);
  let sheetOpen = $state(false);
  const aiLocked = $derived(aiPicked ?? (scope.kind === 'list' ? scope.id : ''));
  const ai = $derived(board.aiAddOn && board.aiReady);
  const parsed = $derived(parseQuickAdd(ai ? '' : draft.value));
  // "~bills" sends the item to that list in plain quick add, whatever the picker says.
  const named = $derived(parsed.list ? matchList(parsed.list, Object.values(board.lists)) : null);
  const listId = $derived(named?.id ?? picked ?? board.quickAddList(viewKey, scope));
  const defaultInboxId = $derived(board.workspaceInboxList());
  const defaultInboxName = $derived(defaultInboxId ? board.lists[defaultInboxId]?.name ?? 'Todo' : 'Auto');
  // A list with a note says what belongs in it, right where a card is filed.
  const activeListForHelp = $derived(ai ? (aiLocked || null) : listId);
  const help = $derived(activeListForHelp ? noteHelp(board.lists[activeListForHelp]?.note_md) : null);
  const defaultPlaceholder = $derived(
    narrow
      ? (ai ? 'Describe a task…' : 'Add a task…')
      : (ai
          ? 'Describe the task — AI picks the list, dates, repeats & details   (c)'
          : 'Add an item…  tomorrow 4pm  #tag  !high  @my-agent  ~list  every monday   (c)'),
  );

  const plainChoices = $derived(
    scope.kind === 'list'
      ? []
      : board.sections
          .filter((s) => scope.kind === 'everything' || s.id === scope.id)
          .map((s) => ({ section: s, lists: board.listsOf(s.id).filter((l) => board.levelOn(l.id) === 'edit') }))
          .filter((c) => c.lists.length),
  );
  const allChoices = $derived(
    board.sections
      .map((s) => ({ section: s, lists: board.listsOf(s.id).filter((l) => board.levelOn(l.id) === 'edit') }))
      .filter((c) => c.lists.length),
  );

  let lastResetKey: string | null = null;
  $effect(() => {
    const key = `${viewKey}|${scope.kind}|${scope.kind === 'list' ? scope.id : ''}`;
    if (lastResetKey === null) {
      lastResetKey = key;
      return;
    }
    if (key === lastResetKey) return;
    lastResetKey = key;
    picked = null;
    aiPicked = null;
    submitError = null;
  });

  $effect(() => {
    void draft.value;
    void ai;
    submitError = null;
  });

  $effect(() => {
    if (typeof window === 'undefined' || !window.matchMedia) return;
    const mq = window.matchMedia('(max-width: 760px)');
    narrow = mq.matches;
    const onChange = (e: MediaQueryListEvent) => (narrow = e.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  });

  // A share from the phone's share sheet: the title lands in the box once, the link (and any
  // text) rides along as the description until the item is filed or the chip is dropped.
  let input = $state<HTMLInputElement>();
  async function openSheet() {
    sheetOpen = true;
    await tick();
    input?.focus();
  }
  $effect(() => {
    if (share.line === null) return;
    draft.value = share.line;
    share.line = null;
    if (narrow) void openSheet();
    else input?.focus();
  });
  $effect(() => {
    if (!narrow) sheetOpen = false;
  });
  const shareNote = $derived(share.body?.split('\n')[0] ?? '');

  function whenLabel(v: string): string {
    const [date, time] = v.split('T');
    const day = shortDate(`${date}T12:00:00Z`);
    if (!time) return day;
    const [h, m] = time.split(':').map(Number);
    const hour = h % 12 || 12;
    return `${day} ${hour}${m ? `:${String(m).padStart(2, '0')}` : ''}${h < 12 ? 'am' : 'pm'}`;
  }

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (ai) {
      const text = [draft.value.trim(), share.body ?? ''].filter(Boolean).join('\n\n');
      if (!text || busy) return;
      const target = aiLocked || null;
      busy = true;
      if (await board.aiAdd(target, text, {}, { route: !target })) {
        draft.value = '';
        share.body = null;
        sheetOpen = false;
      }
      busy = false;
      return;
    }
    if (parsed.list && !named) {
      submitError = `No list matches “~${parsed.list}”. Pick an existing list or remove ~${parsed.list}.`;
      input?.focus();
      return;
    }
    if (!parsed.title || busy || !listId) return;
    submitError = null;
    busy = true;
    const extra = share.body ? { body_md: share.body } : {};
    if (await board.quickAdd(listId, parsed, extra)) {
      draft.value = '';
      share.body = null;
      sheetOpen = false;
    }
    busy = false;
  }
</script>

{#snippet formBody(inSheet: boolean)}
<form class="quick-add" class:wide={ai || scope.kind !== 'list'} class:in-sheet={inSheet} onsubmit={submit}>
  <div class="qa-row">
    {#if ai}
      <select
        aria-label="Add to list"
        value={aiLocked}
        disabled={busy}
        onchange={(e) => {
          aiPicked = e.currentTarget.value;
        }}
      >
        <option value="">Auto ({defaultInboxName})</option>
        {#each allChoices as c (c.section.id)}
          <optgroup label={c.section.name}>
            {#each c.lists as l (l.id)}<option value={l.id}>{l.name}</option>{/each}
          </optgroup>
        {/each}
      </select>
    {:else if scope.kind !== 'list'}
      <select
        aria-label="Add to list"
        value={listId ?? ''}
        onchange={(e) => {
          picked = e.currentTarget.value;
          board.rememberQuickAddList(viewKey, picked);
        }}
      >
        {#each plainChoices as c (c.section.id)}
          <optgroup label={c.section.name}>
            {#each c.lists as l (l.id)}<option value={l.id}>{l.name}</option>{/each}
          </optgroup>
        {/each}
      </select>
    {/if}
    <input
      id="quick-add"
      class:error={!!submitError}
      aria-label="Quick add"
      aria-invalid={submitError ? 'true' : undefined}
      aria-describedby={submitError ? 'quick-add-error' : undefined}
      placeholder={help ?? defaultPlaceholder}
      bind:value={draft.value}
      bind:this={input}
      disabled={busy}
    />
    <AiToggle />
  </div>
  {#if submitError}
    <p id="quick-add-error" class="qa-error" role="alert">{submitError}</p>
  {/if}
  {#if draft.value.trim() || share.body || busy}
    <div class="qa-preview" aria-live="polite">
      {#if share.body}
        <span class="chip" title={share.body}>+ note: {shareNote}</span>
        <button type="button" class="link small" onclick={() => (share.body = null)}>drop the note</button>
      {/if}
      {#if ai}
        <span class="chip">
          {#if busy}
            ✨ Filing with AI…
          {:else if aiLocked}
            ✨ AI will fill in title, owner, dates & repeats in {board.lists[aiLocked]?.name ?? 'list'}
          {:else}
            ✨ AI will route to the right list (default {defaultInboxName}) & fill in dates, repeats and details
          {/if}
        </span>
      {/if}
      {#if parsed.priority}<span class="chip prio-{parsed.priority}">{priorityLabel(parsed.priority)}</span>{/if}
      {#each parsed.tags as t (t)}<span class="chip">#{t}</span>{/each}
      {#each parsed.assignees as a (a)}<span class="chip">@{a}</span>{/each}
      {#if parsed.due}<span class="chip">due {whenLabel(parsed.due)}</span>{/if}
      {#if parsed.start}<span class="chip">starts {whenLabel(parsed.start)}</span>{/if}
      {#if parsed.rrule}<span class="chip">↻ {describeRrule(parsed.rrule)}</span>{/if}
      {#if parsed.list}
        <span class="chip" class:warn={!named}>{named ? `→ ${named.name}` : `no list “${parsed.list}”`}</span>
      {/if}
    </div>
  {/if}
  {#if inSheet}
    <div class="qa-sheet-actions">
      <button type="button" class="secondary" onclick={() => (sheetOpen = false)}>Cancel</button>
      <button type="submit" class="primary" disabled={busy || !draft.value.trim()}>
        {busy ? 'Adding…' : 'Add task'}
      </button>
    </div>
  {/if}
</form>
{/snippet}

{#if narrow}
  <div class="qa-mobile-bar">
    <button
      id="quick-add-trigger"
      type="button"
      class="qa-mobile-trigger"
      onclick={() => void openSheet()}
    >
      <Icon name="plus" size={15} />
      <span>{draft.value.trim() ? 'Resume task draft…' : 'Task'}</span>
    </button>
  </div>
  {#if sheetOpen}
    <div
      class="qa-sheet-scrim"
      role="presentation"
      onclick={() => (sheetOpen = false)}
    ></div>
    <div
      class="qa-sheet"
      role="dialog"
      aria-modal="true"
      aria-label="Add task"
      tabindex="-1"
      use:trapFocus={{ onescape: () => (sheetOpen = false) }}
    >
      <div class="qa-sheet-head">
        <strong>New task</strong>
        <button type="button" class="icon" aria-label="Close" onclick={() => (sheetOpen = false)}>
          <Icon name="x" size={16} />
        </button>
      </div>
      {@render formBody(true)}
    </div>
  {/if}
{:else}
  {@render formBody(false)}
{/if}

<style>
  .qa-mobile-bar {
    display: flex;
    align-items: center;
  }
  .qa-mobile-trigger {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 6px 14px;
    min-height: 36px;
    border-radius: var(--radius-pill);
    background: var(--accent-fill);
    color: var(--on-accent-fill);
    font-weight: 600;
    font-size: var(--fs-sm);
    box-shadow: var(--shadow-sm);
  }
  .qa-sheet-scrim {
    position: fixed;
    inset: 0;
    z-index: calc(var(--z-sheet) - 1);
    background: var(--scrim);
  }
  .qa-sheet {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: var(--z-sheet);
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 14px 16px calc(16px + env(safe-area-inset-bottom, 0px));
    background: var(--surface-float);
    -webkit-backdrop-filter: var(--surface-float-blur);
    backdrop-filter: var(--surface-float-blur);
    border-top: var(--border-card);
    border-radius: var(--radius-lg) var(--radius-lg) 0 0;
    box-shadow: var(--shadow-float-modal);
  }
  .qa-sheet-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  .qa-sheet-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
    margin-top: 8px;
  }
  .quick-add.in-sheet .qa-row {
    flex-wrap: wrap;
  }
  .quick-add.in-sheet .qa-row select {
    max-width: 100%;
    flex: 1 1 100%;
  }
</style>
