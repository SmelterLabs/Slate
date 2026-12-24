<script lang="ts">
  import { matchList, noteHelp, parseQuickAdd } from '../lib/quickadd';
  import { priorityLabel } from '../lib/priority';
  import { draftKey } from '../lib/drafts';
  import { persisted } from '../lib/drafts.svelte';
  import { describeRrule, whenDate } from '../lib/format';
  import { isBareDate } from '../lib/timezone';
  import { splitWhen } from '../lib/when';
  import { board } from '../lib/store.svelte';
  import { share } from '../lib/share.svelte';
  import type { Scope } from '../lib/views';
  import AiToggle from './AiToggle.svelte';
  import Dropdown from './Dropdown.svelte';
  import Icon from './Icon.svelte';

  // When AI add is on, a list page defaults to locking AI to that list (while keeping Auto
  // selectable); wide scopes default to Auto (Claude routes across all editable lists).
  // When AI add is off, plain quick add targets the current list or the view's remembered list.
  let {
    scope,
    viewKey,
    autofocus = false,
    modal = false,
    onsubmitdone,
  }: {
    scope: Scope;
    viewKey: string;
    autofocus?: boolean;
    modal?: boolean;
    onsubmitdone?: () => void;
  } = $props();

  const draft = persisted(() => draftKey.quickAdd());
  let busy = $state(false);
  let picked = $state<string | null>(null);
  let aiPicked = $state<string | null>(null);
  let submitError = $state<string | null>(null);
  let syntaxOpen = $state(false);
  const aiLocked = $derived(aiPicked ?? (scope.kind === 'list' ? scope.id : ''));
  const ai = $derived(board.aiAddOn && board.aiReady);
  const parsed = $derived(parseQuickAdd(ai ? '' : draft.value, new Date(), board.me?.account.handle));
  // "~bills" sends the item to that list in plain quick add, whatever the picker says.
  const named = $derived(parsed.list ? matchList(parsed.list, Object.values(board.lists)) : null);
  const listId = $derived(named?.id ?? picked ?? board.quickAddList(viewKey, scope));
  const defaultInboxId = $derived(board.workspaceInboxList());
  const defaultInboxName = $derived(defaultInboxId ? board.lists[defaultInboxId]?.name ?? 'Todo' : 'Auto');
  // A list with a note says what belongs in it, right where a card is filed.
  const activeListForHelp = $derived(ai ? (aiLocked || null) : listId);
  const help = $derived(activeListForHelp ? noteHelp(board.lists[activeListForHelp]?.note_md) : null);
  const defaultPlaceholder = $derived(ai ? 'Describe a task…' : 'Add a task…');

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

  // A share from the phone's share sheet: the title lands in the box once, the link (and any
  // text) rides along as the description until the item is filed or the chip is dropped.
  let input = $state<HTMLInputElement>();
  $effect(() => {
    if (autofocus) queueMicrotask(() => input?.focus());
  });
  $effect(() => {
    if (share.line === null) return;
    draft.value = share.line;
    share.line = null;
    input?.focus();
  });
  const shareNote = $derived(share.body?.split('\n')[0] ?? '');

  function whenLabel(v: string): string {
    const { time } = splitWhen(v, isBareDate(v));
    const day = whenDate(v, new Date(), false);
    if (!time) return day;
    const [h, m] = time.split(':').map(Number);
    const hour = h % 12 || 12;
    return `${day} ${hour}${m ? `:${String(m).padStart(2, '0')}` : ''}${h < 12 ? 'am' : 'pm'}`;
  }

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (ai) {
      const rawDraft = draft.value;
      const rawShareBody = share.body;
      const text = [rawDraft.trim(), rawShareBody ?? ''].filter(Boolean).join('\n\n');
      if (!text) return;
      const target = aiLocked || null;
      // Queue optimistically so typing is never blocked while the model parses; restore on failure.
      draft.value = '';
      share.body = null;
      onsubmitdone?.();
      void board.aiAdd(target, text, {}, { route: !target }).then((ok) => {
        if (ok) return;
        if (!draft.value.trim()) draft.value = rawDraft;
        if (!share.body && rawShareBody) share.body = rawShareBody;
      });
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
      onsubmitdone?.();
    }
    busy = false;
  }
</script>

<form class="quick-add" class:wide={ai || scope.kind !== 'list'} onsubmit={submit}>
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
      id={modal ? 'quick-add-modal-input' : 'quick-add'}
      class:error={!!submitError}
      aria-label="Quick add"
      aria-invalid={submitError ? 'true' : undefined}
      aria-describedby={submitError ? 'quick-add-error' : undefined}
      placeholder={help ?? defaultPlaceholder}
      bind:value={draft.value}
      bind:this={input}
      disabled={!ai && busy}
    />
    {#if !ai}
      <Dropdown float title="Quick-add syntax" cls="icon small qa-help-btn" align="right" bind:open={syntaxOpen}>
        {#snippet label()}<span aria-hidden="true">?</span>{/snippet}
        <div class="tb-panel qa-syntax" role="note" aria-label="Quick-add syntax">
          <div class="qa-syntax-title">Quick-add shortcuts</div>
          <ul class="qa-syntax-list">
            <li><code>tomorrow 4pm</code> · <code>fri</code> · <code>in 3 days</code> — due date</li>
            <li><code>start:mon</code> — start date</li>
            <li><code>#tag</code> — tag</li>
            <li><code>@handle</code> — assign</li>
            <li><code>!high</code> · <code>!urgent</code> · <code>!1</code>–<code>!4</code> — priority</li>
            <li><code>~list</code> — send to list</li>
            <li><code>every monday</code> · <code>daily</code> — repeat rule</li>
          </ul>
        </div>
      </Dropdown>
    {/if}
    <AiToggle />
  </div>
  {#if submitError}
    <p id="quick-add-error" class="qa-error" role="alert">{submitError}</p>
  {/if}
  {#if draft.value.trim() || share.body || busy || (ai && board.aiWorking > 0)}
    <div class="qa-preview" aria-live="polite">
      {#if share.body}
        <span class="chip" title={share.body}>+ note: {shareNote}</span>
        <button type="button" class="link small" onclick={() => (share.body = null)}>drop the note</button>
      {/if}
      {#if ai}
        <span class="chip">
          {#if board.aiWorking > 0}
            ✨ Filing {board.aiWorking > 1 ? `${board.aiWorking} tasks` : 'with AI'}… (keep typing)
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
</form>
