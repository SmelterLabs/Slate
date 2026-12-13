<script lang="ts">
  // Compact single-row view action strip: Layout dropdown, Filter (with active count badge),
  // Options (opening the unified drawer/sheet, with modified-settings badge), and a
  // permission-gated "+ Task" trigger; active filter chips remain visible beneath the strip.
  import { describeRule } from '../lib/filterfields';
  import { board } from '../lib/store.svelte';
  import {
    defaultConfig,
    isActiveFilter,
    isGroup,
    ruleCount,
    type FilterRule,
    type Layout,
  } from '../lib/views';
  import Dropdown from './Dropdown.svelte';
  import FilterBuilder from './FilterBuilder.svelte';
  import Icon from './Icon.svelte';
  import ViewOptionsDrawer from './ViewOptionsDrawer.svelte';

  let { canAdd = false, onadd }: { canAdd?: boolean; onadd?: () => void } = $props();

  const LAYOUT_LABELS: Record<Layout, string> = {
    board: 'Board',
    list: 'List',
    table: 'Table',
  };

  const config = $derived(board.active.config);
  const scope = $derived(board.selection);
  const rules = $derived(ruleCount(config.filter));
  const filterCount = $derived(rules + (board.q.trim() ? 1 : 0));
  // Keep original indices so removing a visible chip never removes a hidden draft.
  const activeRules = $derived(
    config.filter.rules.map((rule, i) => ({ rule, i })).filter(({ rule }) => isActiveFilter(rule)),
  );
  let layoutOpen = $state(false);
  let filterOpen = $state(false);
  let optionsOpen = $state(false);

  const isMeRule = (r: FilterRule | (typeof config.filter.rules)[number]) =>
    !isGroup(r) && r.field === 'assignee' && r.cmp === 'is' && JSON.stringify(r.value) === '["me"]';
  const meOn = $derived(config.filter.rules.some(isMeRule));

  const modifiedCount = $derived.by(() => {
    const def = defaultConfig(scope);
    let n = 0;
    if (config.group_by !== def.group_by) n++;
    if (JSON.stringify(config.sort) !== JSON.stringify(def.sort)) n++;
    if (meOn) n++;
    if (config.show_subtasks !== def.show_subtasks) n++;
    if (config.show_closed !== def.show_closed) n++;
    if (
      config.collapse_empty !== def.collapse_empty ||
      config.hide_empty_groups !== def.hide_empty_groups ||
      (config.group_by === 'due' && config.due_window_days !== def.due_window_days)
    ) {
      n++;
    }
    if (
      config.density !== def.density ||
      config.title_lines !== def.title_lines ||
      JSON.stringify(config.card_fields) !== JSON.stringify(def.card_fields)
    ) {
      n++;
    }
    if (scope.kind === 'list' && board.alsoShowFor(scope.id).sections.length > 0) n++;
    return n;
  });
</script>

<div class="toolbar cu-bar" role="toolbar" aria-label="View options">
  <Dropdown title="Layout" cls="chip-btn layout-btn" bind:open={layoutOpen}>
    {#snippet label()}<span>{LAYOUT_LABELS[config.layout]}</span><Icon name="down" size={14} />{/snippet}
    <div class="menu" role="menu" aria-label="Layout options">
      {#each ['board', 'list', 'table'] as layout (layout)}
        {@const l = layout as Layout}
        <button
          type="button"
          role="menuitemradio"
          aria-checked={config.layout === l}
          class:on={config.layout === l}
          onclick={() => {
            layoutOpen = false;
            board.setConfig({ layout: l });
          }}>{LAYOUT_LABELS[l]}{#if config.layout === l}<Icon name="check" />{/if}</button
        >
      {/each}
    </div>
  </Dropdown>

  <Dropdown
    float
    title="Filter"
    id="filter-btn"
    bind:open={filterOpen}
    cls="chip-btn {filterCount ? 'active' : ''}"
    align="left"
  >
    {#snippet label()}<Icon name="filter" /> <span>Filter</span>{#if filterCount}<span class="pill">{filterCount}</span>{/if}{/snippet}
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

  <button
    type="button"
    id="options-btn"
    class="chip-btn"
    class:active={modifiedCount > 0}
    aria-expanded={optionsOpen}
    aria-haspopup="dialog"
    title="View options"
    onclick={() => (optionsOpen = !optionsOpen)}
  >
    <Icon name="sliders" /> <span>Options</span>{#if modifiedCount}<span class="pill">{modifiedCount}</span>{/if}
  </button>

  {#if canAdd}
    <button
      type="button"
      id="add-task-btn"
      class="primary add-task"
      title="New task (c)"
      onclick={() => onadd?.()}><Icon name="plus" /> <span>Task</span></button
    >
  {/if}
</div>

<ViewOptionsDrawer open={optionsOpen} onclose={() => (optionsOpen = false)} />

{#if rules}
  <div class="chips" aria-label="Active filters">
    {#each activeRules as { rule, i }, visibleIndex (i)}
      <span class="chip filter-chip">
        <button type="button" class="plain" onclick={() => (filterOpen = true)}>{describeRule(rule, board.ctx)}</button>
        <button
          type="button"
          class="x"
          aria-label="Remove filter"
          onclick={() => board.setConfig({ filter: { ...config.filter, rules: config.filter.rules.filter((_, j) => j !== i) } })}
          ><Icon name="x" size={11} /></button
        >
      </span>
      {#if visibleIndex < activeRules.length - 1}<span class="muted small">{config.filter.op}</span>{/if}
    {/each}
    <button type="button" class="link small" onclick={() => board.setConfig({ filter: { op: 'and', rules: [] } })}>Clear filters</button>
  </div>
{/if}
