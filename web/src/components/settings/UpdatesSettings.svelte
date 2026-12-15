<script lang="ts">
  // Settings > Updates: choose Stable releases vs Main branch, check for updates, and apply
  // one-click updates when the host updater helper is configured.
  import { formatCommitsBehind, updates, type UpdateChannel } from '../../lib/updates.svelte';
  import Icon from '../Icon.svelte';
  import UpdateDetails from '../UpdateDetails.svelte';

  $effect(() => {
    void updates.load();
  });

  function pickChannel(ch: UpdateChannel) {
    void updates.setChannel(ch);
  }
</script>

<div class="upd-settings">
  {#if updates.loading && !updates.status}
    <p class="muted">Checking update status…</p>
  {:else if updates.status}
    {@const s = updates.status}

    <section class="upd-card" aria-label="Current version">
      <div class="upd-row">
        <div>
          <div class="upd-k">Installed version</div>
          <div class="upd-v">
            <strong>Slate {s.display_version}</strong>
            <span class="muted small">
              · {s.channel === 'main' ? 'Main channel' : 'Stable channel'}
            </span>
          </div>
        </div>
        <button
          type="button"
          class="secondary"
          disabled={updates.checking || !s.enabled}
          onclick={() => void updates.checkNow()}
        >
          <Icon name="refresh" size={14} />
          <span>{updates.checking ? 'Checking…' : 'Check now'}</span>
        </button>
      </div>

      {#if !s.enabled}
        <p class="muted small">
          Update checks are turned off on this server (<code>SLATE_UPDATE_CHECK_ENABLED=false</code>).
        </p>
      {:else if s.error}
        <p class="upd-err">{s.error}</p>
      {:else if s.available}
        {@const behind = s.channel === 'main' ? formatCommitsBehind(s.commits_behind) : null}
        <div class="upd-banner">
          <div class="upd-banner-head">
            <strong>
              {#if behind}
                {behind} ({s.latest_version})
              {:else}
                New version available: {s.latest_version}
              {/if}
            </strong>
            {#if s.release_url}
              <a href={s.release_url} target="_blank" rel="noopener noreferrer">View on GitHub</a>
            {/if}
          </div>
          {#if s.latest_title}
            <p class="upd-title">{s.latest_title}</p>
          {/if}
          <UpdateDetails status={s} running={updates.isRunning} surface="banner">
            {#snippet actions()}
              <button type="button" class="primary" onclick={() => void updates.openDialog()}>
                <Icon name="download" size={14} />
                <span>Update now</span>
              </button>
              <span class="muted small">Opens a confirmation summary before backing up and restarting.</span>
            {/snippet}
            {#snippet manualFooter()}
              <p class="muted small">
                Run this on your Slate host to update. To enable one-click updates from the board,
                set <code>SLATE_UPDATER_URL</code> and <code>SLATE_UPDATER_TOKEN</code> in your server
                <code>.env</code> and run <code>deploy/server/deploy.sh</code>.
              </p>
            {/snippet}
          </UpdateDetails>
        </div>
      {:else}
        <p class="muted small">
          {#if s.latest_version}
            You're up to date ({s.latest_version}).
          {:else if s.channel === 'stable'}
            No stable release has been published yet. Switch to <strong>Main branch</strong> below to track commits directly.
          {:else}
            You're up to date.
          {/if}
        </p>
      {/if}

      {#if s.updater_status?.log_tail && s.updater_status.log_tail.length > 0}
        <details class="upd-log">
          <summary>Updater log ({s.updater_status.state})</summary>
          <pre>{s.updater_status.log_tail.join('\n')}</pre>
        </details>
      {/if}
    </section>

    <section class="upd-card" aria-label="Update channel">
      <div class="upd-k">Update channel</div>
      <div class="seg" role="radiogroup" aria-label="Update channel">
        <button
          type="button"
          role="radio"
          aria-checked={s.channel === 'stable'}
          class:active={s.channel === 'stable'}
          disabled={updates.savingChannel}
          onclick={() => pickChannel('stable')}
        >Stable releases</button>
        <button
          type="button"
          role="radio"
          aria-checked={s.channel === 'main'}
          class:active={s.channel === 'main'}
          disabled={updates.savingChannel}
          onclick={() => pickChannel('main')}
        >Main branch</button>
      </div>
      <p class="muted small">
        {#if s.channel === 'stable'}
          <strong>Stable releases</strong> notifies you only when a versioned GitHub Release is published. Recommended for most installations.
        {:else}
          <strong>Main branch</strong> notifies you whenever a new commit lands on <code>main</code>. Best for staying on the latest changes.
        {/if}
      </p>
    </section>
  {:else if updates.error}
    <p class="upd-err">{updates.error}</p>
  {/if}
</div>

<style>
  .upd-settings {
    display: flex;
    flex-direction: column;
    gap: 16px;
    max-width: 680px;
  }
  .upd-card {
    padding: 16px;
    border-radius: 12px;
    border: 1px solid var(--line);
    background: var(--panel);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .upd-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .upd-k {
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: var(--muted);
    margin-bottom: 4px;
  }
  .upd-v {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 15px;
  }
  .upd-banner {
    padding: 12px;
    border-radius: 10px;
    border: 1px solid color-mix(in srgb, var(--accent) 40%, var(--line));
    background: color-mix(in srgb, var(--accent) 7%, var(--bg));
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .upd-banner-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .upd-title {
    margin: 0;
    font-size: 13.5px;
    font-weight: 500;
  }
  .upd-err {
    margin: 0;
    color: var(--danger-ink);
    font-size: 13px;
  }
  .upd-log pre {
    margin: 8px 0 0;
    padding: 8px 10px;
    max-height: 180px;
    overflow: auto;
    border-radius: 8px;
    background: var(--bg);
    border: 1px solid var(--line);
    font-size: 11.5px;
  }
</style>
