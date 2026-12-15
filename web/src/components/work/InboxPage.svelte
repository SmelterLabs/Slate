<script lang="ts">
  import type { HistoryContext } from '../../lib/history';
  import {
    describeEntry,
    groupEntries,
    inbox,
    REASON_LABEL,
    snoozePresets,
    type InboxEntry,
    type InboxGroup,
    type Reason,
  } from '../../lib/inbox.svelte';
  import { ago, dueLabel } from '../../lib/format';
  import { popover } from '../../lib/popover';
  import { fromLocalInput } from '../../lib/reminders';
  import { board } from '../../lib/store.svelte';
  import Icon, { type IconName } from '../Icon.svelte';
  import NeedsPanel from './NeedsPanel.svelte';
  import { waitingOn } from '../../lib/words';

  // The inbox: one row per item, newest first, with what happened in plain English. Opening a
  // row opens the task and marks its entries read; Mark unread, Snooze, and Clear let the user
  // triage safely with Undo toast and Snoozed/Cleared recovery tabs.
  type ActiveTab = 'all' | 'mentions' | 'assigned' | 'agents' | 'unread';
  type Tab = ActiveTab | 'snoozed' | 'cleared';
  const TABS: { key: Tab; label: string }[] = [
    { key: 'all', label: 'All' },
    { key: 'unread', label: 'Unread' },
    { key: 'mentions', label: 'Mentions' },
    { key: 'assigned', label: 'Assigned to me' },
    { key: 'agents', label: 'Agent activity' },
    { key: 'snoozed', label: 'Snoozed' },
    { key: 'cleared', label: 'Cleared' },
  ];
  let tab = $state<Tab>('all');
  let confirmClearAll = $state(false);
  let clearAllBtn = $state<HTMLButtonElement | null>(null);
  let snoozeOpenKey = $state<string | null>(null);
  let snoozeTrigger = $state<HTMLButtonElement | null>(null);
  let customSnooze = $state(false);
  let customValue = $state('');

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
  const want: Record<ActiveTab, (e: InboxEntry) => boolean> = {
    all: () => true,
    unread: (e) => !e.read,
    mentions: (e) => e.reason === 'mention' || e.reason === 'reply',
    assigned: (e) => ['assigned', 'waiting', 'due', 'unblocked', 'nudge', 'reminder', 'digest', 'access'].includes(e.reason),
    agents: isAgent,
  };
  const snoozedGroups = $derived(groupEntries(inbox.snoozed));
  const clearedGroups = $derived(groupEntries(inbox.cleared));
  const groups = $derived.by(() => {
    if (tab === 'snoozed') return snoozedGroups;
    if (tab === 'cleared') return clearedGroups;
    return groupEntries(inbox.entries.filter(want[tab]));
  });
  const counts = $derived.by(() => {
    const out: Record<Tab, number> = {
      all: inbox.entries.filter((e) => !e.read).length,
      unread: inbox.entries.filter((e) => !e.read).length,
      mentions: inbox.entries.filter(want.mentions).filter((e) => !e.read).length,
      assigned: inbox.entries.filter(want.assigned).filter((e) => !e.read).length,
      agents: inbox.entries.filter(want.agents).filter((e) => !e.read).length,
      snoozed: snoozedGroups.length,
      cleared: 0,
    };
    return out;
  });
  const presets = $derived(snoozePresets(board.now));

  function groupKey(g: InboxGroup): string {
    return g.itemId ?? g.entries[0].event.id;
  }

  function selectTab(next: Tab) {
    tab = next;
    snoozeOpenKey = null;
    customSnooze = false;
    if (next === 'cleared') void inbox.loadCleared();
  }

  function toggleSnooze(g: InboxGroup, btn: HTMLButtonElement) {
    const key = groupKey(g);
    if (snoozeOpenKey === key) {
      snoozeOpenKey = null;
      customSnooze = false;
      return;
    }
    snoozeTrigger = btn;
    snoozeOpenKey = key;
    customSnooze = false;
    customValue = '';
  }

  function closeSnooze() {
    snoozeOpenKey = null;
    customSnooze = false;
  }

  function applyCustomSnooze(e: SubmitEvent, g: InboxGroup) {
    e.preventDefault();
    const iso = fromLocalInput(customValue);
    if (!iso) {
      board.flash('Pick a date and time in the future');
      return;
    }
    if (new Date(iso).getTime() <= Date.now()) {
      board.flash('Snooze time must be in the future');
      return;
    }
    const label = dueLabel(iso, board.now, false);
    closeSnooze();
    void inbox.snoozeGroup(g, iso, label);
  }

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

