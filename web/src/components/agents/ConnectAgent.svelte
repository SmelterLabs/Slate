<script lang="ts">
  // Explicit local, app/API or manual setup. New identities begin guest/manual;
  // only the local executor's successful test can establish readiness.
  import { onMount, tick, untrack } from 'svelte';
  import { get, patch, post, put } from '../../lib/api';
  import { handleFrom, HANDLE_RE, SCOPES, snippets, type CreatedToken, type Scope, type SnippetKey } from '../../lib/agentkit';
  import { board } from '../../lib/store.svelte';
  import type { Account } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import PairingSetup from './PairingSetup.svelte';
  import { canManageConnections, type Pairing } from '../../lib/connections';
  import { listLevel } from '../../lib/permissions';
  import { trapFocus } from '../../lib/focustrap';

  let {
    agents,
    preset = null,
    onclose,
    oncreated,
  }: {
    agents: Account[];
    preset?: string | null;
    onclose: () => void;
    oncreated: () => void;
  } = $props();

  // The dialog opens on a preset and then belongs to the person: read the props once.
  const start = untrack(() => ({ preset, first: agents[0]?.id ?? '' }));
  let step = $state<1 | 2>(1);
  let mode = $state<'new' | 'existing'>(start.preset ? 'existing' : 'new');
  let method = $state<'local' | 'mcp' | 'manual' | null>(null);
  let createdAccount = $state<Account | null>(null);
  let pairing = $state<Pairing | null>(null);
  let manualDone = $state(false);
  let dialog: HTMLDivElement;
  onMount(() => {
    dialog.querySelector<HTMLInputElement>('input')?.focus();
  });
  let name = $state('');
  let handle = $state('');
  let handleEdited = $state(false);
  let pick = $state<string>(start.preset ?? start.first);
  let scope = $state<Scope>('write');
  let label = $state('');
  // Reach: the agent's role, and optionally a token narrowed to some lists (service/access.py).
  let agentRole = $state<'member' | 'guest'>('guest');
  let reach = $state<'all' | 'some'>('some');
  let reachLists = $state<string[]>([]);
  let reachLevel = $state<'view' | 'comment' | 'edit'>('edit');
  const allLists = $derived(board.sections.flatMap((sec) => board.listsOf(sec.id).filter((l) => listLevel(board.me?.access, l.id) === 'edit').map((l) => ({ id: l.id, name: `${sec.name} › ${l.name}` }))));
  let busy = $state(false);
  let error = $state<string | null>(null);
  let made = $state<{ token: CreatedToken; handle: string } | null>(null);
  let tab = $state<SnippetKey>('claude');
  let copied = $state<string | null>(null);

  const METHOD_LABELS: Record<'local' | 'mcp' | 'manual', string> = {
    local: 'Let Slate start my agent',
    mcp: 'Let my agent use Slate',
    manual: 'I will pass tasks to it myself',
  };

  const activeStep = $derived<1 | 2 | 3>(pairing || made || manualDone ? 3 : step);
  const selectedAgent = $derived(agents.find((a) => a.id === pick) ?? null);
  const suggested = $derived(handleEdited ? handle : handleFrom(name));
  const handleOk = $derived(HANDLE_RE.test(suggested));
  const summaryName = $derived(
    mode === 'existing'
      ? selectedAgent
        ? `${selectedAgent.display_name} (@${selectedAgent.handle})`
        : ''
      : name.trim()
        ? `${name.trim()} (@${suggested})`
        : '',
  );

  $effect(() => {
    // A submitted form may have scrolled to its footer. Each result starts at its heading.
    if (pairing?.connection.id || made || manualDone) {
      void tick().then(() => {
        dialog.scrollTop = 0;
        dialog.querySelector<HTMLHeadingElement>('h2')?.focus({ preventScroll: true });
      });
    }
  });

  const isNewMcpGuest = $derived(method === 'mcp' && mode === 'new' && agentRole === 'guest');
  const needsLists = $derived(method !== null && (method !== 'mcp' || reach === 'some' || isNewMcpGuest));
  const canAdvanceStep1 = $derived(
    !busy && method !== null && canManageConnections(board.me) &&
      (mode === 'existing' ? !!pick : name.trim() !== '' && handleOk),
  );
  const canSubmit = $derived(
    canAdvanceStep1 && (!needsLists || reachLists.length > 0),
  );
  const step1Hint = $derived(
    !method
      ? 'Choose how to connect to continue'
      : mode === 'existing'
        ? !pick
          ? 'Pick an agent to continue'
          : null
        : name.trim() === ''
          ? 'Enter a name to continue'
          : !handleOk
            ? 'Enter a valid handle to continue'
            : null,
  );
  const step2Hint = $derived(
    busy
      ? null
      : needsLists && reachLists.length === 0
        ? 'Pick at least 1 list to continue'
        : null,
  );
  const kit = $derived(made ? snippets(location.origin, made.token.token, made.handle) : []);
  const shown = $derived(kit.find((s) => s.key === tab) ?? kit[0]);

  function goToStep(next: 1 | 2) {
    if (next === 1 && (busy || createdAccount)) return;
    if (next === 2 && !canAdvanceStep1) return;
    error = null;
    step = next;
    void tick().then(() => {
      if (!dialog) return;
      dialog.scrollTop = 0;
      const first = dialog.querySelector<HTMLElement>(
        next === 2
          ? '.ca-step-body input:not(:disabled), .ca-step-body select:not(:disabled), .ca-step-body button:not(:disabled)'
          : '.ca-step-body input:checked, .ca-step-body input:not(:disabled)',
      );
      (first ?? dialog.querySelector<HTMLHeadingElement>('h2'))?.focus({ preventScroll: true });
    });
  }

  function onFormSubmit(e: SubmitEvent) {
    if (step === 1) {
      e.preventDefault();
      if (canAdvanceStep1) goToStep(2);
      return;
    }
    void submit(e);
  }

  function onTabKey(e: KeyboardEvent, index: number) {
    if (!kit.length) return;
    let next = index;
    if (e.key === 'ArrowRight') next = (index + 1) % kit.length;
    else if (e.key === 'ArrowLeft') next = (index - 1 + kit.length) % kit.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = kit.length - 1;
    else return;
    e.preventDefault();
    const target = kit[next];
    tab = target.key;
    void tick().then(() => {
      dialog?.querySelector<HTMLButtonElement>(`#snippet-tab-${target.key}`)?.focus();
    });
  }

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    if (!canSubmit) return;
    busy = true;
    error = null;
    try {
      let account: Account;
      if (createdAccount) {
        account = createdAccount;
      } else if (mode === 'new') {
        account = await post<Account>('/accounts', {
          handle: suggested,
          display_name: name.trim(),
          kind: 'agent',
          role: method === 'mcp' ? agentRole : 'guest',
          wake: 'manual',
        });
        // Keep the account after a later failure: retry must not create a duplicate.
        createdAccount = account;
        board.accounts[account.id] = account;
      } else {
        account = agents.find((a) => a.id === pick)!;
      }
      // Only NEW accounts get shares here. Existing agents must already have access.
      if (createdAccount && (method !== 'mcp' || agentRole === 'guest')) {
        for (const id of reachLists) {
          await put('/shares', { account_id: account.id, scope_kind: 'list', scope_id: id, level: method === 'mcp' ? reachLevel : 'edit' });
        }
      }
      if (method === 'local') {
        pairing = await post<Pairing>('/agent-connections/pairings', {
          account_id: account.id, label: label.trim() || 'My computer', list_ids: reachLists,
        });
        oncreated();
        return;
      }
      if (method === 'manual') {
        if (mode === 'existing') {
          await patch(`/accounts/${account.id}`, { wake: 'manual' });
          const accounts = await get<Account[]>('/accounts');
          if (accounts.find((a) => a.id === account.id)?.wake !== 'manual') {
            throw new Error('The delivery change could not be confirmed. Try again.');
          }
        }
        manualDone = true;
        oncreated();
        return;
      }
      const limited = (reach === 'some' || (mode === 'new' && agentRole === 'guest')) && reachLists.length;
      const token = await post<CreatedToken>(`/accounts/${account.id}/tokens`, {
        scopes: [scope],
        label: label.trim() || null,
        ...(limited ? { limit: { list_ids: reachLists, level: reachLevel } } : {}),
      });
      made = { token, handle: account.handle };
      oncreated();
    } catch (err) {
      error = err instanceof Error ? err.message : String(err);
    } finally {
      busy = false;
    }
  }

  async function copy(text: string, what: string) {
    try {
      await navigator.clipboard.writeText(text);
      copied = what;
      setTimeout(() => (copied = copied === what ? null : copied), 1600);
    } catch {
      board.flash('Copy failed: select the text and copy it by hand');
    }
  }
