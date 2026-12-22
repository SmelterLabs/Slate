<script lang="ts">
  // Settings (`#/settings[/<category>]`, opened from the gear at the foot of the sidebar): one
  // page for everything that is a setting, with its categories listed on the left. "You" is the
  // signed-in person's own (appearance, notifications, shortcuts, account); "Workspace" is
  // shared (tags, the default filing list, AI task creation, agent rules, members, health, the
  // audit log), and shows an owner or admin the parts only they may change. `#/members`,
  // `#/health` and `#/audit` open here as their category.
  import type { SettingsCategory } from '../../lib/route';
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
  import WorkspaceScheduleSetting from './WorkspaceScheduleSetting.svelte';

  let { category }: { category: SettingsCategory } = $props();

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
        { key: 'appearance', name: 'Appearance', icon: 'sun' },
        { key: 'notifications', name: 'Notifications', icon: 'bell' },
        { key: 'shortcuts', name: 'Shortcuts', icon: 'keyboard' },
        { key: 'account', name: 'Account', icon: 'user' },
      ],
    },
    {
      label: 'Workspace',
      entries: [
        { key: 'tags', name: 'Tags', icon: 'tag' },
        { key: 'workspace', name: 'General', icon: 'layers', admin: true },
        { key: 'ai', name: 'AI task creation', icon: 'sparkle', admin: true },
        { key: 'agents', name: 'Agent rules', icon: 'robot', admin: true },
        { key: 'members', name: 'Members', icon: 'users', admin: true },
        { key: 'health', name: 'Health', icon: 'pulse', admin: true },
        { key: 'updates', name: 'Updates', icon: 'download', admin: true },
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
    health: pages.health,
    audit: pages.audit,
  };
  const page = $derived(lazy[category]);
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
    {#if entry.admin && !board.canManage && category !== 'health'}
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
    {:else if category === 'appearance'}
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
    {:else}
      <section class="work-page set-page" aria-label={entry.name}>
        <header class="work-head">
          <div>
            <h1>{entry.name}</h1>
            <p class="muted">
              {#if category === 'workspace'}
                Defaults for everyone in this workspace.
                {#if board.me?.timezone}Workspace time is <code>{board.me.timezone}</code>.{/if}
              {:else if category === 'ai'}
                The model that turns a sentence typed into quick add into a filed task.
              {:else if category === 'updates'}
                Choose whether Slate tracks stable releases or the main branch, and apply updates.
              {:else}
                What agents may do here, and when their finished work needs a person.
              {/if}
            </p>
          </div>
        </header>
        {#if category === 'workspace'}
          <InboxSetting />
          <WorkspaceScheduleSetting />
        {:else if category === 'ai'}
          <AiSettings />
        {:else if category === 'updates'}
          <UpdatesSettings />
        {:else}
          <AgentDoneSetting />
          <AgentRules />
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
    color: var(--accent-ink);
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
