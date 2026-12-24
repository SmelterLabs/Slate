<script lang="ts">
  // Explicit local, app/API or manual setup. New identities begin guest/manual;
  // only the local executor's successful test can establish readiness.
  import { onMount, tick, untrack } from 'svelte';
  import { patch, post } from '../../lib/api';
  import { handleFrom, HANDLE_RE, SCOPES, snippets, type CreatedToken, type Scope, type SnippetKey } from '../../lib/agentkit';
  import { board } from '../../lib/store.svelte';
  import type { Account } from '../../lib/types';
  import Icon from '../Icon.svelte';
  import PairingSetup from './PairingSetup.svelte';
  import {
    ADAPTER_OPTIONS,
    canConnectPersonalAgent,
    canManageAgent,
    canManageConnections,
    type AdapterKey,
    type Pairing,
  } from '../../lib/connections';
  import { listLevel } from '../../lib/permissions';
  import { trapFocus } from '../../lib/focustrap';

  let {
    agents,
    preset = null,
    intent = null,
    onclose,
    oncreated,
  }: {
    agents: Account[];
    preset?: string | null;
    intent?: 'local' | 'mcp' | 'manual' | null;
    onclose: () => void;
    oncreated: () => void;
  } = $props();

  // The dialog opens on a preset and then belongs to the person: read the props once.
  const isAdmin = $derived(canManageConnections(board.me));
  const isPersonalOnly = $derived(!isAdmin && canConnectPersonalAgent(board.me));
  const canConnect = $derived(isAdmin || isPersonalOnly);
  /** The existing agents this person may connect: all for an admin, a member's own otherwise. */
  const mine = $derived(agents.filter((a) => canManageAgent(board.me, a)));
  const start = untrack(() => ({ preset, intent, first: mine[0]?.id ?? '' }));
  let mode = $state<'new' | 'existing'>(start.preset ? 'existing' : 'new');
  let method = $state<'local' | 'mcp' | 'manual' | null>(start.intent ?? null);
  let adapter = $state<AdapterKey | null>(null);
  let mcpProfile = $state<'core' | 'task-worker' | 'project-collaborator' | 'full'>('project-collaborator');
  const remoteMcpUrl = $derived(
    mcpProfile === 'core'
      ? `${location.origin}/mcp`
      : `${location.origin}/mcp?profile=${mcpProfile}`,
  );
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
  const editableSections = $derived(
    board.sections
      .map((sec) => ({
        id: sec.id,
        name: sec.name,
        lists: board.listsOf(sec.id).filter((l) => listLevel(board.me?.access, l.id) === 'edit'),
      }))
      .filter((sec) => sec.lists.length > 0),
  );
  let selectedSectionId = $state('');
  const activeSection = $derived(
    editableSections.find((s) => s.id === selectedSectionId) ?? editableSections[0] ?? null,
  );
  const activeSectionLists = $derived(activeSection?.lists ?? []);
  const allLists = $derived(
    editableSections.flatMap((sec) => sec.lists.map((l) => ({ id: l.id, name: `${sec.name} › ${l.name}` }))),
  );
  const isNewGuest = $derived(mode === 'new' && (method !== 'mcp' || agentRole === 'guest'));
  const needsReachLists = $derived(
    method === 'local' ||
      (method === 'manual' && mode === 'new') ||
      (method === 'mcp' && (reach === 'some' || isNewGuest)),
  );
  let busy = $state(false);
  let error = $state<string | null>(null);
  let made = $state<{ token: CreatedToken; handle: string } | null>(null);
  let tab = $state<SnippetKey>('claude');
  let copied = $state<string | null>(null);

  $effect(() => {
    // A submitted form may have scrolled to its footer. Each result starts at its heading.
    if (pairing?.connection.id || made || manualDone) {
      void tick().then(() => {
        dialog.scrollTop = 0;
        dialog.querySelector<HTMLHeadingElement>('h2')?.focus({ preventScroll: true });
      });
    }
  });

  $effect(() => {
    if (isNewGuest && activeSection) {
      const allowed = new Set(activeSection.lists.map((l) => l.id));
      if (reachLists.some((id) => !allowed.has(id))) {
        reachLists = reachLists.filter((id) => allowed.has(id));
      }
    }
  });

  const suggested = $derived(handleEdited ? handle : handleFrom(name));
  const handleOk = $derived(HANDLE_RE.test(suggested));
  const canSubmit = $derived(
    !busy && method !== null && canConnect &&
      (mode === 'existing' ? !!pick : name.trim() !== '' && handleOk) &&
      (!needsReachLists || reachLists.length > 0),
  );
  const kit = $derived(made ? snippets(location.origin, made.token.token, made.handle) : []);
  const shown = $derived(kit.find((s) => s.key === tab) ?? kit[0]);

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
        if (isPersonalOnly) {
          account = await post<Account>('/me/agents', {
            handle: suggested,
            display_name: name.trim(),
            wake: method === 'manual' ? 'manual' : 'push',
            ...(reachLists.length
              ? { scope: { list_ids: reachLists, level: method === 'mcp' ? reachLevel : 'edit' } }
              : {}),
          });
        } else {
          account = await post<Account>('/accounts', {
            handle: suggested,
            display_name: name.trim(),
            kind: 'agent',
            role: method === 'mcp' ? agentRole : 'guest',
            wake: 'manual',
            ...(isNewGuest
              ? { initial_shares: { list_ids: reachLists, level: method === 'mcp' ? reachLevel : 'edit' } }
              : {}),
          });
        }
        // Keep the account after a later failure: retry must not create a duplicate.
        createdAccount = account;
        board.accounts[account.id] = account;
      } else {
        account = mine.find((a) => a.id === pick)!;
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
          const saved = await patch<Account>(`/accounts/${account.id}`, { wake: 'manual' });
          if (saved.wake !== 'manual') {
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
      board.fail('Copy failed: select the text and copy it by hand');
    }
  }
