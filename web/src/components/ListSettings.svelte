<script lang="ts">
  // List settings: rename, and the statuses editor (add, rename, recolour, reorder, kind,
  // default). Saving is one PUT /lists/{id}/statuses; if removed statuses still hold items, it
  // asks where they go first (the PUT's `fallback`). Opened by `board.openListSettings(id)`.
  import { untrack } from 'svelte';
  import { board } from '../lib/store.svelte';
  import Icon from './Icon.svelte';
  import {
    CUSTOM_FIELD_TYPES,
    SWATCHES,
    customFieldProblem,
    customFieldTypeLabel,
    draftProblem,
    draftWarning,
    strandedCount,
    type StatusDraft,
  } from '../lib/structure';
  import type { Assignee, CustomField, CustomFieldType, List, StatusKind } from '../lib/types';
  import { trapFocus } from '../lib/focustrap';
  import AssigneePicker from './AssigneePicker.svelte';
  import TagEditor from './TagEditor.svelte';

  let { list }: { list: List } = $props();

  const KINDS: { kind: StatusKind; label: string }[] = [
    { kind: 'open', label: 'Open' },
    { kind: 'active', label: 'Active' },
    { kind: 'done', label: 'Done' },
    { kind: 'cancelled', label: 'Cancelled' },
  ];

  function fromList(l: List): StatusDraft[] {
    return [...l.statuses]
      .sort((a, b) => (a.position ?? 0) - (b.position ?? 0))
      .map((s) => ({ id: s.id, name: s.name, kind: s.kind, color: s.color }));
  }

  // Snapshot of the list when the panel opened; a live change elsewhere does not clobber edits.
  const original = untrack(() => fromList(list));
  let name = $state(untrack(() => list.name));
  let rows = $state<StatusDraft[]>(structuredClone(original));
  let defaultIndex = $state(
    Math.max(0, untrack(() => original.findIndex((s) => s.id === list.default_status_id))),
  );
  let swatchFor = $state<number | null>(null);
  let fallback = $state('');
  let saving = $state(false);
  // The list's own settings: what belongs here, who owns a new card, its tags, whether it counts.
  let savedSettings = $state(untrack(() => ({
    note_md: list.note_md?.trim() ? list.note_md : null,
    default_assignee_id: list.default_assignee_id ?? null,
    default_tags: [...(list.default_tags ?? [])],
    reference: list.reference ?? false,
  })));
  let note = $state(untrack(() => savedSettings.note_md ?? ''));
  let defaultOwnerId = $state(untrack(() => savedSettings.default_assignee_id));
  let defaultTags = $state(untrack(() => [...savedSettings.default_tags]));
  let reference = $state(untrack(() => savedSettings.reference));
  const owner = $derived<Assignee[]>(
    defaultOwnerId && board.accounts[defaultOwnerId] ? [board.accounts[defaultOwnerId]] : [],
  );
  function pickOwner(handles: string[]) {
    // One default owner: the last account picked in the (multi) account picker wins.
    defaultOwnerId = handles.length
      ? (board.pickable.find((a) => a.handle === handles[handles.length - 1])?.id ?? defaultOwnerId)
      : null;
  }
  const settingsChanges = $derived.by(() => {
    const changes: Partial<typeof savedSettings> = {};
    const noteMd = note.trim() ? note : null;
    if (noteMd !== savedSettings.note_md) changes.note_md = noteMd;
    if (defaultOwnerId !== savedSettings.default_assignee_id) changes.default_assignee_id = defaultOwnerId;
    if (JSON.stringify(defaultTags) !== JSON.stringify(savedSettings.default_tags)) {
      changes.default_tags = [...defaultTags];
    }
    if (list.kind !== 'drawer' && reference !== savedSettings.reference) changes.reference = reference;
    return changes;
  });
  const settingsChanged = $derived(Object.keys(settingsChanges).length > 0);

  const problem = $derived(draftProblem(rows));
  const warning = $derived(draftWarning(rows));
  const stranded = $derived(
    strandedCount(
      Object.values(board.items),
      list.id,
      original.map((s) => s.id!),
      rows,
    ),
  );
  const changed = $derived(
    name.trim() !== list.name ||
      settingsChanged ||
      JSON.stringify(rows) !== JSON.stringify(original) ||
      original[defaultIndex]?.id !== list.default_status_id,
  );

  function add() {
    rows.push({ name: '', kind: 'open', color: null });
  }

  function remove(i: number) {
    rows.splice(i, 1);
    if (defaultIndex >= rows.length) defaultIndex = rows.length - 1;
    else if (i < defaultIndex) defaultIndex -= 1;
  }

  function move(i: number, dir: -1 | 1) {
    const j = i + dir;
    if (j < 0 || j >= rows.length) return;
    [rows[i], rows[j]] = [rows[j], rows[i]];
    if (defaultIndex === i) defaultIndex = j;
    else if (defaultIndex === j) defaultIndex = i;
  }

  async function save() {
    if (problem || (stranded && !fallback)) return;
    saving = true;
    if (settingsChanged) {
      const changes = settingsChanges;
      if (!(await board.updateListSettings(list.id, changes))) {
        saving = false;
        return;
      }
      savedSettings = { ...savedSettings, ...changes };
    }
    let ok = true;
    if (name.trim() && name.trim() !== list.name) await board.renameList(list.id, name.trim());
    if (
      JSON.stringify(rows) !== JSON.stringify(original) ||
      original[defaultIndex]?.id !== list.default_status_id
    ) {
      ok = await board.saveStatuses(
        list.id,
        rows,
        stranded ? fallback : null,
        rows[defaultIndex]?.name ?? null,
      );
    }
    saving = false;
    if (ok) board.closeListSettings();
  }

  function kindColor(kind: StatusKind) {
    return `var(--kind-${kind})`;
  }

  // --- custom fields ---------------------------------------------------------------------
  const customFields = $derived(
    [...(list.custom_fields ?? [])].sort((a, b) => a.position - b.position),
  );
  let cfBusy = $state(false);
  let nameDrafts = $state<Record<string, string>>({});
  let focusedFieldId = $state<string | null>(null);
  let rowErrors = $state<Record<string, string>>({});
  let optionsFor = $state<string | null>(null);
  let editOptions = $state<string[]>([]);
  let confirmDeleteId = $state<string | null>(null);
  let addingField = $state(false);
  let newName = $state('');
  let newType = $state<CustomFieldType>('text');
  let newOptions = $state<string[]>(['']);
  let newTouched = $state(false);

  $effect(() => {
    const ids = new Set(customFields.map((f) => f.id));
    for (const f of customFields) {
      if (focusedFieldId !== f.id && !(f.id in rowErrors)) {
        nameDrafts[f.id] = f.name;
      }
    }
    for (const id of Object.keys(nameDrafts)) {
      if (!ids.has(id)) delete nameDrafts[id];
    }
    for (const id of Object.keys(rowErrors)) {
      if (!ids.has(id)) delete rowErrors[id];
    }
    if (optionsFor && !ids.has(optionsFor)) optionsFor = null;
    if (confirmDeleteId && !ids.has(confirmDeleteId)) confirmDeleteId = null;
  });

  const newFieldProblem = $derived(
    customFieldProblem(newName, newType, newOptions, customFields),
  );

  const activeOptionsField = $derived(
    optionsFor ? customFields.find((f) => f.id === optionsFor) ?? null : null,
  );
  const editOptionsProblem = $derived(
    activeOptionsField
      ? customFieldProblem(
          nameDrafts[activeOptionsField.id] ?? activeOptionsField.name,
          'dropdown',
          editOptions,
          customFields,
          activeOptionsField.id,
        )
      : null,
  );
  const editOptionsChanged = $derived(
    !!activeOptionsField &&
      JSON.stringify(editOptions.map((o) => o.trim())) !==
        JSON.stringify(activeOptionsField.options ?? []),
  );
  const editOptionsRemoved = $derived.by(() => {
    if (!activeOptionsField) return false;
    const next = new Set(editOptions.map((o) => o.trim()));
    return (activeOptionsField.options ?? []).some((o) => !next.has(o));
  });

  function openNewField() {
    addingField = true;
    newName = '';
    newType = 'text';
    newOptions = [''];
    newTouched = false;
  }

  function cancelNewField() {
    addingField = false;
    newName = '';
    newType = 'text';
    newOptions = [''];
    newTouched = false;
  }

  function onNewTypeChange(next: CustomFieldType) {
    newType = next;
    if (next === 'dropdown' && !newOptions.length) newOptions = [''];
  }

  function moveOption(arr: string[], i: number, dir: -1 | 1) {
    const j = i + dir;
    if (j < 0 || j >= arr.length) return;
    [arr[i], arr[j]] = [arr[j], arr[i]];
  }

  async function createField() {
    newTouched = true;
    if (newFieldProblem || cfBusy) return;
    cfBusy = true;
    const created = await board.createCustomField(list.id, {
      name: newName.trim(),
      field_type: newType,
      ...(newType === 'dropdown' ? { options: newOptions.map((o) => o.trim()) } : {}),
    });
    cfBusy = false;
    if (created) cancelNewField();
  }

  async function commitFieldName(field: CustomField) {
    if (focusedFieldId === field.id) focusedFieldId = null;
    const draft = (nameDrafts[field.id] ?? field.name).trim();
    if (draft === field.name) {
      delete rowErrors[field.id];
      nameDrafts[field.id] = field.name;
      return;
    }
    const err = customFieldProblem(
      draft,
      field.field_type,
      field.options ?? [],
      customFields,
      field.id,
    );
    if (err) {
      rowErrors[field.id] = err;
      return;
    }
    delete rowErrors[field.id];
    cfBusy = true;
    const updated = await board.updateCustomField(list.id, field.id, { name: draft });
    cfBusy = false;
    if (!updated) nameDrafts[field.id] = field.name;
  }

  async function moveField(i: number, dir: -1 | 1) {
    const j = i + dir;
    if (j < 0 || j >= customFields.length || cfBusy) return;
    const ids = customFields.map((f) => f.id);
    [ids[i], ids[j]] = [ids[j], ids[i]];
    cfBusy = true;
    await board.reorderCustomFields(list.id, ids);
    cfBusy = false;
  }

  function toggleOptions(field: CustomField) {
    if (optionsFor === field.id) {
      optionsFor = null;
      return;
    }
    confirmDeleteId = null;
    optionsFor = field.id;
    editOptions = [...(field.options ?? [''])];
  }

  async function saveOptions(field: CustomField) {
    if (editOptionsProblem || !editOptionsChanged || cfBusy) return;
    cfBusy = true;
    const updated = await board.updateCustomField(list.id, field.id, {
      options: editOptions.map((o) => o.trim()),
    });
    cfBusy = false;
    if (updated) optionsFor = null;
  }

  async function confirmDelete(fieldId: string) {
    if (cfBusy) return;
    cfBusy = true;
    const ok = await board.deleteCustomField(list.id, fieldId);
    cfBusy = false;
    if (ok) {
      confirmDeleteId = null;
      if (optionsFor === fieldId) optionsFor = null;
    }
  }
