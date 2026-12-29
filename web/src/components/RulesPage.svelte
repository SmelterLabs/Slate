<script lang="ts">
  // Repeating Rules page (#/rules): lists every recurring rule the viewer can read, grouped
  // by status tabs (Active, Paused, Ended, All), with Pause/Resume, Edit and End controls.
  import { onMount } from 'svelte';
  import { ApiError } from '../lib/api';
  import { describeRrule, shortDate, whenDate } from '../lib/format';
  import { atLeast } from '../lib/permissions';
  import { priorityLabel } from '../lib/priority';
  import { board } from '../lib/store.svelte';
  import { workspaceDate, workspaceTimezone } from '../lib/timezone';
  import type { Assignee, MissedPolicy, Priority, RecurTrigger, Recurrence, RulePreview } from '../lib/types';
  import { longDay } from '../lib/when';
  import AssigneePicker from './AssigneePicker.svelte';
  import Avatars from './Avatars.svelte';
  import EmptyState from './EmptyState.svelte';
  import Icon from './Icon.svelte';
  import TagPill from './TagPill.svelte';

  type Tab = 'active' | 'paused' | 'ended' | 'all';
  const TABS: { key: Tab; label: string }[] = [
    { key: 'active', label: 'Active' },
    { key: 'paused', label: 'Paused' },
    { key: 'ended', label: 'Ended' },
    { key: 'all', label: 'All' },
  ];

  let tab = $state<Tab>('active');
  let query = $state('');
  let loading = $state(false);
  let editingId = $state<string | null>(null);
  let confirmEndId = $state<string | null>(null);

  // Edit draft state
  let editTitle = $state('');
  let editRrule = $state('');
  let editPriority = $state<Priority | ''>('');
  let editLead = $state(7);
  let editPolicy = $state<MissedPolicy>('spawn_always');
  let editTrigger = $state<RecurTrigger>('schedule');
  let editSkipWeekends = $state(false);
  let editCopyChecklists = $state(true);
  let editAssignees = $state<string[]>([]);
  let saving = $state(false);
  let preview = $state<RulePreview | null>(null);
  let previewError = $state('');

  onMount(() => {
    loading = true;
    void board.loadRules().finally(() => {
      loading = false;
    });
  });

  const allRules = $derived(
    Object.values(board.recurrences).sort((a, b) => {
      const aRank = a.ended_at ? 2 : a.paused_at ? 1 : 0;
      const bRank = b.ended_at ? 2 : b.paused_at ? 1 : 0;
      if (aRank !== bRank) return aRank - bRank;
      return (a.next_run_at ?? '9999').localeCompare(b.next_run_at ?? '9999') || a.title_template.localeCompare(b.title_template);
    }),
  );

  const want: Record<Tab, (r: Recurrence) => boolean> = {
    active: (r) => !r.paused_at && !r.ended_at,
    paused: (r) => !!r.paused_at && !r.ended_at,
    ended: (r) => !!r.ended_at,
    all: () => true,
  };

  const counts = $derived(
    Object.fromEntries(TABS.map((t) => [t.key, allRules.filter(want[t.key]).length])) as Record<Tab, number>,
  );

  const shown = $derived.by(() => {
    const q = query.trim().toLowerCase();
    return allRules.filter((r) => {
      if (!want[tab](r)) return false;
      if (!q) return true;
      const listName = board.lists[r.list_id]?.name.toLowerCase() ?? '';
      return (
        r.title_template.toLowerCase().includes(q) ||
        (r.description ?? '').toLowerCase().includes(q) ||
        r.rrule.toLowerCase().includes(q) ||
        listName.includes(q)
      );
    });
  });

  const canEdit = (r: Recurrence) => atLeast(board.levelOn(r.list_id), 'edit');

  function accountsOf(ids: string[] | undefined): Assignee[] {
    return (ids ?? []).map((id) => board.accounts[id]).filter((a): a is Assignee => !!a);
  }

  /** A rule with no time runs on a day of its own zone, kept at that day's start; one with a time
   * (midnight included) runs at that moment. */
  function nextRun(r: Recurrence, at: string): string {
    const d = new Date(at);
    return r.date_only ? whenDate(workspaceDate(d, r.timezone), board.now) : shortDate(d, board.now);
  }

  function startEdit(r: Recurrence) {
    editingId = r.id;
    confirmEndId = null;
    editTitle = r.title_template;
    editRrule = r.rrule;
    editPriority = r.priority ?? '';
    editLead = r.lead_days ?? 7;
    editPolicy = r.missed_policy ?? 'spawn_always';
    editTrigger = r.trigger ?? 'schedule';
    editSkipWeekends = r.skip_weekends ?? false;
    editCopyChecklists = r.copy_checklists ?? true;
    editAssignees = (r.assignee_ids ?? [])
      .map((id) => board.accounts[id]?.handle)
      .filter((h): h is string => !!h);
    preview = null;
    previewError = '';
  }

  function cancelEdit() {
    editingId = null;
    preview = null;
    previewError = '';
  }

  const ended = (id: string) => !!board.recurrences[id]?.ended_at;
  // A rule can end while it is open here (another person, another tab): nothing is left to edit.
  $effect(() => {
    if (editingId && ended(editingId)) cancelEdit();
  });

  let previewReq = 0;
  $effect(() => {
    const id = editingId;
    const ruleStr = editRrule.trim();
    const trig = editTrigger;
    const skip = editSkipWeekends;
    if (!id || !ruleStr) {
      preview = null;
      previewError = '';
      return;
    }
    const existing = board.recurrences[id];
    const tz = existing?.timezone ?? workspaceTimezone();
    const dt = existing?.dtstart ?? null;
    const req = ++previewReq;
    const t = setTimeout(() => {
      void board
        .previewRule(ruleStr, dt, tz, 4, { trigger: trig, skip_weekends: skip })
        .then((p) => {
          if (req !== previewReq) return;
          preview = p;
          previewError = '';
        })
        .catch((e) => {
          if (req !== previewReq) return;
          preview = null;
          previewError = e instanceof ApiError ? e.detail : e instanceof Error ? e.message : String(e);
        });
    }, 250);
    return () => clearTimeout(t);
  });

  async function saveEdit(e: SubmitEvent) {
    e.preventDefault();
    if (!editingId || ended(editingId) || !editTitle.trim() || !editRrule.trim() || saving) return;
    saving = true;
    const ok = await board.updateRule(editingId, {
      title_template: editTitle.trim(),
      rrule: editRrule.trim(),
      priority: editPriority || null,
      lead_days: Math.max(0, Number(editLead) || 0),
      missed_policy: editPolicy,
      trigger: editTrigger,
      skip_weekends: editSkipWeekends,
      copy_checklists: editCopyChecklists,
      assignees: editAssignees,
    });
    saving = false;
    if (ok) cancelEdit();
  }

  const editWhoAccounts = $derived(
    editAssignees.map((h) => board.pickable.find((a) => a.handle === h)).filter((a): a is Assignee => !!a),
  );
