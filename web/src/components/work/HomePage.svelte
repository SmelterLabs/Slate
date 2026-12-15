<script lang="ts">
  import { tick } from 'svelte';
  import { workspaceFormatter } from '../../lib/timezone';
  import { BUCKETS, myWork, type Bucket } from '../../lib/mywork';
  import { board } from '../../lib/store.svelte';
  import Icon from '../Icon.svelte';
  import DecidePanel from './DecidePanel.svelte';
  import WorkRow from './WorkRow.svelte';
  import NeedsPanel from './NeedsPanel.svelte';

  // My Work: the canonical "what do I do next" page. Needs you first (lib/attention.ts: the same
  // list, words and count as the sidebar badge, window title and app icon), then Decide, then
  // everything assigned to me by when it is due, what depends on another task, what I handed to
  // others (agents included), and what I finished this week.
  const meId = $derived(board.me?.account.id ?? '');
  const work = $derived(myWork(board.plainItems, meId, board.now, board.referenceListIds()));
  let pageEl = $state<HTMLElement | null>(null);

  const hour = $derived(
    Number(
      workspaceFormatter('en-US', { hour: 'numeric', hourCycle: 'h23' }).format(
        board.now,
      ),
    ),
  );
  const greeting = $derived(hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening');
  const firstName = $derived((board.me?.account.display_name ?? '').split(/\s+/)[0]);
  const dateLine = $derived(
    workspaceFormatter('en-US', {
      weekday: 'long',
      month: 'long',
      day: 'numeric',
    }).format(board.now),
  );

  // "Later" and "No due date" start folded so the page opens on what is close. Not saved
  // anywhere: every device opens My Work the same way.
  let folded = $state<Set<Bucket>>(new Set(['later', 'none']));
  function toggle(b: Bucket) {
    const next = new Set(folded);
    if (next.has(b)) next.delete(b);
    else next.add(b);
    folded = next;
  }

  type JumpTarget = 'needs' | 'overdue' | 'today' | 'done';

  async function jumpTo(target: JumpTarget) {
    if ((target === 'overdue' || target === 'today') && folded.has(target)) {
      const next = new Set(folded);
      next.delete(target);
      folded = next;
      await tick();
    }
    const selector =
      target === 'needs'
        ? 'section.needs'
        : target === 'done'
          ? '[data-card="done"]'
          : `[data-bucket="${target}"]`;
    pageEl?.querySelector<HTMLElement>(selector)?.scrollIntoView?.({ behavior: 'smooth', block: 'start' });
  }

  const needsCount = $derived(board.needsTotal);
  const tiles = $derived([
    { key: 'needs' as const, label: 'Needs you', n: needsCount, hot: needsCount > 0, done: false },
    { key: 'overdue' as const, label: 'Overdue', n: work.buckets.overdue.length, hot: work.buckets.overdue.length > 0, done: false },
    { key: 'today' as const, label: 'Due today', n: work.buckets.today.length, hot: false, done: false },
    { key: 'done' as const, label: 'Done this week', n: work.doneRecently.length, hot: false, done: work.doneRecently.length > 0 },
  ]);
</script>

<section class="work-page" aria-label="My Work" bind:this={pageEl}>
  <header class="work-head">
    <div>
      <h1>{greeting}{firstName ? `, ${firstName}` : ''}</h1>
      <p class="muted">{dateLine}</p>
    </div>
  </header>

  <div class="work-tiles">
    {#each tiles as t (t.key)}
      <button
        type="button"
        class="work-tile"
        class:hot={t.hot}
        class:done={t.done}
        data-jump={t.key}
        aria-label="{t.label}: {t.n}"
        onclick={() => void jumpTo(t.key)}
      >
        <span class="work-tile-main">
          <span class="n">{t.n}</span>
          <span class="l">{t.label}</span>
        </span>
        <span class="work-tile-go" aria-hidden="true"><Icon name="chevronRight" size={14} /></span>
      </button>
    {/each}
  </div>

  <NeedsPanel layout="groups" />
  <DecidePanel />

  <div class="work-cols">
    <div class="work-main">
      {#each BUCKETS as b (b.key)}
        {@const rows = work.buckets[b.key]}
        {#if rows.length || b.key === 'today'}
          <div class="work-group" data-bucket={b.key}>
            <button class="work-group-head" aria-expanded={!folded.has(b.key)} onclick={() => toggle(b.key)}>
              <span class="caret" class:open={!folded.has(b.key)}><Icon name="chevronRight" size={14} /></span>
              <span class="name" class:work-late={b.key === 'overdue'}>{b.label}</span>
              <span class="count">{rows.length}</span>
            </button>
            {#if !folded.has(b.key)}
              <div role="list">
                {#each rows as item (item.id)}<WorkRow {item} />{/each}
                {#if !rows.length}<p class="muted small pad-row">Nothing due today.</p>{/if}
              </div>
            {/if}
          </div>
        {/if}
      {/each}
      {#if !work.openCount}
        <p class="muted pad-row">Nothing is assigned to you. Assign yourself with <code>@{board.me?.account.handle}</code> in quick add.</p>
      {/if}
    </div>

    <aside class="work-side">
      {#if work.blocked.length}
        <div class="work-card" data-card="blocked">
          <h2>Depends on <span class="count">{work.blocked.length}</span></h2>
          <p class="muted small">Your tasks that depend on another task. Each moves on by itself when that one is done.</p>
          <div role="list">{#each work.blocked as item (item.id)}<WorkRow {item} showBlockers />{/each}</div>
        </div>
      {/if}

      {#if work.delegated.length}
        <div class="work-card" data-card="delegated">
          <h2>Delegated <span class="count">{work.delegated.length}</span></h2>
          <div role="list">
            {#each work.delegated.slice(0, 12) as item (item.id)}<WorkRow {item} showPeople />{/each}
          </div>
        </div>
      {/if}

      {#if work.doneRecently.length}
        <div class="work-card" data-card="done">
          <h2>Done this week</h2>
          <div role="list">{#each work.doneRecently as item (item.id)}<WorkRow {item} />{/each}</div>
        </div>
      {/if}
    </aside>
  </div>
</section>
