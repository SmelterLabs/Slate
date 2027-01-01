<script lang="ts">
  import { agents } from '../../lib/agents.svelte';
  import type { HistoryContext } from '../../lib/history';
  import { describeEntry, groupEntries, inbox, isActivityEntry, isLoudEntry, REASON_LABEL, type InboxEntry, type InboxGroup, type Reason } from '../../lib/inbox.svelte';
  import { ago } from '../../lib/format';
  import { isClosed } from '../../lib/views';
  import { board } from '../../lib/store.svelte';
  import Icon, { type IconName } from '../Icon.svelte';
  import NeedsPanel from './NeedsPanel.svelte';
  import { waitingOn } from '../../lib/words';

  // The inbox: one row per item, newest first, with what happened in plain English. Opening a
  // row opens the task and marks its entries read; Clear takes it out of the inbox.
  // Level-0 watching/status updates live in Activity so the main tabs stay focused on FYI news.
  type Tab = 'all' | 'unread' | 'mentions' | 'assigned' | 'agents' | 'activity';
  const TABS: { key: Tab; label: string }[] = [
    { key: 'all', label: 'All' },
    { key: 'unread', label: 'Unread' },
    { key: 'mentions', label: 'Mentions' },
    { key: 'assigned', label: 'Assigned to me' },
    { key: 'agents', label: 'Agent activity' },
    { key: 'activity', label: 'Activity' },
  ];
  let tab = $state<Tab>('all');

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
    all: (e) => !isActivityEntry(e),
    unread: (e) => !e.read && isLoudEntry(e),
    mentions: (e) => e.reason === 'mention' || e.reason === 'reply',
    assigned: (e) => ['assigned', 'waiting', 'closed', 'due', 'unblocked', 'nudge', 'reminder', 'digest', 'access'].includes(e.reason),
    agents: isAgent,
    activity: isActivityEntry,
  };
  const groups = $derived(groupEntries(inbox.entries.filter(want[tab])));
  const counts = $derived(
    Object.fromEntries(
      TABS.map((t) => [
        t.key,
        inbox.entries
          .filter(want[t.key])
          .filter((e) => !e.read && (t.key === 'all' || t.key === 'unread' ? isLoudEntry(e) : true))
          .length,
      ]),
    ),
  );

  /** A card an agent closed on the viewer, closed still: Reopen offers it back. */
  const closedOnMe = (g: InboxGroup) => {
    const item = g.itemId ? board.items[g.itemId] : undefined;
    return !!item && isClosed(item) && g.entries.some((e) => e.reason === 'closed');
  };
  /** Back to the column the agent took it from, else the list's first open one. */
  async function reopen(g: InboxGroup) {
    const item = board.items[g.itemId!];
    const before = g.entries.find((e) => e.reason === 'closed')?.event.before;
    const was = board.lists[item.list_id]?.statuses.find((s) => s.id === before);
    await (was ? board.moveToStatus(item.id, was) : board.toggleComplete(item.id));
    void inbox.readItem(item.id);
  }

  const ICON: Record<Reason, IconName> = {
    chat: 'chat',
    mention: 'at',
    reply: 'reply',
    assigned: 'user',
    waiting: 'hourglass',
    failed: 'alert',
    stalled: 'clock',
    closed: 'status',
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

<section class="work-page inbox-page" aria-label="Inbox">
  <header class="work-head">
    <div>
      <h1>Inbox</h1>
      <p class="muted">What happened on tasks you follow. What you have to act on is under Needs you, the same list as My Work.</p>
    </div>
    <div class="inline">
      <button class="secondary" disabled={!inbox.unreadTotal} onclick={() => void inbox.readAll()}>Mark all read</button>
      <button class="secondary" disabled={!inbox.entries.length} onclick={() => inbox.clearAll()}>Clear all</button>
    </div>
  </header>

  <NeedsPanel layout="groups" />

  <div class="inbox-tabs" role="tablist">
    {#each TABS as t (t.key)}
      <button role="tab" aria-selected={tab === t.key} class:active={tab === t.key} onclick={() => (tab = t.key)}>
        {t.label}
        {#if counts[t.key]}<span class="count" class:hot={t.key !== 'activity'}>{counts[t.key]}</span>{/if}
      </button>
    {/each}
  </div>

  {#if !inbox.loaded}
    <p class="muted pad-row">Loading…</p>
  {:else if !groups.length}
    <div class="inbox-empty">
      <div class="big">✓</div>
      <p>{tab === 'all' ? (board.needsMe.length ? 'Inbox zero. Needs you above is what is left to act on.' : agents.rosterPending ? 'Inbox zero.' : 'Inbox zero, and nothing needs you.') : 'Nothing here.'}</p>
    </div>
  {:else}
    <div class="inbox-list" role="list">
      {#each groups as g (g.itemId ?? g.entries[0].event.id)}
        <div class="inbox-row" class:unread={g.unread > 0} role="listitem" data-item={g.itemId}>
          <span class="inbox-dot" aria-label={g.unread ? `${g.unread} unread` : 'read'}></span>
          <button class="inbox-main" onclick={() => inbox.open(g)}>
            <span class="inbox-title">
              <span class="t">{g.title}</span>
              {#if g.listId && board.lists[g.listId]}<span class="work-list">{board.lists[g.listId].name}</span>{/if}
            </span>
            {#each g.entries.slice(0, 3) as e (e.event.id)}
              {@const what = describeEntry(e, { ...ctx, now: board.now })}
              <span class="inbox-line" class:agent={isAgent(e)}>
                <span class="inbox-icon" title={e.reason === 'waiting' ? waitingOn(board.me?.account.display_name) : REASON_LABEL[e.reason]}><Icon name={ICON[e.reason]} size={13} /></span>
                {#if isAgent(e)}<Icon name="robot" size={13} />{/if}
                <span class="what">{what}</span>
              </span>
              {#if e.excerpt && !what.includes(e.excerpt.slice(0, 24))}
                <span class="inbox-excerpt" data-inbox-excerpt>{e.excerpt}</span>
              {/if}
            {/each}
            {#if g.entries.length > 3}<span class="muted small">and {g.entries.length - 3} more</span>{/if}
          </button>
          <span class="inbox-side">
            <span class="muted small">{ago(g.latest, board.now)}</span>
            {#if closedOnMe(g)}<button class="secondary small" data-reopen onclick={() => void reopen(g)}>Reopen</button>{/if}
            <button class="link small" onclick={() => void inbox.clearGroup(g)}>Clear</button>
          </span>
        </div>
      {/each}
    </div>
  {/if}
</section>
