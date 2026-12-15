<script lang="ts">
  import { tick } from 'svelte';
  import type { HistoryContext } from '../../lib/history';
  import { describeEntry, groupEntries, inbox, REASON_LABEL, type InboxEntry, type Reason } from '../../lib/inbox.svelte';
  import { ago } from '../../lib/format';
  import { board } from '../../lib/store.svelte';
  import Icon, { type IconName } from '../Icon.svelte';
  import NeedsPanel from './NeedsPanel.svelte';
  import { waitingOn } from '../../lib/words';

  // The inbox: one row per item, newest first, with what happened in plain English. Opening a
  // row opens the task and marks its entries read; Clear takes it out of the inbox.
  type Tab = 'all' | 'mentions' | 'assigned' | 'agents' | 'unread';
  const TABS: { key: Tab; label: string }[] = [
    { key: 'all', label: 'All' },
    { key: 'unread', label: 'Unread' },
    { key: 'mentions', label: 'Mentions' },
    { key: 'assigned', label: 'Assigned to me' },
    { key: 'agents', label: 'Agent activity' },
  ];
  let tab = $state<Tab>('all');
  let confirmingClear = $state(false);
  let clearAllBtn = $state<HTMLButtonElement | null>(null);
  let confirmClearBtn = $state<HTMLButtonElement | null>(null);
  let tablistEl = $state<HTMLElement | null>(null);

  $effect(() => {
    if (!inbox.entries.length) confirmingClear = false;
  });

  async function startClearAll() {
    confirmingClear = true;
    await tick();
    confirmClearBtn?.focus();
  }

  async function cancelClearAll() {
    confirmingClear = false;
    await tick();
    clearAllBtn?.focus();
  }

  function confirmClearAll() {
    confirmingClear = false;
    void inbox.clearAll();
  }

  function onWindowKey(e: KeyboardEvent) {
    if (confirmingClear && e.key === 'Escape') {
      e.preventDefault();
      void cancelClearAll();
    }
  }

  function onTabKey(e: KeyboardEvent, index: number) {
    let next: number | null = null;
    if (e.key === 'ArrowRight') next = (index + 1) % TABS.length;
    else if (e.key === 'ArrowLeft') next = (index - 1 + TABS.length) % TABS.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = TABS.length - 1;
    if (next === null) return;
    e.preventDefault();
    tab = TABS[next].key;
    tablistEl?.querySelector<HTMLButtonElement>(`#inbox-tab-${TABS[next].key}`)?.focus();
  }

  const ctx: HistoryContext = {
    name: (id) => board.accountName(id),
    title: (id) => board.items[id]?.title,
    status: (id) => {
      for (const l of Object.values(board.lists)) {
        const s = l.statuses.find((x) => x.id === id);
        if (s) return s.name;
      }
      return undefined;
    },
  };

  const isAgent = (e: InboxEntry) => board.accounts[(e.originalEvent ?? e.event).actor_id]?.kind === 'agent';
  const want: Record<Tab, (e: InboxEntry) => boolean> = {
    all: () => true,
    unread: (e) => !e.read,
    mentions: (e) => e.reason === 'mention' || e.reason === 'reply',
    assigned: (e) => ['assigned', 'waiting', 'due', 'unblocked', 'nudge', 'reminder', 'digest', 'access'].includes(e.reason),
    agents: isAgent,
  };
  const groups = $derived(groupEntries(inbox.entries.filter(want[tab])));
  const counts = $derived(
    Object.fromEntries(TABS.map((t) => [t.key, inbox.entries.filter(want[t.key]).filter((e) => !e.read).length])),
  );

  const ICON: Record<Reason, IconName> = {
    chat: 'chat',
    mention: 'at',
    reply: 'reply',
    assigned: 'user',
    waiting: 'hourglass',
    failed: 'alert',
    stalled: 'clock',
    due: 'clock',
    unblocked: 'play',
    nudge: 'robot',
    reminder: 'bell',
    digest: 'sun',
    health: 'pulse',
    access: 'lock',
    comment: 'comment',
    status: 'status',
    update: 'edit',
    archived: 'archive',
    moved: 'list',
    watching: 'eye',
  };
