<script lang="ts">
  // List-scoped custom fields on a task card: Short text, Dropdown, Number, Checkbox.
  // Only mounted when the task's list defines at least one field; saves via the parent's
  // `onsave` (PATCH /items/{id}) and reflects live SSE updates whenever a field is not focused.
  import { saveControl } from '../../lib/control';
  import type { CustomField, CustomFieldValue } from '../../lib/types';

  let {
    itemId,
    fields,
    values,
    readonly = false,
    onsave,
  }: {
    itemId: string;
    fields: CustomField[];
    values: Record<string, CustomFieldValue>;
    readonly?: boolean;
    onsave: (patch: Record<string, CustomFieldValue>) => Promise<boolean>;
  } = $props();

  let focusedId = $state<string | null>(null);
  let textDrafts = $state<Record<string, string>>({});
  let numDrafts = $state<Record<string, string>>({});
  let shownItemId = '';

  $effect(() => {
    const switching = itemId !== shownItemId;
    if (switching) {
      shownItemId = itemId;
      focusedId = null;
    }
    const ids = new Set(fields.map((f) => f.id));
    for (const f of fields) {
      const val = values[f.id];
      if (f.field_type === 'text' && (switching || focusedId !== f.id)) {
        textDrafts[f.id] = typeof val === 'string' ? val : '';
      }
      if (f.field_type === 'number' && (switching || focusedId !== f.id)) {
        numDrafts[f.id] = typeof val === 'number' ? String(val) : '';
      }
    }
    for (const id of Object.keys(textDrafts)) {
      if (!ids.has(id)) delete textDrafts[id];
    }
    for (const id of Object.keys(numDrafts)) {
      if (!ids.has(id)) delete numDrafts[id];
    }
  });

  function strVal(v: CustomFieldValue | undefined): string {
    return typeof v === 'string' ? v : '';
  }

  function numVal(v: CustomFieldValue | undefined): string {
    return typeof v === 'number' ? String(v) : '';
  }

  async function commitText(field: CustomField) {
    if (focusedId === field.id) focusedId = null;
    const raw = textDrafts[field.id] ?? '';
    const next = raw.trim() === '' ? null : raw;
    const cur = values[field.id];
    const prev = typeof cur === 'string' ? cur : null;
    if (next === prev) {
      textDrafts[field.id] = prev ?? '';
      return;
    }
    const ok = await onsave({ [field.id]: next });
    if (!ok) textDrafts[field.id] = prev ?? '';
  }

  async function commitNumber(field: CustomField) {
    if (focusedId === field.id) focusedId = null;
    const raw = (numDrafts[field.id] ?? '').trim();
    const cur = values[field.id];
    const prev = typeof cur === 'number' ? cur : null;
    let next: number | null;
    if (raw === '') {
      next = null;
    } else {
      const parsed = Number(raw);
      if (!Number.isFinite(parsed)) {
        numDrafts[field.id] = prev === null ? '' : String(prev);
        return;
      }
      next = parsed;
    }
    if (next === prev) {
      numDrafts[field.id] = prev === null ? '' : String(prev);
      return;
    }
    const ok = await onsave({ [field.id]: next });
    if (!ok) numDrafts[field.id] = prev === null ? '' : String(prev);
  }
</script>

