<script lang="ts">
  // Basic CSV import dialog with preview, validation errors, and commit.
  import { post } from '../lib/api';
  import { board } from '../lib/store.svelte';
  import type { CsvImportResult, CsvPreview } from '../lib/types';

  let { listId, listName, onclose }: { listId: string; listName: string; onclose: () => void } = $props();

  let csvText = $state('title,description,status,due_date,priority,tags,assignee\n');
  let skipInvalid = $state(false);
  let preview = $state<CsvPreview | null>(null);
  let busy = $state(false);
  let error = $state('');

  async function onFile(e: Event) {
    const file = (e.currentTarget as HTMLInputElement).files?.[0];
    if (!file) return;
    csvText = await file.text();
    preview = null;
    error = '';
  }

  async function runPreview() {
    if (busy || !csvText.trim()) return;
    busy = true;
    error = '';
    try {
      preview = await post<CsvPreview>(`/lists/${listId}/import/csv/preview`, {
        csv: csvText,
        skip_invalid: skipInvalid,
      });
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
      preview = null;
    } finally {
      busy = false;
    }
  }

  async function runImport() {
    if (busy || !csvText.trim()) return;
    busy = true;
    error = '';
    try {
      const res = await post<CsvImportResult>(`/lists/${listId}/import/csv`, {
        csv: csvText,
        skip_invalid: skipInvalid,
      });
      board.flash(`Imported ${res.created} task${res.created === 1 ? '' : 's'} into ${listName}`);
      onclose();
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }
</script>

<div class="csv-backdrop" role="presentation" onclick={(e) => e.target === e.currentTarget && onclose()}>
  <div class="csv-dialog" role="dialog" aria-modal="true" aria-label="Import CSV" data-testid="csv-import-modal">
    <header class="csv-head">
      <h2>Import CSV into {listName}</h2>
      <button type="button" class="icon" aria-label="Close" onclick={onclose}>×</button>
    </header>

    <p class="muted small">
      Columns: <code>title</code> (required), <code>description</code>, <code>status</code>,
      <code>due_date</code>, <code>priority</code>, <code>tags</code>, <code>assignee</code>.
      Up to 500 rows / 1 MB.
    </p>

    <div class="csv-file-row">
      <input type="file" accept=".csv,text/csv" aria-label="Choose CSV file" onchange={onFile} />
    </div>

    <textarea
      aria-label="CSV content"
      rows="7"
      spellcheck="false"
      bind:value={csvText}
      oninput={() => (preview = null)}
    ></textarea>

    <label class="csv-check">
      <input type="checkbox" bind:checked={skipInvalid} />
      <span>Skip invalid rows and import valid ones</span>
    </label>

    {#if error}<p role="alert" class="error">{error}</p>{/if}

    {#if preview}
      <div class="csv-preview" role="status">
        <p class="small">
          <strong>{preview.valid_rows}</strong> of <strong>{preview.total_rows}</strong> row(s) valid.
          {#if preview.errors.length}
            <span class="danger">{preview.errors.length} validation error(s).</span>
          {/if}
        </p>
        {#if preview.errors.length}
          <ul class="csv-errors small">
            {#each preview.errors.slice(0, 6) as err (`${err.row}-${err.field}`)}
              <li>Row {err.row} ({err.field}): {err.message}</li>
            {/each}
          </ul>
        {/if}
        {#if preview.sample.length}
          <div class="csv-table-wrap">
            <table class="csv-table">
              <thead>
                <tr>
                  <th>Title</th>
                  <th>Status</th>
                  <th>Due</th>
                  <th>Priority</th>
                  <th>Tags</th>
                </tr>
              </thead>
              <tbody>
                {#each preview.sample as row (row.row)}
                  <tr>
                    <td>{String(row.title ?? '')}</td>
                    <td>{String(row.status ?? '—')}</td>
                    <td>{String(row.due_date ?? '—')}</td>
                    <td>{String(row.priority ?? '—')}</td>
                    <td>{Array.isArray(row.tags) ? row.tags.join(', ') : ''}</td>
                  </tr>
                {/each}
              </tbody>
            </table>
          </div>
        {/if}
      </div>
    {/if}

    <footer class="csv-actions">
      <button type="button" class="secondary" disabled={busy || !csvText.trim()} onclick={runPreview}>
        {busy ? 'Checking…' : 'Preview'}
      </button>
      <button
        type="button"
        class="primary"
        disabled={busy || !csvText.trim() || (!!preview && preview.valid_rows === 0)}
        onclick={runImport}
      >
        {busy ? 'Importing…' : preview ? `Import ${preview.valid_rows} task(s)` : 'Import CSV'}
      </button>
      <button type="button" class="link" onclick={onclose}>Cancel</button>
    </footer>
  </div>
</div>

<style>
  .csv-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.45);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 60;
    padding: 16px;
  }
  .csv-dialog {
    background: var(--raised);
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 10px;
    width: min(640px, 100%);
    max-height: 88vh;
    overflow: auto;
    padding: 18px 20px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .csv-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  .csv-head h2 {
    margin: 0;
    font-size: 16px;
  }
  textarea {
    width: 100%;
    box-sizing: border-box;
    font-family: var(--mono, monospace);
    font-size: 12px;
  }
  .csv-check {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 13px;
  }
  .csv-preview {
    border: 1px solid var(--line);
    border-radius: 6px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .csv-errors {
    margin: 0;
    padding-left: 18px;
    color: var(--danger-ink);
  }
  .csv-table-wrap {
    overflow-x: auto;
  }
  .csv-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 12px;
  }
  .csv-table th,
  .csv-table td {
    text-align: left;
    padding: 4px 8px;
    border-bottom: 1px solid var(--line);
  }
  .csv-actions {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .danger {
    color: var(--danger-ink);
  }
</style>
