<script lang="ts">
  // The Messages pill at the top right of a desktop (beside Agents in the favorites bar): lights
  // up only for unread chats (agent DMs and channels) and explicit @mentions on cards or docs.
  // Card Asks and waits live in Needs you; general card activity stays in the Inbox.
  import { badge, channelIcon, chatHref } from '../lib/chat';
  import { chat } from '../lib/chat.svelte';
  import { chatPanel } from '../lib/chatpanel.svelte';
  import { trapFocus } from '../lib/focustrap';
  import { inbox } from '../lib/inbox.svelte';
  import { board } from '../lib/store.svelte';
  import { cardAndDocMentions, mentionPreview, unreadChats, unreadDirectMentions, waitingCounts } from '../lib/waiting';
  import Dropdown from './Dropdown.svelte';
  import Icon from './Icon.svelte';

  const SHOW = 10;
  let open = $state(false);

  const counts = $derived(waitingCounts(inbox.entries, chat.channels));
  const chats = $derived(unreadChats(chat.channels, inbox.entries).slice(0, SHOW));
  const groups = $derived(cardAndDocMentions(inbox.entries).slice(0, SHOW));
  const total = $derived(counts.tags + counts.messages);
  const title = $derived(
    total
      ? [
          counts.tags && `${counts.tags} @mention${counts.tags === 1 ? '' : 's'}`,
          counts.messages && `${counts.messages} unread chat message${counts.messages === 1 ? '' : 's'}`,
        ]
          .filter(Boolean)
          .join(', ')
      : 'Messages and @mentions',
  );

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
    const ids = unreadDirectMentions(inbox.entries).map((e) => e.event.id);
    await Promise.all([
      chat.unread ? chat.readAll() : Promise.resolve(),
      ids.length ? inbox.readEvents(ids) : Promise.resolve(),
    ]);
  }
</script>

<Dropdown {title} cls="waiting-bell{total ? ' has' : ''}" align="right" float bind:open>
  {#snippet label()}
    <span class="wb-mark" aria-hidden="true"><Icon name="chat" size={18} /></span>
    <span class="wb-label">Messages</span>
    {#if counts.tags}<span class="wb-chip wb-tags" data-waiting-tags={counts.tags}>@{badge(counts.tags)}</span>{/if}
    {#if counts.messages}<span class="wb-chip wb-msgs" data-waiting-messages={counts.messages}>{badge(counts.messages)}</span>{/if}
  {/snippet}
  <div class="menu wb-menu" data-surface="float" role="dialog" aria-label="Messages and @mentions" use:trapFocus={{ onescape: () => (open = false) }}>
    {#if !chats.length && !groups.length}
      <p class="muted small wb-empty">No unread chats or @mentions.</p>
    {/if}
    {#each chats as row (row.channel.key)}
      <a
        class="wb-row"
        href={chatHref(row.channel.key, row.thread ?? row.channel.first_unread_id)}
        onclick={(e) => openChannel(e, row.channel.key, row.thread)}
      >
        <span class="wb-icon" class:agent={row.channel.kind === 'agent'} aria-hidden="true">
          <Icon name={channelIcon(row.channel)} size={14} />
        </span>
        <span class="wb-body">
          <span class="wb-title">{row.label}</span>
          {#if row.preview}
            <span class="wb-sub">{row.preview}</span>
          {:else if row.channel.kind === 'agent'}
            <span class="wb-sub">Direct chat with agent</span>
          {/if}
        </span>
        <span class="wb-badges">
          {#if row.mentions}<span class="wb-pill hot">@{badge(row.mentions)}</span>{/if}
          {#if !row.mentions || row.unread > row.mentions}
            <span class="wb-pill">{badge(row.unread)} unread</span>
          {/if}
        </span>
      </a>
    {/each}
    {#each groups as g (g.itemId ?? g.docId ?? g.entries[0].event.id)}
      {@const latest = g.entries[0].originalEvent ?? g.entries[0].event}
      {@const who = latest.actor_id ? board.accountName(latest.actor_id) : ''}
      {@const snippet = mentionPreview(latest)}
      <button
        class="wb-row"
        onclick={() => {
          open = false;
          inbox.open(g);
        }}
      >
        <span class="wb-icon mention" aria-hidden="true">@</span>
        <span class="wb-body">
          <span class="wb-title">{(g.itemId && board.items[g.itemId]?.title) || g.title}</span>
          {#if snippet || who}
            <span class="wb-sub">{who ? `${who}: ` : ''}{snippet || 'Mentioned you'}</span>
          {/if}
        </span>
        <span class="wb-badges">
          <span class="wb-pill hot">{g.unread > 1 ? `@${badge(g.unread)} mentions` : '@mention'}</span>
        </span>
      </button>
    {/each}
    <div class="wb-foot">
      <a class="link" href="#/chat" onclick={openAllChat}>Open Chat</a>
      <a class="link" href="#/inbox" onclick={() => (open = false)}>Open Inbox</a>
      {#if total}<button class="link" onclick={() => void markAllRead()}>Mark all read</button>{/if}
      <a class="link" href="#/settings/notifications" onclick={() => (open = false)}>Notification settings</a>
    </div>
  </div>
</Dropdown>
