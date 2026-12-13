<script lang="ts">
  // Access & Tokens tab inside the Agents detail workspace.
  // Replaces AgentManage.svelte and the token-creation flow of ConnectAgent.svelte.
  // Uses human-readable event labels (eventTypeLabel) and plain-language setup guidance.
  import { api, get, patch, post } from '../../lib/api';
  import {
    bars,
    limitText,
    SCOPES,
    scopeText,
    shortDay,
    snippets,
    sourceShare,
    type CreatedToken,
    type Scope,
    type SnippetKey,
    type Usage,
  } from '../../lib/agentkit';
  import { ago } from '../../lib/format';
  import { eventTypeLabel } from '../../lib/history';
  import { listLevel } from '../../lib/permissions';
  import { board } from '../../lib/store.svelte';
  import type { Account } from '../../lib/types';
  import Icon from '../Icon.svelte';

  let {
    account,
    admin,
    ondisabled,
  }: { account: Account; admin: boolean; ondisabled: () => void } = $props();

  let usage = $state<Usage | null>(null);
  let error = $state<string | null>(null);
  let confirm = $state<string | null>(null); // a token id, or 'disable'

  // Inline token creator state
  let creating = $state(false);
  let scope = $state<Scope>('write');
  let reach = $state<'all' | 'some'>('some');
  let reachLists = $state<string[]>([]);
  let reachLevel = $state<'view' | 'comment' | 'edit'>('edit');
  let tokenLabel = $state('');
  let tokenBusy = $state(false);
  let tokenError = $state<string | null>(null);
  let made = $state<CreatedToken | null>(null);
  let snippetTab = $state<SnippetKey>('claude');
  let copied = $state<string | null>(null);

  const editableLists = $derived(
    board.sections.flatMap((sec) =>
      board
        .listsOf(sec.id)
        .filter((l) => listLevel(board.me?.access, l.id) === 'edit')
        .map((l) => ({ id: l.id, name: `${sec.name} › ${l.name}` })),
    ),
  );

  const chart = $derived(usage ? bars(usage.days) : []);
  const share = $derived(usage ? sourceShare(usage.days) : []);
  const kit = $derived(made ? snippets(location.origin, made.token, account.handle) : []);
  const shown = $derived(kit.find((s) => s.key === snippetTab) ?? kit[0]);

  async function reload(id: string) {
    try {
      usage = await get<Usage>(`/accounts/${id}/usage?days=14`);
      error = null;
    } catch (e) {
      error = e instanceof Error ? e.message : String(e);
    }
  }

  let loadedAccountId: string | null = null;
  $effect(() => {
    const id = account.id;
    if (id === loadedAccountId) return;
    loadedAccountId = id;
    usage = null;
    error = null;
    confirm = null;
    creating = false;
    made = null;
    tokenError = null;
    void reload(id);
  });

  async function revoke(id: string) {
    confirm = null;
    try {
      await api('DELETE', `/tokens/${id}`);
      board.flash('Token revoked');
    } catch (e) {
      board.flash(e instanceof Error ? e.message : String(e));
    }
    await reload(account.id);
  }

  async function disable() {
    confirm = null;
    try {
      await patch(`/accounts/${account.id}`, { disabled: true });
      board.flash(`${account.display_name} is disabled; its tokens stopped working`);
      ondisabled();
    } catch (e) {
      board.flash(e instanceof Error ? e.message : String(e));
    }
  }

  async function createToken(e: SubmitEvent) {
    e.preventDefault();
    if (!admin || tokenBusy) return;
    if (reach === 'some' && !reachLists.length) {
      tokenError = 'Select at least one list, or allow everything its role permits.';
      return;
    }
    tokenBusy = true;
    tokenError = null;
    try {
      const limited = reach === 'some' && reachLists.length > 0;
      made = await post<CreatedToken>(`/accounts/${account.id}/tokens`, {
        scopes: [scope],
        label: tokenLabel.trim() || null,
        ...(limited ? { limit: { list_ids: reachLists, level: reachLevel } } : {}),
      });
      creating = false;
      tokenLabel = '';
      await reload(account.id);
    } catch (err) {
      tokenError = err instanceof Error ? err.message : String(err);
    } finally {
      tokenBusy = false;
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

<div class="access-tab" aria-label="Usage and tokens for {account.display_name}">
  {#if error}
    <p class="muted">Could not load usage: {error}</p>
  {:else if !usage}
    <p class="muted">Loading usage…</p>
  {:else}
    <section class="panel-card">
      <h3>Activity summary</h3>
      <div class="nums">
        <span><b>{usage.events_in_window}</b> change{usage.events_in_window === 1 ? '' : 's'} in 14 days</span>
        <span><b>{usage.events_all_time}</b> all time</span>
        {#each share as [src, part] (src)}
          <span class="chip">{src.toUpperCase()} {Math.round(part * 100)}%</span>
        {/each}
        {#if usage.throttled}<span class="chip warn">{usage.throttled} throttled</span>{/if}
      </div>
      <div class="chart" role="img" aria-label="Changes per day over the last 14 days">
        {#each chart as b (b.day)}
          <span class="bar" title="{shortDay(b.day)}: {b.events} change{b.events === 1 ? '' : 's'}">
            <span style:height="{Math.max(b.h * 100, b.events ? 6 : 2)}%" class:zero={!b.events}></span>
          </span>
        {/each}
      </div>
      <div class="axis muted"><span>{shortDay(usage.days[0].day)}</span><span>today</span></div>
      {#if usage.top_types.length}
        <p class="types muted">
          Most frequent: {#each usage.top_types.slice(0, 4) as t, i (t.type)}{i ? ', ' : ''}{eventTypeLabel(t.type)} ×{t.count}{/each}
        </p>
      {/if}
    </section>

    <section class="panel-card" aria-label="Tokens">
      <div class="section-head">
        <div>
          <h3>Access tokens</h3>
          <p class="muted small">
            Rate limits: {usage.rate_limit.reads ? `${usage.rate_limit.reads} reads / ${usage.rate_limit.writes} writes per minute` : 'off'}
          </p>
        </div>
        {#if admin && !creating}
          <button
            class="secondary"
            onclick={() => {
              creating = true;
              made = null;
              tokenError = null;
            }}
          >
            <Icon name="plus" size={14} /> New token
          </button>
        {/if}
      </div>

      {#if made}
        <div class="token-created" aria-label="Token">
          <p role="status">
            <b>Token created.</b> This lets the agent use Slate; it does not set up or test a local computer connection.
          </p>
          <p class="once">
            <Icon name="alert" size={14} /> Copy the token now. Slate stores only a hash and will not show it again.
          </p>
          <div class="secret">
            <code data-testid="new-token">{made.token}</code>
            <button class="secondary" onclick={() => void copy(made!.token, 'token')}>
              <Icon name={copied === 'token' ? 'check' : 'copy'} size={14} />
              {copied === 'token' ? 'Copied' : 'Copy'}
            </button>
          </div>

          <div class="snippet-tabs" role="tablist" aria-label="Setup guide">
            {#each kit as s (s.key)}
              <button
                role="tab"
                aria-selected={snippetTab === s.key}
                class:on={snippetTab === s.key}
                onclick={() => (snippetTab = s.key)}
              >
                {s.label}
              </button>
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
          <div class="inline end">
            <button class="primary" onclick={() => (made = null)}>Done</button>
          </div>
        </div>
      {/if}

      {#if creating}
        <form class="token-form" aria-label="Create access token" onsubmit={createToken}>
          <fieldset class="scopes" disabled={tokenBusy}>
            <legend>Permission level</legend>
            {#each SCOPES as s (s.key)}
              <label class="scope-opt" class:on={scope === s.key}>
                <input type="radio" bind:group={scope} value={s.key} />
                <span><b>{s.label}</b> <span class="muted">{s.text}</span></span>
              </label>
            {/each}
          </fieldset>

          <fieldset class="scopes" disabled={tokenBusy}>
            <legend>List access</legend>
            <label class="scope-opt" class:on={reach === 'all'}>
              <input type="radio" bind:group={reach} value="all" />
              <span><b>Everything its role allows</b> <span class="muted">uses the account's full access</span></span>
            </label>
            <label class="scope-opt" class:on={reach === 'some'}>
              <input type="radio" bind:group={reach} value="some" />
              <span><b>Only selected lists</b> <span class="muted">this token cannot reach anything else</span></span>
            </label>
            {#if reach === 'some'}
              <div class="list-grid" role="group" aria-label="Token lists">
                {#each editableLists as l (l.id)}
                  <label class="list-opt">
                    <input type="checkbox" bind:group={reachLists} value={l.id} />
                    <span>{l.name}</span>
                  </label>
                {/each}
              </div>
              <label class="field">
                <span>Maximum access on selected lists</span>
                <select aria-label="Token level" bind:value={reachLevel}>
                  <option value="view">View</option>
                  <option value="comment">Comment</option>
                  <option value="edit">Edit</option>
                </select>
              </label>
            {/if}
          </fieldset>

          <label class="field">
            <span>Token label <small class="muted">optional note for where it is used</small></span>
            <input bind:value={tokenLabel} placeholder="My laptop" maxlength="80" disabled={tokenBusy} />
          </label>

          {#if tokenError}<p class="bad" role="alert">{tokenError}</p>{/if}
          <div class="inline end">
            <button type="button" class="secondary" onclick={() => (creating = false)} disabled={tokenBusy}>Cancel</button>
            <button class="primary" disabled={tokenBusy}>{tokenBusy ? 'Creating…' : 'Create token'}</button>
          </div>
        </form>
      {/if}

      {#if !usage.tokens.length}
        <p class="muted small">No live tokens yet.</p>
      {:else}
        <ul class="token-list">
          {#each usage.tokens as t (t.id)}
            <li class="token">
              <span class="grow">
                <b>{t.label ?? 'Unlabelled'}</b>
                <span class="chip">{scopeText(t.scopes)}</span>
                {#if limitText(t.limit)}
                  <span class="chip" title="This token is narrowed below its account">{limitText(t.limit)}</span>
                {/if}
                <span class="muted small full">
                  {t.last_used_at ? `used ${ago(t.last_used_at, board.now)}` : 'never used'} · made {ago(t.created_at, board.now)}{#if t.requests && t.requests.read + t.requests.write}
                    · {t.requests.read} reads, {t.requests.write} writes since restart{/if}
                </span>
              </span>
              {#if admin || board.me?.account.id === account.id}
                {#if confirm === t.id}
                  <button class="danger" onclick={() => void revoke(t.id)}>Revoke now</button>
                  <button class="link" onclick={() => (confirm = null)}>Keep</button>
                {:else}
                  <button class="link" onclick={() => (confirm = t.id)}>Revoke</button>
                {/if}
              {/if}
            </li>
          {/each}
        </ul>
      {/if}
    </section>

    {#if admin && board.me?.account.id !== account.id}
      <section class="panel-card danger-zone">
        <div class="section-head">
          <div>
            <h3>Disable agent</h3>
            <p class="muted small">Stops all tokens immediately. History and task assignments remain.</p>
          </div>
          {#if confirm === 'disable'}
            <div class="inline">
              <button class="danger" onclick={() => void disable()}>Disable {account.display_name}</button>
              <button class="secondary" onclick={() => (confirm = null)}>Cancel</button>
            </div>
          {:else}
            <button class="secondary danger-text" onclick={() => (confirm = 'disable')}>Disable agent…</button>
          {/if}
        </div>
      </section>
    {/if}
  {/if}
</div>

<style>
  .access-tab {
    display: flex;
    flex-direction: column;
    gap: 16px;
    max-width: 760px;
  }
  .panel-card {
    padding: 16px;
    border-radius: var(--radius-lg);
    border: 1px solid var(--line);
    background: var(--panel);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  h3 {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
  }
  .section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .nums {
    display: flex;
    flex-wrap: wrap;
    gap: 6px 12px;
    align-items: center;
    font-size: 13px;
  }
  .chip {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: var(--radius-pill);
    background: var(--chip);
  }
  .chip.warn {
    background: color-mix(in srgb, var(--danger) 18%, transparent);
    color: var(--danger-ink);
  }
  .chart {
    display: grid;
    grid-template-columns: repeat(14, 1fr);
    gap: 3px;
    height: 56px;
    align-items: end;
  }
  .bar {
    height: 100%;
    display: flex;
    align-items: flex-end;
  }
  .bar > span {
    width: 100%;
    border-radius: 3px 3px 0 0;
    background: var(--accent);
  }
  .bar > span.zero {
    background: var(--line);
  }
  .axis {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
  }
  .types {
    margin: 0;
    font-size: 12px;
  }
  .token-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .token {
    display: flex;
    gap: 8px;
    align-items: center;
    padding: 10px 12px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    background: var(--card);
  }
  .token .grow {
    display: flex;
    flex-wrap: wrap;
    gap: 3px 8px;
    align-items: center;
    min-width: 0;
    flex: 1;
  }
  .full {
    width: 100%;
  }
  .small {
    font-size: var(--fs-sm);
    margin: 0;
  }
  .token-form,
  .token-created {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 14px;
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    background: var(--card);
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
    font-weight: 600;
    margin-bottom: 4px;
  }
  .scope-opt {
    display: flex;
    gap: 8px;
    align-items: flex-start;
    padding: 8px 10px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
    cursor: pointer;
    font-size: 13px;
  }
  .scope-opt.on {
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .list-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(170px, 1fr));
    gap: 4px 10px;
    max-height: 140px;
    overflow-y: auto;
    padding: 8px;
    border: 1px solid var(--line);
    border-radius: var(--radius);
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
  .once {
    display: flex;
    align-items: center;
    gap: 6px;
    margin: 0;
    padding: 8px 10px;
    border-radius: var(--radius);
    background: color-mix(in srgb, var(--warning) 14%, transparent);
    font-size: 13px;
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
  .snippet-tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
    border-bottom: 1px solid var(--line);
  }
  .snippet-tabs button {
    background: none;
    border: 0;
    border-bottom: 2px solid transparent;
    padding: 6px 10px;
    color: var(--muted);
    cursor: pointer;
    font: inherit;
    font-size: 13px;
  }
  .snippet-tabs button.on {
    color: var(--accent-ink);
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
  .bad {
    color: var(--danger-ink);
    margin: 0;
    font-size: var(--fs-sm);
  }
  .end {
    justify-content: flex-end;
  }
  .secondary,
  .danger {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 12px;
    border: 1px solid var(--line-strong);
    border-radius: var(--radius);
    background: var(--card);
    color: var(--text);
    font: inherit;
    font-size: 13px;
    cursor: pointer;
    white-space: nowrap;
  }
  .secondary:hover {
    background: var(--card-hover);
  }
  .danger {
    background: var(--danger-fill);
    border-color: var(--danger);
    color: #fff;
  }
  .danger-text {
    color: var(--danger-ink);
  }
</style>
