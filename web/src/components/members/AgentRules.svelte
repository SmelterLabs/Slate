<script lang="ts">
  // "Agents may not…": the workspace's agent deny-list (service/agent_rules.py), on the Members
  // page. Each box saves on change; a change by anyone reloads it live (`settings.changed`).
  // It limits agent accounts whatever their token; people, owners and admins included, never.
  import { onDestroy } from 'svelte';
  import { ApiError, get, put } from '../../lib/api';
  import { formatLoadError, type LoadErrorInfo } from '../../lib/loadstate';
  import { changesAgentRules, toggleDenied, type AgentRules } from '../../lib/permissions';
  import { saveControl } from '../../lib/control';
  import { board } from '../../lib/store.svelte';
  import LoadError from '../LoadError.svelte';

  let rules = $state<AgentRules | null>(null);
  let loading = $state(true);
  let loadError = $state<LoadErrorInfo | null>(null);
  let busy = $state(false);

  async function load() {
    if (!rules) loading = true;
    loadError = null;
    try {
      rules = await get<AgentRules>('/settings/agents');
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) return;
      if (!rules) loadError = formatLoadError(e);
      else board.loadFailed('load agent rules', e);
    } finally {
      loading = false;
    }
  }
  $effect(() => {
    void load();
  });
  const off = board.onEvent((ev) => {
    if (changesAgentRules(ev)) void load();
  });
  onDestroy(off);

  async function toggle(key: string, deny: boolean) {
    if (!rules) return;
    busy = true;
    try {
      rules = await put<AgentRules>('/settings/agents', { denied: toggleDenied(rules, key, deny) });
    } catch (e) {
      board.flash(e instanceof Error ? e.message : String(e));
      await load();
    } finally {
      busy = false;
    }
  }
</script>

{#if rules}
  <section class="agent-rules" aria-label="Agents may not">
    <div>
      <strong>Agents may not…</strong>
      <span class="muted small">
        Whatever their token or role. People are never limited by this.{#if rules.default}&nbsp;These are the defaults.{/if}
      </span>
    </div>
    <ul>
      {#each rules.actions as a (a.key)}
        <li>
          <label>
            <input
              type="checkbox"
              checked={rules.denied.includes(a.key)}
              disabled={busy}
              data-agent-rule={a.key}
              onchange={(e) => {
                const el = e.currentTarget;
                void saveControl(el, () => !!rules?.denied.includes(a.key), () => toggle(a.key, el.checked));
              }}
            />
            {a.label}
          </label>
        </li>
      {/each}
    </ul>
  </section>
{:else if loadError}
  <LoadError
    compact
    title="Could not load agent rules"
    reason={loadError.message}
    offline={loadError.kind === 'offline'}
    onretry={() => void load()}
  />
{:else if loading}
  <p class="muted pad-row">Loading…</p>
{/if}
