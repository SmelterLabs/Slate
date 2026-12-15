<script lang="ts">
  // Upper-right banner Update button + shared pre-update confirmation dialog (owners and admins
  // only). Appears quietly only when a newer build is ready on the chosen channel or while an
  // update is running.
  import { copyText } from '../lib/clipboard';
  import { trapFocus } from '../lib/focustrap';
  import { board } from '../lib/store.svelte';
  import { stageLabel, updates } from '../lib/updates.svelte';
  import Icon from './Icon.svelte';

  let { mode = 'desktop' }: { mode?: 'desktop' | 'mobile' } = $props();
  let copied = $state(false);

  const visible = $derived(
    board.canManage && Boolean(updates.status?.available || updates.isRunning),
  );
  const label = $derived.by(() => {
    if (updates.isRunning) return 'Updating…';
    const s = updates.status;
    if (!s) return 'Update available';
    if (s.channel === 'main' && typeof s.commits_behind === 'number' && s.commits_behind > 0) {
      return `Update · ${s.commits_behind} behind`;
    }
    return s.latest_version ? `Update ${s.latest_version}` : 'Update available';
  });

  const targetSummary = $derived.by(() => {
    const s = updates.status;
    if (!s) return '';
    if (s.channel === 'main') {
      const delta =
        typeof s.commits_behind === 'number' && s.commits_behind > 0
          ? ` (${s.commits_behind} commit${s.commits_behind === 1 ? '' : 's'} behind main)`
          : '';
      return `main · ${s.latest_version ?? 'latest'}${delta}`;
    }
    return s.latest_version ?? 'latest release';
  });

  async function copyCommand() {
    const cmd = updates.status?.manual_command;
    if (!cmd) return;
    if (await copyText(cmd)) {
      copied = true;
      setTimeout(() => (copied = false), 2000);
    } else {
      board.flash('Could not copy command.');
    }
  }
</script>