</script>

<svelte:window onkeydown={onWindowKey} />

<section class="work-page inbox-page" aria-label="Inbox">
  <header class="work-head">
    <div>
      <h1>Inbox</h1>
      <p class="muted">What happened on tasks you follow. What you have to act on is under Needs you, the same list as My Work.</p>
    </div>
    <div class="inline">
      <button type="button" class="secondary" disabled={!inbox.unread} onclick={() => void inbox.readAll()}>Mark all read</button>
      {#if confirmingClear}
        <span class="inbox-confirm" role="group" aria-label="Confirm clear all">
          <button type="button" class="secondary inbox-confirm-danger" bind:this={confirmClearBtn} onclick={confirmClearAll}>Confirm clear all</button>
          <button type="button" class="secondary" onclick={() => void cancelClearAll()}>Cancel</button>
        </span>
      {:else}
        <button type="button" class="secondary" bind:this={clearAllBtn} disabled={!inbox.entries.length} onclick={() => void startClearAll()}>Clear all</button>
      {/if}
    </div>
  </header>

  <NeedsPanel layout="groups" />

  <div class="inbox-tabs" role="tablist" aria-label="Filter inbox" bind:this={tablistEl}>
    {#each TABS as t, i (t.key)}
      <button
        type="button"
        id="inbox-tab-{t.key}"
        role="tab"
        aria-selected={tab === t.key}
        aria-controls="inbox-panel"
        tabindex={tab === t.key ? 0 : -1}
        class:active={tab === t.key}
        onclick={() => (tab = t.key)}
        onkeydown={(e) => onTabKey(e, i)}
      >
        {t.label}
        {#if counts[t.key]}<span class="count hot">{counts[t.key]}</span>{/if}
      </button>
    {/each}
  </div>

  <div id="inbox-panel" role="tabpanel" aria-labelledby="inbox-tab-{tab}">
    {#if !inbox.loaded}
      <p class="muted pad-row">Loading…</p>
    {:else if !groups.length}
      <div class="inbox-empty">
        <div class="big">✓</div>
        <p>{tab === 'all' ? (board.needsMe.length ? 'Inbox zero. Needs you above is what is left to act on.' : 'Inbox zero, and nothing needs you.') : 'Nothing here.'}</p>
      </div>
    {:else}
      <div class="inbox-list" role="list">
        {#each groups as g (g.itemId ?? g.entries[0].event.id)}
          <div class="inbox-row" class:unread={g.unread > 0} role="listitem" data-item={g.itemId}>
            <span class="inbox-dot" aria-hidden="true"></span>
            <button type="button" class="inbox-main" onclick={() => inbox.open(g)}>
              <span class="inbox-title">
                <span class="t">{g.title}</span>
                {#if g.unread}<span class="sr-only">, {g.unread} unread</span>{/if}
                {#if g.listId && board.lists[g.listId]}<span class="work-list">{board.lists[g.listId].name}</span>{/if}
              </span>
              {#each g.entries.slice(0, 3) as e (e.event.id)}
                <span class="inbox-line" class:agent={isAgent(e)}>
                  <span class="inbox-icon" title={e.reason === 'waiting' ? waitingOn(board.me?.account.display_name) : REASON_LABEL[e.reason]}><Icon name={ICON[e.reason]} size={13} /></span>
                  {#if isAgent(e)}<Icon name="robot" size={13} />{/if}
                  <span class="what">{describeEntry(e, { ...ctx, now: board.now })}</span>
                </span>
              {/each}
              {#if g.entries.length > 3}<span class="muted small">and {g.entries.length - 3} more</span>{/if}
            </button>
            <span class="inbox-side">
              <span class="muted small">{ago(g.latest, board.now)}</span>
              <button type="button" class="link small" aria-label={`Clear ${g.title}`} onclick={() => void inbox.clearGroup(g)}>Clear</button>
            </span>
          </div>
        {/each}
      </div>
    {/if}
  </div>
</section>
