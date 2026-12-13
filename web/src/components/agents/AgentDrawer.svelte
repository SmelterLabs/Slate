<script lang="ts">
  // Unified right-side drawer for one existing agent: guided Setup, Connections (+ delivery mode),
  // and Access & Tokens. Replaces the four inline controls previously split across each card.
  import { untrack } from 'svelte';
  import { trapFocus } from '../../lib/focustrap';
  import type { SetupIntent } from '../../lib/connections';
  import type { Account, AgentEntry } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import AgentConnections from './AgentConnections.svelte';
  import AgentManage from './AgentManage.svelte';
  import AgentWake from './AgentWake.svelte';
  import ConnectAgent from './ConnectAgent.svelte';

  export type DrawerTab = 'setup' | 'connections' | 'access';

  let {
    entry,
    agents,
    admin,
    privatePresence = false,
    initialTab = 'setup',
    initialIntent = 'local',
    onclose,
    onupdated,
  }: {
    entry: AgentEntry;
    agents: Account[];
    admin: boolean;
    privatePresence?: boolean;
    initialTab?: DrawerTab;
    initialIntent?: SetupIntent | null;
    onclose: () => void;
    onupdated: () => void;
  } = $props();

  const start = untrack(() => ({
    tab: !admin && initialTab === 'setup' ? 'connections' : initialTab,
    intent: initialIntent ?? 'local',
  }));
  let tab = $state<DrawerTab>(start.tab);
  let setupIntent = $state<SetupIntent>(start.intent);
  let setupRun = $state(0);

  function openSetup(intent: SetupIntent) {
    setupIntent = intent;
    setupRun += 1;
    tab = 'setup';
  }

  const readiness = $derived(entry.readiness?.state ?? 'setup_needed');
  const banner = $derived.by(() => {
    if (readiness === 'ready') return null;
    if (readiness === 'offline') return 'Offline · Chat mentions will wait until your computer reconnects.';
    if (readiness === 'problem') return 'Connection needs attention · Run the connection test on your computer.';
    if (readiness === 'manual') return 'Manual delivery · Copy task briefs by hand; chat mentions will not auto-reply.';
    return 'Not connected yet · Chat mentions will not be answered until setup finishes.';
  });
</script>

<button class="drawer-scrim agent-drawer-scrim" aria-label="Close" tabindex="-1" onclick={onclose}></button>
<div
  class="agent-drawer"
  role="dialog"
  aria-label="Set up {entry.account.display_name}"
  aria-modal="true"
  use:trapFocus={{ onescape: onclose }}
>
  <header class="drawer-head">
    <h2 tabindex="-1">{tab === 'setup' ? `Set up ${entry.account.display_name}` : entry.account.display_name}</h2>
    <button type="button" class="icon" aria-label="Close" onclick={onclose}><Icon name="x" size={16} /></button>
  </header>

  <div class="drawer-tabs" role="tablist" aria-label="Agent settings">
    {#if admin}
      <button
        type="button"
        role="tab"
        aria-selected={tab === 'setup'}
        class:on={tab === 'setup'}
        onclick={() => (tab = 'setup')}>Setup</button
      >
    {/if}
    <button
      type="button"
      role="tab"
      aria-selected={tab === 'connections'}
      class:on={tab === 'connections'}
      onclick={() => (tab = 'connections')}>Connections</button
    >
    <button
      type="button"
      role="tab"
      aria-selected={tab === 'access'}
      class:on={tab === 'access'}
      onclick={() => (tab = 'access')}>Access &amp; Tokens</button
    >
  </div>

  <div class="drawer-body">
    {#if tab === 'setup' && admin}
      {#if banner}
        <div class="status-banner" role="status">{banner}</div>
      {/if}
      {#key `${entry.account.id}:${setupIntent}:${setupRun}`}
        <ConnectAgent
          {agents}
          preset={entry.account.id}
          intent={setupIntent}
          embedded={true}
          {onclose}
          oncreated={onupdated}
        />
      {/key}
    {:else if tab === 'connections'}
      <div class="tab-stack">
        <AgentConnections {entry} {admin} onconnect={() => openSetup('local')} />
        {#if !privatePresence}
          <AgentWake account={entry.account} wake={entry.wake ?? 'push'} {admin} onchange={onupdated} />
        {/if}
      </div>
    {:else}
      <AgentManage
        account={entry.account}
        {admin}
        onnewtoken={() => openSetup('mcp')}
        ondisabled={() => {
          onclose();
          onupdated();
        }}
      />
    {/if}
  </div>
</div>

<style>
  .agent-drawer-scrim {
    z-index: 30;
  }
  .agent-drawer {
    position: fixed;
    z-index: 31;
    top: 0;
    right: 0;
    bottom: 0;
    width: min(440px, 100vw);
    background: var(--panel);
    border-left: 1px solid var(--line);
    box-shadow: -8px 0 32px rgba(0, 0, 0, 0.12);
    padding: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    overscroll-behavior: contain;
  }
  .drawer-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 14px 18px 10px;
    border-bottom: 1px solid var(--line);
    flex: none;
  }
  .drawer-head h2 {
    margin: 0;
    font-size: 16px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .drawer-tabs {
    display: flex;
    gap: 18px;
    padding: 0 18px;
    border-bottom: 1px solid var(--line);
    flex: none;
  }
  .drawer-tabs button {
    background: none;
    border: 0;
    border-bottom: 2px solid transparent;
    padding: 10px 0;
    font: inherit;
    font-size: 13px;
    font-weight: 500;
    color: var(--muted);
    cursor: pointer;
    white-space: nowrap;
  }
  .drawer-tabs button:hover {
    color: var(--text);
  }
  .drawer-tabs button.on {
    color: var(--accent-ink);
    border-bottom-color: var(--accent);
    font-weight: 600;
  }
  .drawer-body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 16px 18px 24px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .status-banner {
    padding: 10px 12px;
    border-radius: var(--radius);
    border: 1px solid color-mix(in srgb, var(--warning) 45%, var(--line));
    background: color-mix(in srgb, var(--warning) 12%, transparent);
    color: var(--today-ink);
    font-size: var(--fs-sm);
    line-height: 1.45;
  }
  .tab-stack {
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
</style>
