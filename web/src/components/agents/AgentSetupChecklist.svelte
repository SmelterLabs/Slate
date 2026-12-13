<script lang="ts">
  // Live 3-step onboarding checklist & connection/delivery manager inside the Overview & Setup tab.
  // Replaces PairingSetup.svelte, AgentConnections.svelte, and AgentWake.svelte.
  // Streams pairing and probe events over SSE via `connections` store so each step checks off live.
  import { onMount, untrack } from 'svelte';
  import { patch, post } from '../../lib/api';
  import { connections } from '../../lib/connection-data.svelte';
  import {
    connectionCommand,
    connectionStatus,
    pairingExpired,
    type AgentConnection,
    type Pairing,
  } from '../../lib/connections';
  import { ago, fullStamp } from '../../lib/format';
  import { verb, type HistoryContext } from '../../lib/history';
  import { listLevel } from '../../lib/permissions';
  import { board } from '../../lib/store.svelte';
  import type { AgentEntry, SlateEvent, Wake } from '../../lib/types';
  import type { AgentPlan } from '../../lib/plan';
  import Icon from '../Icon.svelte';

  let {
    entry,
    admin,
    privatePresence,
    presetLists = [],
    recentEvent = null,
    plan = null,
    ctx,
    onchanged,
  }: {
    entry: AgentEntry;
    admin: boolean;
    privatePresence: boolean;
    presetLists?: string[];
    recentEvent?: SlateEvent | null;
    plan?: AgentPlan | null;
    ctx: HistoryContext;
    onchanged: () => void;
  } = $props();

  let now = $state(new Date());
  let pairing = $state<Pairing | null>(null);
  let showCode = $state(false);
  let copied = $state<string | null>(null);
  let label = $state('My computer');
  let selectedLists = $state<string[]>([]);
  let showListPicker = $state(false);
  let busy = $state(false);
  let error = $state<string | null>(null);
  let confirmRevoke = $state<string | null>(null);
  let revokeBusy = $state(false);
  let showConnections = $state(false);
  let deliveryBusy = $state(false);
  let showScheduleGuide = $state(false);

  const allowed = $derived(admin || board.me?.account.id === entry.account.id);
  const data = $derived(connections.byAccount[entry.account.id]);
  const rows = $derived(data?.rows ?? []);
  const activeRows = $derived(rows.filter((c) => c.state !== 'revoked'));
  const latest = $derived(activeRows.at(-1) ?? rows.at(-1) ?? null);
  const readyConn = $derived(
    activeRows.find((c) => connectionStatus(c, now).label === 'Ready') ?? null,
  );
  const isReady = $derived(readyConn !== null);

  // Active pairing row matched from SSE updates so step 2 transitions live when exchanged.
  const pairingRow = $derived(
    pairing ? (rows.find((c) => c.id === pairing!.connection.id) ?? pairing.connection) : null,
  );
  const pairingIsExpired = $derived(
    pairing ? pairingExpired(pairing.expires_at, now) : false,
  );
  const pairingWaiting = $derived(
    pairing !== null && pairingRow?.state === 'waiting' && !pairingIsExpired,
  );

  // Step completion states derived purely from live SSE connection data.
  const step2Done = $derived(
    activeRows.some((c) => ['connected', 'ready', 'problem', 'offline'].includes(c.state)),
  );
  const step3Done = $derived(isReady && entry.wake === 'push');
  const activeStep = $derived(!step2Done ? 2 : !step3Done ? 3 : 0);

  const editableLists = $derived(
    board.sections.flatMap((sec) =>
      board
        .listsOf(sec.id)
        .filter((l) => listLevel(board.me?.access, l.id) === 'edit')
        .map((l) => ({ id: l.id, name: `${sec.name} › ${l.name}` })),
    ),
  );

  const accessSummary = $derived.by(() => {
    const connLists = (latest as (AgentConnection & { list_ids?: string[] }) | null)?.list_ids;
    const ids = connLists?.length ? connLists : selectedLists;
    if (!ids.length) return 'Ready to connect to your editable lists.';
    const names = ids
      .map((id) => board.lists[id]?.name)
      .filter((n): n is string => Boolean(n));
    if (!names.length) return `Can access ${ids.length} selected list${ids.length === 1 ? '' : 's'}.`;
    if (names.length === 1) return `Can access ${names[0]}.`;
    if (names.length === 2) return `Can access ${names[0]} and ${names[1]}.`;
    return `Can access ${names.slice(0, 2).join(', ')} and ${names.length - 2} more.`;
  });

  const command = $derived.by(() => {
    try {
      return connectionCommand(location.origin);
    } catch {
      return 'slate-connect connect --url http://localhost:8000';
    }
  });

  // Reset per-agent pairing state only when switching to a different agent.
  let loadedAccountId: string | null = null;
  $effect(() => {
    const id = entry.account.id;
    if (id !== loadedAccountId) {
      loadedAccountId = id;
      pairing = null;
      showCode = false;
      error = null;
      confirmRevoke = null;
      showListPicker = false;
      if (presetLists.length) {
        selectedLists = [...presetLists];
      } else {
        selectedLists = editableLists.map((l) => l.id);
      }
    }
    if (allowed) {
      return untrack(() => connections.watch(id));
    }
  });

  onMount(() => {
    // Display-only clock for expiry countdown; never triggers network requests.
    const clock = setInterval(() => (now = new Date()), 1000);
    return () => clearInterval(clock);
  });

  async function createCode() {
    if (!admin || busy) return;
    const listIds = selectedLists.length ? selectedLists : editableLists.map((l) => l.id);
    if (!listIds.length) {
      error = 'Select at least one editable list before creating a connection code.';
      showListPicker = true;
      return;
    }
    busy = true;
    error = null;
    try {
      pairing = await post<Pairing>('/agent-connections/pairings', {
        account_id: entry.account.id,
        label: label.trim() || 'My computer',
        list_ids: listIds,
      });
      showCode = false;
      void connections.load(entry.account.id);
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not create a connection code. Try again.';
    } finally {
      busy = false;
    }
  }

  async function copyText(text: string, what: string) {
    try {
      await navigator.clipboard.writeText(text);
      copied = what;
      setTimeout(() => (copied = copied === what ? null : copied), 1800);
    } catch {
      board.flash('Copy failed. Select the text and copy it by hand.');
    }
  }

  async function revokeConnection(id: string) {
    if (!admin || revokeBusy) return;
    revokeBusy = true;
    error = null;
    try {
      await connections.revoke(entry.account.id, id);
      confirmRevoke = null;
      if (pairing?.connection.id === id) pairing = null;
    } catch (e) {
      error = e instanceof Error ? e.message : 'Could not disconnect. Try again.';
    } finally {
      revokeBusy = false;
    }
  }

  async function setDelivery(next: Wake) {
    if (!admin || deliveryBusy) return;
    if (next === 'push' && !isReady) return;
    deliveryBusy = true;
    error = null;
    try {
      await patch(`/accounts/${entry.account.id}`, { wake: next });
      const known = board.accounts[entry.account.id];
      if (known) known.wake = next;
      onchanged();
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    } finally {
      deliveryBusy = false;
    }
  }

  const DELIVERY_LABELS: Record<Wake, string> = {
    push: 'Automatic local delivery',
    pull: 'Scheduled check-in from its own app',
    manual: 'Manual hand-off (Copy brief)',
  };

  const nextTask = $derived(plan?.leases[0] ?? plan?.next[0] ?? null);
