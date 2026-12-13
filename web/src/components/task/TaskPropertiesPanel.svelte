<script lang="ts">
  // Right-pane Properties inspector for a task: single-column grouped metadata designed to fit
  // cleanly down to ACTIVITY_NARROWEST (300px) without horizontal overflow.
  import { saveControl } from '../../lib/control';
  import { dateInput } from '../../lib/format';
  import { workspaceDay } from '../../lib/quickadd';
  import { board } from '../../lib/store.svelte';
  import type { ItemDetail, Priority, Recurrence } from '../../lib/types';
  import { addDays } from '../../lib/when';
  import AssigneePicker from '../AssigneePicker.svelte';
  import DatePicker from '../DatePicker.svelte';
  import DependenciesPanel from '../DependenciesPanel.svelte';
  import PriorityPicker from '../PriorityPicker.svelte';
  import RecurrenceEditor from '../RecurrenceEditor.svelte';
  import TagEditor from '../TagEditor.svelte';
  import Reminders from './Reminders.svelte';

  let {
    item,
    rule,
    save,
    hidden = false,
  }: {
    item: ItemDetail;
    rule: Recurrence | undefined;
    save: (changes: Record<string, unknown>) => Promise<boolean>;
    hidden?: boolean;
  } = $props();

  const accounts = $derived(
    [...board.pickable].sort((a, b) => a.display_name.localeCompare(b.display_name)),
  );

  type WaitMode = 'person' | 'external';
  let waitMode = $state<WaitMode>('person');
  let parkNote = $state('');
  let parkDate = $state('');
  const minParkDate = $derived(addDays(workspaceDay(board.now), 1));
  const canPark = $derived(!!parkNote.trim() && !!parkDate && parkDate >= minParkDate);

  let shownId = '';
  $effect(() => {
    if (item.id !== shownId) {
      shownId = item.id;
      waitMode = (item.parked_until || item.parked_note) && !item.waiting_on_account_id ? 'external' : 'person';
    }
    parkNote = item.parked_note ?? '';
    parkDate = dateInput(item.parked_until ?? null);
  });

  function saveWaitingPerson(el: HTMLSelectElement) {
    const saved = () => board.detail?.waiting_on_account_id ?? '';
    const next = el.value || null;
    const changes: Record<string, unknown> = { waiting_on_account_id: next };
    if (next && (item.parked_until || item.parked_note)) {
      changes.parked_note = null;
      changes.parked_until = null;
    }
    void saveControl(el, saved, () => save(changes));
  }

  function savePark() {
    if (!canPark) return;
    const changes: Record<string, unknown> = {
      parked_note: parkNote.trim(),
      parked_until: parkDate,
    };
    if (item.waiting_on_account_id) {
      changes.waiting_on_account_id = null;
    }
    void save(changes);
  }
</script>

