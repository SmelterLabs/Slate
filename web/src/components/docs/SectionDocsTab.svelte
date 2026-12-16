<script lang="ts">
  // Unified Docs tab inside a section/project view (`#/section/<id>/docs`).
  // Uses the board's shared toolbar primitives so Tasks | Docs | Chat feel like one home.
  import { onDestroy } from 'svelte';
  import { docGlyph, type DocSummary, type SectionDocuments } from '../../lib/docs';
  import { docs } from '../../lib/docs.svelte';
  import { ago } from '../../lib/format';
  import { board } from '../../lib/store.svelte';
  import EmptyState from '../EmptyState.svelte';
  import Icon from '../Icon.svelte';

  let { sectionId, canEdit = false }: { sectionId: string; canEdit?: boolean } = $props();

  let hub = $state<SectionDocuments | null>(null);
  let failed = $state(false);
  let q = $state('');
  let addingDrawer = $state(false);
  let drawerName = $state('');
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | undefined;

  async function load() {
    const gen = ++generation;
    try {
      const out = await docs.hub(sectionId);
      if (gen === generation) {
        hub = out;
        failed = false;
      }
    } catch {
      if (gen === generation) failed = true;
    }
  }

  $effect(() => {
    void sectionId;
    void load();
  });

  const off = board.onEvent((ev) => {
    if (ev.type.startsWith('doc.') || ev.type.startsWith('list.')) {
      clearTimeout(timer);
      timer = setTimeout(() => void load(), 250);
    }
  });

  onDestroy(() => {
    generation++;
    clearTimeout(timer);
    off();
  });

  const sectionListIds = $derived(new Set(board.listsOf(sectionId).map((l) => l.id)));
  const allSectionDocs = $derived.by((): DocSummary[] => {
    const needle = q.trim().toLowerCase();
    return docs.list
      .filter((d) => !d.archived_at && (d.section_id === sectionId || (!!d.list_id && sectionListIds.has(d.list_id))))
      .filter(
        (d) =>
          !needle ||
          d.title.toLowerCase().includes(needle) ||
          (d.tags ?? []).some((t) => t.toLowerCase().includes(needle)) ||
          (d.file?.filename.toLowerCase().includes(needle) ?? false),
      )
      .sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''));
  });

  const drawers = $derived.by(() => {
    const list = hub?.drawers ?? [];
    const needle = q.trim().toLowerCase();
    if (!needle) return list;
    return list.filter((d) => d.list.name.toLowerCase().includes(needle));
  });

  async function addDrawer() {
    const name = drawerName.trim();
    if (!name) return;
    const l = await board.createList(sectionId, name, 'drawer');
    addingDrawer = false;
    drawerName = '';
    if (l) location.hash = `#/list/${l.id}`;
  }

  function placeLabel(d: DocSummary): string {
    if (d.list_id && board.lists[d.list_id]) return board.lists[d.list_id].name;
    return 'Section';
  }
</script>

