<script lang="ts">
  // Settings (`#/settings[/<category>]`, opened from the gear at the foot of the sidebar): one
  // page for everything that is a setting, with its categories listed on the left. "You" is the
  // signed-in person's own (preferences, notifications, shortcuts, account); "Workspace" is
  // shared (tags, AI & agents, members, system, audit log), and shows an owner or admin the
  // parts only they may change. Legacy routes (`#/settings/appearance`, `#/settings/workspace`,
  // `#/settings/agents`, `#/settings/updates`, `#/members`, `#/health`, `#/audit`) open their
  // matching category and sub-tab.
  import type { SettingsCategory, SettingsSubTab } from '../../lib/route';
  import { pages, type LazyPage } from '../../lib/lazy.svelte';
  import { board } from '../../lib/store.svelte';
  import EmptyState from '../EmptyState.svelte';
  import Icon, { type IconName } from '../Icon.svelte';
  import PageLoad from '../PageLoad.svelte';
  import Shortcuts from '../Shortcuts.svelte';
  import AgentRules from '../members/AgentRules.svelte';
  import InboxSetting from '../members/InboxSetting.svelte';
  import Account from './Account.svelte';
  import AgentDoneSetting from './AgentDoneSetting.svelte';
  import AiSettings from './AiSettings.svelte';
  import Appearance from './Appearance.svelte';
  import UpdatesSettings from './UpdatesSettings.svelte';

  let { category, tab = null }: { category: SettingsCategory; tab?: SettingsSubTab | null } = $props();

  interface Entry {
    key: SettingsCategory;
    name: string;
    icon: IconName;
    /** Only an owner or admin sees and opens it. */
    admin?: boolean;
  }
  const GROUPS: { label: string; entries: Entry[] }[] = [
    {
      label: 'You',
      entries: [
        { key: 'preferences', name: 'Preferences', icon: 'sun' },
        { key: 'notifications', name: 'Notifications', icon: 'bell' },
        { key: 'shortcuts', name: 'Shortcuts', icon: 'keyboard' },
        { key: 'account', name: 'Account', icon: 'user' },
      ],
    },
    {
      label: 'Workspace',
      entries: [
        { key: 'tags', name: 'Tags', icon: 'tag' },
        { key: 'ai', name: 'AI & agents', icon: 'sparkle', admin: true },
        { key: 'members', name: 'Members', icon: 'users', admin: true },
        { key: 'system', name: 'System', icon: 'pulse', admin: true },
        { key: 'audit', name: 'Audit log', icon: 'history' },
      ],
    },
  ];
  const groups = $derived(
    GROUPS.map((g) => ({ ...g, entries: g.entries.filter((e) => !e.admin || board.canManage) })),
  );
  const entry = $derived(GROUPS.flatMap((g) => g.entries).find((e) => e.key === category)!);
  // The categories that are whole pages of their own, each in its own chunk.
  const lazy: Partial<Record<SettingsCategory, LazyPage>> = {
    notifications: pages.notifications,
    tags: pages.tags,
    members: pages.members,
    audit: pages.audit,
  };
  const page = $derived(lazy[category]);
  const aiTab = $derived<'creation' | 'rules'>(tab === 'rules' ? 'rules' : 'creation');
  const systemTab = $derived<'health' | 'updates'>(tab === 'updates' ? 'updates' : 'health');
</script>

