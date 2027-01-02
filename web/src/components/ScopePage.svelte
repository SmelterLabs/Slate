<script lang="ts">
  // One scope (Everything, a section or a list) through its active view: tabs, toolbar, quick
  // add, then the board or list layout. The engine runs once here per change, never per card.
  import { tick, untrack } from 'svelte';
  import { board } from '../lib/store.svelte';
  import { agents } from '../lib/agents.svelte';
  import { namesUnknown, runView, type Group, type Scope, type ViewConfig } from '../lib/views';
  import AlsoShow from './AlsoShow.svelte';
  import BoardView from './BoardView.svelte';
  import BulkBar from './BulkBar.svelte';
  import ListLayout from './ListLayout.svelte';
  import QuickAddBar from './QuickAddBar.svelte';
  import TableView from './TableView.svelte';
  import Toolbar from './Toolbar.svelte';
  import ViewTabs from './ViewTabs.svelte';
  import TemplatesModal from './TemplatesModal.svelte';
  import CsvImportModal from './CsvImportModal.svelte';
  import EmptyState from './EmptyState.svelte';
  import Skeleton from './Skeleton.svelte';
  import Icon from './Icon.svelte';
  import ProjectHome from './ProjectHome.svelte';
  import DrawerPage from './docs/DrawerPage.svelte';
  import SectionDocsTab from './docs/SectionDocsTab.svelte';
  import ChannelView from './chat/ChannelView.svelte';
  import { badge, channelKey } from '../lib/chat';
  import { chat as chatState } from '../lib/chat.svelte';
  import { docs as docsState } from '../lib/docs.svelte';
  import { LEVEL_LABEL, atLeast, isPartnerOn, sectionLevel } from '../lib/permissions';

  let {
    scope,
    kiosk = false,
    chat = false,
    docsTab = false,
    threadId = null,
  }: { scope: Scope; kiosk?: boolean; chat?: boolean; docsTab?: boolean; threadId?: string | null } = $props();
  /** The Chat tab: this list's or section's chat in place of a view. */
  const inChat = $derived(chat && scope.kind !== 'everything');
  /** The Docs tab: this section's unified docs view in place of task views. */
  const inDocs = $derived(docsTab && scope.kind === 'section');
  const sectionChannel = $derived(scope.kind === 'section' ? chatState.channel(channelKey('section', scope.id)) : null);
  const sectionDocCount = $derived.by(() => {
    if (scope.kind !== 'section') return 0;
    const listIds = new Set(board.listsOf(scope.id).map((l) => l.id));
    return docsState.list.filter(
      (d) => !d.archived_at && (d.section_id === scope.id || (!!d.list_id && listIds.has(d.list_id))),
    ).length;
  });

  const active = $derived(board.active);
  const config = $derived(active.config);
  // Plain copies, not the $state proxies: see board.plainItems.
  const groups = $derived(
    runView(board.plainItems, $state.snapshot(scope), $state.snapshot(config) as ViewConfig, board.ctx),
  );
  /** A filter on an account that may still be named: its cards would be wrong, so none are shown. */
  const naming = $derived(agents.rosterPending && namesUnknown(config.filter, board.ctx));
  const wide = $derived(scope.kind !== 'list');
  const title = $derived(
    scope.kind === 'everything'
      ? 'Everything'
      : scope.kind === 'section'
        ? (board.sections.find((s) => s.id === scope.id)?.name ?? '')
        : (board.lists[scope.id]?.name ?? ''),
  );
  const crumb = $derived(
    scope.kind === 'list' ? board.sections.find((s) => s.id === board.lists[scope.id]?.section_id)?.name : null,
  );
  const shown = $derived(new Set(groups.flatMap((g) => g.items.map((i) => i.id))).size);

  // Screen order for shift-click ranges.
  $effect(() => {
    board.order = groups.flatMap((g) => g.items.map((i) => i.id));
  });

  // What this token may do here (the server enforces it; this only explains a refusal early).
  const level = $derived(
    scope.kind === 'list'
      ? board.levelOn(scope.id)
      : scope.kind === 'section'
        ? sectionLevel(board.me?.access, scope.id)
        : null,
  );
  const isPrivate = $derived(
    scope.kind === 'list'
      ? !!board.lists[scope.id]?.private
      : scope.kind === 'section'
        ? !!board.sections.find((s) => s.id === scope.id)?.private
        : false,
  );
  const isGuest = $derived(board.me?.account.role === 'guest');

  // Quick add only where this token may file tasks (a guest with a view share gets none).
  const canAdd = $derived(
    Object.values(board.lists).some(
      (l) =>
        (scope.kind === 'everything' || (scope.kind === 'list' ? l.id === scope.id : l.section_id === scope.id)) &&
        atLeast(board.levelOn(l.id), 'edit'),
    ),
  );

  /** A drawer (a list of documents) shows its files instead of task views. */
  const isDrawer = $derived(scope.kind === 'list' && board.lists[scope.id]?.kind === 'drawer');
  const showsTasks = $derived(!inChat && !inDocs && !isDrawer);
  $effect(() => {
    board.orderShown = showsTasks;
    return () => (board.orderShown = false);
  });

  // "Show on board" (board.showOnBoard): scroll to the card, light it and give it the keyboard.
  // A folded column or group opens for this visit only; the saved view and the folds the account
  // remembers stay as they are.
  let pageEl = $state<HTMLElement>();
  /** The layout in use: open group `key` and render at least its first `count` cards. */
  let layout = $state<{ reveal: (key: string, count: number) => void }>();
  $effect(() => {
    const id = board.locating;
    if (!id || !showsTasks || !layout) return;
    const item = board.items[id];
    const group = groups.find((g) => g.items.some((i) => i.id === id));
    if (!group && board.partial) return; // finished, perhaps: it is still to come
    // Not here, and not its own list: the page is on its way there.
    if (item && !group && !(scope.kind === 'list' && scope.id === item.list_id)) return;
    untrack(() => {
      board.locating = null;
      if (group) void locate(id, group);
      else if (item?.parent_id && !config.show_subtasks && !board.needFor(item)) board.flash(`“${item.title}” is a subtask, and this view hides subtasks.`);
      else if (item) board.flash(`The current filters hide “${item.title}”.`);
    });
  });
  async function locate(id: string, group: Group) {
    const find = () => pageEl?.querySelector<HTMLElement>(`:is(.card, .row, .t-row)[data-item="${id}"]`);
    if (!find()) layout?.reveal(group.key, group.items.findIndex((i) => i.id === id) + 1);
    await tick();
    const el = find();
    if (!el) return;
    // Groups passed on the way build their rows, which stops a smooth scroll or moves the card: go at once
    // when it is far, or when rows not built yet lie between.
    const { top } = el.getBoundingClientRect();
    const screen = window.innerHeight;
    const unbuilt = (rest: Element) => {
      const at = rest.getBoundingClientRect();
      return at.height > 0 && at.bottom > Math.min(top, 0) - screen && at.top < Math.max(top, screen) + screen;
    };
    const far =
      config.layout !== 'board' && (Math.abs(top) > 2 * screen || [...pageEl!.querySelectorAll('[data-rest]')].some(unbuilt));
    const still = far || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    el.focus({ preventScroll: true });
    el.scrollIntoView({ block: 'center', inline: 'nearest', behavior: still ? 'auto' : 'smooth' });
    el.classList.add('located');
    setTimeout(() => el.classList.remove('located'), 2400);
  }

  // The gear appears when the store provides board.openListSettings(listId).
  const openSettings = $derived(
    (board as unknown as { openListSettings?: (id: string) => void }).openListSettings,
  );
  let templatesOpen = $state(false);
  let csvImportOpen = $state(false);
