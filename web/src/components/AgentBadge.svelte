<script lang="ts">
  // An agent's live report on an item: "My Agent · Working · 3 min ago" behind a robot icon (a percent and bar only when the
  // agent reported real progress), with the note as a
  // tooltip (card) or underneath (task window). Stripes move through the small pill while the agent
  // works (the task window's dot pulses instead); blocked is red; review amber; either turns calm once
  // a reply is on its way to the agent.
  // It is a flag over the history (AGENTS.md rule 4), so it sits beside the status, never as one.
  // Blocked reads "Waiting on Alex" when the agent named a person, "Agent blocked" when it named
  // nobody (lib/words.ts: one word per mechanism); a working badge shows how
  // long since the agent last reported, so a stalled run is visible on the card.
  import { agents, STATE_LABEL } from '../lib/agents.svelte';
  import { badgeLabel, replied, safeAgentUrl, shortAge, shownProgress } from '../lib/conversation';
  import { ago } from '../lib/format';
  import { canStopRun } from '../lib/permissions';
  import { isStale, isWorking } from '../lib/pickup';
  import { board } from '../lib/store.svelte';
  import { task } from '../lib/task.svelte';
  import type { AgentFlag, Item } from '../lib/types';
  import { APPROVE_CLOSE } from '../lib/words';
  import Icon from './Icon.svelte';
  import RunNow from './RunNow.svelte';

  let { flag, item = null, full = false }: { flag: AgentFlag; item?: Item | null; full?: boolean } = $props();

  const who = $derived(
    board.accounts[flag.by]?.display_name ?? agents.entry(flag.by)?.account.display_name ?? 'An agent',
  );
  const when = $derived(ago(flag.at, board.now));
  // A "working" report nobody has refreshed for six hours is probably abandoned: dim it.
  const stale = $derived(isStale(flag, board.now));
  const striped = $derived(!full && isWorking(flag, item, board.now));
  const pct = $derived(shownProgress(flag.progress));
  const label = $derived(badgeLabel(flag, item, (id) => board.accounts[id], STATE_LABEL));
  const withAgent = $derived(!!item && replied({ ...item, agent: flag }));
  const waitingOnMe = $derived(
    flag.state === 'blocked' && !!item?.waiting_on_account_id && item.waiting_on_account_id === board.me?.account.id,
  );
  // Only a scheme the server accepts (http(s), plus a desktop app's own when configured): the
  // server checks too, but a link is never trusted blind.
  const safeUrl = $derived(safeAgentUrl(flag.url, board.me?.link_schemes));
  // A desktop app's link (myapp://...) is handed to the OS in this tab; a web link opens a new one.
  const newTab = $derived(!!safeUrl && /^https?:/i.test(safeUrl));
  // The full task-window review badge says what to check.
  const note = $derived(
    (withAgent && `${who} has not picked up the reply yet.`) ||
      (full && flag.state === 'review' && item?.standing?.line) ||
      (flag.state === 'failed' && flag.last_error) ||
      flag.note,
  );
  const attempts = $derived(flag.state === 'failed' && (flag.attempts ?? 0) > 0 ? flag.attempts! : null);
  const nextRetry = $derived.by(() => {
    if (flag.state !== 'failed') return null;
    if (flag.retries_paused) return 'Retries paused';
    if (!flag.next_retry_at) return null;
    const ms = new Date(flag.next_retry_at).getTime() - board.now.getTime();
    if (!Number.isFinite(ms)) return null;
    if (ms <= 0) return 'Next retry due now';
    const mins = Math.max(1, Math.round(ms / 60_000));
    return mins < 60 ? `Next retry in ${mins} min` : `Next retry in ${Math.round(mins / 60)} h`;
  });
  const canControl = $derived(
    !!item &&
      canStopRun(board.me, item.list_id, board.accounts[flag.by] ?? agents.entry(flag.by)?.account ?? null),
  );
  const tip = $derived(
    `${who}: ${label}${attempts != null ? ` (attempt ${attempts})` : ''}${pct != null ? ` (${pct}%)` : ''} · ${when}` +
      (nextRetry ? ` · ${nextRetry}` : '') +
      (note ? `\n${note}` : ''),
  );
</script>

<span
  class="agent-badge state-{flag.state}"
  class:finished={flag.state === 'review' && flag.finished}
  class:with-agent={withAgent}
  class:full
  class:stale
  class:striped
  class:has-pct={pct != null}
  class:waiting-me={waitingOnMe}
  title={tip}
  data-agent-state={flag.state}
  data-agent-label={label}