<div class="settings-shell">
  <nav class="set-nav" aria-label="Settings">
    <h2 class="set-title">Settings</h2>
    <!-- A narrow window has no room for the list: one drop-down names every category. -->
    <select
      class="set-pick"
      aria-label="Settings category"
      value={category}
      onchange={(e) => (location.hash = `#/settings/${e.currentTarget.value}`)}
    >
      {#each groups as g (g.label)}
        <optgroup label={g.label}>
          {#each g.entries as e (e.key)}<option value={e.key}>{e.name}</option>{/each}
        </optgroup>
      {/each}
    </select>
    {#each groups as g (g.label)}
      <div class="set-group-label">{g.label}</div>
      {#each g.entries as e (e.key)}
        <a
          class="set-nav-item"
          class:active={e.key === category}
          href="#/settings/{e.key}"
          aria-current={e.key === category ? 'page' : undefined}
          ><Icon name={e.icon} size={15} /><span>{e.name}</span></a
        >
      {/each}
    {/each}
  </nav>

  <div class="set-content">
    {#if entry.admin && !board.canManage}
      <EmptyState
        icon="lock"
        title="Owners and admins only"
        hint={category === 'members'
          ? 'Ask an owner or admin to change roles or sharing.'
          : 'Ask an owner or admin to change workspace settings.'}
      />
    {:else if page}
      {@const Page = page.component}
      {#if Page}<Page />{:else}<PageLoad {page} />{/if}
    {:else if category === 'preferences'}
      <Appearance />
    {:else if category === 'account'}
      <Account />
    {:else if category === 'shortcuts'}
      <section class="work-page set-page" aria-label="Shortcuts">
        <header class="work-head">
          <div>
            <h1>Shortcuts</h1>
            <p class="muted">The keyboard does most of what the mouse does. Press <kbd>?</kbd> anywhere to see this list.</p>
          </div>
        </header>
        <Shortcuts />
      </section>
    {:else if category === 'ai'}
      <section class="work-page set-page" aria-label="AI & agents">
        <header class="work-head">
          <div>
            <h1>AI &amp; agents</h1>
            <p class="muted">Default filing list, AI task creation, and what agents may do in this workspace.</p>
          </div>
        </header>
        <div class="inbox-tabs" role="tablist" aria-label="AI & agents sections">
          <button
            type="button"
            role="tab"
            aria-selected={aiTab === 'creation'}
            class:active={aiTab === 'creation'}
            onclick={() => (location.hash = '#/settings/ai')}
          >
            <Icon name="sparkle" size={14} /> Task creation
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={aiTab === 'rules'}
            class:active={aiTab === 'rules'}
            onclick={() => (location.hash = '#/settings/ai?tab=rules')}
          >
            <Icon name="robot" size={14} /> Agent rules
          </button>
        </div>
        {#if aiTab === 'creation'}
          <InboxSetting />
          <AiSettings />
        {:else}
          <AgentDoneSetting />
          <AgentRules />
        {/if}
      </section>
    {:else if category === 'system'}
      <section class="work-page" class:set-page={systemTab === 'updates'} aria-label="System">
        <header class="work-head">
          <div>
            <h1>System</h1>
            <p class="muted">Server health, background jobs, and Slate updates.</p>
          </div>
        </header>
        <div class="inbox-tabs" role="tablist" aria-label="System sections">
          <button
            type="button"
            role="tab"
            aria-selected={systemTab === 'health'}
            class:active={systemTab === 'health'}
            onclick={() => (location.hash = '#/settings/system')}
          >
            <Icon name="pulse" size={14} /> Health
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={systemTab === 'updates'}
            class:active={systemTab === 'updates'}
            onclick={() => (location.hash = '#/settings/system?tab=updates')}
          >
            <Icon name="download" size={14} /> Updates
          </button>
        </div>
        {#if systemTab === 'health'}
          {@const HealthPage = pages.health.component}
          {#if HealthPage}<HealthPage embedded />{:else}<PageLoad page={pages.health} />{/if}
        {:else}
          <UpdatesSettings />
        {/if}
      </section>
    {/if}
  </div>
</div>

<style>
  .settings-shell {
    display: grid;
    grid-template-columns: 216px minmax(0, 1fr);
    min-height: 100%;
  }
  .set-nav {
    position: sticky;
    top: 0;
    align-self: start;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 20px 10px 24px 16px;
  }
  .set-title {
    padding: 0 8px 6px;
  }
  .set-group-label {
    padding: 14px 8px 4px;
    color: var(--muted);
    font-size: var(--fs-xs);
    font-weight: 600;
    letter-spacing: 0.04em;
    text-transform: uppercase;
  }
  .set-nav-item {
    display: flex;
    align-items: center;
    gap: 9px;
    padding: 6px 8px;
    border-radius: 6px;
    color: var(--text);
    white-space: nowrap;
  }
  .set-nav-item :global(.ic) {
    color: var(--muted);
  }
  .set-nav-item:hover {
    background: var(--card-hover);
  }
  .set-nav-item.active {
    background: var(--accent-soft);
    color: var(--accent-ink);
    font-weight: 600;
  }
  .set-nav-item.active :global(.ic) {
    color: var(--accent);
  }
  .set-pick {
    display: none;
  }
  .set-content {
    min-width: 0;
  }
  /* Every category starts at the left edge beside the list, not centred in the wide page. */
  .set-content :global(> .work-page) {
    margin: 0;
  }
  .set-page {
    max-width: 780px;
  }
  @media (max-width: 860px) {
    .settings-shell {
      grid-template-columns: minmax(0, 1fr);
    }
    /* The category list becomes the heading and one drop-down. */
    .set-nav {
      position: static;
      flex-direction: row;
      align-items: center;
      gap: 12px;
      padding: 14px 12px 0;
    }
    .set-title {
      padding: 0;
    }
    .set-pick {
      display: block;
      flex: 1;
      min-width: 0;
      max-width: 320px;
      font-weight: 600;
    }
    .set-group-label,
    .set-nav-item {
      display: none;
    }
  }
</style>