</script>

{#snippet toCome()}
  <p class="muted pad to-come" role="status" data-partial>
    {board.restLate
      ? 'Finished tasks and descriptions have not loaded yet. Trying again…'
      : 'Still loading finished tasks and descriptions…'}
  </p>
{/snippet}

<section
  class="list-page"
  class:kiosk-page={kiosk}
  class:board-mode={config.layout === 'board' && !inChat && !inDocs}
  class:chat-mode={inChat}
  data-scope={scope.kind}
  bind:this={pageEl}
>
  <div class="list-head">
    <div class="list-head-left">
      <h2>
        {#if crumb}<span class="muted crumb">{crumb} /</span>{/if}
        {title}
        {#if kiosk}<span class="muted view-name">· {active.name}</span>{/if}
      </h2>
      {#if !inChat && !inDocs && !naming}<span class="list-count" title="Tasks currently visible in this view">{board.partial ? '…' : shown}</span>{/if}
      {#if scope.kind === 'everything' && !kiosk}
        <div class="seg" role="group" aria-label="Everything scope" data-everything-scope>
          <button
            class:on={board.everythingScope === 'mine'}
            aria-pressed={board.everythingScope === 'mine'}
            onclick={() => (board.everythingScope = 'mine')}
            title="Tasks assigned to you, created unassigned by you, or waiting on you">Mine</button
          >
          <button
            class:on={board.everythingScope === 'all'}
            aria-pressed={board.everythingScope === 'all'}
            onclick={() => (board.everythingScope = 'all')}
            title="All visible tasks across the workspace">All</button
          >
        </div>
      {/if}
      {#if scope.kind === 'list' && !isDrawer && board.lists[scope.id]?.reference}<span class="ref-mark" data-reference>Reference</span>{/if}
      {#if isPrivate}<span class="private-chip" title="Private: only owners, admins and people it is shared with"
          ><Icon name="lock" size={12} /> Private</span
        >{/if}
    </div>
    <div class="list-head-right">
      {#if scope.kind === 'list' && !isDrawer && canAdd && !kiosk && !isGuest}
        <button class="share-btn" type="button" onclick={() => (templatesOpen = true)} title="Save or apply task and list templates"
          >Templates</button
        >
        <button class="share-btn" type="button" onclick={() => (csvImportOpen = true)} title="Import tasks from a CSV file"
          >Import CSV</button
        >
      {/if}
      {#if scope.kind !== 'everything' && !kiosk && (board.canManage || (scope.kind === 'section' && isPartnerOn(board.me?.access, scope.id)))}
        {@const target = scope}
        <button class="share-btn" onclick={() => board.openShare(target.kind, target.id)} title="Who can see and change this {target.kind}"
          ><Icon name="share" size={14} /> Share</button
        >
      {/if}
      {#if scope.kind === 'list' && openSettings && !kiosk}
        {@const id = scope.id}
        <button class="icon" aria-label="List settings" title="List settings" onclick={() => openSettings.call(board, id)}
          ><Icon name="gear" size={16} /></button
        >
      {/if}
    </div>
  </div>
  {#if scope.kind === 'section' && !kiosk}
    <nav class="project-tabs" aria-label="Project sections" data-project-tabs>
      <a class="project-tab" class:on={!inChat && !inDocs} aria-current={!inChat && !inDocs ? 'page' : undefined} href="#/section/{scope.id}">
        <Icon name="board" size={14} />
        <span>Tasks</span>
        {#if shown && !naming}<span class="count">{board.partial ? '…' : shown}</span>{/if}
      </a>
      <a class="project-tab" class:on={inDocs} aria-current={inDocs ? 'page' : undefined} href="#/section/{scope.id}/docs">
        <Icon name="page" size={14} />
        <span>Docs</span>
        {#if sectionDocCount}<span class="count">{sectionDocCount}</span>{/if}
      </a>
      <a class="project-tab" class:on={inChat} aria-current={inChat ? 'page' : undefined} href="#/section/{scope.id}/chat">
        <Icon name="chat" size={14} />
        <span>Chat</span>
        {#if sectionChannel?.mentions}<span class="count hot" title="Mentions you">@{badge(sectionChannel.mentions)}</span
          >{:else if sectionChannel?.unread}<span class="count" title="Unread">{badge(sectionChannel.unread)}</span>{/if}
      </a>
    </nav>
  {/if}
  <!-- For a guest on a private project: welcome + what needs them now come first, then tasks.
       For everyone: tasks come before the compact foldable Project home panel. -->
  {#if scope.kind === 'section' && isPrivate && !inChat && !inDocs && !kiosk && isGuest}
    {#key scope.id}<ProjectHome id={scope.id} part="welcome" />{/key}
  {/if}
  {#if inDocs && scope.kind === 'section'}
    {#key scope.id}
      <SectionDocsTab sectionId={scope.id} canEdit={atLeast(level ?? undefined, 'edit')} />
    {/key}
  {:else if inChat && scope.kind !== 'everything'}
    {#if scope.kind === 'list'}<ViewTabs chat />{/if}
    {#key scope.id}
      <ChannelView channelKey={channelKey(scope.kind, scope.id)} {threadId} embedded />
    {/key}
  {:else if isDrawer && scope.kind === 'list'}
    {@const drawerId = scope.id}
    <nav class="drawer-tabs" aria-label="Drawer tabs">
      <span class="on">Files</span>
      <a href="#/list/{drawerId}/chat"><Icon name="chat" size={13} /> Chat</a>
    </nav>
    {#key drawerId}<DrawerPage listId={drawerId} />{/key}
  {:else}
  {#if scope.kind === 'list' && level && !atLeast(level, 'edit') && !kiosk}
    <div class="level-banner" role="note">
      <Icon name={level === 'view' ? 'eye' : 'comment'} size={14} />
      {LEVEL_LABEL[level]}: {level === 'view'
        ? 'you can read this list and its tasks, but not change them.'
        : 'you can read and comment here, but not change tasks.'}
    </div>
  {/if}
  {#if !kiosk}
    <ViewTabs />
    <Toolbar {canAdd} />
    {#if scope.kind === 'list' && board.lists[scope.id]}
      {@const listId = scope.id}
      <AlsoShow
        options={board.alsoShowOptions(listId)}
        own={board.alsoShowOwn(listId)}
        setting={board.alsoShowFor(listId)}
        saving={board.alsoShowSaving}
        onchange={(setting) => board.setAlsoShow(listId, setting)}
      />
    {/if}
    {#if canAdd}<QuickAddBar {scope} viewKey={active.key} />{/if}
    <BulkBar />
  {/if}

  {#if naming}
    <Skeleton />
  {:else}
  {#if board.partial}
    <!-- Finished tasks and descriptions are still to come, so nothing here is "no results" yet. -->
    {#if !kiosk && !shown}{@render toCome()}{/if}
  {:else if !shown && !kiosk && (board.q.trim() || config.filter.rules.length)}
    <EmptyState
      icon="search"
      title="No tasks match"
      hint={board.q.trim()
        ? `Nothing in this view matches “${board.q.trim()}”.`
        : 'The filters on this view hide every task.'}
    >
      {#if board.q.trim()}<button class="primary" onclick={() => (board.q = '')}>Clear search</button>{/if}
      {#if config.filter.rules.length}
        <button class="chip-btn" onclick={() => board.setConfig({ filter: { ...config.filter, rules: [] } })}
          >Clear filters</button
        >
      {/if}
    </EmptyState>
  {:else if !shown && !kiosk && config.layout !== 'board'}
    <EmptyState
      icon="sparkle"
      title={scope.kind === 'everything' ? 'All clear' : 'Nothing here yet'}
      hint="Add a task above (press c), or ask an agent to file one. New tasks appear here live."
    />
  {/if}

  {#if config.layout === 'board'}
    <BoardView bind:this={layout} {groups} {config} {wide} {scope} viewKey={active.key} {kiosk} {canAdd} />
  {:else if config.layout === 'table'}
    <TableView bind:this={layout} {groups} {config} {scope} viewKey={active.key} />
  {:else}
    <ListLayout bind:this={layout} {groups} {config} {wide} {scope} />
  {/if}
  <!-- Under the tasks on screen, which must not move when this comes and goes. -->
  {#if board.partial && !kiosk && shown && (board.restLate || groups.every((g) => g.pending))}{@render toCome()}{/if}
  {#if scope.kind === 'section' && isPrivate && !inChat && !inDocs && !kiosk}
    {#key scope.id}<ProjectHome id={scope.id} part="details" />{/key}
  {/if}
  {/if}
  {/if}
</section>

{#if templatesOpen && scope.kind === 'list' && board.lists[scope.id]}
  <TemplatesModal
    listId={scope.id}
    sectionId={board.lists[scope.id].section_id}
    listName={board.lists[scope.id].name}
    onclose={() => (templatesOpen = false)}
  />
{/if}

{#if csvImportOpen && scope.kind === 'list' && board.lists[scope.id]}
  <CsvImportModal
    listId={scope.id}
    listName={board.lists[scope.id].name}
    onclose={() => (csvImportOpen = false)}
  />
{/if}
