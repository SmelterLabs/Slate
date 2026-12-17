<script lang="ts">
  import { patch } from '../../lib/api';
  import { fullStamp } from '../../lib/format';
  import { onMount, untrack } from 'svelte';
  import { connections } from '../../lib/connection-data.svelte';
  import {
    ADAPTER_OPTIONS,
    INSTALL_COMMANDS,
    connectionCommand,
    connectionExpired,
    connectionStatus,
    type AdapterKey,
    type Pairing,
  } from '../../lib/connections';
  import { board } from '../../lib/store.svelte';

  let {
    initial,
    initialAdapter = null,
    onnew,
    onswitched,
  }: {
    initial: Pairing;
    initialAdapter?: AdapterKey | null;
    onnew: () => Promise<Pairing>;
    onswitched?: () => void;
  } = $props();
  let now = $state(new Date());
  let show = $state(false);
  let copied = $state(false);
  let busy = $state(false);
  let switching = $state(false);
  let switched = $state(false);
  let error = $state<string | null>(null);
  let installer = $state<'uv' | 'pipx'>('uv');
  let adapter = $state<AdapterKey | null>(untrack(() => initialAdapter));
  const data = $derived(connections.byAccount[initial.connection.account_id]);
  const row = $derived(data?.rows.find((c) => c.id === initial.connection.id) ?? initial.connection);
  const current = $derived({ ...row, expires_at: row.expires_at ?? initial.expires_at });
  const status = $derived(connectionStatus(current, now));
  const expired = $derived(connectionExpired(current, now));
  const waiting = $derived(row.state === 'waiting' && !expired);
  const isLocalWake = $derived(switched || board.accounts[initial.connection.account_id]?.wake === 'push');
  const installCmd = $derived(INSTALL_COMMANDS[installer]);
  const command = $derived(connectionCommand(location.origin, adapter));

  $effect(() => {
    const id = initial.connection.account_id;
    return untrack(() => connections.watch(id));
  });
  onMount(() => {
    // Display-only clock: never performs a request.
    const clock = setInterval(() => (now = new Date()), 1000);
    return () => clearInterval(clock);
  });
  async function copy(text: string) {
    try { await navigator.clipboard.writeText(text); copied = true; }
    catch { board.flash('Copy failed. Select the text and copy it by hand.'); }
  }
  async function renew() {
    busy = true; error = null;
    try { await onnew(); show = false; copied = false; }
    catch (e) { error = e instanceof Error ? e.message : 'Could not create a code. Try again.'; }
    finally { busy = false; }
  }
  async function switchToLocal() {
    switching = true; error = null;
    try {
      await patch(`/accounts/${initial.connection.account_id}`, { wake: 'push' });
      const known = board.accounts[initial.connection.account_id];
      if (known) known.wake = 'push';
      switched = true;
      onswitched?.();
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not switch delivery mode. Try again.';
    } finally {
      switching = false;
    }
  }
</script>

