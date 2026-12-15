<script lang="ts">
  // Shared update details block used by both the header Update modal and Settings > Updates banner:
  // release notes, live progress status, action row, and manual command copy box.
  import type { Snippet } from 'svelte';
  import { copyText } from '../lib/clipboard';
  import { board } from '../lib/store.svelte';
  import { stageLabel, type UpdateStatus } from '../lib/updates.svelte';
  import Icon from './Icon.svelte';

  let {
    status,
    running,
    surface = 'modal',
    actions,
    manualActions,
    manualFooter,
    upToDate,
  }: {
    status: UpdateStatus;
    running: boolean;
    surface?: 'modal' | 'banner';
    actions?: Snippet;
    manualActions?: Snippet;
    manualFooter?: Snippet;
    upToDate?: Snippet;
  } = $props();

  let copied = $state(false);
  let copyTimer: ReturnType<typeof setTimeout> | null = null;
  let destroyed = false;

  function clearCopyTimer() {
    if (copyTimer !== null) {
      clearTimeout(copyTimer);
      copyTimer = null;
    }
  }

  $effect(() => () => {
    destroyed = true;
    clearCopyTimer();
  });

  async function copyCommand() {
    const cmd = status.manual_command;
    if (!cmd) return;
    const ok = await copyText(cmd);
    if (destroyed) return;
    if (ok) {
      copied = true;
      clearCopyTimer();
      copyTimer = setTimeout(() => {
        copied = false;
        copyTimer = null;
      }, 2000);
    } else {
      board.flash('Could not copy command.');
    }
  }
</script>

{#if status.notes_md}
  <pre class="upd-notes" class:upd-banner-surface={surface === 'banner'}>{status.notes_md}</pre>
{/if}

{#if running}
  <div class="upd-progress" class:upd-banner-surface={surface === 'banner'} role="status">
    <Icon name="refresh" size={14} />
    <span>{stageLabel(status.updater_status?.stage)}</span>
  </div>
{:else if !status.available}
  {#if upToDate}
    {@render upToDate()}
  {/if}
{:else if status.updater_configured}
  {#if actions}
    <div class="upd-actions">
      {@render actions()}
    </div>
  {/if}
{:else}
  <div class="upd-cmd-box" class:upd-banner-surface={surface === 'banner'}>
    <code>{status.manual_command}</code>
    <button type="button" class="secondary small" onclick={() => void copyCommand()}>
      <Icon name={copied ? 'check' : 'copy'} size={13} />
      <span>{copied ? 'Copied' : 'Copy'}</span>
    </button>
  </div>
  {#if manualActions}
    <div class="upd-actions">
      {@render manualActions()}
    </div>
  {/if}
  {#if manualFooter}
    {@render manualFooter()}
  {/if}
{/if}

<style>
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
  .upd-notes.upd-banner-surface {
    background: var(--panel);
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
    padding: 10px 12px;
    border-radius: 8px;
    background: color-mix(in srgb, var(--accent) 12%, var(--bg));
    font-size: 13px;
    font-weight: 500;
  }
  .upd-progress.upd-banner-surface {
    background: color-mix(in srgb, var(--accent) 12%, var(--panel));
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
  .upd-cmd-box.upd-banner-surface {
    background: var(--panel);
  }
  .upd-cmd-box code {
    flex: 1;
    font-size: 12px;
    overflow-x: auto;
    white-space: nowrap;
  }
</style>
