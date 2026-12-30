<script lang="ts">
  // View bar: layout and Group on the left; Sort, Filter, Me, Customize and "+ Task" on the
  // right; then a chip per active filter rule. Every control edits the view's draft
  // (board.setConfig); the view tabs offer Save and Revert.
  import { describeRule } from '../lib/filterfields';
  import { safeColor } from '../lib/mdcore';
  import { board } from '../lib/store.svelte';
  import {
    ALL_CARD_FIELDS,
    CARD_FIELD_NAMES,
    COLUMN_LABELS,
    GROUP_NAMES,
    SORT_NAMES,
    availableBuiltinColumns,
    customFieldColumnKey,
    defaultColumns,
    isActiveFilter,
    isMeRule,
    keyName,
    ruleCount,
    type CardField,
    type GroupBy,
    type Layout,
    type SortField,
    type SortKey,
  } from '../lib/views';
  import Dropdown from './Dropdown.svelte';
  import FilterBuilder from './FilterBuilder.svelte';
  import Icon, { type IconName } from './Icon.svelte';

  let { canAdd = true }: { canAdd?: boolean } = $props();

  const LAYOUT_META: Record<Layout, { label: string; icon: IconName }> = {
    board: { label: 'Board', icon: 'board' },
    list: { label: 'List', icon: 'list' },
    table: { label: 'Table', icon: 'lines' },
  };
  const layoutOptions: Layout[] = ['board', 'list', 'table'];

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
  const rules = $derived(ruleCount(config.filter));
  // Keep original indices so removing a visible chip never removes a hidden draft.
  const activeRules = $derived(config.filter.rules.map((rule, i) => ({ rule, i })).filter(({ rule }) => isActiveFilter(rule)));
  let filterOpen = $state(false);
  let groupOpen = $state(false);
  let layoutOpen = $state(false);

  const alsoShowListId = $derived(scope.kind === 'list' && board.lists[scope.id] ? scope.id : null);
  const alsoShowOptions = $derived(alsoShowListId ? board.alsoShowOptions(alsoShowListId) : []);
  const alsoShowSetting = $derived(
    alsoShowListId ? board.alsoShowFor(alsoShowListId) : { sections: [] as string[], everyone: false },
  );
  const customizeCount = $derived(
    (config.show_subtasks ? 1 : 0) +
      (config.show_closed ? 1 : 0) +
      (config.hide_empty_groups ? 1 : 0) +
      (alsoShowSetting.sections.length > 0 ? 1 : 0),
  );

  function toggleAlsoShowSection(sectionId: string) {
    if (!alsoShowListId || board.alsoShowSaving) return;
    const sections = alsoShowSetting.sections.includes(sectionId)
      ? alsoShowSetting.sections.filter((s) => s !== sectionId)
      : [...alsoShowSetting.sections, sectionId];
    void board.setAlsoShow(
      alsoShowListId,
      sections.length ? { ...alsoShowSetting, sections } : { sections, everyone: alsoShowSetting.everyone },
    );
  }

  const cardName = (f: CardField) => CARD_FIELD_NAMES[f];
  // The Customize menu groups a card's details by what they tell you.
  const cardGroups: { label: string; fields: CardField[] }[] = [
    { label: 'When and who', fields: ['due', 'start', 'recurrence', 'assignees', 'waiting'] },
    { label: 'Labels', fields: ['priority', 'tags', 'status', 'list'] },
    { label: 'Counts and marks', fields: ['description', 'subtasks', 'comments', 'checklist', 'attachments', 'blocked'] },
  ];
  const isColumnLayout = $derived(config.layout === 'table' || config.layout === 'list');
  const hideListStatus = $derived(config.layout === 'list' && config.group_by === 'status');
  const builtinColumns = $derived(
    availableBuiltinColumns(scope).filter((c) => !(hideListStatus && c === 'status')),
  );
  const listCustomFields = $derived(
    scope.kind === 'list'
      ? [...(board.lists[scope.id]?.custom_fields ?? [])].sort((a, b) => a.position - b.position)
      : [],
  );
  const enabledColumns = $derived(new Set<string>(config.columns ?? defaultColumns(scope)));
  function toggleColumn(key: string, on: boolean) {
    const set = new Set(enabledColumns);
    if (on) set.add(key);
    else set.delete(key);
    // Preserve hidden columns (e.g. `status` while a List view is grouped by status) so
    // toggling another column does not drop `status` when switching back to Table or another group.
    const ordered: string[] = [
      ...availableBuiltinColumns(scope).filter((c) => set.has(c)),
      ...listCustomFields.map((f) => customFieldColumnKey(f.id)).filter((k) => set.has(k)),
    ];
    board.setConfig({ columns: ordered });
  }
  // "Me": local view lens ("assignee is me"), toggled without dirtying the saved view.
  const meOn = $derived(config.filter.rules.some(isMeRule));
  function toggleMe() {
    board.setLens({ me: !meOn });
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
  const sortLabel = $derived(
    config.sort.length && config.sort[0].field !== 'manual'
      ? `${keyName(config.sort[0].field)}${config.sort.length > 1 ? ` +${config.sort.length - 1}` : ''}`
      : 'Sort',
  );
</script>

<div class="toolbar cu-bar" role="toolbar" aria-label="View options">
  <div class="seg" role="group" aria-label="Layout">
    <button class:on={config.layout === 'board'} onclick={() => board.setLens({ layout: 'board' })} title="Board (b)"
      >Board</button
    >
    <button class:on={config.layout === 'list'} onclick={() => board.setLens({ layout: 'list' })} title="List (b)"
      >List</button
    >
    <button class:on={config.layout === 'table'} onclick={() => board.setLens({ layout: 'table' })} title="Table"
      >Table</button
    >
  </div>
  <div class="layout-dd">
    <Dropdown float title="Layout" cls="chip-btn layout-dd-btn" bind:open={layoutOpen}>
      {#snippet label()}<Icon name={LAYOUT_META[config.layout].icon} /> {LAYOUT_META[config.layout].label} <Icon name="down" size={12} />{/snippet}
      <div class="menu" role="menu" aria-label="Layout options">
        {#each layoutOptions as l (l)}
          <button
            role="menuitemradio"
            aria-checked={config.layout === l}
            class:on={config.layout === l}
            onclick={() => {
              layoutOpen = false;
              board.setLens({ layout: l });
            }}
          >
            <span><Icon name={LAYOUT_META[l].icon} /> {LAYOUT_META[l].label}</span>
            {#if config.layout === l}<Icon name="check" />{/if}
          </button>
        {/each}
      </div>
    </Dropdown>
  </div>

  <Dropdown float title="Group by" cls="chip-btn {config.group_by !== 'none' ? 'active' : ''}" bind:open={groupOpen}>
    {#snippet label()}<Icon name="layers" /> Group: {keyName(config.group_by)}{/snippet}
    <div class="menu" role="menu" aria-label="Group options">
      {#each groupOptions as g (g)}
        <button
          role="menuitemradio"
          aria-checked={config.group_by === g}
          class:on={config.group_by === g}
          onclick={() => {
            groupOpen = false;
            board.setConfig({ group_by: g });
          }}>{keyName(g)}{#if config.group_by === g}<Icon name="check" />{/if}</button
        >
      {/each}
    </div>
  </Dropdown>

  <span class="tb-spacer"></span>

  <Dropdown float title="Sort" cls="chip-btn {config.sort.length && config.sort[0].field !== 'manual' ? 'active' : ''}" align="right">
    {#snippet label()}<Icon name="sort" /> {sortLabel}{/snippet}
    <div class="tb-panel">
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
          <button class="chip" onclick={() => setSort(i, { ...key, dir: key.dir === 'asc' ? 'desc' : 'asc' })}
            >{key.dir === 'asc' ? '↑ asc' : '↓ desc'}</button
          >
          <button class="icon small" aria-label="Remove sort" onclick={() => setSort(i, null)}><Icon name="x" size={12} /></button>
        </div>
      {/each}
      <button
        class="link small"
        onclick={() => board.setConfig({ sort: [...config.sort, { field: 'due', dir: 'asc' }] })}>+ Sort key</button
      >
      <p class="muted small">Empty values always sort last.</p>
    </div>
  </Dropdown>

  <Dropdown float title="Filter" id="filter-btn" bind:open={filterOpen} cls="chip-btn {rules + (board.q.trim() ? 1 : 0) ? 'active' : ''}" align="right">
    {#snippet label()}<Icon name="filter" /> Filter{#if rules + (board.q.trim() ? 1 : 0)}&nbsp;<span class="pill">{rules + (board.q.trim() ? 1 : 0)}</span>{/if}{/snippet}
    <div class="tb-panel wide">
      <label class="tb-view-search">
        <Icon name="search" size={14} />
        <input
          id="view-search"
          type="search"
          placeholder="Filter cards in this view…  /"
          aria-label="Filter this view"
          bind:value={board.q}
          onkeydown={(e) => {
            if (e.key === 'Escape') {
              e.stopPropagation();
              filterOpen = false;
              e.currentTarget.blur();
            }
          }}
        />
        {#if board.q}
          <button
            type="button"
            class="icon small"
            aria-label="Clear text filter"
            onclick={() => (board.q = '')}><Icon name="x" size={12} /></button
          >
        {/if}
      </label>
      <FilterBuilder node={config.filter} onchange={(n) => board.setConfig({ filter: n })} />
    </div>
  </Dropdown>

  <button class="chip-btn" class:active={meOn} aria-pressed={meOn} title="Only tasks assigned to me" onclick={toggleMe}
    ><Icon name="me" /> Me</button
  >

  <!-- float: the panel is taller than most windows; anchored inside the page it stretched the
       scroll height, and closing it made the content jump out from under the next click. -->
  <Dropdown float title="Customize" cls="chip-btn {customizeCount ? 'active' : ''}" align="right">
    {#snippet label()}<Icon name="gear" /> Customize{#if customizeCount}&nbsp;<span class="pill">{customizeCount}</span>{/if}{/snippet}
    <div class="tb-panel customize" aria-label="Customize view">
      {#if isColumnLayout}
        <div class="cz-head">Visible columns</div>
        <div class="cz-chips" data-customize-columns>
          {#each builtinColumns as col (col)}
            <label class="cz-chip"
              ><input
                type="checkbox"
                role="switch"
                checked={enabledColumns.has(col)}
                onchange={(e) => toggleColumn(col, e.currentTarget.checked)}
              /><span>{COLUMN_LABELS[col]}</span></label
            >
          {/each}
        </div>
        {#if listCustomFields.length}
          <div class="cz-head">Custom fields</div>
          <div class="cz-chips" data-customize-custom-fields>
            {#each listCustomFields as field (field.id)}
              {@const key = customFieldColumnKey(field.id)}
              <label class="cz-chip"
                ><input
                  type="checkbox"
                  role="switch"
                  checked={enabledColumns.has(key)}
                  onchange={(e) => toggleColumn(key, e.currentTarget.checked)}
                /><span>{field.name}</span></label
              >
            {/each}
          </div>
        {/if}
      {:else}
        <!-- What a card shows: each detail is a chip that is lit when on, grouped by kind. -->
        {#each cardGroups as g (g.label)}
          <div class="cz-head">{g.label}</div>
          <div class="cz-chips">
            {#each g.fields as f (f)}
              <label class="cz-chip"
                ><input
                  type="checkbox"
                  role="switch"
                  checked={config.card_fields.includes(f)}
                  onchange={(e) => toggleField(f, e.currentTarget.checked)}
                /><span>{cardName(f)}</span></label
              >
            {/each}
          </div>
        {/each}
        <div class="cz-head">Card size</div>
        <div class="cz-row">
          <span>Title</span>
          <div class="seg" role="group" aria-label="Title lines">
            {#each [1, 2, 3, 0] as n (n)}
              <button class:on={config.title_lines === n} onclick={() => board.setConfig({ title_lines: n })}
                >{n ? `${n} line${n > 1 ? 's' : ''}` : 'Full'}</button
              >
            {/each}
          </div>
        </div>
      {/if}
      <div class="cz-row">
        <span>Spacing</span>
        <div class="seg" role="group" aria-label="Density">
          <button class:on={config.density === 'comfortable'} onclick={() => board.setConfig({ density: 'comfortable' })}
            >Comfortable</button
          >
          <button class:on={config.density === 'compact'} onclick={() => board.setConfig({ density: 'compact' })}
            >Compact</button
          >
        </div>
      </div>
      <div class="cz-head">{isColumnLayout ? 'Groups & items' : 'Columns'}</div>
      {#if !isColumnLayout}
        <label class="switch-row"
          ><span>Fold empty columns</span><input
            type="checkbox"
            role="switch"
            checked={config.collapse_empty}
            onchange={(e) => board.setConfig({ collapse_empty: e.currentTarget.checked })}
          /></label
        >
      {/if}
      <label class="switch-row"
        ><span>{isColumnLayout ? 'Hide empty groups' : 'Hide empty columns'}</span><input
          type="checkbox"
          role="switch"
          checked={config.hide_empty_groups}
          onchange={(e) => board.setConfig({ hide_empty_groups: e.currentTarget.checked })}
        /></label
      >
      <label class="switch-row"
        ><span>Closed items (done earlier days)</span><input
          type="checkbox"
          role="switch"
          checked={config.show_closed}
          onchange={(e) => board.setLens({ show_closed: e.currentTarget.checked })}
        /></label
      >
      <label class="switch-row"
        ><span>Subtasks as their own cards</span><input
          type="checkbox"
          role="switch"
          checked={config.show_subtasks}
          onchange={(e) => board.setConfig({ show_subtasks: e.currentTarget.checked })}
        /></label
      >
      {#if config.group_by === 'due'}
        <label class="switch-row"
          ><span>Named days after today</span><input
            class="tiny"
            type="number"
            min="0"
            max="30"
            aria-label="Due window days"
            value={config.due_window_days}
            onchange={(e) =>
              board.setConfig({ due_window_days: Math.max(0, Math.min(30, Number(e.currentTarget.value) || 0)) })}
          /></label
        >
      {/if}
      {#if alsoShowListId && alsoShowOptions.length}
        <div class="cz-head">Cross-section cards</div>
        <div class="cz-chips" role="group" aria-label="Cross-section cards">
          {#each alsoShowOptions as { section, count } (section.id)}
            {@const pressed = alsoShowSetting.sections.includes(section.id)}
            <button
              type="button"
              class="cz-section-chip"
              aria-pressed={pressed}
              aria-disabled={board.alsoShowSaving || undefined}
              disabled={!pressed && alsoShowSetting.sections.length >= 100}
              style:--chip={safeColor(section.color, 'var(--accent)')}
              onclick={() => toggleAlsoShowSection(section.id)}
            >
              {#if pressed}<span class="cz-tick" aria-hidden="true">✓</span>{:else}<span class="cz-dot" aria-hidden="true"></span>{/if}
              <span>{section.name}</span>
              <span class="muted">{count ?? '…'}</span>
            </button>
          {/each}
        </div>
      {/if}
      <!-- Theme and style are the person's, not this view's: Settings, Appearance. -->
      <a class="link small cz-more" href="#/settings/appearance"><Icon name="sun" size={13} /> Theme and style are in Settings</a>
    </div>
  </Dropdown>

  {#if canAdd}
    <button
      class="primary add-task"
      title="New task (c)"
      onclick={() => document.getElementById('quick-add')?.focus()}><Icon name="plus" /> Task</button
    >
  {/if}
</div>

{#if rules}
  <div class="chips" aria-label="Active filters">
    {#each activeRules as { rule, i }, visibleIndex (i)}
      <span class="chip filter-chip">
        <button class="plain" onclick={() => (filterOpen = true)}>{describeRule(rule, board.ctx)}</button>
        <button
          class="x"
          aria-label="Remove filter"
          onclick={() => {
            if (isMeRule(rule)) board.setLens({ me: false });
            else board.setConfig({ filter: { ...config.filter, rules: config.filter.rules.filter((_, j) => j !== i) } });
          }}
          ><Icon name="x" size={11} /></button
        >
      </span>
      {#if visibleIndex < activeRules.length - 1}<span class="muted small">{config.filter.op}</span>{/if}
    {/each}
    <button
      class="link small"
      onclick={() => {
        board.setLens({ me: false });
        board.setConfig({ filter: { op: 'and', rules: [] } });
      }}>Clear filters</button
    >
  </div>
{/if}
