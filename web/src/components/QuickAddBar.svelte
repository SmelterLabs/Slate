<script lang="ts">
  import { matchList, noteHelp, parseQuickAdd } from '../lib/quickadd';
  import { priorityLabel } from '../lib/priority';
  import { draftKey } from '../lib/drafts';
  import { persisted } from '../lib/drafts.svelte';
  import { describeRrule, shortDate } from '../lib/format';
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
  const offline = $derived(!board.online);
  let busy = $state(false);
  let picked = $state<string | null>(null);
  let aiPicked = $state<string | null>(null);
  let submitError = $state<string | null>(null);
  let narrow = $state(typeof window !== 'undefined' && !!window.matchMedia?.('(max-width: 760px)').matches);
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
  $effect(() => {
    if (share.line === null) return;
    draft.value = share.line;
    share.line = null;
    input?.focus();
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
    if (offline) return;
    if (ai) {
      const text = [draft.value.trim(), share.body ?? ''].filter(Boolean).join('\n\n');
      if (!text || busy) return;
      const target = aiLocked || null;
      busy = true;
      if (await board.aiAdd(target, text, {}, { route: !target })) {
        draft.value = '';
        share.body = null;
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
    }
    busy = false;
  }
</script>

<form class="quick-add" class:wide={ai || scope.kind !== 'list'} class:offline onsubmit={submit}>
  <div class="qa-row">
    {#if offline}
      <span class="qa-offline-icon" aria-hidden="true"><Icon name="lock" size={14} /></span>
    {/if}
    {#if ai}
      <select
        aria-label="Add to list"
        value={aiLocked}
        disabled={busy || offline}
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
        disabled={busy || offline}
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
      aria-label={offline ? 'Quick add task (disabled while offline)' : 'Quick add'}
      aria-invalid={submitError ? 'true' : undefined}
      aria-describedby={submitError ? 'quick-add-error' : offline ? 'quick-add-offline' : undefined}
      placeholder={help ?? defaultPlaceholder}
      bind:value={draft.value}
      bind:this={input}
      disabled={busy || offline}
    />
    {#if offline}
      <span id="quick-add-offline" class="qa-offline-hint">Editing paused while offline</span>
      <button type="submit" class="qa-offline-btn" disabled>Add</button>
    {:else}
      <AiToggle />
    {/if}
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
</form>