<section class="pairing" aria-label="Connect your computer">
  <div role="status" aria-live="polite">
    <h3>{data?.error ? 'Status unknown' : status.label}</h3>
    <p>{data?.error ?? status.detail}</p>
  </div>
  {#if waiting}
    <ol>
      <li>
        <b>Install <code>slate-connect</code> on the agent’s computer</b>
        <div class="inline compact" role="group" aria-label="Installer">
          <button type="button" class="chip-btn" class:on={installer === 'uv'} onclick={() => (installer = 'uv')}>uv</button>
          <button type="button" class="chip-btn" class:on={installer === 'pipx'} onclick={() => (installer = 'pipx')}>pipx</button>
        </div>
        <pre><code>{installCmd}</code></pre>
        <button type="button" class="secondary" onclick={() => void copy(installCmd)}>Copy install command</button>
        <p class="muted">This connects an existing agent. Provider keys and tools stay on your computer—not in Slate.</p>
      </li>
      <li>
        <b>Choose your adapter and run the pairing command</b>
        <div class="adapter-grid" role="group" aria-label="Runtime adapter">
          {#each ADAPTER_OPTIONS as opt (opt.key)}
            <button
              type="button"
              class="adapter-opt"
              class:on={adapter === opt.key}
              aria-pressed={adapter === opt.key}
              onclick={() => (adapter = adapter === opt.key ? null : opt.key)}
            >
              <b>{opt.label}</b>
              <span class="muted">{opt.summary}</span>
            </button>
          {/each}
        </div>
        <pre><code>{command}</code></pre>
        <button type="button" class="secondary" onclick={() => void copy(command)}>Copy command</button>
      </li>
      <li>
        <b>Enter this code when the terminal asks</b>
        <p>Keep it private. It can be used once, and only for the lists you selected.</p>
        <label class="field"><span>Connection code</span><input aria-label="Connection code" type={show ? 'text' : 'password'} value={initial.code} readonly autocomplete="off" spellcheck="false" /></label>
        <div class="inline">
          <button type="button" class="secondary" aria-pressed={show} onclick={() => (show = !show)}>{show ? 'Hide code' : 'Show code'}</button>
          <button type="button" class="secondary" onclick={() => void copy(initial.code)}>Copy code</button>
        </div>
        <p class="muted">Expires at {fullStamp(initial.expires_at)} ({Math.max(0, Math.ceil((Date.parse(initial.expires_at) - now.getTime()) / 1000))} seconds left).</p>
        <p class="muted">Code refused or already used? Check that you copied the whole code and used this Slate address. If it still fails, create a new code below. Never paste provider keys here.</p>
      </li>
      <li>
        <b>Verify and keep it running</b>
        <p>Run <code>slate-connect doctor &lt;name&gt; --test</code> to prove the agent answers, then <code>slate-connect run &lt;name&gt;</code> (or <code>slate-connect install-service &lt;name&gt;</code> to survive reboots).</p>
      </li>
    </ol>
  {:else if row.state !== 'waiting' && row.state !== 'revoked' && !expired}
    <p>Continue on the agent’s computer. Run its connection test and keep the connection running so Slate can send tasks.</p>
    {#if isLocalWake}
      <p role="status">Delivery mode is set to local connection. Slate can send tasks to this computer.</p>
    {:else}
      <div>
        <button type="button" class="secondary" disabled={switching} onclick={() => void switchToLocal()}>
          {switching ? 'Switching…' : 'Switch to local connection'}
        </button>
      </div>
    {/if}
  {/if}
  {#if copied}<p role="status">Copied</p>{/if}
  {#if error}<p class="bad" role="alert">{error}</p>{/if}
  {#if waiting || expired || row.state === 'revoked'}
    <button type="button" class="secondary" disabled={busy} onclick={() => void renew()}>{busy ? 'Creating…' : 'Create a new code'}</button>
    <p class="muted">A new code starts a separate connection. Disconnect any older connection you no longer need from the agent card.</p>
  {/if}
  <p class="muted">You can close this window. Connection status stays on the agent card; the code will not be shown again.</p>
</section>

<style>
  .pairing { display: grid; gap: 10px; min-width: 0; }
  h3, p { margin: 0 0 8px; }
  ol { margin: 0; padding-left: 22px; }
  li { margin-bottom: 16px; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--chip); padding: 10px; border-radius: var(--radius); margin: 6px 0; }
  input { width: 100%; min-width: 0; }
  .bad { color: var(--danger-ink); }
  .muted { font-size: var(--fs-sm); }
  .compact { gap: 6px; margin: 6px 0; }
  .chip-btn {
    font: inherit;
    font-size: 12px;
    padding: 2px 10px;
    border-radius: var(--radius-pill);
    border: 1px solid var(--line);
    background: var(--panel);
    color: var(--muted);
    cursor: pointer;
  }
  .chip-btn.on {
    border-color: var(--accent);
    background: var(--accent-soft);
    color: var(--text);
  }
  .adapter-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
    margin: 6px 0;
  }
  .adapter-opt {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 2px;
    text-align: left;
    padding: 7px 9px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
    color: var(--text);
    font: inherit;
    cursor: pointer;
  }
  .adapter-opt.on {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .adapter-opt b { font-size: 13px; }
  .adapter-opt span { font-size: 11px; }
  .secondary { font: inherit; color: var(--text); background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 6px 10px; cursor: pointer; }
  @media (max-width: 520px) {
    .adapter-grid { grid-template-columns: minmax(0, 1fr); }
  }
</style>
