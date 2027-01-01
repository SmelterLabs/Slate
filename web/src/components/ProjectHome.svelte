<script lang="ts">
  import { onDestroy } from 'svelte';
  import { chatPanel } from '../lib/chatpanel.svelte';
  import { get, patch } from '../lib/api';
  import { board } from '../lib/store.svelte';
  import { withStorage } from '../lib/storage';
  import { isClosed } from '../lib/views';
  import DocsHub from './docs/DocsHub.svelte';
  import Icon from './Icon.svelte';
  import NeedsPanel from './work/NeedsPanel.svelte';
  import { atLeast, isPartnerOn, sectionLevel } from '../lib/permissions';
  import { safeWhiteboard } from '../lib/collaboration';
  import { myWork } from '../lib/mywork';
  import type { Section } from '../lib/types';

  interface ProjectParticipant {
    id: string;
    display_name: string;
    handle: string;
    kind: string;
    level: string;
  }
  interface ProjectPayload {
    section: Section;
    participants: ProjectParticipant[];
    invited_by_name?: string | null;
  }

  let { id, part = 'both' }: { id: string; part?: 'welcome' | 'details' | 'both' } = $props();

  let project = $state<ProjectPayload | null>(null);
  let error = $state('');
  let busy = $state(false);
  let whiteboard = $state('');
  let editing = $state(false);
  let listName = $state('');

  const section = $derived(board.sections.find((s) => s.id === id));
  const projectName = $derived(section?.name ?? project?.section.name ?? 'this project');
  const lists = $derived(board.listsOf(id).filter((list) => list.kind !== 'drawer'));
  const listIds = $derived(new Set(lists.map((l) => l.id)));
  const meId = $derived(board.me?.account.id ?? '');
  const isGuest = $derived(board.me?.account.role === 'guest');
  const isPartner = $derived(isPartnerOn(board.me?.access, id));
  const canShareSection = $derived(board.canManage || isPartner);
  const canEdit = $derived(atLeast(sectionLevel(board.me?.access, id), 'edit'));
  const work = $derived(
    myWork(
      board.workItems.filter((item) => listIds.has(item.list_id)),
      meId,
      board.now,
    ),
  );
  const ownerAttention = $derived([
    ...new Map(
      [...work.askedOfMe, ...work.waitingOnMe, ...Object.values(work.buckets).flat()].map((item) => [
        item.id,
        item,
      ]),
    ).values(),
  ]);

  // Guest first page: questions & attention rows for this project, plus open tasks assigned to the guest here.
  const projectNeeds = $derived(board.needsMe.filter((a) => listIds.has(a.item.list_id)));
  const assignedToMe = $derived(
    meId
      ? board.workItems.filter(
          (item) =>
            listIds.has(item.list_id) &&
            !isClosed(item) &&
            item.assignees.some((a) => a.id === meId),
        )
      : [],
  );

  // Per-person folded state for the compact Project home details panel.
  const foldKey = $derived(meId ? `slate.projectHome.folded.${meId}` : '');
  let folded = $state(false);
  $effect(() => {
    const pref = board.prefs.project_home_folded;
    if (typeof pref === 'boolean') {
      folded = pref;
      return;
    }
    if (foldKey) {
      const stored = withStorage((s) => s.getItem(foldKey), null);
      if (stored !== null) folded = stored === 'true';
    }
  });
  function toggleFold() {
    const next = !folded;
    folded = next;
    if (foldKey) withStorage((s) => s.setItem(foldKey, String(next)), undefined);
    void board.setPrefs({ project_home_folded: next });
  }

  let generation = 0;
  async function load() {
    const gen = ++generation;
    try {
      const result = await get<ProjectPayload>(`/sections/${id}/project`);
      if (gen === generation) {
        project = result;
        error = '';
      }
    } catch (e) {
      if (gen === generation) {
        project = null;
        error = String(e);
      }
    }
  }
  $effect(() => {
    void id;
    void load();
  });
  const off = board.onEvent((ev) => {
    if (ev.type.startsWith('share.') || ev.type.startsWith('account.') || ev.type.startsWith('section.')) void load();
  });
  onDestroy(() => {
    generation++;
    off();
  });

  function openSectionChat(e: MouseEvent) {
    // A wide screen opens the chat panel on this section and stays here; a phone goes to the Chat tab.
    if (!chatPanel.fits || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    chatPanel.show(`section:${id}`);
  }

  async function createList() {
    if (busy || !listName.trim()) return;
    busy = true;
    const made = await board.createList(id, listName.trim());
    busy = false;
    if (made) {
      listName = '';
      location.hash = `#/list/${made.id}`;
    }
  }

  async function saveBoard() {
    if (busy) return;
    busy = true;
    try {
      await patch(`/sections/${id}`, { whiteboard_url: whiteboard.trim() });
      editing = false;
      await load();
      await board.reloadStructure();
    } catch (e) {
      error = String(e);
    } finally {
      busy = false;
    }
  }

  const participants = $derived(project?.participants ?? []);
  const summaryText = $derived.by(() => {
    const l = `${lists.length} ${lists.length === 1 ? 'list' : 'lists'}`;
    const p = `${participants.length} ${participants.length === 1 ? 'person' : 'people'}`;
    return `${l} · ${p}`;
  });
</script>

{#if (part === 'welcome' || part === 'both') && isGuest}
  <section class="guest-welcome" aria-label="Welcome to {projectName}" data-testid="guest-first-page">
    <div class="guest-welcome-head">
      <div>
        <h3 class="guest-welcome-title">Welcome to {projectName}</h3>
        <p class="muted small">
          {#if isPartner}
            {#if project?.invited_by_name}{project.invited_by_name} made you a partner on this project.{:else}You're a partner on this project.{/if} You can edit everything here and invite guests.
          {:else if project?.invited_by_name}
            {project.invited_by_name} invited you to this project.
          {:else}
            You have access to this project.
          {/if}
        </p>
      </div>
      <div class="guest-welcome-actions">
        {#if isPartner}
          <button type="button" class="chip-btn" onclick={() => board.openShare('section', id)}>Share &amp; invite</button>
        {/if}
        <a class="chip-btn" href="#/section/{id}/chat" onclick={openSectionChat}>Open chat</a>
        {#if safeWhiteboard(project?.section.whiteboard_url)}
          <a
            class="chip-btn"
            href={project?.section.whiteboard_url ?? ''}
            target="_blank"
            rel="noopener noreferrer"
            referrerpolicy="no-referrer">Open whiteboard ↗</a
          >
        {/if}
      </div>
    </div>
    <NeedsPanel
      layout="rows"
      items={projectNeeds}
      assigned={assignedToMe}
      showProjects={false}
      heading="Needs you here"
      emptyText="Nothing needs you here right now."
    />
  </section>
{/if}

{#if part === 'details' || part === 'both'}
  <div class="project-home" class:folded aria-label="Project home">
    <div class="project-bar">
      <button
        type="button"
        class="project-fold-btn"
        aria-expanded={!folded}
        data-testid="project-home-toggle"
        onclick={toggleFold}
      >
        <span class="caret" class:open={!folded}><Icon name="chevronRight" size={14} /></span>
        <strong>Project home</strong>
        <span class="muted small">{summaryText}</span>
      </button>
      <div class="project-bar-actions">
        {#if !isGuest}
          <a class="chip-btn" href="#/section/{id}/chat" onclick={openSectionChat}>Open chat</a>
          {#if safeWhiteboard(project?.section.whiteboard_url)}
            <a
              class="chip-btn"
              href={project?.section.whiteboard_url ?? ''}
              target="_blank"
              rel="noopener noreferrer"
              referrerpolicy="no-referrer">Open whiteboard ↗</a
            >
          {/if}
        {/if}
        {#if canShareSection}
          <button type="button" class="chip-btn" onclick={() => board.openShare('section', id)}>Share &amp; invite</button>
        {/if}
      </div>
    </div>

    {#if !folded}
      {#if error}<p role="alert">{error}</p>{/if}
      {#if !isGuest}
        <section aria-label="Your project attention">
          <h3>Your attention in this project</h3>
          <p class="muted small">
            {work.openCount} owned tasks · {work.askedOfMe.length} tasks with open Asks · {work.waitingOnMe.length} waiting on you.
          </p>
          {#each ownerAttention.slice(0, 5) as item (item.id)}
            <a class="project-link" href="#/list/{item.list_id}?task={item.id}"
              >{item.title}<span class="muted"
                >{work.askedOfMe.some((i) => i.id === item.id)
                  ? 'Asked of you'
                  : item.waiting_on_account_id === meId
                    ? 'Waiting on you'
                    : 'Owned by you'}</span
              ></a
            >
          {:else}
            <p class="muted small">No owned tasks or open task requests for you here.</p>
          {/each}
          {#if ownerAttention.length > 5}
            <details>
              <summary>{ownerAttention.length - 5} more in this project</summary>
              {#each ownerAttention.slice(5) as item (item.id)}
                <a class="project-link" href="#/list/{item.list_id}?task={item.id}">{item.title}</a>
              {/each}
            </details>
          {/if}
        </section>
      {/if}
      <div class="project-grid">
        <section aria-label="Project work and ideas">
          <h3>Lists</h3>
          {#each lists as list (list.id)}
            <a class="project-link" href="#/list/{list.id}">
              <span>{list.name}</span>{' '}
              {#if list.reference}
                <span class="ref-mark" data-reference>Reference</span>
              {:else}
                <span class="muted">{board.openCount(list.id)} open</span>
              {/if}
            </a>
          {/each}
          {#if !lists.length}<p class="muted small">Start with a Work or Ideas list. Nothing is created automatically.</p>{/if}
          {#if canEdit}
            <form onsubmit={(e) => { e.preventDefault(); void createList(); }}>
              <label>New project list<input aria-label="New project list" bind:value={listName} placeholder="Work or Ideas" maxlength="100" /></label>
              <button class="chip-btn" disabled={busy || !listName.trim()}>Create list</button>
            </form>
          {/if}
        </section>
        <DocsHub sectionId={id} {canEdit} />
        <section aria-label="Project participants">
          <h3>Participants</h3>
          {#each participants as person (person.id)}
            <p class="small">{person.display_name} <span class="muted">@{person.handle} · {person.kind} · {person.level}</span></p>
          {/each}
          <p class="muted small">Section access only; private lists may have different participants.</p>
        </section>
      </div>
      {#if canEdit && !isGuest}
        <details>
          <summary>External whiteboard settings</summary>
          <p class="muted small">A link, not a Slate canvas. Manage whiteboard permissions separately; opening it does not grant access.</p>
          {#if !editing}
            <button type="button" class="chip-btn" onclick={() => { editing = true; whiteboard = project?.section.whiteboard_url ?? ''; }}>Edit whiteboard link</button>
          {:else}
            <form onsubmit={(e) => { e.preventDefault(); void saveBoard(); }}>
              <label>Whiteboard HTTPS URL<input type="url" aria-label="Whiteboard HTTPS URL" bind:value={whiteboard} placeholder="https://…" maxlength="2048" /></label>
              <button class="chip-btn" disabled={busy || (!!whiteboard && !safeWhiteboard(whiteboard))}>Save whiteboard</button>
              <button type="button" class="link" onclick={() => (editing = false)}>Cancel</button>
            </form>
          {/if}
        </details>
      {/if}
    {/if}
  </div>
{/if}

<style>
  .guest-welcome {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px 14px;
    border: 1px solid var(--line);
    border-radius: 10px;
    background: var(--panel);
  }
  .guest-welcome :global(.needs) {
    margin-bottom: 0;
  }
  .guest-welcome-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 12px;
  }
  .guest-welcome-title {
    font-size: 15px;
    margin: 0 0 2px;
  }
  .guest-welcome-head p {
    margin: 0;
  }
  .guest-welcome-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
  }
  .project-home {
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 10px 14px;
    background: var(--panel);
  }
  .project-home.folded {
    padding: 8px 14px;
  }
  .project-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 12px;
  }
  .project-fold-btn {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    background: none;
    border: 0;
    padding: 2px 0;
    color: inherit;
    cursor: pointer;
    font: inherit;
    text-align: left;
  }
  .project-fold-btn .caret {
    display: inline-flex;
    transition: transform 0.14s ease;
  }
  .project-fold-btn .caret.open {
    transform: rotate(90deg);
  }
  .project-bar-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
  }
  .project-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px;
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
  }
  .project-grid section {
    min-width: 0;
  }
  .project-link {
    display: flex;
    justify-content: space-between;
    gap: 8px;
    padding: 5px 0;
    overflow-wrap: anywhere;
  }
  h3 {
    font-size: 13px;
    margin: 0 0 8px;
  }
  form {
    display: flex;
    flex-wrap: wrap;
    align-items: end;
    gap: 8px;
    margin-top: 8px;
  }
  label {
    display: grid;
    flex: 1 1 150px;
    gap: 4px;
    font-size: 12px;
    min-width: 0;
  }
  input {
    width: 100%;
    box-sizing: border-box;
  }
  details {
    margin-top: 10px;
    padding-top: 8px;
    border-top: 1px solid var(--line);
  }
  @media (max-width: 720px) {
    .project-grid {
      grid-template-columns: 1fr;
      gap: 10px;
    }
  }
</style>
