<script lang="ts">
  // Upper-right banner Update button (owners and admins only). Appears quietly when a newer build
  // is available on the workspace's chosen channel, or while an update is in progress.
  import { board } from '../lib/store.svelte';
  import { stageLabel, updates } from '../lib/updates.svelte';
  import Icon from './Icon.svelte';

  let { mode = 'desktop' }: { mode?: 'desktop' | 'mobile' } = $props();
  let open = $state(false);
  let copied = $state(false);

  const visible = $derived(
    board.canManage && Boolean(updates.status?.available || updates.isRunning),
  );
  const label = $derived(
    updates.isRunning
      ? 'Updating…'
      : updates.status?.latest_version
        ? `Update ${updates.status.latest_version}`
        : 'Update available',
  );

  async function copyCommand() {
    const cmd = updates.status?.manual_command;
    if (!cmd) return;
    try {
      await navigator.clipboard.writeText(cmd);
      copied = true;
      setTimeout(() => (copied = false), 2000);
    } catch {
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
      aria-label={label}
      aria-expanded={open}
      onclick={() => (open = !open)}
    >
      <Icon name={updates.isRunning ? 'refresh' : 'download'} size={mode === 'mobile' ? 18 : 14} />
      {#if mode === 'desktop'}<span>{label}</span>{/if}
    </button>

    {#if open}
      <button
        type="button"
        class="upd-backdrop"
        aria-label="Close update panel"
        tabindex="-1"
        onclick={() => (open = false)}
      ></button>
      <div class="upd-pop" role="dialog" aria-label="Slate update">
        <div class="upd-head">
          <div>
            <strong>
              {#if updates.isRunning}
                Updating Slate
              {:else}
                Update available{updates.status?.latest_version ? ` (${updates.status.latest_version})` : ''}
              {/if}
            </strong>
            <div class="muted small">
              Current: v{updates.status?.current_version}
              {#if updates.status?.current_rev && updates.status.current_rev !== 'dev'}
                · r{updates.status.current_rev}
              {/if}
              · {updates.status?.channel === 'main' ? 'Main branch' : 'Stable'}
            </div>
          </div>
          <button type="button" class="icon" aria-label="Close" onclick={() => (open = false)}>
            <Icon name="x" size={14} />
          </button>
        </div>

        {#if updates.status?.latest_title}
          <p class="upd-title">{updates.status.latest_title}</p>
        {/if}
        {#if updates.status?.notes_md}
          <pre class="upd-notes">{updates.status.notes_md}</pre>
        {/if}

        {#if updates.isRunning}
          <div class="upd-progress" role="status">
            <Icon name="refresh" size={14} />
            <span>{stageLabel(updates.status?.updater_status?.stage)}</span>
          </div>
        {:else if updates.status?.updater_configured}
          <div class="upd-actions">
            <button type="button" class="primary" onclick={() => void updates.apply()}>
              <Icon name="download" size={14} />
              <span>Update now</span>
            </button>
            {#if updates.status?.release_url}
              <a
                class="secondary"
                href={updates.status.release_url}
                target="_blank"
                rel="noopener noreferrer"
              >Release notes</a>
            {/if}
          </div>
          <p class="muted small">Backs up the database automatically before restarting.</p>
        {:else}
          <div class="upd-cmd-box">
            <code>{updates.status?.manual_command}</code>
            <button type="button" class="secondary small" onclick={() => void copyCommand()}>
              <Icon name={copied ? 'check' : 'copy'} size={13} />
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>
          </div>
          <p class="muted small">
            Run on your Slate host to update, or enable one-click updates in
            <a href="#/settings/updates" onclick={() => (open = false)}>Settings → Updates</a>.
          </p>
        {/if}
      </div>
    {/if}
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
    color: var(--ink);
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
  .upd-backdrop {
    position: fixed;
    inset: 0;
    border: 0;
    background: transparent;
    z-index: 48;
    cursor: default;
  }
  .upd-pop {
    position: absolute;
    top: calc(100% + 8px);
    right: 0;
    width: min(360px, calc(100vw - 24px));
    padding: 14px;
    border-radius: 12px;
    background: var(--panel);
    border: 1px solid var(--line);
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.18);
    z-index: 49;
    display: flex;
    flex-direction: column;
    gap: 10px;
    text-align: left;
  }
  .upd-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 8px;
  }
  .upd-title {
    margin: 0;
    font-size: 13px;
    font-weight: 500;
  }
  .upd-notes {
    margin: 0;
    padding: 8px 10px;
    max-height: 150px;
    overflow: auto;
    border-radius: 8px;
    background: var(--bg);
    border: 1px solid var(--line);
    font-family: inherit;
    font-size: 12px;
    line-height: 1.45;
    white-space: pre-wrap;
    color: var(--ink-2, var(--ink));
  }
  .upd-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .upd-progress {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 10px;
    border-radius: 8px;
    background: color-mix(in srgb, var(--accent) 10%, var(--bg));
    font-size: 13px;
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
</style>
