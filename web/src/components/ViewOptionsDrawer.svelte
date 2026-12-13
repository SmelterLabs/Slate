<script lang="ts">
  // Unified view options panel: right-side drawer on desktop, bottom sheet on mobile.
  // Consolidates Group, Sort, Me, Subtasks, Closed, AlsoShow (on list scopes), Columns,
  // and Card fields/size without duplicating any toggles.
  import { trapFocus } from '../lib/focustrap';
  import { board } from '../lib/store.svelte';
  import {
    ALL_CARD_FIELDS,
    CARD_FIELD_NAMES,
    GROUP_NAMES,
    SORT_NAMES,
    isGroup,
    keyName,
    type CardField,
    type FilterRule,
    type GroupBy,
    type SortField,
    type SortKey,
  } from '../lib/views';
  import AlsoShow from './AlsoShow.svelte';
  import Icon from './Icon.svelte';

  let { open = false, onclose }: { open: boolean; onclose: () => void } = $props();

  const config = $derived(board.active.config);
  const scope = $derived(board.selection);
  const groupOptions = $derived(
    (Object.keys(GROUP_NAMES) as GroupBy[]).filter(
      (g) =>
        (g !== 'status' || scope.kind === 'list') &&
        (g !== 'list' || scope.kind !== 'list') &&
        (g !== 'section' || scope.kind === 'everything'),
    ),
  );
  const sortOptions = Object.keys(SORT_NAMES) as SortField[];
  const cardOptions = ALL_CARD_FIELDS as CardField[];
  const cardName = (f: CardField) => CARD_FIELD_NAMES[f];
  const cardGroups: { label: string; fields: CardField[] }[] = [
    { label: 'When and who', fields: ['due', 'start', 'recurrence', 'assignees', 'waiting'] },
    { label: 'Labels', fields: ['priority', 'tags', 'status', 'list'] },
    { label: 'Counts and marks', fields: ['description', 'subtasks', 'comments', 'checklist', 'attachments', 'blocked'] },
  ];

  const isMeRule = (r: FilterRule | (typeof config.filter.rules)[number]) =>
    !isGroup(r) && r.field === 'assignee' && r.cmp === 'is' && JSON.stringify(r.value) === '["me"]';
  const meOn = $derived(config.filter.rules.some(isMeRule));
  function toggleMe() {
    const rest = config.filter.rules.filter((r) => !isMeRule(r));
    board.setConfig({
      filter: {
        ...config.filter,
        op: meOn ? config.filter.op : 'and',
        rules: meOn ? rest : [...rest, { field: 'assignee', cmp: 'is', value: ['me'] }],
      },
    });
  }

  function setSort(i: number, key: SortKey | null) {
    const next = [...config.sort];
    if (key) next[i] = key;
    else next.splice(i, 1);
    board.setConfig({ sort: next });
  }

  function toggleField(f: CardField, on: boolean) {
    const set = new Set(config.card_fields);
    if (on) set.add(f);
    else set.delete(f);
    board.setConfig({ card_fields: cardOptions.filter((x) => set.has(x)) });
  }

  const alsoShowListId = $derived(scope.kind === 'list' && board.lists[scope.id] ? scope.id : null);
  const alsoShowOptions = $derived(alsoShowListId ? board.alsoShowOptions(alsoShowListId) : []);

  function portal(node: HTMLElement) {
    document.body.appendChild(node);
    return { destroy: () => node.remove() };
  }
</script>