</script>

<section class="work-page rules-page" aria-label="Repeating rules">
  <header class="work-head">
    <div>
      <h1>Repeating rules</h1>
      <p class="muted">Recurring task schedules across your lists. Pause, edit, or end any rule here.</p>
    </div>
    <div class="rules-search">
      <input
        type="search"
        aria-label="Filter repeating rules"
        placeholder="Filter rules…"
        bind:value={query}
      />
    </div>
  </header>

  <div class="inbox-tabs" role="tablist" aria-label="Rule status">
    {#each TABS as t (t.key)}
      <button role="tab" aria-selected={tab === t.key} class:active={tab === t.key} onclick={() => (tab = t.key)}>
        {t.label}
        {#if counts[t.key]}<span class="count">{counts[t.key]}</span>{/if}
      </button>
    {/each}
  </div>

  {#if loading && !allRules.length}
    <p class="muted pad-row">Loading…</p>
  {:else if !shown.length}
    <EmptyState
      icon="repeat"
      title={allRules.length ? 'No matching rules' : 'No repeating rules yet'}
      hint={allRules.length
        ? 'Try another tab or clear the filter.'
        : 'Add a repeat in Quick Add (e.g. "Pay rent every 1st") or from any task window.'}
    />
  {:else}
    <div class="rules-list" role="list">
      {#each shown as r (r.id)}
        {@const list = board.lists[r.list_id]}
        {@const editable = canEdit(r)}
        {@const state = r.ended_at ? 'ended' : r.paused_at ? 'paused' : 'active'}
        <article class="rule-card" class:dimmed={state !== 'active'} role="listitem" data-rule={r.id}>
          {#if editingId === r.id}
            <form class="rule-edit" onsubmit={saveEdit}>
              <div class="rule-edit-grid">
                <label>
                  <span class="muted small">Title template</span>
                  <input type="text" required maxlength="500" bind:value={editTitle} />
                </label>
                <label>
                  <span class="muted small">Schedule (RRULE)</span>
                  <input type="text" required bind:value={editRrule} placeholder="FREQ=WEEKLY;BYDAY=MO" />
                </label>
                <label>
                  <span class="muted small">Priority</span>
                  <select bind:value={editPriority}>
                    <option value="">None</option>
                    <option value="urgent">Urgent</option>
                    <option value="high">High</option>
                    <option value="normal">Normal</option>
                    <option value="low">Low</option>
                  </select>
                </label>
                <label>
                  <span class="muted small">Lead days</span>
                  <input type="number" min="0" max="365" bind:value={editLead} />
                </label>
                <label>
                  <span class="muted small">Trigger</span>
                  <select bind:value={editTrigger}>
                    <option value="schedule">On schedule</option>
                    <option value="on_done">After completion</option>
                  </select>
                </label>
                <label>
                  <span class="muted small">If previous is still open</span>
                  <select bind:value={editPolicy}>
                    <option value="spawn_always">Still create next</option>
                    <option value="roll_forward">Move forward</option>
                    <option value="skip_if_open">Skip while open</option>
                  </select>
                </label>
              </div>
              <div class="rule-edit-row">
                <div class="rule-edit-assignees">
                  <span class="muted small">Assignees</span>
                  <AssigneePicker assignees={editWhoAccounts} onchange={(h) => { editAssignees = h; }} />
                </div>
                <label class="inline small">
                  <input type="checkbox" bind:checked={editSkipWeekends} /> Skip weekends
                </label>
                <label class="inline small">
                  <input type="checkbox" bind:checked={editCopyChecklists} /> Copy checklists
                </label>
              </div>
              {#if previewError}
                <p class="qa-error small" role="alert">{previewError}</p>
              {:else if preview}
                <p class="muted small">
                  <strong>{preview.description}</strong>
                  {#if preview.occurrences.length}
                    · Next: {preview.occurrences.slice(0, 3).map((o) => longDay(o.local.slice(0, 10))).join(', ')}
                  {/if}
                </p>
              {/if}
              <div class="inline">
                <button type="submit" class="primary small" disabled={saving || !!previewError}>
                  {saving ? 'Saving…' : 'Save rule'}
                </button>
                <button type="button" class="link small" onclick={cancelEdit}>Cancel</button>
              </div>
            </form>
          {:else}
            <div class="rule-main">
              <div class="rule-top">
                <span class="rule-title">{r.title_template}</span>
                <span class="rule-state state-{state}">
                  {state === 'active' ? 'Active' : state === 'paused' ? 'Paused' : 'Ended'}
                </span>
                {#if r.priority}
                  <span class="chip prio-{r.priority}">{priorityLabel(r.priority)}</span>
                {/if}
              </div>
              <div class="rule-sub muted small">
                <span><Icon name="repeat" size={12} /> {r.description || describeRrule(r.rrule)}</span>
                {#if list}
                  <span>·</span>
                  <a class="link" href="#/list/{list.id}">{list.name}</a>
                {/if}
                {#if state === 'active' && r.next_run_at}
                  <span>· Next: {nextRun(r, r.next_run_at)}</span>
                {:else if state === 'paused' && r.paused_at}
                  <span>· Paused {shortDate(r.paused_at, board.now)}</span>
                {:else if state === 'ended' && r.ended_at}
                  <span>· Ended {shortDate(r.ended_at, board.now)}</span>
                {/if}
              </div>
              {#if (r.assignee_ids?.length ?? 0) > 0 || (r.tags?.length ?? 0) > 0}
                <div class="rule-meta">
                  {#if r.assignee_ids?.length}<Avatars people={accountsOf(r.assignee_ids)} />{/if}
                  {#each r.tags ?? [] as t (t)}<TagPill name={t} />{/each}
                </div>
              {/if}
            </div>
            {#if editable && !r.ended_at}
              <div class="rule-actions">
                <button
                  type="button"
                  class="secondary small"
                  onclick={() => void board.ruleAction(r.id, r.paused_at ? 'resume' : 'pause')}
                >
                  {r.paused_at ? 'Resume' : 'Pause'}
                </button>
                <button type="button" class="secondary small" onclick={() => startEdit(r)}>Edit</button>
                {#if confirmEndId === r.id}
                  <button
                    type="button"
                    class="primary danger-fill small"
                    onclick={() => {
                      confirmEndId = null;
                      void board.ruleAction(r.id, 'end');
                    }}>Really end?</button
                  >
                  <button type="button" class="link small" onclick={() => (confirmEndId = null)}>Cancel</button>
                {:else}
                  <button type="button" class="link danger small" onclick={() => (confirmEndId = r.id)}>End</button>
                {/if}
              </div>
            {/if}
          {/if}
        </article>
      {/each}
    </div>
  {/if}
</section>

<style>
  .rules-search input {
    min-width: 210px;
    padding: 6px 10px;
    border-radius: 8px;
    border: 1px solid var(--line);
    background: var(--panel);
    color: var(--text);
  }
  .rules-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-top: 12px;
  }
  .rule-card {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 14px;
    padding: 12px 14px;
    border: 1px solid var(--line);
    border-radius: 10px;
    background: var(--panel);
  }
  .rule-card.dimmed {
    opacity: 0.78;
  }
  .rule-main {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
    flex: 1;
  }
  .rule-top {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }
  .rule-title {
    font-weight: 600;
    color: var(--text);
  }
  .rule-state {
    font-size: 11px;
    font-weight: 600;
    padding: 2px 7px;
    border-radius: 999px;
    border: 1px solid var(--line);
  }
  .rule-state.state-active {
    color: var(--accent-ink);
    border-color: color-mix(in srgb, var(--accent) 40%, var(--line));
    background: color-mix(in srgb, var(--accent) 10%, transparent);
  }
  .rule-state.state-paused {
    color: var(--prio-high-ink);
    border-color: color-mix(in srgb, var(--prio-high) 40%, var(--line));
    background: color-mix(in srgb, var(--prio-high) 12%, transparent);
  }
  .rule-state.state-ended {
    color: var(--muted);
  }
  .rule-sub {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }
  .rule-meta {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }
  .rule-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }
  .rule-edit {
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .rule-edit-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 8px 12px;
  }
  .rule-edit-grid label {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .rule-edit-grid input,
  .rule-edit-grid select {
    padding: 6px 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--bg);
    color: var(--text);
  }
  .rule-edit-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 14px;
  }
  .rule-edit-assignees {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  @media (max-width: 760px) {
    .rule-card {
      flex-direction: column;
    }
    .rule-actions {
      width: 100%;
      justify-content: flex-start;
    }
  }
</style>
