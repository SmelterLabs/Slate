<script lang="ts">
  import { workspaceFormatter } from './lib/timezone';
  import { flushSync, untrack } from 'svelte';
  import {
    consumeTaskHistoryBack,
    docOf,
    isKiosk,
    markTaskHistoryState,
    PAGE_LABELS,
    pageOf,
    parseRoute,
    routeTitle,
    settingsCategoryOf,
    taskOf,
    withTaskHash,
    type Page,
  } from './lib/route';
  import { docs } from './lib/docs.svelte';
  import { inbox } from './lib/inbox.svelte';
  import { chat } from './lib/chat.svelte';
  import { chatChannelOf, chatHref, isAgentChat, threadOf } from './lib/chat';
  import { chatPanel } from './lib/chatpanel.svelte';
  import { chatPanelOf, FLASH_MS, flashTitle, windowBadge } from './lib/chatpanel';
  import AiReceipt from './components/AiReceipt.svelte';
  import ChatPanel from './components/chat/ChatPanel.svelte';
  import { pointerMoved, stepTo } from './lib/itemrow';
  import { board, scopeKey } from './lib/store.svelte';
  import { taskWindow } from './lib/taskwindow.svelte';
  import { checkForNewBuild } from './lib/freshness';
  import { updates } from './lib/updates.svelte';
  import UpdateButton from './components/UpdateButton.svelte';
  import UpdateDialog from './components/UpdateDialog.svelte';
  import { takeInvitation } from './lib/collaboration';
  import { takeShare } from './lib/share';
  import { share } from './lib/share.svelte';
  let invitation = $state(takeInvitation());
  import TokenScreen from './components/TokenScreen.svelte';
  import Nav from './components/Nav.svelte';
  import NeedsBadge from './components/NeedsBadge.svelte';
  import FavoritesBar from './components/FavoritesBar.svelte';
  import SearchBar from './components/SearchBar.svelte';
  import AgentChatButton from './components/AgentChatButton.svelte';
  import QuickAddModal from './components/QuickAddModal.svelte';
  import ScopePage from './components/ScopePage.svelte';
  import ShareDialog from './components/ShareDialog.svelte';
  import TaskModal from './components/task/TaskModal.svelte';
  import MediaViewer from './components/task/MediaViewer.svelte';
  import { task } from './lib/task.svelte';
  import { syncPush } from './lib/push';
  import HomePage from './components/work/HomePage.svelte';
  import InboxPage from './components/work/InboxPage.svelte';
  import CommandPalette from './components/work/CommandPalette.svelte';
  import PullToRefresh from './components/PullToRefresh.svelte';
  import Skeleton from './components/Skeleton.svelte';
  import EmptyState from './components/EmptyState.svelte';
  import Icon from './components/Icon.svelte';
  import PageLoad from './components/PageLoad.svelte';
  import { neighbour } from './lib/near.svelte';
  import { pages, prefetchPages } from './lib/lazy.svelte';

  let navOpen = $state(false);
  let sheet = $state(false);
  let palette = $state(false);
  let quickAddOpen = $state(false);
  /** True when the app opened on the bare root (or right after sign-in) before routing a 1-project guest. */
  let bareLanding = $state(location.hash === '' || location.hash === '#' || location.hash === '#/');
  /** My Work or Inbox, when the hash names one; otherwise the scope page. */
  let page = $state<Page | null>(pageOf(location.hash));
  const kiosk = isKiosk(location.search, location.hash);
  let docId = $state<string | null>(docOf(location.hash));
  let settingsCategory = $state(settingsCategoryOf(location.hash));
  let chatChannel = $state<string | null>(chatChannelOf(location.hash));
  let chatThread = $state<string | null>(threadOf(location.hash));
  /** A list or section on its Chat tab (`#/list/<id>/chat`). */
  let scopeChat = $state(parseRoute(location.hash).chat ?? false);
  /** A section or list on its Docs tab (`#/section/<id>/docs`). */
  let scopeDocs = $state(parseRoute(location.hash).docs ?? false);
  let lastRouteWithoutTask = '';

  // The URL names the scope and view: it survives a reload, and the back button works.
  function readHash() {
    board.focusId = null;
    const nextInvite = takeInvitation();
    if (nextInvite !== null) invitation = nextInvite;
    // The phone's share sheet (`/?title=…&url=…`, manifest share_target) or `#/share?…`: read
    // it into a quick-add draft, strip it from the address and land where quick add is.
    const shared = takeShare();
    if (shared) {
      share.line = shared.line;
      share.body = shared.body;
    }
    const r = parseRoute(location.hash);
    page = pageOf(location.hash);
    navOpen = false;
    docId = docOf(location.hash);
    settingsCategory = settingsCategoryOf(location.hash);
    chatChannel = chatChannelOf(location.hash);
    chatThread = threadOf(location.hash);
    scopeChat = r.chat ?? false;
    scopeDocs = r.docs ?? false;
    // `?chat=<key>` on any page opens the chat panel there (a link from an agent or a message);
    // a narrow window shows the Chat page instead, since the panel would cover everything.
    const wantPanel = chatPanelOf(location.hash);
    if (wantPanel && page !== 'chat') {
      if (chatPanel.fits) chatPanel.show(wantPanel.channel, wantPanel.thread);
      else {
        location.hash = chatHref(wantPanel.channel, wantPanel.thread);
        return;
      }
    }
    // `?task=<id>` reconciles on every route (primary, secondary, docs, chat, and scope pages):
    // opening a link reopens the task, Back closes it, and leaving `?task=` via `g` chords or nav
    // closes a centered modal while letting a docked task window stay open beside the board.
    const routeWithoutTask = withTaskHash(location.hash, null) || '#/home';
    const routeChanged = lastRouteWithoutTask !== '' && routeWithoutTask !== lastRouteWithoutTask;
    lastRouteWithoutTask = routeWithoutTask;
    const backPending = consumeTaskHistoryBack();
    const taskId = taskOf(location.hash);
    if (taskId) {
      if (board.openId !== taskId) void board.open(taskId);
    } else if (board.openId) {
      if (backPending) {
        // Another task opened before the previous modal's `history.back()` landed: keep it open
        // and push its `?task=` onto the now-settled history entry.
        history.pushState(markTaskHistoryState(history.state), '', withTaskHash(location.hash, board.openId));
      } else if (routeChanged && taskWindow.docked && window.innerWidth > 760) {
        history.replaceState(history.state, '', withTaskHash(location.hash, board.openId));
      } else {
        board.close();
      }
    }
    // These pages leave the scope alone.
    if (
      page === 'rules' ||
      page === 'docs' ||
      page === 'chat' ||
      page === 'agents' ||
      page === 'archive' ||
      page === 'members' ||
      page === 'audit' ||
      page === 'health' ||
      page === 'settings'
    )
      return;
    if (scopeKey(r.scope) !== scopeKey(board.selection)) {
      board.clearSelection();
      board.q = '';
    }
    board.selection = r.scope;
    board.viewId = r.viewId;
    if (r.viewId) board.rememberView(r.scope, r.viewId);
  }

  $effect(() => {
    untrack(readHash);
    window.addEventListener('hashchange', readHash);
    // A view change still waiting to be saved goes out as the page closes or reloads.
    const flush = () => {
      board.flushDrafts();
      inbox.flushPendingClear();
    };
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('hashchange', readHash);
      window.removeEventListener('pagehide', flush);
    };
  });

  // Start the board whenever a token appears (page load with a stored token, or sign-in).
  let started = false;
  $effect(() => {
    if (board.token && invitation === null && !started) {
      started = true;
      if (!board.ready) void board.start();
    }
    if (!board.token) {
      started = false;
      bareLanding = true;
    }
  });

  // A guest with one project opens straight into it; several projects open My Work.
  $effect(() => {
    if (!bareLanding || !board.ready) return;
    bareLanding = false;
    if (board.me?.account.role !== 'guest') return;
    const h = location.hash;
    if (h && h !== '#' && h !== '#/' && h !== '#/home') return;
    const activeSections = board.sections.filter((s) => !s.archived_at);
    if (activeSections.length === 1) {
      history.replaceState(history.state, '', `#/section/${activeSections[0].id}`);
      readHash();
    }
  });

  // The inbox follows the board's stream once it is live; opening a task reads its entries.
  $effect(() => {
    if (!board.authenticated) return;
    untrack(() => inbox.start());
    return () => inbox.stop();
  });

  // The docs index feeds the palette, the favorites bar and the Docs page.
  $effect(() => {
    if (!board.authenticated) return;
    untrack(() => docs.start());
    return () => docs.stop();
  });

  // Chat's channel list and unread badges follow the stream the same way.
  $effect(() => {
    if (!board.authenticated) return;
    untrack(() => chat.start());
    return () => chat.stop();
  });

  // A new deploy reaches an open board by itself: look when the live stream comes back (a
  // deploy restarts the server) and when the tab is shown again (lib/freshness.ts).
  // Update availability follows the same rhythm plus live `updates.available` SSE pushes.
  let wasReconnecting = false;
  $effect(() => {
    const conn = board.conn;
    if (conn === 'reconnecting') {
      wasReconnecting = true;
    } else if (conn === 'live') {
      const reconnected = wasReconnecting;
      wasReconnecting = false;
      untrack(() => {
        void checkForNewBuild();
        if (reconnected && board.ready && board.canManage) void updates.load(true);
      });
    }
    if (board.ready && board.canManage) untrack(() => void updates.load());
  });
  $effect(() => {
    const onShow = () => {
      if (!document.hidden) {
        void checkForNewBuild();
        if (board.ready && board.canManage) void updates.refreshIfStale();
      }
    };
    document.addEventListener('visibilitychange', onShow);
    return () => document.removeEventListener('visibilitychange', onShow);
  });

  // Phone/desktop notifications: keep this browser's subscription current with the server, and
  // let a tapped notification route an already open window (public/sw.js posts the link).
  // The on-demand pages, fetched in the background once the board is up (lib/lazy.svelte.ts).
  $effect(() => {
    if (board.ready && !kiosk) prefetchPages();
  });
  $effect(() => {
    if (board.ready) void syncPush().catch((e) => board.loadFailed('sync device notifications', e));
  });
  $effect(() => {
    if (!('serviceWorker' in navigator)) return;
    const onMessage = (e: MessageEvent) => {
      if (e.data?.type === 'slate-open' && typeof e.data.url === 'string') location.hash = new URL(e.data.url).hash;
    };
    navigator.serviceWorker.addEventListener('message', onMessage);
    return () => navigator.serviceWorker.removeEventListener('message', onMessage);
  });
  $effect(() => {
    if (board.openId) {
      const id = board.openId;
      untrack(() => inbox.readItem(id));
    }
  });

  // The title and, for Slate installed as an app, the count on its taskbar or dock icon: Needs
  // you (lib/attention.ts), the same number as the pill and My Work, because that is the count
  // that means "stop and act". Unread chat keeps its own badge on Chat. While the window is not
  // in front and chat is unread, the title flips between that and "New in #Todo" every
  // FLASH_MS: a browser cannot flash a taskbar button, so the title, the toast and the push
  // are what chat gets.
  let inFront = $state(typeof document === 'undefined' || (!document.hidden && document.hasFocus()));
  $effect(() => {
    const update = () => (inFront = !document.hidden && document.hasFocus());
    window.addEventListener('focus', update);
    window.addEventListener('blur', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      window.removeEventListener('focus', update);
      window.removeEventListener('blur', update);
      document.removeEventListener('visibilitychange', update);
    };
  });
  const where = $derived.by(() => {
    const s = board.selection;
    if (s.kind === 'list') return board.lists[s.id]?.name ?? '';
    if (s.kind === 'section') return board.sections.find((x) => x.id === s.id)?.name ?? '';
    return 'Everything';
  });
  const openTaskTitle = $derived.by(() => {
    const id = board.openId;
    if (!id) return null;
    if (board.detail?.id === id) return board.detail.title;
    return board.items[id]?.title ?? null;
  });
  const openDocTitle = $derived.by(() => {
    if (page !== 'docs' || !docId) return null;
    if (docs.current?.id === docId) return docs.draft?.title ?? docs.current.title;
    return docs.list.find((d) => d.id === docId)?.title ?? null;
  });
  const openChatChannel = $derived.by((): { name: string; kind: 'general' | 'list' | 'section' | 'agent' } | null => {
    if (page !== 'chat' || !chatChannel) return null;
    const ch = chat.channel(chatChannel);
    if (ch) return { name: ch.name, kind: ch.kind };
    if (chatChannel === 'general') return { name: 'General', kind: 'general' };
    if (isAgentChat(chatChannel)) {
      const name = board.accounts[chatChannel.slice(6)]?.display_name ?? '';
      return name ? { name, kind: 'agent' } : null;
    }
    if (chatChannel.startsWith('list:')) {
      const name = board.lists[chatChannel.slice(5)]?.name ?? '';
      return name ? { name, kind: 'list' } : null;
    }
    if (chatChannel.startsWith('section:')) {
      const name = board.sections.find((s) => `section:${s.id}` === chatChannel)?.name ?? '';
      return name ? { name, kind: 'section' } : null;
    }
    return null;
  });
  const titleContext = $derived(
    routeTitle({
      page,
      taskTitle: openTaskTitle,
      scopeName: where,
      scopeChat,
      scopeDocs,
      docTitle: openDocTitle,
      chatChannelName: openChatChannel?.name ?? null,
      chatChannelKind: openChatChannel?.kind ?? null,
      settingsCategory,
    }),
  );

  $effect(() => {
    const { title, count } = windowBadge(board.token ? board.needsTotal : 0, board.token ? titleContext : null);
    const flash = board.token && !inFront ? flashTitle(chat.channels) : null;
    document.title = title;
    const nav = navigator as Navigator & { setAppBadge?: (n?: number) => Promise<void>; clearAppBadge?: () => Promise<void> };
    if (count) void nav.setAppBadge?.(count).catch(() => { /* the browser badge is optional */ });
    else void nav.clearAppBadge?.().catch(() => { /* the in-app count is still current */ });
    if (!flash) return;
    let other = true;
    const timer = setInterval(() => {
      document.title = other ? flash : title;
      other = !other;
    }, FLASH_MS);
    return () => {
      clearInterval(timer);
      document.title = title;
    };
  });

  const missing = $derived.by(() => {
    const s = board.selection;
    if (s.kind === 'list') return !board.lists[s.id];
    if (s.kind === 'section') return !board.sections.some((x) => x.id === s.id);
    return false;
  });

  /** A guest with no shared sections or lists left (e.g. removed and signed back in). */
  const guestNoAccess = $derived(
    board.ready &&
      board.me?.account.role === 'guest' &&
      !board.me.access?.all &&
      Object.keys(board.me.access?.sections ?? {}).length === 0 &&
      Object.keys(board.me.access?.lists ?? {}).length === 0 &&
      board.sections.length === 0 &&
      Object.keys(board.lists).length === 0,
  );

  // Monitor mode: a clock, and a cursor that hides when the mouse rests.
  const clockFmt = workspaceFormatter(undefined, {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
  let cursor = $state(true);
  let cursorTimer: ReturnType<typeof setTimeout> | undefined;
  function wake() {
    if (!kiosk) return;
    cursor = true;
    clearTimeout(cursorTimer);
    cursorTimer = setTimeout(() => (cursor = false), 3000);
  }

  function typing(t: EventTarget | null): boolean {
    const el = t as HTMLElement | null;
    return !!el && (/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName) || el.isContentEditable);
  }

  /** j / k: the next or previous task on the page, in screen order, from the one the mouse is on,
   * else from the one highlighted last; Enter opens it.
   * When a task window is open, step directly to the next or previous task in the current view. */
  function step(dir: 1 | -1) {
    if (board.openId) {
      const ids = board.order.length
        ? board.order
        : [...document.querySelectorAll<HTMLElement>('main [data-item]')]
            .filter((el) => el.offsetParent)
            .map((el) => el.dataset.item)
            .filter((id): id is string => !!id);
      if (!ids.length) return;
      const at = ids.indexOf(board.openId);
      const nextId = ids[at < 0 ? (dir > 0 ? 0 : ids.length - 1) : Math.min(ids.length - 1, Math.max(0, at + dir))];
      if (nextId && nextId !== board.openId) void board.open(nextId);
      return;
    }
    const id = focusedItemId();
    const isPlace = (el: HTMLElement) => (id ? el.dataset.item === id : el.classList.contains('kb-focus'));
    const next = neighbour('main [data-item]', isPlace, dir);
    if (!next) return;
    stepTo(next.dataset.item ?? null);
    for (const el of document.querySelectorAll('main .kb-focus')) el.classList.remove('kb-focus');
    next.classList.add('kb-focus');
    next.scrollIntoView({ block: 'nearest' });
  }

  /** The hovered or j/k-focused task, only while it is still rendered and visible on this page. */
  function focusedItemId(): string | null {
    const id = board.focusId;
    if (!id) return null;
    const el = [...document.querySelectorAll<HTMLElement>('main [data-item]')].find(
      (node) => node.dataset.item === id && node.offsetParent,
    );
    if (el) return id;
    board.focusId = null;
    return null;
  }

  /** Only a task with explicit keyboard focus (`.kb-focus` from j/k, or containing activeElement):
   * prevents `e` from accidentally completing a card that merely sits under a resting pointer. */
  function keyboardFocusedItemId(): string | null {
    const id = board.focusId;
    if (!id) return null;
    const active = document.activeElement;
    const el = [...document.querySelectorAll<HTMLElement>('main [data-item]')].find(
      (node) =>
        node.dataset.item === id &&
        node.offsetParent &&
        (node.classList.contains('kb-focus') || (active instanceof Node && node.contains(active))),
    );
    return el ? id : null;
  }

  function clickModalControl(selector: string) {
    const el = document.querySelector<HTMLElement>(selector);
    el?.click();
  }

  // `g` then a letter jumps: g h My Work, g i Inbox, g e Everything.
  let chord = 0;

  function onKey(e: KeyboardEvent) {
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k' && !kiosk) {
      e.preventDefault();
      palette = !palette;
      return;
    }
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === 'z' && !typing(e.target) && board.ready && !kiosk) {
      e.preventDefault();
      void board.undoLast();
      return;
    }
    if (e.key === 'Escape') {
      if (task.viewing) task.closeViewer();
      else if (quickAddOpen) quickAddOpen = false;
      else if (palette) palette = false;
      else if (sheet) sheet = false;
      else if (board.openId) board.close();
      else if (board.selected.size) board.clearSelection();
      else navOpen = false;
      if (typing(e.target)) (e.target as HTMLElement).blur();
      return;
    }
    if (typing(e.target) || e.metaKey || e.ctrlKey || e.altKey || !board.ready || kiosk) return;
    if (chord && Date.now() - chord < 1200) {
      chord = 0;
      const to = { h: '#/home', i: '#/inbox', e: '#/everything', p: '#/docs', m: '#/chat' }[e.key];
      if (to) {
        e.preventDefault();
        location.hash = to;
        return;
      }
    }
    chord = 0;
    // With the task window open, only the keys about that task act; the board behind stays put.
    if (board.openId && !['e', 's', 'g', '?', 'j', 'k', 'd', 'a', 'p', 'm'].includes(e.key)) return;
    switch (e.key) {
      case 'g':
        chord = Date.now();
        return;
      case 'j':
        e.preventDefault();
        return step(1);
      case 'k':
        e.preventDefault();
        return step(-1);
      case 'd':
        if (board.openId) {
          e.preventDefault();
          clickModalControl('.tw [data-tw-due] button');
        }
        return;
      case 'a':
        if (board.openId) {
          e.preventDefault();
          clickModalControl('.tw [data-tw-assignees] button');
        }
        return;
      case 'p':
        if (board.openId) {
          e.preventDefault();
          clickModalControl('.tw [data-tw-priority] button');
        }
        return;
      case 'm':
        if (board.openId) {
          e.preventDefault();
          clickModalControl('.tw .tw-move');
        }
        return;
      case 'Enter': {
        const id = !board.openId && document.activeElement === document.body ? focusedItemId() : null;
        if (id) {
          e.preventDefault();
          void board.open(id);
        }
        return;
      }
      case 'e': {
        // Done: complete the open task, or the keyboard-focused card (never a resting pointer hover).
        const id = board.openId ?? keyboardFocusedItemId();
        if (id) void board.toggleComplete(id);
        return;
      }
      case '/':
        e.preventDefault();
        if (document.getElementById('view-search')) {
          document.getElementById('view-search')?.focus();
        } else {
          document.getElementById('filter-btn')?.click();
          flushSync(); // the box is there before the next key is typed
          document.getElementById('view-search')?.focus();
        }
        return;
      case 'c':
        e.preventDefault();
        quickAddOpen = true;
        return;
      case 'b':
        board.setLens({ layout: board.active.config.layout === 'board' ? 'list' : 'board' });
        return;
      case 'f':
        e.preventDefault();
        document.getElementById('filter-btn')?.click();
        return;
      case 'x': {
        const id = focusedItemId();
        if (id) board.toggleSelect(id);
        return;
      }
      case 's': {
        // Star: pin the open task, or the card under the pointer, to the favorites bar.
        const id = board.openId ?? focusedItemId();
        if (id) void board.toggleFavorite('item', id);
        return;
      }
      case '?':
        sheet = !sheet;
        return;
    }
  }