<section class="work-page inbox-page" aria-label="Inbox">
  <header class="work-head">
    <div>
      <h1>Inbox</h1>
      <p class="muted">What happened on tasks you follow. What you have to act on is under Needs you, the same list as My Work.</p>
    </div>
    <div class="inline inbox-head-actions">
      <button class="secondary" disabled={!inbox.unread} onclick={() => void inbox.readAll()}>Mark all read</button>
      <div class="inbox-clear-wrap">
        <button
          bind:this={clearAllBtn}
          class="secondary"
          disabled={!inbox.entries.length}
          aria-expanded={confirmClearAll}
          aria-haspopup="dialog"
          onclick={() => (confirmClearAll = !confirmClearAll)}>Clear all</button
        >
        {#if confirmClearAll}
          <div
            class="inbox-confirm"
            role="dialog"
            aria-label="Confirm clear all"
            use:popover={{ close: () => (confirmClearAll = false), trigger: clearAllBtn, nav: false }}
          >
            <p class="inbox-confirm-title">Clear all {inbox.entries.length} notification{inbox.entries.length === 1 ? '' : 's'}?</p>
            <p class="muted small">You can undo right away or restore them later from the Cleared tab.</p>
            <div class="inbox-confirm-actions">
              <button class="secondary small" type="button" onclick={() => (confirmClearAll = false)}>Cancel</button>
              <button
                class="primary small"
                type="button"
                onclick={() => {
                  confirmClearAll = false;
                  void inbox.clearAll();
                }}>Clear all</button
              >
            </div>
          </div>
        {/if}
      </div>
    </div>
  </header>

  <NeedsPanel layout="groups" />

  <div class="inbox-tabs" role="tablist">
    {#each TABS as t (t.key)}
      <button role="tab" aria-selected={tab === t.key} class:active={tab === t.key} onclick={() => selectTab(t.key)}>
        {t.label}
        {#if counts[t.key]}<span class="count" class:hot={t.key !== 'snoozed'}>{counts[t.key]}</span>{/if}
      </button>
    {/each}
  </div>

  {#if !inbox.loaded || (tab === 'cleared' && !inbox.clearedLoaded)}
    <p class="muted pad-row">Loading…</p>
  {:else if !groups.length}
    <div class="inbox-empty">
      <div class="big">✓</div>
      <p>
        {#if tab === 'all'}
          {board.needsMe.length ? 'Inbox zero. Needs you above is what is left to act on.' : 'Inbox zero, and nothing needs you.'}
        {:else if tab === 'snoozed'}
          No snoozed notifications.
        {:else if tab === 'cleared'}
          No cleared notifications in the last 30 days.
        {:else}
          Nothing here.
        {/if}
      </p>
    </div>
  {:else}
    <div class="inbox-list" role="list">
      {#each groups as g (groupKey(g))}
        {@const key = groupKey(g)}
        {@const snoozeOpen = snoozeOpenKey === key}
        <div class="inbox-row" class:unread={tab !== 'cleared' && g.unread > 0} class:menu-open={snoozeOpen} role="listitem" data-item={g.itemId}>
          <span class="inbox-dot" aria-label={tab !== 'cleared' && g.unread ? `${g.unread} unread` : 'read'}></span>
          <button class="inbox-main" onclick={() => inbox.open(g)}>
            <span class="inbox-title">
              <span class="t">{g.title}</span>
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
            {#if tab === 'snoozed' && g.snoozedUntil}
              <span class="inbox-wake small">
                <Icon name="clock" size={12} />
                <span>Snoozed until {dueLabel(g.snoozedUntil, board.now, false)}</span>
              </span>
            {/if}
          </button>
          <div class="inbox-side">
            <span class="inbox-time muted small">{ago(g.latest, board.now)}</span>
            <div class="inbox-actions" class:always={tab === 'snoozed' || tab === 'cleared'}>
              {#if tab === 'snoozed'}
                <button
                  class="inbox-action-btn"
                  type="button"
                  onclick={() => void inbox.unsnoozeGroup(g)}
                >
                  <Icon name="restore" size={13} />
                  <span>Unsnooze</span>
                </button>
                <button
                  class="inbox-action-btn"
                  type="button"
                  onclick={() => void inbox.clearGroup(g)}
                >
                  <Icon name="x" size={13} />
                  <span>Clear</span>
                </button>
              {:else if tab === 'cleared'}
                <button
                  class="inbox-action-btn"
                  type="button"
                  onclick={() => void inbox.restoreGroup(g)}
                >
                  <Icon name="restore" size={13} />
                  <span>Restore</span>
                </button>
              {:else}
                {#if g.unread === 0 && !g.channel}
                  <button
                    class="inbox-action-btn"
                    type="button"
                    onclick={() => void inbox.unreadGroup(g)}
                  >
                    <Icon name="eye" size={13} />
                    <span>Mark unread</span>
                  </button>
                {/if}
                <div class="inbox-snooze-wrap">
                  <button
                    class="inbox-action-btn"
                    class:active={snoozeOpen}
                    type="button"
                    aria-expanded={snoozeOpen}
                    aria-haspopup="menu"
                    onclick={(e) => toggleSnooze(g, e.currentTarget)}
                  >
                    <Icon name="clock" size={13} />
                    <span>Snooze</span>
                  </button>
                  {#if snoozeOpen}
                    <div
                      class="inbox-snooze-menu"
                      role="menu"
                      aria-label="Snooze until"
                      use:popover={{ close: closeSnooze, trigger: snoozeTrigger }}
                    >
                      <div class="inbox-snooze-head">Snooze until</div>
                      {#each presets as p (p.key)}
                        <button
                          class="inbox-snooze-item"
                          role="menuitem"
                          type="button"
                          onclick={() => {
                            closeSnooze();
                            void inbox.snoozeGroup(g, p.until, `${p.label.toLowerCase()} (${p.hint})`);
                          }}
                        >
                          <span>{p.label}</span>
                          <span class="muted small">{p.hint}</span>
                        </button>
                      {/each}
                      <div class="inbox-snooze-sep"></div>
                      {#if !customSnooze}
                        <button
                          class="inbox-snooze-item"
                          role="menuitem"
                          type="button"
                          onclick={() => (customSnooze = true)}
                        >
                          <span class="inbox-snooze-custom-label"><Icon name="calendar" size={13} /> Pick date &amp; time</span>
                        </button>
                      {:else}
                        <form class="inbox-snooze-form" onsubmit={(e) => applyCustomSnooze(e, g)}>
                          <input
                            type="datetime-local"
                            aria-label="Custom snooze time"
                            bind:value={customValue}
                            required
                          />
                          <button class="primary small" type="submit">Snooze</button>
                        </form>
                      {/if}
                    </div>
                  {/if}
                </div>
                <button
                  class="inbox-action-btn"
                  type="button"
                  onclick={() => void inbox.clearGroup(g)}
                >
                  <Icon name="x" size={13} />
                  <span>Clear</span>
                </button>
              {/if}
            </div>
          </div>
        </div>
      {/each}
    </div>
  {/if}
</section>