<section class="cf-section" data-custom-fields aria-label="Custom fields">
  <h2 class="sec-label">Custom fields</h2>
  <div class="cf-grid">
    {#each fields as f (f.id)}
      <div class="cf-cell" data-cf-field={f.id} data-cf-type={f.field_type}>
        {#if f.field_type === 'checkbox'}
          <span class="cf-label">{f.name}</span>
        {:else}
          <label class="cf-label" for="cf-{itemId}-{f.id}">{f.name}</label>
        {/if}
        <div class="cf-ctrl">
          {#if f.field_type === 'text'}
            <input
              id="cf-{itemId}-{f.id}"
              type="text"
              class="cf-input"
              aria-label={f.name}
              placeholder="—"
              maxlength="2000"
              disabled={readonly}
              value={textDrafts[f.id] ?? ''}
              oninput={(e) => (textDrafts[f.id] = e.currentTarget.value)}
              onfocus={() => (focusedId = f.id)}
              onblur={() => void commitText(f)}
              onkeydown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.currentTarget.blur();
                }
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  textDrafts[f.id] = strVal(values[f.id]);
                  e.currentTarget.blur();
                }
              }}
            />
          {:else if f.field_type === 'dropdown'}
            <select
              id="cf-{itemId}-{f.id}"
              class="cf-input"
              aria-label={f.name}
              disabled={readonly}
              value={strVal(values[f.id])}
              onchange={(e) => {
                const el = e.currentTarget;
                const next = el.value || null;
                const saved = () => strVal(values[f.id]);
                void saveControl(el, saved, () => onsave({ [f.id]: next }));
              }}
            >
              <option value="">—</option>
              {#each f.options ?? [] as opt (opt)}
                <option value={opt}>{opt}</option>
              {/each}
            </select>
          {:else if f.field_type === 'number'}
            <input
              id="cf-{itemId}-{f.id}"
              type="number"
              step="any"
              class="cf-input"
              aria-label={f.name}
              placeholder="—"
              disabled={readonly}
              value={numDrafts[f.id] ?? ''}
              oninput={(e) => (numDrafts[f.id] = e.currentTarget.value)}
              onfocus={() => (focusedId = f.id)}
              onblur={() => void commitNumber(f)}
              onkeydown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  e.currentTarget.blur();
                }
                if (e.key === 'Escape') {
                  e.stopPropagation();
                  numDrafts[f.id] = numVal(values[f.id]);
                  e.currentTarget.blur();
                }
              }}
            />
          {:else if f.field_type === 'checkbox'}
            <label class="cf-check">
              <input
                id="cf-{itemId}-{f.id}"
                type="checkbox"
                aria-label={f.name}
                disabled={readonly}
                checked={values[f.id] === true}
                onchange={(e) => {
                  const el = e.currentTarget;
                  const next = el.checked;
                  const saved = () => values[f.id] === true;
                  void saveControl(el, saved, () => onsave({ [f.id]: next }));
                }}
              />
              <span class="cf-check-text">{values[f.id] === true ? 'Yes' : 'No'}</span>
            </label>
          {/if}
        </div>
      </div>
    {/each}
  </div>
</section>

<style>
  .cf-section {
    margin: 0 0 18px;
  }
  .sec-label {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin: 0 0 6px;
    font-size: var(--fs-xs);
    font-weight: 600;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .cf-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    column-gap: 24px;
    row-gap: 4px;
  }
  .cf-cell {
    display: grid;
    grid-template-columns: minmax(90px, 130px) minmax(0, 1fr);
    align-items: center;
    gap: 8px;
    min-height: 36px;
    padding: 4px 0;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 50%, transparent);
  }
  .cf-label {
    color: var(--muted);
    font-size: 13px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .cf-ctrl {
    min-width: 0;
  }
  .cf-input {
    width: 100%;
    border: 1px solid transparent;
    border-radius: 6px;
    background: transparent;
    color: var(--text);
    padding: 4px 7px;
    font: inherit;
    font-size: var(--fs-sub);
  }
  .cf-input:hover:not(:disabled) {
    background: var(--card-hover);
    border-color: var(--line);
  }
  .cf-input:focus {
    outline: none;
    background: var(--panel);
    border-color: var(--accent);
  }
  .cf-input:disabled {
    opacity: 0.7;
    cursor: default;
  }
  .cf-check {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 4px 7px;
    border-radius: 6px;
    font-size: var(--fs-sub);
    cursor: pointer;
  }
  .cf-check:hover {
    background: var(--card-hover);
  }
  .cf-check-text {
    color: var(--text);
  }
  @media (max-width: 1024px) {
    .cf-grid {
      grid-template-columns: 1fr;
    }
  }
</style>
