<script lang="ts">
  // Workspace schedule defaults (GET/PUT /settings/schedule): workspace timezone, default
  // date-only due time (17:00), and date-only agent start / unpark time (06:00). Shown under
  // Settings → General for owners and admins.
  import { onDestroy } from 'svelte';
  import { get, put } from '../../lib/api';
  import { board } from '../../lib/store.svelte';
  import {
    setWorkspaceSchedule,
    setWorkspaceTimezone,
    supportedTimezones,
  } from '../../lib/timezone';
  import TimePicker from '../TimePicker.svelte';

  interface ScheduleState {
    timezone: string;
    timezone_from_env: boolean;
    default_due_time: string;
    agent_start_time: string;
  }

  let loaded = $state(false);
  let saving = $state(false);
  let timezone = $state('UTC');
  // The zone as the server last gave it: only a zone the person changed is sent, so saving a
  // clock time does not pin the server's SLATE_TIMEZONE as this workspace's own choice.
  let savedTimezone = 'UTC';
  let timezoneFromEnv = $state(false);
  let defaultDue = $state('17:00');
  let agentStart = $state('06:00');

  const uid = $props.id();
  const tzListId = `ws-tz-list-${uid}`;
  const allZones = $derived(supportedTimezones([timezone]));

  async function load() {
    try {
      const res = await get<ScheduleState>('/settings/schedule');
      timezone = savedTimezone = res.timezone;
      timezoneFromEnv = res.timezone_from_env;
      defaultDue = res.default_due_time;
      agentStart = res.agent_start_time;
      loaded = true;
    } catch (e) {
      board.flash(e instanceof Error ? e.message : String(e));
    }
  }

  $effect(() => {
    void load();
  });

  const off = board.onEvent((ev) => {
    if (ev.type === 'settings.changed' && ev.field === 'workspace.schedule') void load();
  });
  onDestroy(off);

  async function save(e: SubmitEvent) {
    e.preventDefault();
    saving = true;
    try {
      const zone = timezone.trim();
      const res = await put<ScheduleState>('/settings/schedule', {
        ...(zone === savedTimezone ? {} : { timezone: zone || null }),
        default_due_time: defaultDue || null,
        agent_start_time: agentStart || null,
      });
      timezone = savedTimezone = res.timezone;
      timezoneFromEnv = res.timezone_from_env;
      defaultDue = res.default_due_time;
      agentStart = res.agent_start_time;
      setWorkspaceSchedule(res);
      if (board.me) {
        board.me = {
          ...board.me,
          default_due_time: res.default_due_time,
          agent_start_time: res.agent_start_time,
          timezone: board.me.account.timezone ? board.me.timezone : res.timezone,
        };
        if (!board.me.account.timezone) setWorkspaceTimezone(res.timezone);
      }
      board.flash('Workspace schedule saved');
    } catch (err) {
      board.flash(err instanceof Error ? err.message : String(err));
    } finally {
      saving = false;
    }
  }
</script>

{#if loaded}
  <section class="agent-rules ws-schedule" aria-label="Workspace schedule">
    <div>
      <strong>Workspace schedule</strong>
      <span class="muted small">
        Timezone and default clock times used for date-only due dates, recurring rules, and agent starts.
      </span>
    </div>
    <form class="ws-form" onsubmit={save}>
      <div class="ws-field">
        <label for="ws-timezone">Workspace timezone</label>
        <input
          id="ws-timezone"
          type="text"
          list={tzListId}
          maxlength="64"
          bind:value={timezone}
          placeholder="UTC"
        />
        <datalist id={tzListId}>
          {#each allZones as z (z)}
            <option value={z}></option>
          {/each}
        </datalist>
        {#if timezoneFromEnv}
          <span class="muted small">Set by the server's <code>SLATE_TIMEZONE</code>. Choosing another zone here overrides it for this workspace.</span>
        {/if}
      </div>

      <div class="ws-times">
        <div class="ws-field">
          <span class="ws-label">Default due time</span>
          <TimePicker
            label="Default due"
            value={defaultDue}
            compact
            onchange={(hhmm) => (defaultDue = hhmm || '17:00')}
          />
          <span class="muted small">Clock time given to a date entered without a time (default 17:00). Tasks already dated keep their day.</span>
        </div>

        <div class="ws-field">
          <span class="ws-label">Agent start time</span>
          <TimePicker
            label="Agent start"
            value={agentStart}
            compact
            onchange={(hhmm) => (agentStart = hhmm || '06:00')}
          />
          <span class="muted small">When agents start date-only tasks and parked cards return (default 06:00).</span>
        </div>
      </div>

      <div class="ws-actions">
        <button class="secondary" type="submit" disabled={saving}>
          {saving ? 'Saving…' : 'Save schedule'}
        </button>
      </div>
    </form>
  </section>
{/if}

<style>
  .ws-schedule {
    flex-direction: column;
    align-items: stretch;
    gap: 14px;
  }
  .ws-form {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .ws-field {
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
  }
  .ws-field label,
  .ws-label {
    font-size: var(--fs-sm);
    font-weight: 600;
  }
  .ws-times {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 14px;
  }
  /* The list floats above the field. In the flow it closed on blur and moved Save away from under
     the pointer, so the click that should have saved landed on nothing. */
  .ws-field :global(.timepick) {
    position: relative;
  }
  .ws-field :global(.time-list) {
    position: absolute;
    bottom: calc(100% + 4px);
    left: 0;
    right: 0;
    z-index: 20;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
  }
  .ws-actions {
    display: flex;
    justify-content: flex-start;
  }
</style>