>
  {#if striped}<span class="stripes" aria-hidden="true" data-agent-stripes><i></i></span>{/if}
  <span class="ab-row">
    <span class="dot" class:pulse-ring={full && flag.state === 'working' && !stale} aria-hidden="true"></span>
    <span class="bot" aria-hidden="true"><Icon name="robot" size={12} /></span>
    <span class="who">{who}</span>
    <span class="sep">·</span>
    <span class="what">{label}{#if pct != null}&nbsp;{pct}%{/if}</span>
    {#if attempts != null}<span class="sep">·</span><span class="when" data-retry-attempts>Attempt {attempts}</span>{/if}
    {#if full && nextRetry}<span class="sep">·</span><span class="when" data-next-retry>{nextRetry}</span>{/if}
    {#if full}<span class="sep">·</span><span class="when">{when}</span>{:else if flag.state === 'working'}<span
        class="sep age">·</span><span class="when age" data-agent-age>{shortAge(flag.at, board.now)}</span>{/if}
    {#if safeUrl}<span class="sep open-sep">·</span><a
        class="open"
        href={safeUrl}
        target={newTab ? '_blank' : null}
        rel="noopener noreferrer"
        title="Open where {who} is working"
        onclick={(e) => e.stopPropagation()}><span class="open-word">Open&nbsp;</span>↗</a
      >{/if}
  </span>
  {#if full && note}<span class="note" data-last-error={flag.state === 'failed' ? '' : null}>{note}</span>{/if}
  {#if !full && nextRetry}<span class="when small" data-next-retry>{nextRetry}</span>{/if}
  {#if full && item && withAgent}
    <span class="again" data-replied-run><RunNow {item} /></span>
  {:else if full && item && flag.state === 'review'}
    <span class="ab-actions">
      <button
        class="reviewed"
        data-approve
        title="Close this card. To change something, write to {who} in the comments instead."
        onclick={(e) => {
          e.stopPropagation();
          void board.toggleComplete(item.id);
        }}>{APPROVE_CLOSE}</button
      >
      {#if !flag.finished}
        <button
          class="reviewed"
          data-keep-open
          title="Take Ready for review off and leave the card open. {who} does not start again by itself."
          onclick={(e) => {
            e.stopPropagation();
            void task.clearAgentFlag(item.id);
          }}>Keep open</button
        >
      {/if}
    </span>
  {:else if full && item && flag.state === 'blocked'}
    {#if flag.reconciliation_required}
      {#if canControl && board.me?.account.kind === 'person'}
        <button
          class="reviewed"
          data-confirm-stopped
          data-clear-blocked
          title="Confirm {who} stopped working on this card so it can be run again."
          onclick={(e) => {
            e.stopPropagation();
            void task.clearAgentFlag(item.id);
          }}>Confirm stopped</button
        >
      {/if}
    {:else}
      <button
        class="reviewed"
        data-clear-blocked
        title="Take {who}'s blocked badge off this card. It does not change who the card waits on."
        onclick={(e) => {
          e.stopPropagation();
          void task.clearAgentFlag(item.id);
        }}>✕ Clear</button
      >
      {#if !item.waiting_on_account_id}
        <!-- Blocked and waiting on nobody (it stopped at a step limit): the next move is a run. -->
        <span class="again" data-blocked-run><RunNow {item} /></span>
      {/if}
    {/if}
  {/if}
  {#if item && flag.state === 'failed'}
    <!-- Could not run: nobody is asked anything; retry automatically unless paused, or run now. -->
    <span class="ab-actions">
      <span class="again" data-failed-run><RunNow {item} /></span>
      {#if full && canControl && (attempts != null || flag.retries_paused)}
        <button
          class="reviewed"
          data-pause-retries={flag.retries_paused ? null : ''}
          data-resume-retries={flag.retries_paused ? '' : null}
          title={flag.retries_paused
            ? 'Resume automatic retries for this failed run'
            : 'Pause automatic retries until you resume them or press Run now'}
          onclick={(e) => {
            e.stopPropagation();
            void board.setRetriesPaused(item.id, !flag.retries_paused);
          }}>{flag.retries_paused ? 'Resume retries' : 'Pause retries'}</button
        >
      {/if}
    </span>
  {/if}
  {#if pct != null}
    <span class="bar" aria-hidden="true"><span style:width="{pct}%"></span></span>
  {/if}
</span>

<style>
  .agent-badge {
    --tone: var(--accent);
    --ink: var(--accent-ink);
    display: inline-flex;
    flex-direction: column;
    gap: 3px;
    max-width: 100%;
    min-width: 0;
    box-sizing: border-box;
    padding: 3px 8px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--tone) 45%, transparent);
    background: color-mix(in srgb, var(--tone) 12%, transparent);
    color: var(--text);
    font-size: 12px;
    line-height: 1.3;
  }
  .agent-badge.full {
    border-radius: var(--radius);
    padding: 8px 12px;
    font-size: 13px;
    width: 100%;
    box-sizing: border-box;
  }
  .state-blocked {
    --tone: var(--danger);
    --ink: var(--danger-ink);
  }
  .state-review {
    --tone: var(--prio-high);
    --ink: var(--review-ink);
  }
  .state-review.finished {
    --tone: var(--success);
    --ink: var(--done-ink);
  }
  .with-agent,
  .with-agent.finished {
    --tone: var(--accent);
    --ink: var(--accent-ink);
  }
  .state-failed {
    --tone: var(--muted);
    --ink: var(--muted);
  }
  .stale {
    opacity: 0.55;
  }
  .waiting-me {
    font-weight: 600;
  }
  /* not .row: that global class is the List layout's row (app.css) */
  .ab-row {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    min-width: 0;
    max-width: 100%;
    white-space: nowrap;
  }
  /* A narrow card squeezes the name and the label (each ellipsised; the name gives way first and
     keeps a few letters); the dot, icon, separators, age and Open link keep their width, so
     nothing spills past the pill. */
  .ab-row > * {
    flex: none;
  }
  .ab-row > .who,
  .ab-row > .what {
    flex: 0 1 auto;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* The name shrinks far faster, so the label gives way only once the name is down to a few letters. */
  .ab-row > .who {
    flex-shrink: 1000;
    min-width: 2.5em;
  }
  .ab-row > .what {
    min-width: 0;
  }
  /* "Working" is the one word this pill is for: it is never cut. Where the card is a column wide the
     link gives up its word, and a percent the age; in a compact column the dot and age go too, and in
     the narrowest the robot and name (the tooltip has them all). `agent-pill` is the slot a card
     or row gives the pill. */
  @container agent-pill (max-width: 260px) {
    .state-working .what {
      flex-shrink: 0;
    }
    .ab-row {
      gap: 3px;
    }
    .open-sep {
      display: none;
    }
    .open {
      margin: -3px -4px;
      padding: 3px 4px;
    }
    .open-word {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }
    .has-pct .age {
      display: none;
    }
  }
  @container agent-pill (max-width: 190px) {
    .state-working :is(.dot, .age) {
      display: none;
    }
    .state-working .who {
      min-width: 0;
    }
  }
  @container agent-pill (max-width: 140px) {
    .state-working :is(.bot, .who, .who + .sep) {
      display: none;
    }
  }
  .who {
    font-weight: 600;
  }
  .sep,
  .when {
    color: var(--muted);
  }
  .open {
    color: var(--ink);
    font-weight: 600;
    text-decoration: none;
  }
  .open:hover {
    text-decoration: underline;
  }
  .bot {
    display: inline-flex;
    color: var(--ink);
  }
  .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: var(--tone);
    flex: none;
    --ring: calc(15 / 7); /* .pulse-ring (design.css): 4px out on every side */
  }
  .striped {
    position: relative;
    isolation: isolate;
    background: color-mix(in srgb, var(--tone) 30%, transparent);
  }
  .striped :is(.sep, .when, .bot, .open) {
    color: inherit;
  }
  .stripes {
    position: absolute;
    inset: 0;
    z-index: -1;
    border-radius: inherit;
    overflow: hidden;
  }
  /* One stripe and one gap are 24px, so moving by 24px ends where it began. */
  .stripes i {
    position: absolute;
    inset: 0 -12px 0 -36px;
    transform: skewX(-30deg);
    background: repeating-linear-gradient(
      90deg,
      color-mix(in srgb, var(--tone) 36%, transparent) 0 12px,
      transparent 12px 24px
    );
    animation: stripes 2s linear infinite;
  }
  @keyframes stripes {
    to {
      translate: 24px 0;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .stripes i {
      animation: none;
    }
  }
  .reviewed {
    align-self: flex-start;
    margin-top: 4px;
    padding: 4px 10px;
    border-radius: 6px;
    border: 1px solid color-mix(in srgb, var(--tone) 60%, transparent);
    background: color-mix(in srgb, var(--tone) 18%, transparent);
    color: var(--text);
    font: inherit;
    font-weight: 600;
    cursor: pointer;
  }
  .reviewed:hover {
    background: color-mix(in srgb, var(--tone) 30%, transparent);
  }
  .ab-actions {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
  }
  .ab-actions .reviewed {
    margin-top: 0;
  }
  .note {
    color: var(--muted);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  .bar {
    display: block;
    height: 3px;
    border-radius: 2px;
    background: color-mix(in srgb, var(--tone) 20%, transparent);
    overflow: hidden;
  }
  .bar > span {
    display: block;
    height: 100%;
    background: var(--tone);
    transition: width 0.4s ease;
  }
</style>