</script>

<button class="drawer-scrim" aria-label="Close" tabindex="-1" onclick={onclose}></button>
<div bind:this={dialog} class="settings connect-agent" role="dialog" aria-label="Add my agent" aria-modal="true" use:trapFocus={{ onescape: onclose }}>
  <div class="drawer-top">
    <h2 tabindex="-1">{made ? `Connect @${made.handle}` : 'Add my agent'}</h2>
    <button class="icon" aria-label="Close" onclick={onclose}><Icon name="x" size={16} /></button>
  </div>

  {#if !canConnect}
    <p role="status">An account manager must connect agents, or workspace personal BYO agents must be enabled.</p>
  {:else if pairing}
    <PairingSetup
      initial={pairing}
      initialAdapter={adapter}
      onnew={async () => {
        const next = await post<Pairing>('/agent-connections/pairings', {
          account_id: pairing!.connection.account_id, label: label.trim() || 'My computer', list_ids: reachLists,
        });
        pairing = next;
        return next;
      }}
      onswitched={() => oncreated()}
    />
    <div class="inline end"><button class="primary" onclick={onclose}>Done</button></div>
  {:else if manualDone}
    <section class="ca-done" aria-label="Manual agent added">
      <p role="status">{mode === 'new' ? 'Agent account added.' : 'Agent set to manual delivery.'} No local executor was connected and no token was created.</p>
      <p>Assign a task, then use Copy brief on its card and pass it to the agent yourself. Creating an account does not install or start an agent.</p>
      <button class="primary" onclick={onclose}>Done</button>
    </section>
  {:else if !made}
    <form class="ca-form" aria-label="Agent setup" onsubmit={submit}>
      <fieldset class="scopes" disabled={!!createdAccount || busy}>
        <legend>Choose how your agent connects</legend>
        <label class="scope" class:on={method === 'mcp'}>
          <input type="radio" bind:group={method} value="mcp" aria-label="Let my agent use Slate" />
          <span>
            <b>Personal Assistant / Remote MCP (OAuth 2.1)</b><br />
            <span class="muted">For cloud assistants &amp; interactive IDEs. Connect via OAuth 2.1 at <code>/mcp</code> or create a scoped API token.</span>
          </span>
        </label>
        <label class="scope" class:on={method === 'local'}>
          <input type="radio" bind:group={method} value="local" aria-label="Let Slate start my agent" />
          <span>
            <b>Autonomous Background Runner (<code>slate-connect</code>)</b><br />
            <span class="muted">Pair Hermes, Claude Code, Codex, or a custom runner on your computer so Slate can dispatch tasks, chat, and docs.</span>
          </span>
        </label>
        <label class="scope" class:on={method === 'manual'}>
          <input type="radio" bind:group={method} value="manual" aria-label="I will pass tasks to it myself" />
          <span>
            <b>Manual brief handoff</b><br />
            <span class="muted">Copy task briefs by hand. No token or local connection.</span>
          </span>
        </label>
      </fieldset>
      {#if method === 'mcp'}
        <section class="oauth-card" aria-label="Remote MCP OAuth 2.1">
          <div class="oauth-head">
            <b>Remote MCP endpoint (OAuth 2.1 PKCE)</b>
            <select aria-label="MCP tool profile" bind:value={mcpProfile}>
              <option value="core">core (5 tools)</option>
              <option value="task-worker">task-worker</option>
              <option value="project-collaborator">project-collaborator</option>
              <option value="full">full (all tools)</option>
            </select>
          </div>
          <p class="muted small">
            Paste this URL into an OAuth-capable assistant or IDE. Slate prompts you to approve exact project/list scope—no manual token required.
          </p>
          <div class="secret">
            <code>{remoteMcpUrl}</code>
            <button type="button" class="secondary" onclick={() => void copy(remoteMcpUrl, 'remote-mcp')}>
              <Icon name={copied === 'remote-mcp' ? 'check' : 'copy'} size={14} />
              {copied === 'remote-mcp' ? 'Copied' : 'Copy URL'}
            </button>
          </div>
          <p class="muted small">Or create a scoped bearer token below for scripts and static MCP configs:</p>
        </section>
      {/if}
      {#if method === 'local'}
        <fieldset class="scopes" disabled={busy}>
          <legend>Runtime adapter <small class="muted">(optional — you can also pick in the terminal)</small></legend>
          <div class="adapter-pick" role="group" aria-label="Runtime adapter">
            {#each ADAPTER_OPTIONS as opt (opt.key)}
              <button
                type="button"
                class="adapter-chip"
                class:on={adapter === opt.key}
                aria-pressed={adapter === opt.key}
                onclick={() => (adapter = adapter === opt.key ? null : opt.key)}
              >
                <b>{opt.label}</b>
                <span class="muted">{opt.summary}</span>
              </button>
            {/each}
          </div>
        </fieldset>
      {/if}
      {#if method}
      <fieldset class="scopes" disabled={!!createdAccount || busy}>
      {#if mine.length}
        <div class="ca-seg" role="radiogroup" aria-label="Account">
          <label><input type="radio" bind:group={mode} value="new" /> New agent</label>
          <label><input type="radio" bind:group={mode} value="existing" /> Existing agent</label>
        </div>
      {/if}

      {#if mode === 'new'}
        <label class="field">
          <span>Name</span>
          <!-- svelte-ignore a11y_autofocus -->
          <input bind:value={name} placeholder="Research bot" maxlength="100" autofocus />
        </label>
        <label class="field">
          <span>Handle <small class="muted">used for assigning and @mentions</small></span>
          <input
            value={suggested}
            oninput={(e) => {
              handle = e.currentTarget.value;
              handleEdited = true;
            }}
            placeholder="research-bot"
            maxlength="32"
            aria-invalid={suggested !== '' && !handleOk}
          />
          {#if suggested !== '' && !handleOk}
            <small class="bad">2–32 characters: a lowercase letter, then letters, digits, - or _.</small>
          {/if}
        </label>
      {:else}
        <label class="field">
          <span>Agent</span>
          <select bind:value={pick}>
            {#each mine as a (a.id)}<option value={a.id}>{a.display_name} (@{a.handle})</option>{/each}
          </select>
        </label>
      {/if}

      </fieldset>
      {#if createdAccount}<p class="muted">@{createdAccount.handle} has been added. Retry finishes this setup without creating another account.</p>{/if}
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
      {#if !(mode === 'existing' && method === 'manual')}
      <fieldset class="scopes reach" disabled={busy}>
        <legend>What it can reach</legend>
        {#if method === 'mcp' && mode === 'new' && !createdAccount}
          <label class="field">
            <span>Role</span>
            <select aria-label="Agent role" bind:value={agentRole}>
              <option value="member">Member: every list that is not private</option>
              <option value="guest">Guest: only the lists picked below</option>
            </select>
          </label>
        {/if}
        {#if method === 'mcp'}
        <label class="scope" class:on={reach === 'all'}>
          <input type="radio" bind:group={reach} value="all" />
          <span><b>Everything its role allows</b> <span class="muted">the account's own access</span></span>
        </label>
        <label class="scope" class:on={reach === 'some'}>
          <input type="radio" bind:group={reach} value="some" />
          <span><b>Only some lists</b> <span class="muted">this token cannot see or touch anything else</span></span>
        </label>
        {/if}
        {#if needsReachLists}
          {#if isNewGuest}
            <p class="muted small">New guest agents work in one project only. Account and list access save together.</p>
            {#if activeSection}
              <label class="field">
                <span>Project</span>
                <select
                  aria-label="Project"
                  value={activeSection.id}
                  disabled={!!createdAccount || busy}
                  onchange={(e) => {
                    selectedSectionId = e.currentTarget.value;
                    reachLists = [];
                  }}
                >
                  {#each editableSections as sec (sec.id)}
                    <option value={sec.id}>{sec.name}</option>
                  {/each}
                </select>
              </label>
              <div class="reach-box">
                <span class="reach-box-title">Lists in {activeSection.name}</span>
                <div class="reach-lists" role="group" aria-label={`Lists in ${activeSection.name}`}>
                  {#each activeSectionLists as l (l.id)}
                    <label class="reach-list"><input type="checkbox" bind:group={reachLists} value={l.id} disabled={!!createdAccount || busy} /> {l.name}</label>
                  {/each}
                </div>
              </div>
            {:else}
              <p class="muted">No editable lists available. Create a list or ask for edit access first.</p>
            {/if}
          {:else}
            <p class="muted small">Choose only the lists this agent needs. {mode === 'new' ? 'The token will be limited, but a member account can access other non-private lists.' : 'Existing agents must already have access to the selected lists.'}</p>
            <div class="reach-lists" role="group" aria-label="Selected lists">
              {#each allLists as l (l.id)}
                <label class="reach-list"><input type="checkbox" bind:group={reachLists} value={l.id} /> {l.name}</label>
              {/each}
            </div>
            {#if !allLists.length}<p class="muted">No editable lists available. Create a list or ask for edit access first.</p>{/if}
          {/if}
          {#if method === 'mcp'}
          <label class="field">
            <span>At most</span>
            <select aria-label="Token level" bind:value={reachLevel} disabled={!!createdAccount && isNewGuest}>
              <option value="view">View</option>
              <option value="comment">Comment</option>
              <option value="edit">Edit</option>
            </select>
          </label>
          {/if}
        {/if}
      </fieldset>
      {/if}

      {#if method !== 'manual'}<label class="field">
        <span>{method === 'local' ? 'Computer label' : 'Token label'} <small class="muted">which computer or run uses it</small></span>
        <input bind:value={label} placeholder="My laptop" maxlength="80" disabled={busy} />
      </label>{/if}

      {#if error}<p class="bad" role="alert">{error}</p>{/if}
      <div class="inline end">
        <button type="button" class="secondary" onclick={onclose}>Cancel</button>
        <button class="primary" disabled={!canSubmit}>{busy ? 'Saving…' : method === 'local' ? 'Create connection code' : method === 'manual' ? (mode === 'existing' ? 'Save' : 'Add agent') : 'Create token'}</button>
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
        {#each kit as s (s.key)}
          <button role="tab" aria-selected={tab === s.key} class:on={tab === s.key} onclick={() => (tab = s.key)}
            >{s.label}</button
          >
        {/each}
      </div>
      {#if shown}
        <div class="snippet" role="tabpanel" aria-label={shown.label}>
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
        Set <code>SLATE_TOKEN</code> in your agent’s environment using the token above, then run the read-only
        setup snippet to verify the connection. Nothing is claimed or completed until you connect your own handler.
      </p>
      <div class="inline end"><button class="primary" onclick={onclose}>Done</button></div>
    </section>
  {/if}
</div>

<style>
  .reach-box {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: 8px;
  }
  .reach-box-title {
    font-size: 12px;
    color: var(--muted);
  }
  .reach-box .reach-lists {
    border: 0;
    padding: 0;
    border-radius: 0;
  }
  .reach-lists {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
    gap: 4px 12px;
    max-height: 160px;
    overflow-y: auto;
    padding: 6px 8px;
    border: 1px solid var(--line);
    border-radius: 8px;
  }
  .reach-list {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: var(--fs-sm);
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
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
  }
  .secondary:hover {
    background: var(--card-hover);
  }
  .connect-agent {
    width: min(640px, calc(100vw - 16px));
    overscroll-behavior: contain;
  }
  .drawer-top {
    position: sticky;
    top: -14px;
    z-index: 1;
    background: var(--panel);
    padding-block: 6px;
  }
  .ca-form,
  .ca-done {
    display: flex;
    flex-direction: column;
    gap: 12px;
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
    font-size: 13px;
    margin-bottom: 4px;
  }
  .scope {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    cursor: pointer;
  }
  .scope.on {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .scope input {
    margin-top: 3px;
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
  .oauth-card {
    display: flex;
    flex-direction: column;
    gap: 8px;
    padding: 10px 12px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--card);
  }
  .oauth-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 13px;
  }
  .oauth-head select {
    font: inherit;
    font-size: 12px;
    padding: 3px 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--panel);
    color: var(--text);
  }
  .adapter-pick {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
  }
  .adapter-chip {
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
  .adapter-chip.on {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .adapter-chip b {
    font-size: 13px;
  }
  .adapter-chip span {
    font-size: 11px;
  }
  @media (max-width: 520px) {
    .adapter-pick {
      grid-template-columns: minmax(0, 1fr);
    }
  }
</style>
