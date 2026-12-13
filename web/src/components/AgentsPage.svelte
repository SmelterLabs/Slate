<script lang="ts">
  // The Agents workspace (#/agents and #/agents/:handle): master-detail split layout with a
  // compact left roster rail showing live readiness indicators and a right detail workspace
  // with Overview & Setup (live 3-step SSE onboarding checklist), Activity & Queue, and
  // Access & Tokens. Nothing here polls: roster, feed, plan, and connection state all update
  // over the board's existing SSE stream.
  import { onDestroy, onMount, untrack } from 'svelte';
  import { agents, isOnline, STATE_LABEL } from '../lib/agents.svelte';
  import { get } from '../lib/api';
  import { changesReference } from '../lib/board/events';
  import { connections } from '../lib/connection-data.svelte';
  import { canManageConnections, connectionStatus } from '../lib/connections';
  import { shownProgress } from '../lib/conversation';
  import { ago, fullStamp } from '../lib/format';
  import { verb } from '../lib/history';
  import { leaseLine, movesPlan, planWhen, REASON_LABEL, type AgentPlan, type PlanOut } from '../lib/plan';
  import { board } from '../lib/store.svelte';
  import { waitingOn } from '../lib/words';
  import type { Account, AgentEntry, SlateEvent } from '../lib/types';
  import Icon from './Icon.svelte';
  import AddAgentModal from './agents/AddAgentModal.svelte';
  import AgentAccessTab from './agents/AgentAccessTab.svelte';
  import AgentSetupChecklist from './agents/AgentSetupChecklist.svelte';

  let { handle = null }: { handle?: string | null } = $props();

  type Tab = 'overview' | 'activity' | 'access';

  interface Stats {
    routes: { method: string; route: string; count: number; p50_ms: number; p95_ms: number }[];
    live_streams: number;
  }

  let activeTab = $state<Tab>('overview');
  let showAddModal = $state(false);
  let showAllActivity = $state(false);
  let presetListsByAccount = $state<Record<string, string[]>>({});
  let stats = $state<Stats | null>(null);
  let plan = $state<AgentPlan[] | null>(null);
  let planGeneration = 0;

  const admin = $derived(canManageConnections(board.me));
  const privatePresence = $derived(!!board.me?.access && !board.me.access.all);

  // Selected agent: matches #/agents/:handle when present, otherwise defaults to the first agent.
  const selected = $derived.by<AgentEntry | null>(() => {
    if (!agents.agents.length) return null;
    if (handle) {
      return agents.agents.find((a) => a.account.handle === handle) ?? agents.agents[0];
    }
    return agents.agents[0];
  });

  // Reset tab when switching to a different agent if Access tab isn't allowed for that agent.
  let lastSelectedId = $state<string | null>(null);
  $effect(() => {
    const id = selected?.account.id ?? null;
    if (id !== lastSelectedId) {
      lastSelectedId = id;
      activeTab = 'overview';
      showAllActivity = false;
    }
  });

  const canManageSelected = $derived(
    selected ? admin || board.me?.account.id === selected.account.id : false,
  );

  // Watch connection status for every agent the current user is allowed to inspect so the
  // left roster rail and detail readiness badges update live over SSE.
  $effect(() => {
    const ids = agents.agents
      .filter((a) => admin || board.me?.account.id === a.account.id)
      .map((a) => a.account.id);
    const unsubs = untrack(() => ids.map((id) => connections.watch(id)));
    return () => {
      for (const off of unsubs) off();
    };
  });

  onMount(() => {
    void agents.load();
    if (board.canManage) {
      void get<Stats>('/stats')
        .then((s) => (stats = s))
        .catch((e) => board.loadFailed('load agent statistics', e));
    }
    void loadPlan();
  });

  async function loadPlan() {
    const generation = ++planGeneration;
    try {
      const out = await get<PlanOut>('/agents/plan');
      if (generation === planGeneration) plan = out.agents;
    } catch (e) {
      if (generation === planGeneration) {
        plan = plan ?? [];
        board.loadFailed('load the agent plan', e);
      }
    }
  }

  let planTimer: ReturnType<typeof setTimeout> | undefined;
  const offPlan = board.onEvent((ev) => {
    if (!movesPlan(ev.type) && !changesReference(ev)) return;
    clearTimeout(planTimer);
    planTimer = setTimeout(() => void loadPlan(), 400);
  });
  onDestroy(() => {
    offPlan();
    clearTimeout(planTimer);
  });

  const busy = $derived(agents.agents.flatMap((a) => a.working));
  const inProgress = $derived(busy.filter((w) => w.state === 'working').length);
  const blocked = $derived(busy.filter((w) => w.state === 'blocked').length);
  const review = $derived(busy.filter((w) => w.state === 'review').length);
  const median = $derived.by(() => {
    if (!stats?.routes.length) return null;
    const total = stats.routes.reduce((n, r) => n + r.count, 0);
    return stats.routes.reduce((ms, r) => ms + (r.p50_ms * r.count) / total, 0);
  });

  const selectedPlan = $derived(
    selected ? (plan ?? []).find((p) => p.id === selected.account.id) ?? null : null,
  );
  const selectedQueueCount = $derived(
    (selected?.working.length ?? 0) +
      (selectedPlan?.next.length ?? 0) +
      (selectedPlan?.leases.length ?? 0),
  );
  const selectedFeed = $derived(
    selected && !showAllActivity
      ? agents.feed.filter((e) => e.actor_id === selected.account.id)
      : agents.feed,
  );
  const selectedRecentEvent = $derived(
    selected ? agents.feed.find((e) => e.actor_id === selected.account.id) ?? null : null,
  );

  const ctx = {
    name: (id: string) => board.accountName(id) ?? agents.entry(id)?.account.display_name,
    status: (id: string) => {
      for (const l of Object.values(board.lists)) {
        const s = l.statuses.find((x) => x.id === id);
        if (s) return s.name;
      }
      return undefined;
    },
    title: (id: string) => board.items[id]?.title,
  };

  function presence(a: AgentEntry): { tone: string; text: string } {
    if (privatePresence) return { tone: 'unknown', text: 'Shared lists only' };
    if (a.live_streams > 0) return { tone: 'on', text: 'Live now' };
    const last = [a.last_seen_at, a.last_event_at].filter(Boolean).sort().at(-1);
    if (!last) return { tone: 'off', text: 'Never seen' };
    const via = a.last_seen_via && a.last_seen_via !== 'stream' ? ` via ${a.last_seen_via.toUpperCase()}` : '';
    return { tone: isOnline(a, board.now) ? 'on' : 'off', text: `Seen ${ago(last, board.now)}${via}` };
  }

  function readinessOf(a: AgentEntry): { tone: 'ready' | 'pending' | 'bad' | 'setup'; label: string } {
    const data = connections.byAccount[a.account.id];
    if (data?.loaded && !data.error) {
      const active = data.rows.filter((c) => c.state !== 'revoked');
      const ready = active.find((c) => connectionStatus(c, board.now).label === 'Ready');
      if (ready) return { tone: 'ready', label: 'Ready' };
      const latest = active.at(-1);
      if (latest) {
        const st = connectionStatus(latest, board.now);
        if (st.label === 'Needs attention' || st.label === 'Offline') {
          return { tone: 'bad', label: st.label };
        }
        return { tone: 'pending', label: st.label };
      }
    }
    if (!privatePresence && isOnline(a, board.now)) {
      return { tone: 'ready', label: 'Online' };
    }
    return { tone: 'setup', label: 'Setup needed' };
  }

  function selectAgent(agentHandle: string) {
    location.hash = `#/agents/${encodeURIComponent(agentHandle)}`;
  }

  function handleAgentCreated(account: Account, listIds: string[]) {
    showAddModal = false;
    if (listIds.length) {
      presetListsByAccount = { ...presetListsByAccount, [account.id]: listIds };
    }
    void agents.load().then(() => {
      activeTab = 'overview';
      selectAgent(account.handle);
    });
  }

  function who(id: string): string {
    return ctx.name(id) ?? 'An agent';
  }

  function itemTitle(ev: SlateEvent): string | null {
    if (!ev.item_id) return null;
    const after = ev.after as { title?: string } | null;
    return board.items[ev.item_id]?.title ?? (typeof after?.title === 'string' ? after.title : null);
  }