</script>

<button class="drawer-scrim" aria-label="Close" tabindex="-1" onclick={onclose}></button>
<div bind:this={dialog} class="settings connect-agent" role="dialog" aria-label="Add my agent" aria-modal="true" use:trapFocus={{ onescape: onclose }}>
  <div class="drawer-top">
    <h2 tabindex="-1">{made ? `Connect @${made.handle}` : 'Add my agent'}</h2>
    <button class="icon" aria-label="Close" onclick={onclose}><Icon name="x" size={16} /></button>
  </div>

  {#if !canManageConnections(board.me)}
    <p role="status">An account manager must connect agents. Your access does not allow this.</p>
  {:else}
    <nav class="wizard-steps" aria-label="Setup progress">
      <ol>
        <li class="wizard-step" class:done={activeStep > 1} class:current={activeStep === 1} aria-current={activeStep === 1 ? 'step' : undefined}>
          <span class="step-badge" aria-hidden="true">
            {#if activeStep > 1}<Icon name="check" size={12} />{:else}1{/if}
          </span>
          <span>Method</span>
        </li>
        <li class="step-line" aria-hidden="true"></li>
        <li class="wizard-step" class:done={activeStep > 2} class:current={activeStep === 2} aria-current={activeStep === 2 ? 'step' : undefined}>
          <span class="step-badge" aria-hidden="true">
            {#if activeStep > 2}<Icon name="check" size={12} />{:else}2{/if}
          </span>
          <span>Access</span>
        </li>
        <li class="step-line" aria-hidden="true"></li>
        <li class="wizard-step" class:current={activeStep === 3} aria-current={activeStep === 3 ? 'step' : undefined}>
          <span class="step-badge" aria-hidden="true">3</span>
          <span>Connect</span>
        </li>
      </ol>
    </nav>

    {#if pairing}
      <PairingSetup initial={pairing} onnew={async () => {
        const next = await post<Pairing>('/agent-connections/pairings', {
          account_id: pairing!.connection.account_id, label: label.trim() || 'My computer', list_ids: reachLists,
        });
        pairing = next;
        return next;
      }} />
      <div class="inline end"><button class="primary" onclick={onclose}>Done</button></div>
    {:else if manualDone}
      <section class="ca-done" aria-label="Manual agent added">
        <p role="status">{mode === 'new' ? 'Agent account added.' : 'Agent set to manual delivery.'} No local executor was connected and no token was created.</p>
        <p>Assign a task, then use Copy brief on its card and pass it to the agent yourself. Creating an account does not install or start an agent.</p>
        <div class="inline end"><button class="primary" onclick={onclose}>Done</button></div>
      </section>
    {:else if !made}
      <form class="ca-form" aria-label="Agent setup" onsubmit={onFormSubmit}>
        {#if step === 1}
          <div class="ca-step-body">
            <fieldset class="scopes" disabled={!!createdAccount || busy}>
              <legend>How would you like to use your agent?</legend>
              <label class="scope" class:on={method === 'local'}><input type="radio" bind:group={method} value="local" /><span><b>Let Slate start my agent</b><br /><span class="muted">Connect an agent already installed on your computer.</span></span></label>
              <label class="scope" class:on={method === 'mcp'}><input type="radio" bind:group={method} value="mcp" /><span><b>Let my agent use Slate</b><br /><span class="muted">Add Slate to its app with an API token or MCP connector.</span></span></label>
              <label class="scope" class:on={method === 'manual'}><input type="radio" bind:group={method} value="manual" /><span><b>I will pass tasks to it myself</b><br /><span class="muted">Copy task briefs by hand. No token or local connection.</span></span></label>
            </fieldset>

            {#if method}
              <fieldset class="scopes" disabled={!!createdAccount || busy}>
                {#if agents.length}
                  <div class="ca-seg" role="radiogroup" aria-label="Account">
                    <label><input type="radio" bind:group={mode} value="new" /> New agent</label>
                    <label><input type="radio" bind:group={mode} value="existing" /> Existing agent</label>
                  </div>
                {/if}

                {#if mode === 'new'}
                  <div class="ca-identity">
                    <label class="field">
                      <span>Name <span class="req" aria-hidden="true">*</span></span>
                      <input bind:value={name} placeholder="Research bot" maxlength="100" required />
                    </label>
                    <label class="field">
                      <span>Handle <span class="req" aria-hidden="true">*</span> <small class="muted">for @mentions</small></span>
                      <input
                        value={suggested}
                        oninput={(e) => {
                          handle = e.currentTarget.value;
                          handleEdited = true;
                        }}
                        placeholder="research-bot"
                        maxlength="32"
                        required
                        aria-invalid={suggested !== '' && !handleOk}
                      />
                    </label>
                  </div>
                  {#if suggested !== '' && !handleOk}
                    <small class="bad">2–32 characters: a lowercase letter, then letters, digits, - or _.</small>
                  {/if}
                {:else}
                  <label class="field">
                    <span>Agent</span>
                    <select bind:value={pick}>
                      {#each agents as a (a.id)}<option value={a.id}>{a.display_name} (@{a.handle})</option>{/each}
                    </select>
                  </label>
                {/if}
              </fieldset>
            {/if}
          </div>

          <div class="ca-footer">
            <button type="button" class="secondary" onclick={onclose}>Cancel</button>
            <div class="ca-actions">
              {#if step1Hint}<span class="muted small ca-hint" role="status" aria-live="polite">{step1Hint}</span>{/if}
              <button type="button" class="primary" disabled={!canAdvanceStep1} onclick={() => goToStep(2)}>Next</button>
            </div>
          </div>
        {:else}
          <div class="ca-step-body">
            <div class="ca-summary">
              <span class="ca-summary-text">
                {method ? METHOD_LABELS[method] : ''}{#if summaryName}<span class="muted ca-dot">·</span>{summaryName}{/if}
              </span>
              <button type="button" class="link small" disabled={!!createdAccount || busy} onclick={() => goToStep(1)}>Edit</button>
            </div>

            {#if createdAccount}
              <p class="muted small">@{createdAccount.handle} has been added. Retry finishes this setup without creating another account.</p>
            {/if}

            {#if method === 'mcp'}
              <fieldset class="scopes" disabled={busy}>
                <legend>What it may do</legend>
                {#each SCOPES as s (s.key)}
                  <label class="scope" class:on={scope === s.key}>
                    <input type="radio" bind:group={scope} value={s.key} />
                    <span><b>{s.label}</b> <span class="muted">{s.text}</span></span>
                  </label>
                {/each}
              </fieldset>
            {/if}

            <fieldset class="scopes reach" disabled={busy}>
              <legend>What it can reach</legend>
              {#if method === 'mcp' && mode === 'new' && !createdAccount}
                <label class="field">
                  <span>Role</span>
                  <select aria-label="Agent role" bind:value={agentRole}>
                    <option value="guest">Guest: only the lists picked below</option>
                    <option value="member">Member: every list that is not private</option>
                  </select>
                </label>
              {/if}

              {#if method === 'mcp' && !isNewMcpGuest}
                <label class="scope" class:on={reach === 'all'}>
                  <input type="radio" bind:group={reach} value="all" />
                  <span><b>Everything its role allows</b> <span class="muted">the account's own access</span></span>
                </label>
                <label class="scope" class:on={reach === 'some'}>
                  <input type="radio" bind:group={reach} value="some" />
                  <span><b>Only some lists</b> <span class="muted">this token cannot see or touch anything else</span></span>
                </label>
              {/if}

              {#if needsLists}
                <div class="reach-box">
                  <div class="reach-box-head">
                    <span class="reach-title">Selected lists <span class="muted">(Required)</span></span>
                    {#if method === 'mcp'}
                      <label class="reach-level">
                        <span class="muted small">At most</span>
                        <select aria-label="Token level" bind:value={reachLevel}>
                          <option value="view">View</option>
                          <option value="comment">Comment</option>
                          <option value="edit">Edit</option>
                        </select>
                      </label>
                    {/if}
                  </div>
                  {#if allLists.length}
                    <div class="reach-lists" role="group" aria-label="Selected lists">
                      {#each allLists as l (l.id)}
                        <label class="reach-list"><input type="checkbox" bind:group={reachLists} value={l.id} /> <span>{l.name}</span></label>
                      {/each}
                    </div>
                  {:else}
                    <p class="muted small">No editable lists available. Create a list or ask for edit access first.</p>
                  {/if}
                </div>
              {/if}
            </fieldset>

            {#if method !== 'manual'}
              <label class="field">
                <span>{method === 'local' ? 'Computer label' : 'Token label'} <small class="muted">which computer or run uses it</small></span>
                <input bind:value={label} placeholder="My laptop" maxlength="80" disabled={busy} />
              </label>
            {/if}

            {#if error}<p class="bad" role="alert">{error}</p>{/if}
          </div>

          <div class="ca-footer">
            <button type="button" class="secondary" disabled={busy || !!createdAccount} onclick={() => goToStep(1)}>Back</button>
            <div class="ca-actions">
              {#if step2Hint}<span class="muted small ca-hint" role="status" aria-live="polite">{step2Hint}</span>{/if}
              <button type="submit" class="primary" disabled={!canSubmit}>{busy ? 'Creating…' : method === 'local' ? 'Create connection code' : method === 'manual' ? 'Add agent' : 'Create token'}</button>
            </div>
          </div>
        {/if}
      </form>
    {:else}
      <section class="ca-done" aria-label="Token">
        <p role="status">Token created. This lets the agent use Slate; it does not set up or test a local executor.</p>
        <p class="once"><Icon name="alert" size={14} /> Copy the token now. Slate stores only a hash and will not show it again.</p>
        <div class="secret">
          <code data-testid="new-token">{made.token.token}</code>
          <button class="secondary" onclick={() => void copy(made!.token.token, 'token')}>
            <Icon name={copied === 'token' ? 'check' : 'copy'} size={14} />
            {copied === 'token' ? 'Copied' : 'Copy'}
          </button>
        </div>

        <div class="tabs" role="tablist" aria-label="Setup">
          {#each kit as s, i (s.key)}
            <button
              id={`snippet-tab-${s.key}`}
              type="button"
              role="tab"
              aria-selected={tab === s.key}
              aria-controls={`snippet-panel-${s.key}`}
              tabindex={tab === s.key ? 0 : -1}
              class:on={tab === s.key}
              onclick={() => (tab = s.key)}
              onkeydown={(e) => onTabKey(e, i)}
            >{s.label}</button>
          {/each}
        </div>
        {#if shown}
          <div class="snippet" id={`snippet-panel-${shown.key}`} role="tabpanel" aria-labelledby={`snippet-tab-${shown.key}`}>
            <div class="snippet-head">
              <p class="muted">{shown.hint}</p>
              <button class="secondary" onclick={() => void copy(shown.code, shown.key)}>
                <Icon name={copied === shown.key ? 'check' : 'copy'} size={14} />
                {copied === shown.key ? 'Copied' : 'Copy'}
              </button>
            </div>
            <pre><code>{shown.code}</code></pre>
          </div>
        {/if}
        <p class="muted small">
          For the MCP work loop, start with <code>slate_work next</code> and set <code>kinds</code> to
          <code>["task"]</code> for cards. An interactive session can claim a card with <code>slate_item report</code>.
          For REST check-in, use <code>GET /api/v1/checkin</code>. See the Agent Quickstart guide.
        </p>
        <div class="inline end"><button class="primary" onclick={onclose}>Done</button></div>
      </section>
    {/if}
  {/if}
</div>

<style>
  .connect-agent {
    width: min(560px, calc(100vw - 16px));
    overscroll-behavior: contain;
    gap: 10px;
  }
  .drawer-top {
    position: sticky;
    top: -14px;
    z-index: 1;
    background: var(--panel);
    padding-block: 4px;
  }
  .wizard-steps {
    padding-bottom: 10px;
    border-bottom: 1px solid var(--line);
  }
  .wizard-steps ol {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: var(--fs-sm);
  }
  .wizard-step {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    color: var(--muted);
    font-weight: 500;
    white-space: nowrap;
  }
  .wizard-step.done {
    color: var(--text);
  }
  .wizard-step.current {
    color: var(--accent-ink);
    font-weight: 600;
  }
  .step-badge {
    width: 20px;
    height: 20px;
    border-radius: var(--radius-pill);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: var(--fs-xs);
    font-weight: 600;
    background: var(--chip);
    border: 1px solid var(--line);
    color: var(--muted);
    flex: none;
  }
  .wizard-step.done .step-badge {
    background: color-mix(in srgb, var(--success) 14%, transparent);
    border-color: color-mix(in srgb, var(--success) 40%, transparent);
    color: var(--done-ink);
  }
  .wizard-step.current .step-badge {
    background: var(--accent-fill);
    border-color: var(--accent-fill);
    color: var(--on-accent-fill);
  }
  .step-line {
    flex: 1;
    height: 1px;
    background: var(--line);
    min-width: 12px;
  }
  .ca-form,
  .ca-done {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .ca-step-body {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .ca-summary {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 7px 10px;
    border-radius: var(--radius);
    background: var(--bg);
    border: 1px solid var(--line);
    font-size: var(--fs-sm);
  }
  .ca-summary-text {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 500;
  }
  .ca-dot {
    margin-inline: 6px;
  }
  .ca-identity {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }
  @media (max-width: 520px) {
    .ca-identity {
      grid-template-columns: 1fr;
    }
  }
  .req {
    color: var(--danger-ink);
  }
  .ca-seg {
    display: flex;
    gap: 16px;
  }
  .ca-seg label {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .scopes {
    border: 0;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 6px;
  }
  .scopes legend {
    font-size: var(--fs-sm);
    font-weight: 600;
    margin-bottom: 4px;
  }
  .scope {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    padding: 7px 10px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--raised);
    cursor: pointer;
    font-size: var(--fs-sm);
  }
  .scope.on {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .scope input {
    margin-top: 3px;
  }
  .reach-box {
    display: grid;
    gap: 8px;
    padding: 10px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--bg);
  }
  .reach-box-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }
  .reach-title {
    font-size: var(--fs-sm);
    font-weight: 600;
  }
  .reach-title .muted {
    font-weight: 400;
  }
  .reach-level {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .reach-level select {
    padding: 3px 6px;
    font-size: var(--fs-sm);
  }
  .reach-lists {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: 6px 10px;
    max-height: 120px;
    overflow-y: auto;
  }
  .reach-list {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: var(--fs-sm);
    padding: 5px 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--raised);
    min-width: 0;
    cursor: pointer;
  }
  .reach-list span {
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .ca-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
    flex-wrap: wrap;
  }
  .ca-actions {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-left: auto;
    flex-wrap: wrap;
    justify-content: flex-end;
  }
  .ca-hint {
    text-align: right;
  }
  .secondary {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 12px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--panel);
    color: var(--text);
    font: inherit;
    cursor: pointer;
    white-space: nowrap;
  }
  .secondary:hover:not(:disabled) {
    background: var(--card-hover);
  }
  .secondary:disabled {
    opacity: 0.5;
  }
  .bad {
    color: var(--danger-ink);
    margin: 0;
  }
  .end {
    justify-content: flex-end;
  }
  .once {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0;
    padding: 8px 10px;
    border-radius: var(--radius);
    background: color-mix(in srgb, var(--prio-high) 14%, transparent);
  }
  .secret {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .secret code {
    flex: 1;
    min-width: 0;
    overflow-wrap: anywhere;
    padding: 8px 10px;
    border-radius: var(--radius);
    background: var(--chip);
    font-size: 13px;
    user-select: all;
  }
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    border-bottom: 1px solid var(--line);
  }
  .tabs button {
    background: none;
    border: 0;
    border-bottom: 2px solid transparent;
    padding: 6px 10px;
    color: var(--muted);
    cursor: pointer;
    font: inherit;
  }
  .tabs button.on {
    color: var(--text);
    border-bottom-color: var(--accent);
  }
  .snippet-head {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    margin-bottom: 6px;
  }
  .snippet-head p {
    flex: 1;
    margin: 0;
    font-size: 12px;
  }
  .snippet pre {
    margin: 0;
    padding: 10px 12px;
    border-radius: var(--radius);
    background: var(--chip);
    overflow-x: auto;
    font-size: 12px;
    line-height: 1.5;
  }
  .small {
    font-size: 12px;
    margin: 0;
  }
</style>