<div class="props-pane" {hidden} role="tabpanel" aria-label="Properties" data-properties-panel>
  <section class="prop-group" aria-label="Basics">
    <h3 class="group-heading">Basics</h3>

    <div class="prop-row">
      <span class="prop-label label">Assignees</span>
      <div class="prop-value">
        <AssigneePicker assignees={item.assignees} onchange={(handles) => save({ assignees: handles })} />
      </div>
    </div>

    <div class="prop-row">
      <span class="prop-label label">Priority</span>
      <div class="prop-value">
        <PriorityPicker value={item.priority} onchange={(p: Priority | null) => save({ priority: p })} />
      </div>
    </div>

    <div class="prop-row">
      <span class="prop-label label">Dates</span>
      <div class="prop-value dates">
        <DatePicker label="Start" value={item.start_at} onchange={(when) => save({ start_at: when })} />
        <span class="muted arrow">→</span>
        <DatePicker label="Due" value={item.due_at} dateOnly={item.due_date_only} onchange={(when) => save({ due_at: when })} />
      </div>
    </div>

    <div class="prop-row">
      <span class="prop-label label">Tags</span>
      <div class="prop-value">
        <TagEditor tags={item.tags} onchange={(tags) => save({ tags })} />
      </div>
    </div>
  </section>

  <hr class="prop-divider" />

  <section class="prop-group" aria-label="Waiting">
    <h3 class="group-heading">Waiting</h3>
    <div class="wait-card">
      <div class="wait-seg" role="tablist" aria-label="Waiting type">
        <button
          type="button"
          role="tab"
          aria-selected={waitMode === 'person'}
          class:active={waitMode === 'person'}
          data-wait-mode="person"
          onclick={() => (waitMode = 'person')}
        >Person or agent</button>
        <button
          type="button"
          role="tab"
          aria-selected={waitMode === 'external'}
          class:active={waitMode === 'external'}
          data-wait-mode="external"
          onclick={() => (waitMode = 'external')}
        >External date</button>
      </div>

      {#if waitMode === 'person'}
        <select
          class="wait-select"
          aria-label="Waiting on"
          value={item.waiting_on_account_id ?? ''}
          onchange={(e) => saveWaitingPerson(e.currentTarget)}
        >
          <option value="">Nobody</option>
          {#each accounts as a (a.id)}
            <option value={a.id}>{a.display_name}{a.kind === 'agent' ? ' 🤖' : ''}</option>
          {/each}
        </select>
      {:else}
        <div class="park-stack">
          <input
            type="text"
            aria-label="Waiting on note"
            maxlength="140"
            placeholder="Who or what it waits for"
            bind:value={parkNote}
          />
          <div class="park-controls">
            <input
              type="date"
              aria-label="Waiting until date"
              min={minParkDate}
              bind:value={parkDate}
            />
            <button
              type="button"
              class="secondary"
              data-park-save
              disabled={!canPark}
              onclick={savePark}
            >Park</button>
            {#if item.parked_until || item.parked_note}
              <button
                type="button"
                class="link"
                data-park-clear
                onclick={() => void save({ parked_note: null, parked_until: null })}
              >Clear</button>
            {/if}
          </div>
        </div>
      {/if}
    </div>
  </section>

  <hr class="prop-divider" />

  <section class="prop-group" aria-label="Schedule">
    <h3 class="group-heading">Schedule</h3>

    <div class="prop-row">
      <span class="prop-label label">Reminders</span>
      <div class="prop-value">
        <Reminders {item} />
      </div>
    </div>

    {#if !item.parent_id || item.recurrence_id}
      <div class="prop-row">
        <span class="prop-label label">Repeats</span>
        <div class="prop-value">
          <RecurrenceEditor {item} {rule} />
        </div>
      </div>
    {/if}
  </section>

  <hr class="prop-divider" />

  <section class="prop-group deps-group" aria-label="Dependencies">
    <DependenciesPanel {item} />
  </section>
</div>

<style>
  .props-pane {
    flex: 1;
    min-height: 0;
    min-width: 0;
    overflow-y: auto;
    overflow-x: hidden;
    padding: 16px 18px 28px;
    background: color-mix(in srgb, var(--bg) 60%, var(--panel));
  }
  .props-pane[hidden] {
    display: none;
  }
  .prop-group {
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-width: 0;
  }
  .group-heading {
    margin: 0 0 2px;
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
  }
  .prop-divider {
    border: 0;
    border-top: 1px solid var(--line);
    margin: 16px 0;
  }
  .prop-row {
    display: grid;
    grid-template-columns: 80px minmax(0, 1fr);
    align-items: start;
    gap: 8px;
    min-height: 30px;
  }
  .prop-label {
    color: var(--muted);
    font-size: 13px;
    padding-top: 5px;
    white-space: nowrap;
  }
  .prop-value {
    min-width: 0;
    font-size: 13px;
  }
  .dates {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-wrap: wrap;
  }
  .arrow {
    padding: 0 2px;
  }
  .wait-card {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 8px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--panel);
  }
  .wait-seg {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 2px;
    padding: 2px;
    border-radius: 6px;
    background: var(--chip);
  }
  .wait-seg button {
    border: 0;
    background: none;
    color: var(--muted);
    font-size: 11.5px;
    font-weight: 500;
    padding: 5px 6px;
    border-radius: 5px;
    text-align: center;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .wait-seg button:hover {
    color: var(--text);
  }
  .wait-seg button.active {
    background: var(--panel);
    color: var(--text);
    font-weight: 600;
    box-shadow: 0 1px 2px rgb(0 0 0 / 0.12);
  }
  .wait-select {
    width: 100%;
    min-width: 0;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--panel);
    color: var(--text);
    padding: 6px 8px;
    font-size: 13px;
  }
  .park-stack {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
  }
  .park-stack input[type='text'] {
    width: 100%;
    min-width: 0;
  }
  .park-controls {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
    min-width: 0;
  }
  .park-controls input[type='date'] {
    flex: 1 1 130px;
    min-width: 0;
  }
  .deps-group :global(.deps) {
    min-width: 0;
  }
  .deps-group :global(.deps > h3) {
    margin: 0 0 8px;
    font-size: 11px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.06em;
    color: var(--muted);
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .deps-group :global(.dep-add) {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }
  .deps-group :global(.dep-add select),
  .deps-group :global(.dep-add input) {
    max-width: 100%;
    min-width: 0;
  }
</style>