</script>

<section class="agents-page" aria-label="Agents">
  <header class="ag-head">
    <div class="ag-title">
      <h1>Agents</h1>
      <p class="muted">Connect your agents, watch what they are working on, and manage their access.</p>
    </div>
    <div class="ag-head-right">
      <div class="ag-stats" aria-label="Summary">
        <div class="stat"><b>{inProgress}</b><span>in progress</span></div>
        <div class="stat" class:warn={blocked > 0}><b>{blocked}</b><span>blocked</span></div>
        <div class="stat" class:note={review > 0}><b>{review}</b><span>to review</span></div>
        {#if median != null}
          <div class="stat" title="Median server response time since Slate started">
            <b>{median.toFixed(1)}<small> ms</small></b><span>API median</span>
          </div>
        {/if}
      </div>
      {#if admin}
        <button class="primary connect" onclick={() => (showAddModal = true)}>
          <Icon name="plus" size={14} /> Add my agent
        </button>
      {/if}
    </div>
  </header>

  {#if agents.error && !agents.loaded}
    <p class="muted pad">Could not load agents: {agents.error}</p>
  {:else if !agents.loaded}
    <p class="muted pad">Loading…</p>
  {:else if !agents.agents.length}
    <div class="empty-workspace">
      <div class="empty-icon" aria-hidden="true"><Icon name="robot" size={26} /></div>
      <h2>No agents yet</h2>
      <p class="muted">
        {#if admin}
          Add an agent to connect your computer, link an AI assistant, or hand off tasks on your boards.
        {:else}
          An admin can add and connect agents from this workspace.
        {/if}
      </p>
      {#if admin}
        <button class="primary connect" onclick={() => (showAddModal = true)}>
          <Icon name="plus" size={14} /> Add my agent
        </button>
      {/if}
    </div>
  {:else}
    <div class="ag-split" class:has-handle={!!handle}>
      <aside class="ag-rail" aria-label="All agents">
        <div class="rail-head">
          <span class="rail-label">All agents ({agents.agents.length})</span>
        </div>
        <ul class="rail-list">
          {#each agents.agents as a (a.account.id)}
            {@const rd = readinessOf(a)}
            {@const isSelected = selected?.account.id === a.account.id}
            <li>
              <button
                type="button"
                class="rail-item"
                class:selected={isSelected}
                aria-current={isSelected ? 'page' : undefined}
                onclick={() => selectAgent(a.account.handle)}
              >
                <span class="rail-avatar" aria-hidden="true">
                  <Icon name="robot" size={16} />
                  <span class="rail-dot tone-{rd.tone}"></span>
                </span>
                <span class="rail-info">
                  <span class="rail-name">{a.account.display_name}</span>
                  <span class="rail-meta">
                    <span class="rail-status tone-{rd.tone}">{rd.label}</span>
                    <span class="rail-sep">·</span>
                    <span class="muted" title="Open items assigned">{a.open_assigned} assigned</span>
                  </span>
                </span>
              </button>
            </li>
          {/each}
        </ul>
        {#if agents.people.length}
          <div class="rail-people muted">
            People: {#each agents.people as p, i (p.account.id)}{i ? ', ' : ''}{p.account.display_name}<span
                class="presence-inline {presence(p).tone}"
                title={presence(p).text}
              ></span>{/each}
          </div>
        {/if}
      </aside>

      {#if selected}
        {@const rd = readinessOf(selected)}
        {@const p = presence(selected)}
        <div class="ag-detail">
          <a class="mobile-back" href="#/agents">← All agents</a>

          <header class="detail-head">
            <div class="detail-identity">
              <span class="detail-avatar" aria-hidden="true">
                <Icon name="robot" size={20} />
                <span class="detail-dot tone-{rd.tone}"></span>
              </span>
              <div class="detail-names">
                <div class="detail-title-row">
                  <h2>{selected.account.display_name}</h2>
                  <span class="readiness-pill tone-{rd.tone}">
                    <span class="pill-dot" aria-hidden="true"></span>
                    {rd.label}
                  </span>
                </div>
                <p class="muted detail-sub">
                  @{selected.account.handle} · {p.text}{#if selected.live_streams > 1} · {selected.live_streams} streams{/if}
                </p>
              </div>
            </div>
            <div class="detail-chips">
              <span class="chip" title="Changes in the last 24 hours">
                {selected.events_24h} change{selected.events_24h === 1 ? '' : 's'} / 24 h
              </span>
              {#if selected.throttled}
                <span class="chip warn" title="Requests refused by the rate limit since Slate started">
                  {selected.throttled} throttled
                </span>
              {/if}
            </div>
          </header>

          <div class="detail-tabs" role="tablist" aria-label="Agent sections">
            <button
              type="button"
              role="tab"
              class="tab-btn"
              class:active={activeTab === 'overview'}
              aria-selected={activeTab === 'overview'}
              onclick={() => (activeTab = 'overview')}
            >
              Overview &amp; Setup
            </button>
            <button
              type="button"
              role="tab"
              class="tab-btn"
              class:active={activeTab === 'activity'}
              aria-selected={activeTab === 'activity'}
              onclick={() => (activeTab = 'activity')}
            >
              Activity &amp; Queue
              {#if selectedQueueCount > 0}
                <span class="tab-count">{selectedQueueCount}</span>
              {/if}
            </button>
            {#if canManageSelected}
              <button
                type="button"
                role="tab"
                class="tab-btn"
                class:active={activeTab === 'access'}
                aria-selected={activeTab === 'access'}
                onclick={() => (activeTab = 'access')}
              >
                Access &amp; Tokens
              </button>
            {/if}
          </div>

          <div class="detail-panel" role="tabpanel">
            {#if activeTab === 'overview'}
              <AgentSetupChecklist
                entry={selected}
                {admin}
                {privatePresence}
                presetLists={presetListsByAccount[selected.account.id] ?? []}
                recentEvent={selectedRecentEvent}
                plan={selectedPlan}
                {ctx}
                onchanged={() => void agents.load()}
              />
            {:else if activeTab === 'activity'}
              <div class="activity-stack">
                <section class="panel-card">
                  <h3>Working on now</h3>
                  {#if selected.working.length}
                    <ul class="now">
                      {#each selected.working as w (w.item_id)}
                        {@const waits = w.state === 'blocked' ? board.items[w.item_id]?.waiting_on_account_id : null}
                        <li class="state-{w.state}">
                          <button class="link" onclick={() => board.open(w.item_id)}>
                            <span class="dot" aria-hidden="true"></span>
                            <span class="what">
                              {waits ? waitingOn(board.accounts[waits]) : STATE_LABEL[w.state]}{#if shownProgress(w.progress) != null}&nbsp;{shownProgress(w.progress)}%{/if}
                            </span>
                            <span class="title">{w.title}</span>
                          </button>
                          {#if w.note}<span class="note muted">{w.note}</span>{/if}
                          {#if shownProgress(w.progress) != null}
                            <span class="bar"><span style:width="{shownProgress(w.progress)}%"></span></span>
                          {/if}
                        </li>
                      {/each}
                    </ul>
                  {:else}
                    <p class="muted">Not on anything right now.</p>
                  {/if}
                </section>

                <section class="panel-card next-up" aria-label="Next up" data-next-up>
                  <h3>Next up <span class="muted">· the next 24 h</span></h3>
                  {#if plan === null}
                    <p class="muted">Loading…</p>
                  {:else if !selectedPlan || (!selectedPlan.next.length && !selectedPlan.leases.length)}
                    <p class="muted">Nothing is queued to run for {selected.account.display_name} in the next day.</p>
                  {:else}
                    <div class="plan-agent" data-plan-agent={selected.account.handle}>
                      <ul>
                        {#each selectedPlan.leases as l (l.item_id)}
                          {@const line = leaseLine(l)}
                          <li class="holding" data-lease-state={l.state}>
                            <span class="when">{line.when}</span>
                            <button class="link item" onclick={() => board.open(l.item_id)}>{l.title ?? l.item_id}</button>
                            <span class="why muted">{line.why}</span>
                          </li>
                        {/each}
                        {#each selectedPlan.next as n (n.item_id)}
                          <li class="reason-{n.reason}" data-plan-reason={n.reason}>
                            <time class="when" datetime={n.at ?? undefined}>{planWhen(n.at, board.now)}</time>
                            <button class="link item" onclick={() => board.open(n.item_id)}>{n.title}</button>
                            <span class="why muted">{REASON_LABEL[n.reason]}{n.list ? ` · ${n.list}` : ''}</span>
                          </li>
                        {/each}
                      </ul>
                    </div>
                  {/if}
                </section>

                <section class="panel-card feed" aria-label="Agent activity" aria-live="polite">
                  <div class="feed-head">
                    <h3>
                      Live activity
                      {#if !showAllActivity}
                        <span class="muted">· {selected.account.display_name}</span>
                      {/if}
                    </h3>
                    <button
                      type="button"
                      class="ghost small"
                      onclick={() => (showAllActivity = !showAllActivity)}
                    >
                      {showAllActivity ? `Only ${selected.account.display_name}` : 'Show all agents'}
                    </button>
                  </div>
                  {#if !selectedFeed.length}
                    <p class="muted">Nothing yet. Changes appear here the moment they happen.</p>
                  {:else}
                    <ol>
                      {#each selectedFeed as ev (ev.id)}
                        {@const t = itemTitle(ev)}
                        <li class="ev type-{ev.type.replace('.', '-')}">
                          <span class="when muted" title={fullStamp(ev.at)}>{ago(ev.at, board.now)}</span>
                          <span class="text">
                            <b>{who(ev.actor_id)}</b>
                            {verb(ev, { ...ctx, now: board.now })}
                            {#if t && ev.item_id}
                              <button class="link item" onclick={() => board.open(ev.item_id!)}>{t}</button>
                            {/if}
                            {#if ev.source === 'mcp'}<span class="src">MCP</span>{/if}
                          </span>
                        </li>
                      {/each}
                    </ol>
                  {/if}
                </section>
              </div>
            {:else if activeTab === 'access' && canManageSelected}
              <AgentAccessTab
                account={selected.account}
                {admin}
                ondisabled={() => {
                  activeTab = 'overview';
                  location.hash = '#/agents';
                  void agents.load();
                }}
              />
            {/if}
          </div>
        </div>
      {/if}
    </div>
  {/if}
</section>

{#if showAddModal}
  <AddAgentModal
    onclose={() => (showAddModal = false)}
    oncreated={handleAgentCreated}
  />
{/if}

<style>
  .agents-page {
    padding: 20px 24px 48px;
    max-width: 1180px;
    margin: 0 auto;
  }
  .ag-head {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-end;
    justify-content: space-between;
    gap: 14px;
    margin-bottom: 18px;
  }
  .ag-title h1 {
    margin: 0 0 4px;
    font-size: 22px;
  }
  .ag-title p {
    margin: 0;
  }
  .ag-head-right {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
  }
  .ag-stats {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .stat {
    display: flex;
    flex-direction: column;
    min-width: 72px;
    padding: 6px 10px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
  }
  .stat b {
    font-size: 16px;
    font-variant-numeric: tabular-nums;
  }
  .stat small {
    font-size: 11px;
    font-weight: 400;
    color: var(--muted);
  }
  .stat span {
    font-size: 11px;
    color: var(--muted);
  }
  .stat.warn b {
    color: var(--danger-ink);
  }
  .stat.note b {
    color: var(--review-ink);
  }
  .connect {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 14px;
  }
  .pad {
    padding: 12px 0;
  }

  /* Empty workspace */
  .empty-workspace {
    border: 1px solid var(--line);
    border-radius: 12px;
    background: var(--card);
    padding: 36px 24px;
    text-align: center;
    max-width: 520px;
    margin: 24px auto;
  }
  .empty-icon {
    display: inline-grid;
    place-items: center;
    width: 48px;
    height: 48px;
    border-radius: 50%;
    background: var(--accent-soft);
    color: var(--accent-ink);
    margin-bottom: 12px;
  }
  .empty-workspace h2 {
    margin: 0 0 6px;
    font-size: 18px;
  }
  .empty-workspace p {
    margin: 0 0 16px;
    font-size: 14px;
  }

  /* Master-detail split */
  .ag-split {
    display: grid;
    grid-template-columns: 260px minmax(0, 1fr);
    gap: 20px;
    align-items: start;
  }

  /* Left roster rail */
  .ag-rail {
    border: 1px solid var(--line);
    border-radius: 12px;
    background: var(--panel);
    overflow: hidden;
    position: sticky;
    top: 12px;
  }
  .rail-head {
    padding: 10px 12px;
    border-bottom: 1px solid var(--line);
  }
  .rail-label {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .rail-list {
    list-style: none;
    margin: 0;
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .rail-item {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 10px;
    border: 1px solid transparent;
    border-radius: 8px;
    background: transparent;
    color: var(--text);
    text-align: left;
    cursor: pointer;
    font: inherit;
  }
  .rail-item:hover {
    background: var(--hover);
  }
  .rail-item.selected {
    background: var(--card);
    border-color: var(--line);
    box-shadow: var(--shadow-sm, 0 1px 2px color-mix(in srgb, var(--text) 6%, transparent));
  }
  .rail-avatar {
    position: relative;
    display: grid;
    place-items: center;
    width: 30px;
    height: 30px;
    border-radius: 50%;
    background: var(--accent-soft);
    color: var(--accent-ink);
    flex: none;
  }
  .rail-dot {
    position: absolute;
    right: -1px;
    bottom: -1px;
    width: 10px;
    height: 10px;
    border-radius: 50%;
    border: 2px solid var(--panel);
    background: var(--kind-cancelled);
  }
  .rail-item.selected .rail-dot {
    border-color: var(--card);
  }
  .rail-dot.tone-ready,
  .detail-dot.tone-ready,
  .readiness-pill.tone-ready .pill-dot {
    background: var(--kind-done);
  }
  .rail-dot.tone-setup,
  .rail-dot.tone-pending,
  .detail-dot.tone-setup,
  .detail-dot.tone-pending,
  .readiness-pill.tone-setup .pill-dot,
  .readiness-pill.tone-pending .pill-dot {
    background: var(--prio-high);
  }
  .rail-dot.tone-bad,
  .detail-dot.tone-bad,
  .readiness-pill.tone-bad .pill-dot {
    background: var(--danger);
  }
  .rail-info {
    display: flex;
    flex-direction: column;
    min-width: 0;
    flex: 1;
    gap: 1px;
  }
  .rail-name {
    font-size: 13px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .rail-meta {
    display: flex;
    align-items: center;
    gap: 4px;
    font-size: 11px;
    overflow: hidden;
    white-space: nowrap;
  }
  .rail-status.tone-ready {
    color: var(--kind-done);
    font-weight: 500;
  }
  .rail-status.tone-setup,
  .rail-status.tone-pending {
    color: var(--review-ink);
    font-weight: 500;
  }
  .rail-status.tone-bad {
    color: var(--danger-ink);
    font-weight: 500;
  }
  .rail-sep {
    color: var(--muted);
  }
  .rail-people {
    padding: 8px 12px;
    border-top: 1px solid var(--line);
    font-size: 11px;
  }
  .presence-inline {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--kind-cancelled);
    margin-left: 3px;
  }
  .presence-inline.on {
    background: var(--kind-done);
  }

  /* Right detail workspace */
  .ag-detail {
    min-width: 0;
    border: 1px solid var(--line);
    border-radius: 12px;
    background: var(--card);
    padding: 18px 20px 22px;
  }
  .mobile-back {
    display: none;
    margin-bottom: 12px;
    font-size: 13px;
    color: var(--accent-ink);
    text-decoration: none;
    font-weight: 500;
  }
  .detail-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 14px;
  }
  .detail-identity {
    display: flex;
    align-items: center;
    gap: 12px;
    min-width: 0;
  }
  .detail-avatar {
    position: relative;
    display: grid;
    place-items: center;
    width: 40px;
    height: 40px;
    border-radius: 50%;
    background: var(--accent-soft);
    color: var(--accent-ink);
    flex: none;
  }
  .detail-dot {
    position: absolute;
    right: -1px;
    bottom: -1px;
    width: 11px;
    height: 11px;
    border-radius: 50%;
    border: 2px solid var(--card);
    background: var(--kind-cancelled);
  }
  .detail-names {
    min-width: 0;
  }
  .detail-title-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .detail-title-row h2 {
    margin: 0;
    font-size: 18px;
  }
  .detail-sub {
    margin: 2px 0 0;
    font-size: 12px;
  }
  .readiness-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 500;
    background: var(--chip);
    color: var(--text);
  }
  .readiness-pill.tone-ready {
    background: color-mix(in srgb, var(--kind-done) 14%, transparent);
    color: var(--kind-done);
  }
  .readiness-pill.tone-setup,
  .readiness-pill.tone-pending {
    background: color-mix(in srgb, var(--prio-high) 14%, transparent);
    color: var(--review-ink);
  }
  .readiness-pill.tone-bad {
    background: color-mix(in srgb, var(--danger) 14%, transparent);
    color: var(--danger-ink);
  }
  .pill-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
  }
  .detail-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .chip {
    font-size: 12px;
    padding: 2px 8px;
    border-radius: 999px;
    background: var(--chip);
  }
  .chip.warn {
    background: color-mix(in srgb, var(--danger) 18%, transparent);
    color: var(--danger-ink);
  }

  /* Horizontal tab bar */
  .detail-tabs {
    display: flex;
    gap: 4px;
    border-bottom: 1px solid var(--line);
    margin-bottom: 18px;
    overflow-x: auto;
  }
  .tab-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 12px;
    border: 0;
    border-bottom: 2px solid transparent;
    background: none;
    color: var(--muted);
    font: inherit;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    margin-bottom: -1px;
  }
  .tab-btn:hover {
    color: var(--text);
  }
  .tab-btn.active {
    color: var(--accent-ink);
    border-bottom-color: var(--accent);
  }
  .tab-count {
    font-size: 11px;
    padding: 0 6px;
    border-radius: 999px;
    background: var(--chip);
    color: var(--text);
  }

  /* Activity & Queue tab */
  .activity-stack {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .panel-card {
    border: 1px solid var(--line);
    border-radius: 10px;
    background: var(--panel);
    padding: 12px 14px;
  }
  .panel-card h3 {
    margin: 0 0 8px;
    font-size: 14px;
  }
  .panel-card p {
    margin: 0;
    font-size: 13px;
  }
  .now {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .now li {
    --tone: var(--accent);
    --ink: var(--accent-ink);
    display: flex;
    flex-direction: column;
    gap: 3px;
    padding: 6px 8px;
    border-radius: 8px;
    background: color-mix(in srgb, var(--tone) 10%, transparent);
  }
  .now li.state-blocked,
  .now li.state-failed {
    --tone: var(--danger);
    --ink: var(--danger-ink);
  }
  .now li.state-review {
    --tone: var(--prio-high);
    --ink: var(--review-ink);
  }
  .now .link {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    text-align: left;
    background: none;
    border: 0;
    padding: 0;
    color: var(--text);
    cursor: pointer;
    font: inherit;
  }
  .now .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--tone);
    flex: none;
  }
  .now .state-working .dot {
    animation: pulse 1.6s ease-in-out infinite;
  }
  @keyframes pulse {
    50% {
      opacity: 0.35;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .now .state-working .dot {
      animation: none;
    }
  }
  .now .what {
    font-size: 12px;
    font-weight: 600;
    color: var(--ink);
    white-space: nowrap;
  }
  .now .title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .now .note {
    font-size: 12px;
    overflow-wrap: anywhere;
  }
  .bar {
    display: block;
    height: 3px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--tone) 20%, transparent);
    overflow: hidden;
  }
  .bar > span {
    display: block;
    height: 100%;
    background: var(--tone);
  }

  .plan-agent ul {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .plan-agent li {
    display: grid;
    grid-template-columns: 74px minmax(0, 1fr);
    gap: 2px 8px;
    align-items: baseline;
    font-size: 13px;
  }
  .plan-agent .when {
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
    font-variant-numeric: tabular-nums;
  }
  .plan-agent .reason-run_requested .when,
  .plan-agent .holding .when {
    color: var(--accent-ink);
    font-weight: 600;
  }
  .plan-agent .reason-ask .when {
    color: var(--review-ink);
  }
  .plan-agent .item {
    background: none;
    border: 0;
    padding: 0;
    color: var(--text);
    cursor: pointer;
    font: inherit;
    text-align: left;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .plan-agent .why {
    grid-column: 2;
    font-size: 12px;
  }

  .feed-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
  }
  .feed-head h3 {
    margin: 0;
  }
  .small {
    font-size: 12px;
    padding: 3px 8px;
  }
  .feed ol {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  .ev {
    display: grid;
    grid-template-columns: 74px minmax(0, 1fr);
    gap: 8px;
    padding: 6px 0;
    border-top: 1px solid var(--line);
    font-size: 13px;
    animation: arrive 0.6s ease-out;
  }
  @keyframes arrive {
    from {
      background: color-mix(in srgb, var(--accent) 16%, transparent);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .ev {
      animation: none;
    }
  }
  .ev:first-child {
    border-top: 0;
  }
  .ev .when {
    font-size: 12px;
    white-space: nowrap;
  }
  .ev .text {
    overflow-wrap: anywhere;
  }
  .ev .item {
    background: none;
    border: 0;
    padding: 0;
    color: var(--accent-ink);
    cursor: pointer;
    font: inherit;
    text-align: left;
  }
  .ev .src {
    font-size: 11px;
    margin-left: 4px;
    padding: 0 5px;
    border-radius: 4px;
    background: var(--chip);
    color: var(--muted);
  }
  .type-item-reported {
    font-weight: 500;
  }

  @media (max-width: 900px) {
    .agents-page {
      padding: 14px 12px 32px;
    }
    .ag-split {
      grid-template-columns: minmax(0, 1fr);
    }
    .ag-rail {
      position: static;
    }
    .ag-split.has-handle .ag-rail {
      display: none;
    }
    .ag-split:not(.has-handle) .ag-detail {
      display: none;
    }
    .ag-split.has-handle .mobile-back {
      display: inline-block;
    }
  }
</style>