{#if open}
  <!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_static_element_interactions -->
  <div
    class="vo-backdrop"
    use:portal
    onclick={(e) => {
      if (e.target === e.currentTarget) onclose();
    }}
  >
    <div
      class="vo-drawer"
      role="dialog"
      aria-modal="true"
      aria-label="View options"
      use:trapFocus={{ onescape: onclose }}
    >
      <div class="vo-handle" aria-hidden="true"></div>
      <div class="vo-head">
        <h3>View options</h3>
        <button type="button" class="icon" aria-label="Close view options" onclick={onclose}>
          <Icon name="x" size={16} />
        </button>
      </div>

      <div class="vo-body">
        <section class="vo-section">
          <div class="cz-head">Organize</div>
          <label class="vo-row">
            <span>Group by</span>
            <select
              aria-label="Group by"
              value={config.group_by}
              onchange={(e) => board.setConfig({ group_by: e.currentTarget.value as GroupBy })}
            >
              {#each groupOptions as g (g)}
                <option value={g}>{keyName(g)}</option>
              {/each}
            </select>
          </label>

          <div class="vo-sort">
            <div class="vo-subhead">Sort</div>
            {#each config.sort as key, i (i)}
              <div class="inline">
                <span class="muted small">{i === 0 ? 'Sort by' : 'then'}</span>
                <select
                  aria-label="Sort field {i + 1}"
                  value={key.field}
                  onchange={(e) => setSort(i, { ...key, field: e.currentTarget.value as SortField })}
                >
                  {#each sortOptions as f (f)}<option value={f}>{keyName(f)}</option>{/each}
                </select>
                <button
                  type="button"
                  class="chip"
                  onclick={() => setSort(i, { ...key, dir: key.dir === 'asc' ? 'desc' : 'asc' })}
                  >{key.dir === 'asc' ? '↑ asc' : '↓ desc'}</button
                >
                <button type="button" class="icon small" aria-label="Remove sort" onclick={() => setSort(i, null)}>
                  <Icon name="x" size={12} />
                </button>
              </div>
            {/each}
            <button
              type="button"
              class="link small"
              onclick={() => board.setConfig({ sort: [...config.sort, { field: 'due', dir: 'asc' }] })}
              >+ Sort key</button
            >
            <p class="muted small vo-hint">Empty values always sort last.</p>
          </div>
        </section>

        <section class="vo-section">
          <div class="cz-head">Show</div>
          <label class="switch-row">
            <span>Only assigned to me (Me)</span>
            <input type="checkbox" role="switch" checked={meOn} onchange={toggleMe} />
          </label>
          <label class="switch-row">
            <span>Subtasks as their own cards</span>
            <input
              type="checkbox"
              role="switch"
              checked={config.show_subtasks}
              onchange={(e) => board.setConfig({ show_subtasks: e.currentTarget.checked })}
            />
          </label>
          <label class="switch-row">
            <span>Closed items (done earlier days)</span>
            <input
              type="checkbox"
              role="switch"
              checked={config.show_closed}
              onchange={(e) => board.setConfig({ show_closed: e.currentTarget.checked })}
            />
          </label>
        </section>

        {#if alsoShowListId && alsoShowOptions.length}
          <section class="vo-section vo-also-show">
            <div class="cz-head">Cross-section cards</div>
            <AlsoShow
              options={alsoShowOptions}
              own={board.alsoShowOwn(alsoShowListId)}
              setting={board.alsoShowFor(alsoShowListId)}
              saving={board.alsoShowSaving}
              onchange={(setting) => board.setAlsoShow(alsoShowListId, setting)}
            />
          </section>
        {/if}

        <section class="vo-section">
          <div class="cz-head">Columns</div>
          <label class="switch-row">
            <span>Fold empty columns</span>
            <input
              type="checkbox"
              role="switch"
              checked={config.collapse_empty}
              onchange={(e) => board.setConfig({ collapse_empty: e.currentTarget.checked })}
            />
          </label>
          <label class="switch-row">
            <span>Hide empty columns</span>
            <input
              type="checkbox"
              role="switch"
              checked={config.hide_empty_groups}
              onchange={(e) => board.setConfig({ hide_empty_groups: e.currentTarget.checked })}
            />
          </label>
          {#if config.group_by === 'due'}
            <label class="switch-row">
              <span>Named days after today</span>
              <input
                class="tiny"
                type="number"
                min="0"
                max="30"
                aria-label="Due window days"
                value={config.due_window_days}
                onchange={(e) =>
                  board.setConfig({ due_window_days: Math.max(0, Math.min(30, Number(e.currentTarget.value) || 0)) })}
              />
            </label>
          {/if}
        </section>

        <section class="vo-section" aria-label="Customize view">
          <div class="cz-head">Card fields</div>
          {#each cardGroups as g (g.label)}
            <div class="vo-subhead">{g.label}</div>
            <div class="cz-chips">
              {#each g.fields as f (f)}
                <label class="cz-chip">
                  <input
                    type="checkbox"
                    role="switch"
                    checked={config.card_fields.includes(f)}
                    onchange={(e) => toggleField(f, e.currentTarget.checked)}
                  />
                  <span>{cardName(f)}</span>
                </label>
              {/each}
            </div>
          {/each}

          <div class="cz-head">Card size</div>
          <div class="cz-row">
            <span>Title</span>
            <div class="seg" role="group" aria-label="Title lines">
              {#each [1, 2, 3, 0] as n (n)}
                <button
                  type="button"
                  class:on={config.title_lines === n}
                  onclick={() => board.setConfig({ title_lines: n })}
                  >{n ? `${n} line${n > 1 ? 's' : ''}` : 'Full'}</button
                >
              {/each}
            </div>
          </div>
          <div class="cz-row">
            <span>Spacing</span>
            <div class="seg" role="group" aria-label="Density">
              <button
                type="button"
                class:on={config.density === 'comfortable'}
                onclick={() => board.setConfig({ density: 'comfortable' })}
                >Comfortable</button
              >
              <button
                type="button"
                class:on={config.density === 'compact'}
                onclick={() => board.setConfig({ density: 'compact' })}
                >Compact</button
              >
            </div>
          </div>
        </section>

        <a class="link small cz-more" href="#/settings/appearance" onclick={onclose}>
          <Icon name="sun" size={13} /> Theme and style are in Settings
        </a>
      </div>
    </div>
  </div>
{/if}

<style>
  .vo-backdrop {
    position: fixed;
    inset: 0;
    z-index: 60;
    background: rgb(0 0 0 / 0.32);
    display: flex;
    justify-content: flex-end;
    animation: fade-in var(--dur-2, 140ms) var(--ease, ease-out);
  }
  .vo-drawer {
    width: min(380px, 92vw);
    height: 100%;
    background: var(--panel);
    border-left: 1px solid var(--line);
    box-shadow: var(--shadow-pop, -8px 0 32px rgb(0 0 0 / 0.25));
    display: flex;
    flex-direction: column;
    min-height: 0;
    outline: none;
  }
  .vo-handle {
    display: none;
  }
  .vo-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 16px;
    border-bottom: 1px solid var(--line);
    flex: none;
  }
  .vo-head h3 {
    margin: 0;
    font-size: 1rem;
    font-weight: 600;
  }
  .vo-body {
    flex: 1 1 auto;
    overflow-y: auto;
    padding: 14px 16px 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .vo-section {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .vo-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    font-size: var(--fs-sm);
  }
  .vo-row select {
    min-width: 140px;
    max-width: 58%;
  }
  .vo-subhead {
    font-size: var(--fs-xs);
    font-weight: 600;
    color: var(--muted);
    margin-top: 2px;
  }
  .vo-sort {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .vo-sort .inline {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .vo-hint {
    margin: 0;
  }
  .vo-also-show :global(.also-show) {
    flex-wrap: wrap;
    white-space: normal;
    overflow-x: visible;
    padding: 8px 10px;
  }
  .vo-also-show :global(.also-show .label) {
    flex: 1 0 100%;
    font-size: var(--fs-xs);
    color: var(--muted);
  }

  @media (max-width: 760px) {
    .vo-backdrop {
      align-items: flex-end;
      justify-content: stretch;
    }
    .vo-drawer {
      width: 100%;
      height: auto;
      max-height: 82dvh;
      border-left: 0;
      border-top: 1px solid var(--line);
      border-radius: 16px 16px 0 0;
      padding-bottom: env(safe-area-inset-bottom);
      animation: sheet-up 150ms var(--ease, ease-out);
    }
    .vo-handle {
      display: block;
      width: 36px;
      height: 4px;
      border-radius: 999px;
      background: var(--line-strong, var(--line));
      margin: 8px auto 0;
      flex: none;
    }
  }
</style>