<div class="section-docs" data-testid="section-docs-tab">
  <div class="toolbar section-docs-toolbar">
    <input
      class="search"
      type="search"
      bind:value={q}
      placeholder="Filter docs and drawers…"
      aria-label="Filter docs and drawers"
    />
    {#if canEdit}
      <a class="primary small" href="#/docs?new=1&in=s:{sectionId}">
        <Icon name="plus" size={14} /> New page
      </a>
      <a class="chip-btn" href="#/docs?upload=1&in=s:{sectionId}">
        <Icon name="clip" size={14} /> Upload file
      </a>
      <button class="chip-btn" type="button" onclick={() => (addingDrawer = !addingDrawer)}>
        <Icon name="folder" size={14} /> New drawer
      </button>
    {/if}
    <a class="chip-btn" href="#/docs">
      <Icon name="open" size={13} /> All docs
    </a>
  </div>

  {#if addingDrawer && canEdit}
    <form
      class="section-docs-new-drawer"
      onsubmit={(e) => {
        e.preventDefault();
        void addDrawer();
      }}
    >
      <!-- svelte-ignore a11y_autofocus -->
      <input
        bind:value={drawerName}
        placeholder="Drawer name, e.g. Contracts"
        aria-label="New drawer name"
        maxlength="100"
        autofocus
      />
      <button class="primary small" disabled={!drawerName.trim()}>Create drawer</button>
      <button type="button" class="link small" onclick={() => (addingDrawer = false)}>Cancel</button>
    </form>
  {/if}

  {#if failed}
    <p class="muted small">Could not load this section’s documents.</p>
  {:else}
    {#if hub?.needs_you.length}
      <section class="section-docs-needs" aria-label="Document requests needing you">
        <h3><Icon name="at" size={13} /> Needs you ({hub.needs_you.length})</h3>
        <ul>
          {#each hub.needs_you as n (n.comment.id)}
            <li>
              <a href={n.url.replace(/^\//, '')}>
                <span class="sd-kind" class:ask={n.kind === 'ask'}>{n.kind === 'ask' ? 'Asked' : 'Review'}</span>
                <span class="sd-doc">{n.doc.icon ?? docGlyph({ kind: n.doc.kind, file: null })} {n.doc.title}</span>
                <span class="muted sd-snippet"
                  >{board.accountName(n.comment.author_id) ?? 'Someone'}: {n.comment.body_md.split('\n')[0].slice(0, 120)}</span
                >
              </a>
            </li>
          {/each}
        </ul>
      </section>
    {/if}

    {#if drawers.length}
      <section class="section-docs-group" aria-label="Drawers">
        <h3>Drawers</h3>
        <div class="section-docs-cards">
          {#each drawers as d (d.list.id)}
            <a class="section-doc-card" href="#/list/{d.list.id}">
              <span class="sd-card-title"><Icon name="folder" size={14} /> {d.list.name}</span>
              <span class="muted small">
                {d.counts.docs} doc{d.counts.docs === 1 ? '' : 's'}{#if d.needs_you} · <strong class="sd-accent"
                    >{d.needs_you} need{d.needs_you === 1 ? 's' : ''} you</strong
                  >{/if}
              </span>
            </a>
          {/each}
        </div>
      </section>
    {/if}

    <section class="section-docs-group" aria-label="Pages and files">
      <h3>Pages &amp; files {#if allSectionDocs.length}<span class="muted">({allSectionDocs.length})</span>{/if}</h3>
      {#if !allSectionDocs.length && !drawers.length}
        <EmptyState
          icon="page"
          title={q.trim() ? 'No matching docs' : 'No docs here yet'}
          hint={q.trim()
            ? `Nothing in this project matches “${q.trim()}”.`
            : 'Create a page, upload a file, or add a drawer to keep this project’s documents alongside its tasks and chat.'}
        >
          {#if q.trim()}
            <button class="chip-btn" onclick={() => (q = '')}>Clear filter</button>
          {:else if canEdit}
            <a class="primary" href="#/docs?new=1&in=s:{sectionId}">New page</a>
          {/if}
        </EmptyState>
      {:else if allSectionDocs.length}
        <ul class="section-docs-list">
          {#each allSectionDocs as d (d.id)}
            <li>
              <a class="section-doc-row" href="#/docs/{d.id}">
                <span class="sd-row-title">
                  <span class="sd-glyph" aria-hidden="true">{d.icon ?? docGlyph(d)}</span>
                  <span class="sd-name">{d.title}</span>
                  {#if d.kind === 'file' && d.file}<span class="muted small">r{d.file.revision_no}</span>{/if}
                </span>
                <span class="sd-row-meta muted small">
                  <span>{placeLabel(d)}</span>
                  {#if d.open_threads}
                    <span class="sd-accent">{d.open_threads} thread{d.open_threads === 1 ? '' : 's'}</span>
                  {/if}
                  {#if d.updated_at}
                    <span>{ago(d.updated_at, board.now)}</span>
                  {/if}
                </span>
              </a>
            </li>
          {/each}
        </ul>
      {/if}
    </section>
  {/if}
</div>

<style>
  .section-docs {
    display: flex;
    flex-direction: column;
    gap: 14px;
    min-height: 0;
  }
  .section-docs-toolbar {
    padding: 0;
  }
  .section-docs-toolbar .primary,
  .section-docs-toolbar .chip-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    text-decoration: none;
  }
  .section-docs-new-drawer {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    padding: 10px 12px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
  }
  .section-docs-new-drawer input {
    flex: 1 1 200px;
    min-width: 0;
  }
  .section-docs-needs {
    padding: 10px 12px;
    border: 1px solid var(--accent);
    border-radius: var(--radius);
    background: var(--accent-soft);
  }
  .section-docs-needs h3,
  .section-docs-group h3 {
    margin: 0 0 8px;
    font-size: var(--fs-xs);
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    display: flex;
    align-items: center;
    gap: 5px;
  }
  .section-docs-needs h3 {
    color: var(--text);
  }
  .section-docs-needs ul,
  .section-docs-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .section-docs-needs a {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 2px 8px;
    padding: 5px 6px;
    border-radius: 6px;
    text-decoration: none;
  }
  .section-docs-needs a:hover {
    background: var(--card-hover);
  }
  .sd-kind {
    padding: 0 6px;
    border-radius: 8px;
    background: var(--chip);
    font-size: var(--fs-xs);
    align-self: center;
  }
  .sd-kind.ask {
    background: var(--accent-fill);
    color: var(--on-accent-fill);
  }
  .sd-doc {
    font-weight: 600;
    font-size: var(--fs-sm);
  }
  .sd-snippet {
    grid-column: 2;
    font-size: var(--fs-xs);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .section-docs-cards {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
    gap: 10px;
  }
  .section-doc-card {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 10px 12px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
    text-decoration: none;
  }
  .section-doc-card:hover,
  .section-doc-row:hover {
    background: var(--card-hover);
    border-color: var(--line-strong, var(--line));
  }
  .sd-card-title {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-weight: 600;
  }
  .section-doc-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
    text-decoration: none;
  }
  .sd-row-title {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .sd-name {
    font-weight: 500;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .sd-row-meta {
    display: inline-flex;
    align-items: center;
    gap: 10px;
    flex: none;
  }
  .sd-accent {
    color: var(--accent-ink);
    font-weight: 600;
  }
</style>
