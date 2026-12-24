<script lang="ts">
  // Pre-update confirmation and progress dialog (owners and admins only). Mounted once at the
  // App.svelte root so both the mobile topbar icon and desktop pill open the same visible dialog.
  import { onDestroy, tick } from 'svelte';
  import { copyText } from '../lib/clipboard';
  import { trapFocus } from '../lib/focustrap';
  import { board } from '../lib/store.svelte';
  import { stageLabel, targetSummary, updates } from '../lib/updates.svelte';
  import Icon from './Icon.svelte';

  let copied = $state(false);
  let copiedTimer: ReturnType<typeof setTimeout> | null = null;
  const s = $derived(updates.status);
  const summary = $derived(targetSummary(s));
  const noPassword = $derived(updates.needsPassword && board.me?.has_password === false);
  let password = $state('');
  let problem = $state<string | null>(null);
  let passwordEl = $state<HTMLInputElement>();

  async function start(e: SubmitEvent) {
    e.preventDefault();
    const once = password;
    password = ''; // sent once: a refusal asks for it again
    problem = null;
    const failed = await updates.apply(once || undefined);
    if (!failed || !updates.needsPassword) return;
    problem = failed;
    await tick();
    passwordEl?.focus();
  }

  onDestroy(() => {
    if (copiedTimer) clearTimeout(copiedTimer);
  });

  async function copyCommand() {
    const cmd = s?.manual_command;
    if (!cmd) return;
    if (await copyText(cmd)) {
      copied = true;
      if (copiedTimer) clearTimeout(copiedTimer);
      copiedTimer = setTimeout(() => {
        copied = false;
        copiedTimer = null;
      }, 2000);
    } else {
      board.fail('Could not copy command.');
    }
  }
</script>

<div
  class="upd-modal-backdrop"
  role="presentation"
  onclick={(e) => {
    if (e.target === e.currentTarget) updates.closeDialog();
  }}
>
  <div
    class="upd-modal"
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
              <span> → <strong>{summary}</strong></span>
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

    <div class="upd-body">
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

        {#if !updates.isRunning && !problem && s.updater_status?.state === 'failed'}
          <p class="upd-problem" role="alert">The last update did not finish: {s.updater_status.error ?? 'see the updater log in Settings → Updates.'}</p>
        {/if}
        {#if updates.isRunning}
          <div class="upd-progress" role="status">
            <Icon name="refresh" size={14} />
            <span>{stageLabel(s.updater_status?.stage)}</span>
          </div>
        {:else if !s.available}
          <p class="muted small">Slate is already up to date on the {s.channel === 'main' ? 'Main' : 'Stable'} channel.</p>
        {:else if !s.updater_configured}
          <div class="upd-cmd-box">
            <code>{s.manual_command}</code>
            <button type="button" class="secondary small" onclick={() => void copyCommand()}>
              <Icon name={copied ? 'check' : 'copy'} size={13} />
              <span>{copied ? 'Copied' : 'Copy'}</span>
            </button>
          </div>
        {/if}
      {/if}
    </div>

    {#if s && !updates.isRunning && s.available}
      {#if s.updater_configured}
        <form class="upd-actions" onsubmit={start}>
          {#if noPassword}
            <p class="upd-ask">
              You are signed in with a token, so updating needs your password, and this account has none. Set one in
              <a href="#/settings/account" onclick={() => updates.closeDialog()}>Settings → Account</a>, then come back here.
            </p>
          {:else if updates.needsPassword}
            <label class="upd-ask">
              <span>You are signed in with a token, so confirm this with your password.</span>
              <input
                type="password"
                autocomplete="current-password"
                maxlength="128"
                placeholder="Password"
                aria-invalid={!!problem}
                bind:this={passwordEl}
                bind:value={password}
              />
            </label>
            {#if problem}<p class="upd-problem" role="alert">{problem}</p>{/if}
          {/if}
          {#if !noPassword}
            <button class="primary" disabled={updates.checking || (updates.needsPassword && !password)}>
              <Icon name="download" size={14} />
              <span>Update now</span>
            </button>
          {/if}
          <button type="button" class="secondary" onclick={() => updates.closeDialog()}>Cancel</button>
          {#if s.release_url}
            <a
              class="upd-link"
              href={s.release_url}
              target="_blank"
              rel="noopener noreferrer"
            >View on GitHub</a>
          {/if}
        </form>
      {:else}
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

<style>
  .upd-modal-backdrop {
    position: fixed;
    inset: 0;
    background: var(--scrim);
    backdrop-filter: blur(4px);
    z-index: 90;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .upd-modal {
    width: min(480px, 100%);
    max-height: calc(100dvh - 32px);
    box-sizing: border-box;
    padding: 18px 20px;
    border-radius: 14px;
    background: var(--raised);
    border: 1px solid var(--line);
    box-shadow: var(--shadow-modal);
    display: flex;
    flex-direction: column;
    gap: 12px;
    text-align: left;
    overflow: hidden;
  }
  .upd-head {
    flex-shrink: 0;
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
  }
  .upd-head h3 {
    margin: 0 0 2px;
    font-size: 16px;
  }
  .upd-body {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .upd-checklist {
    margin: 0;
    padding: 10px 12px 10px 26px;
    border-radius: 10px;
    background: var(--panel);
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
    flex-shrink: 0;
    overflow: auto;
    border-radius: 8px;
    background: var(--bg);
    border: 1px solid var(--line);
    font-family: inherit;
    font-size: 12px;
    line-height: 1.45;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    color: var(--muted);
  }
  .upd-actions {
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .upd-actions button,
  .upd-actions a {
    white-space: nowrap;
  }
  .upd-ask {
    flex-basis: 100%;
    display: grid;
    gap: 6px;
    margin: 0;
    font-size: 13px;
    line-height: 1.45;
  }
  .upd-actions .upd-ask a {
    white-space: normal;
  }
  .upd-ask input {
    width: 100%;
    box-sizing: border-box;
    padding: 7px 10px;
    border: 1px solid var(--line);
    border-radius: 8px;
    background: var(--bg);
    color: var(--text);
    font: inherit;
  }
  .upd-problem {
    flex-basis: 100%;
    margin: 0;
    font-size: 13px;
    color: var(--danger-ink);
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
    min-width: 0;
    max-width: 100%;
    padding: 8px 10px;
    border-radius: 8px;
    background: var(--bg);
    border: 1px solid var(--line);
  }
  .upd-cmd-box code {
    flex: 1;
    min-width: 0;
    font-size: 11.5px;
    overflow-x: auto;
    white-space: nowrap;
  }
  .upd-cmd-box button {
    flex-shrink: 0;
    white-space: nowrap;
  }
  @media (max-width: 760px) {
    .upd-modal {
      padding: 16px;
    }
    .upd-actions {
      gap: 6px;
    }
    .upd-actions button {
      padding: 7px 10px;
      font-size: 12.5px;
    }
    .upd-link {
      font-size: 12px;
    }
  }
</style>