</script>

<div class="setup-pane">
  <div class="setup-main">
    <!-- Plain-Language Callout -->
    {#if !allowed}
      <div class="callout neutral" role="status">
        <span class="callout-icon" aria-hidden="true"><Icon name="info" size={16} /></span>
        <div>
          <h3>Connection status is private</h3>
          <p>Connection status is not shared with your access. It is unknown, not offline.</p>
        </div>
      </div>
    {:else if data?.error}
      <div class="callout warn" role="alert">
        <span class="callout-icon" aria-hidden="true"><Icon name="alert" size={16} /></span>
        <div>
          <h3>Connection status unknown</h3>
          <p>{data.error}</p>
          <button
            class="secondary small-btn"
            onclick={() => {
              error = null;
              void connections.load(entry.account.id);
            }}>Check again</button
          >
        </div>
      </div>
    {:else if step3Done}
      <div class="callout ok" role="status">
        <span class="callout-icon" aria-hidden="true"><Icon name="check" size={16} /></span>
        <div>
          <h3>{entry.account.display_name} is ready</h3>
          <p>Your computer connection is verified and automatic local delivery is active.</p>
        </div>
      </div>
    {:else if entry.wake === 'pull'}
      <div class="callout neutral" role="status">
        <span class="callout-icon" aria-hidden="true"><Icon name="clock" size={16} /></span>
        <div>
          <h3>{entry.account.display_name} checks in on its own schedule</h3>
          <p>Connect a computer below if you want Slate to deliver tasks and chat mentions automatically.</p>
        </div>
      </div>
    {:else}
      <div class="callout warn" role="status" data-purpose="setup-callout">
        <span class="callout-icon" aria-hidden="true"><Icon name="alert" size={16} /></span>
        <div>
          <h3>{entry.account.display_name} cannot answer tasks or chat mentions yet</h3>
          <p>Finish the steps below to verify your computer connection.</p>
        </div>
      </div>
    {/if}

    <!-- 3-Step Interactive Onboarding Checklist -->
    <div class="checklist" data-purpose="onboarding-checklist">
      <!-- Step 1: Account Created -->
      <section class="step done" aria-label="Step 1: Agent account created">
        <span class="step-badge done" aria-hidden="true"><Icon name="check" size={14} /></span>
        <div class="step-body">
          <div class="step-title">1. Agent account created</div>
          <p class="step-desc muted">{accessSummary}</p>
        </div>
      </section>

      <!-- Step 2: Connect Your Computer -->
      <section
        class="step"
        class:active={activeStep === 2}
        class:done={step2Done}
        aria-label="Step 2: Connect your computer"
      >
        <span class="step-badge" class:done={step2Done} class:active={activeStep === 2} aria-hidden="true">
          {#if step2Done}<Icon name="check" size={14} />{:else}2{/if}
        </span>
        <div class="step-body">
          <div class="step-title">Connect your computer</div>
          {#if !allowed}
            <p class="step-desc muted">Only workspace admins can pair or manage computer connections.</p>
          {:else if step2Done && !pairingWaiting}
            {@const latestStatus = latest ? connectionStatus(latest, now) : null}
            <p class="step-desc muted">
              Connected as <b>{latest?.label ?? 'My computer'}</b> · {latestStatus?.label ?? 'Connected'}.
              {#if latest?.last_seen_at}Last checked {ago(latest.last_seen_at, now)}.{/if}
            </p>
            {#if admin}
              <div class="step-actions">
                <button class="secondary" onclick={() => (showConnections = !showConnections)}>
                  {showConnections ? 'Hide connections' : `Manage connections (${rows.length})`}
                </button>
                <button class="secondary" disabled={busy} onclick={() => void createCode()}>
                  {busy ? 'Creating…' : 'Create a new code'}
                </button>
              </div>
            {/if}
          {:else}
            <p class="step-desc muted">Run the connector on the computer where your agent lives.</p>

            {#if pairingWaiting && pairing}
              <div class="pairing-box" role="status" aria-live="polite">
                <div class="pairing-status">
                  <b>Waiting for your computer</b>
                  <span class="muted">
                    Expires in {Math.max(0, Math.ceil((Date.parse(pairing.expires_at) - now.getTime()) / 1000))}s
                  </span>
                </div>
                <ol class="guide-steps">
                  <li>
                    <b>Install the Slate connector</b> on the computer where your agent runs. Your model keys stay on your computer, never in Slate.
                  </li>
                  <li>
                    <b>Run this command in a terminal on that computer:</b>
                    <div class="code-row">
                      <pre><code>{command}</code></pre>
                      <button class="secondary" type="button" onclick={() => void copyText(command, 'cmd')}>
                        {copied === 'cmd' ? 'Copied' : 'Copy command'}
                      </button>
                    </div>
                  </li>
                  <li>
                    <b>Paste this one-time code when prompted:</b>
                    <div class="code-row">
                      <input
                        aria-label="Connection code"
                        type={showCode ? 'text' : 'password'}
                        value={pairing.code}
                        readonly
                        autocomplete="off"
                        spellcheck="false"
                      />
                      <button
                        class="secondary"
                        type="button"
                        aria-pressed={showCode}
                        onclick={() => (showCode = !showCode)}
                      >
                        {showCode ? 'Hide code' : 'Show code'}
                      </button>
                      <button
                        class="secondary"
                        type="button"
                        onclick={() => void copyText(pairing!.code, 'code')}
                      >
                        {copied === 'code' ? 'Copied' : 'Copy code'}
                      </button>
                    </div>
                    <p class="muted small">
                      Single-use, expires at {fullStamp(pairing.expires_at)}. Keep it private — this code is never saved after you leave.
                    </p>
                  </li>
                  <li>
                    <b>Finish the terminal prompts</b> to choose your agent runtime and folder. This step checks off automatically once connected.
                  </li>
                </ol>
                <div class="step-actions">
                  <button class="secondary" type="button" disabled={busy} onclick={() => void createCode()}>
                    {busy ? 'Creating…' : 'Create a new code'}
                  </button>
                  {#if admin && rows.length}
                    <button class="secondary" type="button" onclick={() => (showConnections = !showConnections)}>
                      {showConnections ? 'Hide connections' : `Manage connections (${rows.length})`}
                    </button>
                  {/if}
                </div>
              </div>
            {:else if pairing && pairingIsExpired}
              <div class="pairing-box" role="status">
                <b>Code expired</b>
                <p class="muted small">Create a new connection code and enter it in the terminal on your agent's computer.</p>
                <button class="primary" type="button" disabled={busy} onclick={() => void createCode()}>
                  {busy ? 'Creating…' : 'Create a new code'}
                </button>
              </div>
            {:else if admin}
              {#if showListPicker}
                <div class="inline-config">
                  <label class="field">
                    <span>Computer label</span>
                    <input bind:value={label} placeholder="My laptop" maxlength="80" disabled={busy} />
                  </label>
                  <div class="field">
                    <span>Lists this connection can reach</span>
                    <div class="list-grid" role="group" aria-label="Connection lists">
                      {#each editableLists as l (l.id)}
                        <label class="list-opt">
                          <input type="checkbox" bind:group={selectedLists} value={l.id} />
                          <span>{l.name}</span>
                        </label>
                      {/each}
                    </div>
                  </div>
                </div>
              {/if}
              <div class="step-actions">
                <button
                  class="primary"
                  type="button"
                  disabled={busy}
                  onclick={() => void createCode()}
                >
                  {busy ? 'Creating…' : 'Create connection code'}
                </button>
                {#if editableLists.length > 0}
                  <button
                    class="secondary"
                    type="button"
                    onclick={() => (showListPicker = !showListPicker)}
                  >
                    {showListPicker ? 'Hide options' : 'Choose lists & label'}
                  </button>
                {/if}
              </div>
            {/if}
          {/if}

          {#if showConnections && rows.length}
            <ul class="conn-list" aria-label="Connections for {entry.account.display_name}">
              {#each rows as row (row.id)}
                {@const st = connectionStatus(row, now)}
                <li class="conn-item">
                  <div class="conn-row">
                    <div>
                      <b>{row.label}</b>
                      <span class="conn-state muted">· {st.label}</span>
                      <p class="muted small">{st.detail}</p>
                      {#if row.verified_at}
                        <p class="muted small">Last verified test: {fullStamp(row.verified_at)}</p>
                      {/if}
                    </div>
                    {#if admin && row.state !== 'revoked'}
                      <div class="conn-actions">
                        {#if confirmRevoke === row.id}
                          <button
                            class="danger-btn"
                            disabled={revokeBusy}
                            onclick={() => void revokeConnection(row.id)}
                          >
                            {revokeBusy ? 'Disconnecting…' : 'Revoke access'}
                          </button>
                          <button class="secondary" disabled={revokeBusy} onclick={() => (confirmRevoke = null)}>
                            Cancel
                          </button>
                        {:else}
                          <button class="secondary" onclick={() => (confirmRevoke = row.id)}>
                            Disconnect
                          </button>
                        {/if}
                      </div>
                    {/if}
                  </div>
                </li>
              {/each}
            </ul>
          {/if}

          {#if error}<p class="bad" role="alert">{error}</p>{/if}
        </div>
      </section>

      <!-- Step 3: Verify Connection & Enable Delivery -->
      <section
        class="step"
        class:active={activeStep === 3}
        class:done={step3Done}
        class:locked={!step2Done}
        aria-label="Step 3: Verify connection and enable delivery"
      >
        <span class="step-badge" class:done={step3Done} class:active={activeStep === 3} aria-hidden="true">
          {#if step3Done}<Icon name="check" size={14} />{:else}3{/if}
        </span>
        <div class="step-body">
          <div class="step-title">Verify connection &amp; enable delivery</div>

          {#if !step2Done}
            <div class="toggle-row">
              <button
                type="button"
                class="toggle-switch"
                aria-pressed="false"
                disabled
                title="Unlocks after connection test passes"
              >
                <span class="knob"></span>
              </button>
              <span class="muted small">Automatic local delivery (unlocks after connection test passes)</span>
            </div>
          {:else if !isReady}
            {@const st = latest ? connectionStatus(latest, now) : null}
            <p class="step-desc muted">
              {st?.detail ?? 'Run the connection test on your computer. Automatic local delivery turns on as soon as the test passes.'}
            </p>
            <div class="toggle-row">
              <button
                type="button"
                class="toggle-switch"
                aria-pressed="false"
                disabled
                title="Unlocks after connection test passes"
              >
                <span class="knob"></span>
              </button>
              <span class="muted small">Waiting for connection test to pass…</span>
            </div>
          {:else}
            <div class="toggle-row">
              <button
                type="button"
                class="toggle-switch"
                class:on={entry.wake === 'push'}
                aria-pressed={entry.wake === 'push'}
                aria-label="Automatic local delivery"
                disabled={!admin || deliveryBusy}
                onclick={() => void setDelivery(entry.wake === 'push' ? 'manual' : 'push')}
              >
                <span class="knob"></span>
              </button>
              <span class="small">
                {entry.wake === 'push'
                  ? 'Automatic local delivery is active'
                  : 'Automatic local delivery is paused'}
              </span>
            </div>
          {/if}

          {#if !privatePresence}
            <div class="delivery-row">
              <span class="muted small">Delivery mode:</span>
              {#if admin}
                <select
                  aria-label="How {entry.account.display_name} receives tasks"
                  value={entry.wake}
                  disabled={deliveryBusy}
                  onchange={(e) => void setDelivery(e.currentTarget.value as Wake)}
                >
                  <option value="push" disabled={!isReady}>
                    {DELIVERY_LABELS.push}{isReady ? '' : ' (verify connection first)'}
                  </option>
                  <option value="pull">{DELIVERY_LABELS.pull}</option>
                  <option value="manual">{DELIVERY_LABELS.manual}</option>
                </select>
              {:else}
                <span class="small">{DELIVERY_LABELS[entry.wake ?? 'push']}</span>
              {/if}
              {#if entry.wake === 'pull'}
                <button
                  type="button"
                  class="link small"
                  onclick={() => (showScheduleGuide = !showScheduleGuide)}
                >
                  {showScheduleGuide ? 'Hide setup guide' : 'Setup guide'}
                </button>
              {/if}
            </div>

            {#if entry.wake === 'pull' && showScheduleGuide}
              <div class="inline-guide">
                <p class="muted small">
                  Configure a recurring schedule in {entry.account.display_name}'s app (for example every morning) to check Slate for assigned tasks, send progress updates while working, and mark each task done or ready for review when finished.
                </p>
              </div>
            {/if}
          {/if}
        </div>
      </section>
    </div>
  </div>

  <!-- Compact Bottom Strip: Recent Activity + Next Up preview -->
  <footer class="activity-strip" data-purpose="recent-activity-strip">
    <div class="strip-item">
      <span class="strip-label">Recent activity</span>
      <span class="sep">·</span>
      {#if recentEvent}
        <span>{ago(recentEvent.at, now)} · {verb(recentEvent, { ...ctx, now })}</span>
      {:else}
        <span class="muted">No activity yet</span>
      {/if}
    </div>
    {#if nextTask}
      <div class="strip-item">
        <span class="strip-label">Next up</span>
        <span class="sep">·</span>
        <button class="link small" onclick={() => board.open(nextTask.item_id)}>
          {nextTask.title ?? nextTask.item_id}
        </button>
      </div>
    {/if}
  </footer>
</div>

<style>
  .setup-pane {
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 20px;
    flex: 1;
    min-height: 0;
  }
  .setup-main {
    display: flex;
    flex-direction: column;
    gap: 16px;
    max-width: 760px;
  }
  .callout {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    padding: 14px 16px;
    border-radius: var(--radius-lg);
    border: 1px solid var(--line);
    background: var(--panel);
  }
  .callout.warn {
    background: color-mix(in srgb, var(--warning) 10%, var(--panel));
    border-color: color-mix(in srgb, var(--warning) 40%, var(--line));
  }
  .callout.ok {
    background: color-mix(in srgb, var(--success) 10%, var(--panel));
    border-color: color-mix(in srgb, var(--success) 40%, var(--line));
  }
  .callout-icon {
    width: 22px;
    height: 22px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    flex: none;
    margin-top: 1px;
    background: var(--chip);
    color: var(--muted);
  }
  .callout.warn .callout-icon {
    background: color-mix(in srgb, var(--warning) 20%, transparent);
    color: var(--today-ink);
  }
  .callout.ok .callout-icon {
    background: color-mix(in srgb, var(--success) 20%, transparent);
    color: var(--done-ink);
  }
  .callout h3 {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
    color: var(--text);
  }
  .callout p {
    margin: 3px 0 0;
    font-size: 13px;
    color: var(--muted);
  }
  .checklist {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .step {
    display: flex;
    align-items: flex-start;
    gap: 14px;
    padding: 14px 18px;
    border-radius: var(--radius-lg);
    border: 1px solid var(--line);
    background: var(--card);
    transition: border-color var(--dur-1) var(--ease);
  }
  .step.active {
    border: 2px solid var(--accent);
    background: color-mix(in srgb, var(--accent) 4%, var(--card));
  }
  .step.locked {
    background: var(--panel);
    opacity: 0.78;
  }
  .step-badge {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    display: grid;
    place-items: center;
    font-size: 12px;
    font-weight: 600;
    flex: none;
    margin-top: 1px;
    background: var(--chip);
    color: var(--muted);
  }
  .step-badge.done {
    background: color-mix(in srgb, var(--success) 20%, transparent);
    color: var(--done-ink);
  }
  .step-badge.active {
    background: var(--accent-fill);
    color: var(--on-accent-fill);
  }
  .step-body {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .step-title {
    font-size: 14px;
    font-weight: 600;
    color: var(--text);
  }
  .step-desc {
    margin: 0;
    font-size: 13px;
  }
  .step-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-top: 2px;
  }
  .pairing-box {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px 14px;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--panel);
  }
  .pairing-status {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 13px;
  }
  .guide-steps {
    margin: 0;
    padding-left: 18px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    font-size: 13px;
  }
  .code-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-top: 6px;
  }
  .code-row pre {
    flex: 1;
    min-width: 180px;
    margin: 0;
    padding: 8px 10px;
    border-radius: var(--radius);
    background: var(--chip);
    font-size: 12px;
    overflow-x: auto;
  }
  .code-row input {
    flex: 1;
    min-width: 180px;
    padding: 6px 10px;
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    background: var(--bg);
    color: var(--text);
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 12px;
  }
  .inline-config {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 10px 12px;
    border-radius: var(--radius);
    border: 1px solid var(--line);
    background: var(--panel);
  }
  .list-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: 4px 10px;
    max-height: 140px;
    overflow-y: auto;
    padding: 6px 8px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--card);
  }
  .list-opt {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: var(--fs-sm);
    min-width: 0;
  }
  .list-opt span {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .conn-list {
    list-style: none;
    margin: 4px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .conn-item {
    padding: 10px 12px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--panel);
  }
  .conn-row {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .conn-actions {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .toggle-row {
    display: flex;
    align-items: center;
    gap: 10px;
  }
  .toggle-switch {
    width: 36px;
    height: 20px;
    border-radius: var(--radius-pill);
    border: 0;
    padding: 2px;
    background: var(--line-strong);
    display: flex;
    align-items: center;
    cursor: pointer;
    transition: background var(--dur-1) var(--ease);
    flex: none;
  }
  .toggle-switch:disabled {
    cursor: not-allowed;
    opacity: 0.65;
  }
  .toggle-switch.on {
    background: var(--accent-fill);
    justify-content: flex-end;
  }
  .toggle-switch .knob {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: var(--on-accent-fill);
  }
  .delivery-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 4px;
  }
  .delivery-row select {
    max-width: 100%;
  }
  .inline-guide {
    padding: 10px 12px;
    border-radius: var(--radius);
    background: var(--panel);
    border: 1px solid var(--line);
  }
  .activity-strip {
    margin-top: auto;
    padding-top: 12px;
    border-top: 1px solid var(--line);
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 16px;
    font-size: var(--fs-sm);
    color: var(--muted);
  }
  .strip-item {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
  }
  .strip-label {
    font-weight: 600;
    color: var(--text);
    white-space: nowrap;
  }
  .sep {
    color: var(--faint);
  }
  .small {
    font-size: var(--fs-sm);
    margin: 0;
  }
  .bad {
    color: var(--danger-ink);
    margin: 0;
    font-size: var(--fs-sm);
  }
  .secondary,
  .danger-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    background: var(--panel);
    color: var(--text);
    font: inherit;
    font-size: 13px;
    cursor: pointer;
    white-space: nowrap;
  }
  .secondary:hover {
    background: var(--card-hover);
  }
  .small-btn {
    margin-top: 8px;
  }
  .danger-btn {
    background: var(--danger-fill);
    border-color: var(--danger);
    color: #fff;
  }
</style>
