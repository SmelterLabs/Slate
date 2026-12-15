<script lang="ts">
  // Shared header notification bell for desktop (.page-search-row-right) and mobile (.topbar).
  // Shows the combined unread count (Inbox + Chat) and lets the user jump to unread items or
  // clear both queues together with "Mark all read".
  import { badge, channelIcon, chatHref } from '../lib/chat';
  import { chat } from '../lib/chat.svelte';
  import { chatPanel } from '../lib/chatpanel.svelte';
  import { trapFocus } from '../lib/focustrap';
  import { ago } from '../lib/format';
  import type { HistoryContext } from '../lib/history';
  import { describeEntry, groupEntries, inbox } from '../lib/inbox.svelte';
  import { board } from '../lib/store.svelte';
  import { mentionPreview, unreadChats } from '../lib/waiting';
  import Dropdown from './Dropdown.svelte';
  import Icon from './Icon.svelte';

  let { cls = '' }: { cls?: string } = $props();

  const SHOW = 8;
  let open = $state(false);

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

  const total = $derived(inbox.unread + chat.unread);
  const unreadChatKeys = $derived(new Set(chat.channels.filter((c) => c.unread > 0).map((c) => c.key)));
  const inboxGroups = $derived(
    groupEntries(inbox.entries.filter((e) => !e.read && !(e.channel && unreadChatKeys.has(e.channel)))).slice(0, SHOW),
  );
  const chats = $derived(unreadChats(chat.channels, inbox.entries).slice(0, SHOW));

  const title = $derived(total ? `Notifications, ${total} unread` : 'Notifications');

  function openChannel(e: MouseEvent, key: string, thread: string | null = null) {
    open = false;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    if (!chatPanel.fits || /^#\/chat(\/|$|\?)/.test(location.hash)) return;
    e.preventDefault();
    chatPanel.show(key, thread);
  }

  function openAllChat(e: MouseEvent) {
    open = false;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    if (!chatPanel.fits || /^#\/chat(\/|$|\?)/.test(location.hash)) return;
    e.preventDefault();
    chatPanel.show();
  }

  async function markAllRead() {
    await Promise.all([inbox.readAll(), chat.readAll()]);
  }
</script>

<Dropdown {title} cls="inbox-bell {cls}{total ? ' has' : ''}" align="right" float bind:open>
  {#snippet label()}
    <span class="ib-mark" aria-hidden="true"><Icon name="bell" size={18} /></span>
    {#if total}<span class="ib-badge" data-unread-total={total} aria-hidden="true">{badge(total)}</span>{/if}
  {/snippet}
  <div class="menu ib-menu" role="dialog" aria-label="Notifications" use:trapFocus={{ onescape: () => (open = false) }}>
    <header class="ib-head">
      <span class="ib-head-title">Notifications</span>
      <span class="ib-head-meta">
        {#if total}
          <span>{inbox.unread} inbox</span>
          <span aria-hidden="true">·</span>
          <span>{chat.unread} chat</span>
        {:else}
          All caught up
        {/if}
      </span>
    </header>

    <div class="ib-list">
      {#if !inboxGroups.length && !chats.length}
        <p class="muted small ib-empty">No unread notifications.</p>
      {/if}

      {#each inboxGroups as g (g.itemId ?? g.docId ?? g.channel ?? g.entries[0].event.id)}
        {@const entry = g.entries[0]}
        {@const latest = entry.originalEvent ?? entry.event}
        {@const snippet = mentionPreview(latest)}
        {@const summary = snippet || describeEntry(entry, { ...ctx, now: board.now })}
        <button
          type="button"
          class="ib-row"
          onclick={() => {
            open = false;
            inbox.open(g);
          }}
        >
          <span class="ib-dot" class:mention={entry.reason === 'mention'} aria-hidden="true"></span>
          <span class="ib-body">
            <span class="ib-row-top">
              <span class="ib-title">{(g.itemId && board.items[g.itemId]?.title) || g.title}</span>
              <span class="ib-time">{ago(g.latest, board.now)}</span>
            </span>
            <span class="ib-sub">{summary}</span>
          </span>
        </button>
      {/each}

      {#each chats as row (row.channel.key)}
        <a
          class="ib-row"
          href={chatHref(row.channel.key, row.thread ?? row.channel.first_unread_id)}
          onclick={(e) => openChannel(e, row.channel.key, row.thread)}
        >
          <span class="ib-icon" class:agent={row.channel.kind === 'agent'} aria-hidden="true">
            <Icon name={channelIcon(row.channel)} size={13} />
          </span>
          <span class="ib-body">
            <span class="ib-row-top">
              <span class="ib-title">{row.label}</span>
              <span class="ib-badges">
                {#if row.mentions}<span class="ib-pill hot">@{badge(row.mentions)}</span>{/if}
                {#if !row.mentions || row.unread > row.mentions}
                  <span class="ib-pill">{badge(row.unread)} unread</span>
                {/if}
              </span>
            </span>
            {#if row.preview}
              <span class="ib-sub">{row.preview}</span>
            {:else if row.channel.kind === 'agent'}
              <span class="ib-sub">Direct chat with agent</span>
            {:else}
              <span class="ib-sub">Unread chat messages</span>
            {/if}
          </span>
        </a>
      {/each}
    </div>

    <div class="ib-foot">
      <div class="ib-foot-links">
        <a class="link" href="#/inbox" onclick={() => (open = false)}>Open Inbox</a>
        <a class="link" href="#/chat" onclick={openAllChat}>Open Chat</a>
        <a class="link" href="#/settings/notifications" onclick={() => (open = false)}>Notification settings</a>
      </div>
      {#if total}
        <button type="button" class="secondary small" onclick={() => void markAllRead()}>Mark all read</button>
      {/if}
    </div>
  </div>
</Dropdown>
