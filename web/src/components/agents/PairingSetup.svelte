<script lang="ts">
  import { fullStamp } from '../../lib/format';
  import { onMount, untrack } from 'svelte';
  import { connections } from '../../lib/connection-data.svelte';
  import { connectionCommand, connectionStatus, pairingExpired, type Pairing } from '../../lib/connections';
  import { board } from '../../lib/store.svelte';

  let { initial, onnew }: { initial: Pairing; onnew: () => Promise<Pairing> } = $props();
  let now = $state(new Date());
  let show = $state(false);
  let copied = $state(false);
  let busy = $state(false);
  let error = $state<string | null>(null);
  const data = $derived(connections.byAccount[initial.connection.account_id]);
  const row = $derived(data?.rows.find((c) => c.id === initial.connection.id) ?? initial.connection);
  const status = $derived(connectionStatus({ ...row, expires_at: initial.expires_at }, now));
  const expired = $derived(pairingExpired(initial.expires_at, now));
  const waiting = $derived(row.state === 'waiting' && !expired);
  const command = connectionCommand(location.origin);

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
</script>

<section class="pairing" aria-label="Connect your computer">
  <div role="status" aria-live="polite">
    <h3>{data?.error ? 'Status unknown' : status.label}</h3>
    <p>{data?.error ?? status.detail}</p>
  </div>
  {#if waiting}
    <ol class="pair-steps">
      <li>
        <b>Open a terminal on the agent’s computer and run</b>
        <p class="muted">Make sure the Slate connection client is installed on that computer. Provider keys stay on your computer—never in Slate.</p>
        <pre><code>{command}</code></pre>
        <button type="button" class="primary full" onclick={() => void copy(command)}>Copy setup command</button>
      </li>
      <li>
        <b>Enter this one-time connection code when asked</b>
        <p class="muted">Keep it private. It can be used once, and only for the lists you selected.</p>
        <label class="field">
          <span>One-time connection code</span>
          <div class="code-row">
            <input aria-label="Connection code" type={show ? 'text' : 'password'} value={initial.code} readonly autocomplete="off" spellcheck="false" />
            <button type="button" class="secondary" aria-pressed={show} onclick={() => (show = !show)}>{show ? 'Hide' : 'Show'}</button>
            <button type="button" class="secondary" onclick={() => void copy(initial.code)}>Copy</button>
          </div>
        </label>
        <p class="muted">Expires at {fullStamp(initial.expires_at)} ({Math.max(0, Math.ceil((Date.parse(initial.expires_at) - now.getTime()) / 1000))} seconds left).</p>
        <p class="muted">Code refused or already used? Check that you copied the whole code and used this Slate address. If it still fails, create a new code below. Never paste provider keys here.</p>
      </li>
      <li>
        <b>Run the connection test</b>
        <p class="muted">Choose your runtime, profile and project folder in the terminal, then run its connection test. Delivery switches to local connection automatically once the test passes.</p>
      </li>
    </ol>
  {:else if row.state === 'ready'}
    <p class="ready-note">Connection test passed. Delivery switched to local connection automatically and this agent is ready to answer tasks and chat mentions.</p>
  {:else if row.state !== 'waiting' && row.state !== 'revoked'}
    <p>Continue on the agent’s computer. Run its connection test and keep the connection running. Delivery switches to local connection automatically once the test passes.</p>
  {/if}
  {#if copied}<p role="status">Copied</p>{/if}
  {#if error}<p class="bad" role="alert">{error}</p>{/if}
  {#if waiting || expired || row.state === 'revoked'}
    <button type="button" class="secondary" disabled={busy} onclick={() => void renew()}>{busy ? 'Creating…' : 'Create a new code'}</button>
    <p class="muted">A new code starts a separate connection. Disconnect any older connection you no longer need from the Connections tab.</p>
  {/if}
  <p class="muted">You can close this drawer. Connection status stays on the agent card; the code will not be shown again.</p>
</section>

<style>
  .pairing { display: grid; gap: 10px; min-width: 0; }
  h3, p { margin: 0 0 8px; }
  .pair-steps { margin: 0; padding-left: 20px; }
  li { margin-bottom: 14px; }
  pre { white-space: pre-wrap; overflow-wrap: anywhere; background: var(--chip); padding: 10px; border-radius: var(--radius); margin: 6px 0 8px; font-size: var(--fs-sm); }
  .code-row { display: flex; gap: 6px; align-items: center; }
  .code-row input { flex: 1; min-width: 0; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
  .full { width: 100%; justify-content: center; }
  .ready-note { color: var(--done-ink); font-weight: 500; }
  .bad { color: var(--danger-ink); }
  .muted { font-size: var(--fs-sm); }
  .secondary { font: inherit; color: var(--text); background: var(--panel); border: 1px solid var(--line); border-radius: 6px; padding: 6px 10px; cursor: pointer; white-space: nowrap; }
</style>