</script>

{#snippet optionEditor(opts: string[], scope: string)}
  <ol class="cf-option-rows" data-cf-options={scope}>
    {#each opts as _, j (j)}
      <li class="cf-option-row">
        <span class="updown">
          <button
            type="button"
            aria-label="Move option {j + 1} up"
            disabled={j === 0 || cfBusy}
            onclick={() => moveOption(opts, j, -1)}>▲</button
          >
          <button
            type="button"
            aria-label="Move option {j + 1} down"
            disabled={j === opts.length - 1 || cfBusy}
            onclick={() => moveOption(opts, j, 1)}>▼</button
          >
        </span>
        <input
          aria-label="Option {j + 1}"
          placeholder="Option label"
          maxlength="100"
          bind:value={opts[j]}
        />
        <button
          type="button"
          class="x"
          aria-label="Remove option {j + 1}"
          disabled={opts.length <= 1 || cfBusy}
          onclick={() => opts.splice(j, 1)}>✕</button
        >
      </li>
    {/each}
  </ol>
  <div class="inline">
    <button type="button" class="link plain" disabled={cfBusy} onclick={() => opts.push('')}>
      + Add option
    </button>
  </div>
{/snippet}

<button class="drawer-scrim" aria-label="Close" tabindex="-1" onclick={() => board.closeListSettings()}
></button>
<div class="settings" role="dialog" aria-label="List settings" aria-modal="true" use:trapFocus={{ onescape: () => board.closeListSettings() }}>
  <div class="drawer-top">
    <h2>List settings</h2>
    <button class="icon" aria-label="Close" onclick={() => board.closeListSettings()}>✕</button>
  </div>

  <label class="field">
    <span class="muted small">Name</span>
    <input aria-label="List name" bind:value={name} />
  </label>

  <label class="field">
    <span class="muted small">What belongs here</span>
    <textarea
      aria-label="What belongs here"
      bind:value={note}
      rows="4"
      maxlength="2000"
      placeholder="What belongs in this list, and how a card here is finished"
    ></textarea>
  </label>

  <div class="field">
    <span class="muted small">Default owner</span>
    <AssigneePicker assignees={owner} onchange={pickOwner} />
  </div>

  <div class="field">
    <span class="muted small">Default tags</span>
    <TagEditor tags={defaultTags} maxTags={5} onchange={(t) => { defaultTags = t; }} />
  </div>

  {#if list.kind !== 'drawer'}
    <label class="field ref-check">
      <input type="checkbox" aria-label="Reference list: not counted as work" bind:checked={reference} />
      <span>Reference list: not counted as work</span>
    </label>
  {/if}

  <div class="field" role="radiogroup" aria-label="Kind">
    <span class="muted small">Kind</span>
    <div class="seg kind-row" style:justify-self="start">
      <button role="radio" aria-checked={(list.kind ?? 'tasks') === 'tasks'} class:on={(list.kind ?? 'tasks') === 'tasks'} onclick={() => void board.setListKind(list.id, 'tasks')}><Icon name="list" size={13} /> List of tasks</button>
      <button role="radio" aria-checked={list.kind === 'drawer'} class:on={list.kind === 'drawer'} onclick={() => void board.setListKind(list.id, 'drawer')}><Icon name="folder" size={13} /> Drawer of documents</button>
    </div>
    <span class="muted small">A list becomes a drawer only while it holds no tasks; a drawer's documents stay where they are either way.</span>
  </div>

  {#if list.kind !== 'drawer'}
  <div class="field">
    <span class="muted small">Statuses: the board's columns, left to right</span>
    <ol class="status-rows">
      {#each rows as row, i (row)}
        <li class="status-row" data-status-row={i}>
          <span class="updown">
            <button aria-label="Move {row.name || 'status'} up" disabled={i === 0} onclick={() => move(i, -1)}
              >▲</button
            >
            <button
              aria-label="Move {row.name || 'status'} down"
              disabled={i === rows.length - 1}
              onclick={() => move(i, 1)}>▼</button
            >
          </span>
          <button
            class="swatch"
            aria-label="Colour of {row.name || 'status'}"
            style:background={row.color ?? kindColor(row.kind)}
            onclick={() => (swatchFor = swatchFor === i ? null : i)}
          ></button>
          <input class="status-name" aria-label="Status name" placeholder="Name" bind:value={row.name} />
          <select aria-label="Kind of {row.name || 'status'}" bind:value={row.kind}>
            {#each KINDS as k (k.kind)}<option value={k.kind}>{k.label}</option>{/each}
          </select>
          <label class="default" title="New items start here">
            <input
              type="radio"
              name="default-status"
              aria-label="Default status {row.name}"
              checked={defaultIndex === i}
              onchange={() => (defaultIndex = i)}
            />
            <span class="small muted">default</span>
          </label>
          <button
            class="x"
            aria-label="Remove {row.name || 'status'}"
            disabled={rows.length === 1}
            onclick={() => remove(i)}>✕</button
          >
          {#if swatchFor === i}
            <span class="swatches">
              <button
                class="swatch auto"
                aria-label="Kind colour"
                style:background={kindColor(row.kind)}
                onclick={() => {
                  row.color = null;
                  swatchFor = null;
                }}>A</button
              >
              {#each SWATCHES as c (c)}
                <button
                  class="swatch"
                  class:on={row.color === c}
                  aria-label="Colour {c}"
                  style:background={c}
                  onclick={() => {
                    row.color = c;
                    swatchFor = null;
                  }}
                ></button>
              {/each}
            </span>
          {/if}
        </li>
      {/each}
    </ol>
    <div class="inline">
      <button class="link plain" onclick={add}>+ Add status</button>
    </div>
    <p class="muted small">
      Kinds tell Slate what a column means: Open (not started), Active (in progress), Done
      (complete; stamps the completion time) and Cancelled.
    </p>
  </div>

  <div class="field" data-custom-fields-editor>
    <span class="muted small">Custom fields: extra fields on cards in this list</span>
    {#if customFields.length}
      <ol class="status-rows cf-rows">
        {#each customFields as cf, i (cf.id)}
          <li class="status-row cf-row" data-cf-row={cf.id}>
            <span class="updown">
              <button
                type="button"
                aria-label="Move {cf.name} up"
                disabled={i === 0 || cfBusy}
                onclick={() => void moveField(i, -1)}>▲</button
              >
              <button
                type="button"
                aria-label="Move {cf.name} down"
                disabled={i === customFields.length - 1 || cfBusy}
                onclick={() => void moveField(i, 1)}>▼</button
              >
            </span>
            <input
              class="status-name"
              aria-label="Custom field name for {cf.name}"
              maxlength="100"
              value={nameDrafts[cf.id] ?? cf.name}
              oninput={(e) => {
                nameDrafts[cf.id] = e.currentTarget.value;
                if (cf.id in rowErrors) delete rowErrors[cf.id];
              }}
              onfocus={() => (focusedFieldId = cf.id)}
              onblur={() => void commitFieldName(cf)}
              onkeydown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.currentTarget.blur();
                }
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  nameDrafts[cf.id] = cf.name;
                  delete rowErrors[cf.id];
                  e.currentTarget.blur();
                }
              }}
            />
            <span class="cf-type-badge">{customFieldTypeLabel(cf.field_type)}</span>
            {#if cf.field_type === 'dropdown'}
              <button
                type="button"
                class="cf-opts-btn"
                aria-expanded={optionsFor === cf.id}
                data-cf-options-toggle={cf.id}
                onclick={() => toggleOptions(cf)}
              >
                {cf.options?.length ?? 0} {(cf.options?.length ?? 0) === 1 ? 'option' : 'options'}
              </button>
            {/if}
            <button
              type="button"
              class="x"
              aria-label="Delete {cf.name}"
              disabled={cfBusy}
              onclick={() => {
                optionsFor = null;
                confirmDeleteId = confirmDeleteId === cf.id ? null : cf.id;
              }}>✕</button
            >
            {#if rowErrors[cf.id]}
              <p class="error small cf-row-note">{rowErrors[cf.id]}</p>
            {/if}
            {#if optionsFor === cf.id}
              <div class="cf-subpanel" data-cf-options-panel={cf.id}>
                {@render optionEditor(editOptions, cf.id)}
                {#if editOptionsRemoved}
                  <p class="muted small">
                    Removing an option clears that choice from cards that used it.
                  </p>
                {/if}
                {#if editOptionsProblem}
                  <p class="error small">{editOptionsProblem}</p>
                {/if}
                <div class="inline">
                  <button
                    type="button"
                    class="primary"
                    disabled={!editOptionsChanged || !!editOptionsProblem || cfBusy}
                    onclick={() => void saveOptions(cf)}>Save options</button
                  >
                  <button type="button" class="link" onclick={() => (optionsFor = null)}>Cancel</button>
                </div>
              </div>
            {/if}
            {#if confirmDeleteId === cf.id}
              <div class="cf-subpanel cf-confirm" role="alertdialog" aria-label="Confirm delete {cf.name}" data-cf-confirm={cf.id}>
                <span class="small">Delete “{cf.name}” and its values on all cards in this list?</span>
                <div class="inline">
                  <button
                    type="button"
                    class="danger"
                    disabled={cfBusy}
                    onclick={() => void confirmDelete(cf.id)}>Delete field</button
                  >
                  <button type="button" class="link" onclick={() => (confirmDeleteId = null)}>Cancel</button>
                </div>
              </div>
            {/if}
          </li>
        {/each}
      </ol>
    {:else if !addingField}
      <p class="muted small">No custom fields yet.</p>
    {/if}

    {#if addingField}
      <div class="cf-subpanel cf-create" data-cf-create>
        <div class="status-row">
          <input
            class="status-name"
            aria-label="New field name"
            placeholder="Field name"
            maxlength="100"
            bind:value={newName}
            oninput={() => (newTouched = true)}
            onkeydown={(e) => {
              if (e.key === 'Enter' && newType !== 'dropdown') {
                e.preventDefault();
                void createField();
              }
              if (e.key === 'Escape') {
                e.stopPropagation();
                cancelNewField();
              }
            }}
          />
          <select
            aria-label="New field type"
            value={newType}
            onchange={(e) => onNewTypeChange(e.currentTarget.value as CustomFieldType)}
          >
            {#each CUSTOM_FIELD_TYPES as t (t.type)}
              <option value={t.type}>{t.label}</option>
            {/each}
          </select>
        </div>
        {#if newType === 'dropdown'}
          <span class="muted small">Dropdown options</span>
          {@render optionEditor(newOptions, 'new')}
        {/if}
        {#if newTouched && newFieldProblem}
          <p class="error small">{newFieldProblem}</p>
        {/if}
        <div class="inline">
          <button
            type="button"
            class="primary"
            disabled={!!newFieldProblem || cfBusy}
            onclick={() => void createField()}>Add field</button
          >
          <button type="button" class="link" onclick={cancelNewField}>Cancel</button>
        </div>
      </div>
    {:else}
      <div class="inline">
        <button type="button" class="link plain" onclick={openNewField}>+ Add custom field</button>
      </div>
    {/if}
  </div>
  {/if}

  {#if stranded}
    <label class="field stranded">
      <span
        >{board.partial ? 'Some items are' : stranded === 1 ? '1 item is' : `${stranded} items are`} on a status you removed. Move {stranded === 1 &&
        !board.partial
          ? 'it'
          : 'them'} to:</span
      >
      <select aria-label="Move items to" bind:value={fallback}>
        <option value="" disabled>Pick a status</option>
        {#each rows.filter((r) => r.name.trim()) as r (r)}<option value={r.name.trim()}>{r.name}</option
          >{/each}
      </select>
    </label>
  {/if}
  {#if problem}<p class="error small">{problem}</p>{:else if warning}<p class="muted small">
      {warning}
    </p>{/if}

  <div class="inline">
    <button
      class="primary"
      disabled={!changed || !!problem || (stranded > 0 && !fallback) || saving}
      onclick={save}>{saving ? 'Saving…' : 'Save'}</button
    >
    <button class="link" onclick={() => board.closeListSettings()}>Cancel</button>
  </div>
</div>