{#if visible}
  <div class="upd-wrap" class:upd-mobile={mode === 'mobile'}>
    <button
      type="button"
      class={mode === 'mobile' ? 'icon upd-trigger-icon' : 'upd-pill'}
      class:running={updates.isRunning}
      title={updates.status
        ? `Slate ${updates.status.display_version} → ${targetSummary}`
        : label}
      aria-label={label}
      onclick={() => void updates.openDialog()}
    >
      <Icon name={updates.isRunning ? 'refresh' : 'download'} size={mode === 'mobile' ? 18 : 14} />
      {#if mode === 'desktop'}<span>{label}</span>{/if}
    </button>
  </div>
{/if}

{#if mode === 'desktop' && updates.dialogOpen && board.canManage}
  {@const s = updates.status}
  <div
    class="upd-modal-backdrop"
    role="presentation"
    onclick={(e) => {
      if (e.target === e.currentTarget) updates.closeDialog();
    }}
  >
    <div
      class="upd-modal"
      data-surface="modal"
      role="dialog"
      aria-modal="true"
      aria-label="Update Slate"
      use:trapFocus={{ onescape: () => updates.closeDialog() }}
    >
      <div class="upd-head">
        <div>
          <h3>{updates.isRunning ? 'Updating Slate' : 'Update Slate'}</h3>
          {#if s}
            <div class="muted small">
              <strong>Slate {s.display_version}</strong>
              {#if s.available}
                <span> → <strong>{targetSummary}</strong></span>
              {/if}
            </div>
          {/if}
        </div>
        <button
          type="button"
          class="icon"
          aria-label="Close"
          onclick={() => updates.closeDialog()}
        >
          <Icon name="x" size={16} />
        </button>
      </div>

      {#if updates.checking && !updates.isRunning}
        <p class="muted small">Refreshing against GitHub…</p>
      {/if}

      {#if s}
        <ul class="upd-checklist">
          <li>
            <strong>What happens next:</strong>
            {#if s.updater_configured}
              Slate backs up the SQLite database, pulls and rebuilds the container, restarts Slate, and reloads this tab.
            {:else}
              Run the command below on your Slate host to pull the new image and restart the container.
            {/if}
          </li>
          <li>
            <strong>Connected services:</strong>
            The Slate server restarts (~15–45 s). Connected agent runners stay running and reconnect automatically.
          </li>
          <li class:upd-warn={s.active_runs > 0}>
            <strong>Active work:</strong>
            {#if s.active_runs > 0}
              {s.active_runs} active agent run{s.active_runs === 1 ? '' : 's'} in progress — active leases will pause briefly while Slate restarts.
            {:else}
              No active agent runs right now — safe to update.
            {/if}
          </li>
        </ul>

        {#if s.notes_md}
          <pre class="upd-notes">{s.notes_md}</pre>
        {/if}

        {#if updates.isRunning}
          <div class="upd-progress" role="status">
            <Icon name="refresh" size={14} />
            <span>{stageLabel(s.updater_status?.stage)}</span>
          </div>
        {:else if !s.available}
          <p class="muted small">Slate is already up to date on the {s.channel === 'main' ? 'Main' : 'Stable'} channel.</p>
        {:else if s.updater_configured}
          <div class="upd-actions">
            <button type="button" class="primary" disabled={updates.checking} onclick={() => void updates.apply()}>
              <Icon name="download" size={14} />
              <span>Update now</span>
            </button>
            <button type="button" class="secondary" onclick={() => updates.closeDialog()}>Cancel</button>
            {#if s.release_url}
              <a
                class="upd-link"
                href={s.release_url}
                target="_blank"
                rel="noopener noreferrer"
              >View on GitHub</a>
            {/if}
          </div>
        {:else}
          <div class="upd-cmd-box">
            <code>{s.manual_command}</code>
            <button type="button" class="secondary small" onclick={() => void copyCommand()}>
              <Icon name={copied ? 'check' : 'copy'} size={13} />
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>
          </div>
          <div class="upd-actions">
            <button type="button" class="secondary" onclick={() => updates.closeDialog()}>Close</button>
            <a
              class="upd-link"
              href="#/settings/updates"
              onclick={() => updates.closeDialog()}
            >Settings → Updates</a>
          </div>
        {/if}
      {/if}
    </div>
  </div>
{/if}

<style>
  .upd-wrap {
    position: relative;
    display: inline-flex;
    align-items: center;
  }
  .upd-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 11px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, var(--line));
    background: color-mix(in srgb, var(--accent) 12%, var(--panel));
    color: var(--text);
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: background 120ms ease, border-color 120ms ease;
  }
  .upd-pill:hover {
    background: color-mix(in srgb, var(--accent) 20%, var(--panel));
    border-color: var(--accent);
  }
  .upd-trigger-icon {
    color: var(--accent);
  }
  .upd-modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.45);
    backdrop-filter: blur(4px);
    z-index: 90;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .upd-modal {
    width: min(480px, 100%);
    padding: 18px 20px;
    border-radius: 14px;
    background: var(--raised);
    border: 1px solid var(--line);
    box-shadow: 0 18px 48px rgba(0, 0, 0, 0.28);
    display: flex;
    flex-direction: column;
    gap: 12px;
    text-align: left;
  }
  .upd-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
  }
  .upd-head h3 {
    margin: 0 0 2px;
    font-size: 16px;
  }
  .upd-checklist {
    margin: 0;
    padding: 10px 12px 10px 26px;
    border-radius: 10px;
    background: var(--bg);
    border: 1px solid var(--line);
    display: flex;
    flex-direction: column;
    gap: 6px;
    font-size: 13px;
    line-height: 1.45;
  }
  .upd-warn {
    color: var(--review-ink);
  }
  .upd-notes {
    margin: 0;
    padding: 8px 10px;
    max-height: 160px;
    overflow: auto;
    border-radius: 8px;
    background: var(--bg);
    border: 1px solid var(--line);
    font-family: inherit;
    font-size: 12px;
    line-height: 1.45;
    white-space: pre-wrap;
    color: var(--muted);
  }
  .upd-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .upd-link {
    margin-left: auto;
    font-size: 12.5px;
    color: var(--muted);
  }
  .upd-progress {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 12px;
    border-radius: 8px;
    background: color-mix(in srgb, var(--accent) 12%, var(--bg));
    font-size: 13px;
    font-weight: 500;
  }
  .upd-cmd-box {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    border-radius: 8px;
    background: var(--bg);
    border: 1px solid var(--line);
  }
  .upd-cmd-box code {
    flex: 1;
    font-size: 11.5px;
    overflow-x: auto;
    white-space: nowrap;
  }
  @media (prefers-reduced-transparency: reduce), (prefers-contrast: more) {
    .upd-modal-backdrop {
      backdrop-filter: none;
    }
  }
</style>