</script>

<svelte:window onkeydown={onKey} onmousemove={wake} onpointermove={pointerMoved} />

{#if invitation !== null || !board.token}
  <TokenScreen {invitation} oncancel={() => (invitation = null)} />
{:else}
  <div class="shell" class:nav-open={navOpen} class:selecting={board.selected.size > 0} class:kiosk class:no-cursor={kiosk && !cursor}>
    {#if kiosk}
      <header class="kiosk-bar">
        <span class="brand">Slate</span>
        <span class="clock">{clockFmt.format(board.now)}</span>
        <span class="conn conn-{board.conn}" title={board.conn === 'live' ? 'Live' : 'Reconnecting'}></span>
      </header>
    {:else}
      <header class="topbar">
        <button class="icon menu" aria-label="Menu" onclick={() => (navOpen = !navOpen)}><Icon name="menu" size={18} /></button>
        <span class="brand">Slate</span>
        <span class="where">{page ? PAGE_LABELS[page] : where}</span>
        <button class="icon top-search" aria-label="Search" onclick={() => (palette = true)}><Icon name="search" size={18} /></button>
        <UpdateButton mode="mobile" />
        <NeedsBadge mode="top" />
        <AgentChatButton cls="top-agent" />
        <a class="icon top-inbox" href="#/inbox" aria-label="Inbox{inbox.unread ? `, ${inbox.unread} unread` : ''}"
          ><Icon name="bell" size={18} />{#if inbox.unread}<span class="badge">{inbox.unread > 99 ? '99+' : inbox.unread}</span>{/if}</a
        >
      </header>
      <FavoritesBar />
      <Nav onpick={() => (navOpen = false)} {page} {docId} />
      <button class="scrim" aria-label="Close menu" tabindex="-1" onclick={() => (navOpen = false)}
      ></button>
    {/if}
    {#if !kiosk}<PullToRefresh />{/if}
    <!-- My Work and the Inbox show the full Needs you panel, so the pill stays off them. -->
    {#if board.ready && !kiosk && page !== 'home' && page !== 'inbox'}<NeedsBadge mode="float" />{/if}
    <main class="main">
      {#if !board.online}
        <div class="banner offline" role="status">
          <Icon name="wifiOff" />You're offline. This is what was loaded; changes can't be saved until you're back.
        </div>
      {:else if board.conn === 'reconnecting'}
        <div class="banner" role="status">
          <Icon name="wifiOff" />Reconnecting… other people's changes will catch up when the line is back.
        </div>
      {/if}
      {#if board.ready && !kiosk && !guestNoAccess}
        <div class="page-search-row">
          <SearchBar onsearch={() => (palette = true)} />
          <div class="page-search-row-right">
            <UpdateButton mode="desktop" />
            <AgentChatButton />
          </div>
        </div>
      {/if}
      {#if !board.ready && board.stalled}
        <EmptyState icon="wifiOff" title="Can't reach Slate" hint="Still trying. The board opens by itself when Slate answers.">
          <button class="secondary" onclick={() => location.reload()}>Reload</button>
        </EmptyState>
      {:else if !board.ready}
        <Skeleton />
      {:else if guestNoAccess && page !== 'settings' && !kiosk}
        <EmptyState
          icon="lock"
          title="Nothing is shared with you any more"
          hint="You no longer have access to any project or list in this workspace. Ask the workspace owner to share a project or send a new invitation if you still need access."
        >
          <button class="secondary" onclick={() => void board.logout()}>Sign out</button>
        </EmptyState>
      {:else if page === 'rules' && !kiosk}
        {@const RulesPage = pages.rules.component}
        {#if RulesPage}<RulesPage />{:else}<PageLoad page={pages.rules} />{/if}
      {:else if page === 'agents'}
        {@const AgentsPage = pages.agents.component}
        {#if AgentsPage}<AgentsPage />{:else}<PageLoad page={pages.agents} />{/if}
      {:else if page === 'docs' && !kiosk}
        {@const DocsPage = pages.docs.component}
        {#if DocsPage}<DocsPage id={docId} />{:else}<PageLoad page={pages.docs} />{/if}
      {:else if page === 'archive' && !kiosk}
        {@const ArchivePage = pages.archive.component}
        {#if ArchivePage}<ArchivePage />{:else}<PageLoad page={pages.archive} />{/if}
      {:else if (page === 'settings' || page === 'members' || page === 'audit' || page === 'health') && !kiosk}
        {@const SettingsPage = pages.settings.component}
        {#if SettingsPage}<SettingsPage category={settingsCategory} />{:else}<PageLoad page={pages.settings} />{/if}
      {:else if page === 'chat' && !kiosk}
        {@const ChatPage = pages.chat.component}
        {#if ChatPage}<ChatPage channelKey={chatChannel} threadId={chatThread} />{:else}<PageLoad page={pages.chat} />{/if}
      {:else if missing}
        <EmptyState
          icon="archive"
          title="That {board.selection.kind} is gone"
          hint="It was archived or deleted. Pick another on the left, or restore it from the Archive page."
        >
          <a class="primary" href="#/everything">Go to Everything</a>
        </EmptyState>
      {:else if page === 'home' && !kiosk}
        <HomePage />
      {:else if page === 'inbox' && !kiosk}
        <InboxPage />
      {:else}
        <ScopePage scope={board.selection} {kiosk} chat={scopeChat && !kiosk} docsTab={scopeDocs && !kiosk} threadId={chatThread} />
      {/if}
    </main>
    {#if board.ready && !kiosk && chatPanel.open && page !== 'chat' && !scopeChat}
      <ChatPanel />
    {/if}
    {#if board.openId}
      <TaskModal />
    {/if}
    <!-- Above the task window; also opened from a chat message's files, with no task open. -->
    <MediaViewer />
    {#if palette}
      <CommandPalette
        onclose={() => (palette = false)}
        onshortcuts={() => (sheet = true)}
        onquickadd={() => (quickAddOpen = true)}
      />
    {/if}
    {#if quickAddOpen}
      <QuickAddModal onclose={() => (quickAddOpen = false)} />
    {/if}
    {#if sheet}
      {@const ShortcutSheet = pages.shortcuts.component}
      {#if ShortcutSheet}<ShortcutSheet onclose={() => (sheet = false)} />{:else}<PageLoad page={pages.shortcuts} dialog />{/if}
    {/if}
    {#if board.shareTarget}
      <ShareDialog kind={board.shareTarget.kind} id={board.shareTarget.id} />
    {/if}
    {#if !kiosk && updates.dialogOpen && board.canManage}
      <UpdateDialog />
    {/if}
    {#if !kiosk}<AiReceipt />{/if}
    {#if board.toast}
      <div class="toast" class:soft={!board.toastFailed} role="alert">
        <span class="toast-icon"><Icon name={board.toastFailed ? 'alert' : 'info'} size={16} /></span>
        <span>{board.toast}</span>
        {#if board.toastAction}
          {@const act = board.toastAction}
          <button
            class="toast-action"
            onclick={() => {
              act.run();
              board.toast = null;
              board.toastAction = null;
            }}>{act.label}</button
          >
        {/if}
      </div>
    {/if}
  </div>
{/if}
