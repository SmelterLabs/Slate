<script lang="ts">
  // An agent's live report on an item: "My Agent · Working · 3 min ago" behind a robot icon (a percent and bar only when the
  // agent reported real progress), with the note as a
  // tooltip (card) or underneath (task window). Working pulses; blocked is red; review amber.
  // It is a flag over the history (AGENTS.md rule 4), so it sits beside the status, never as one.
  // Blocked reads "Waiting on Alex" when the agent named a person, "Agent blocked" when it named
  // nobody (lib/words.ts: one word per mechanism); a working badge shows how
  // long since the agent last reported, so a stalled run is visible on the card.
  import { agents, STATE_LABEL } from '../lib/agents.svelte';
  import { pendingApproval } from '../lib/attention';
  import { badgeLabel, safeAgentUrl, shortAge, shownProgress } from '../lib/conversation';
  import { ago } from '../lib/format';
  import { liveActivity } from '../lib/liveactivity.svelte';
  import { WORK_FRESH_MS } from '../lib/pickup';
  import { board } from '../lib/store.svelte';
  import { task } from '../lib/task.svelte';
  import type { AgentFlag, Item } from '../lib/types';
  import { NEEDS_APPROVAL, OK_CLOSE } from '../lib/words';
  import Icon from './Icon.svelte';
  import RunNow from './RunNow.svelte';

  let { flag, item = null, full = false }: { flag: AgentFlag; item?: Item | null; full?: boolean } = $props();

  const who = $derived(
    board.accounts[flag.by]?.display_name ?? agents.entry(flag.by)?.account.display_name ?? 'An agent',
  );
  const when = $derived(ago(flag.at, board.now));
  // A "working" report nobody has refreshed for six hours is probably abandoned: dim it.
  const stale = $derived(
    flag.state === 'working' && board.now.getTime() - new Date(flag.at).getTime() > WORK_FRESH_MS,
  );
  const approval = $derived.by(() => {
    void liveActivity.approvalRev;
    if (flag.state !== 'working') return null;
    return item
      ? pendingApproval({ id: item.id, agent: flag }, liveActivity.approvals)
      : flag.approval && !flag.approval.decided
        ? flag.approval
        : null;
  });
  const pct = $derived(approval ? null : shownProgress(flag.progress));
  const label = $derived(approval ? NEEDS_APPROVAL : badgeLabel(flag, item, (id) => board.accounts[id], STATE_LABEL));
  const waitingOnMe = $derived(
    flag.state === 'blocked' && !!item?.waiting_on_account_id && item.waiting_on_account_id === board.me?.account.id,
  );
  // Only a scheme the server accepts (http(s), plus a desktop app's own when configured): the
  // server checks too, but a link is never trusted blind.
  const safeUrl = $derived(safeAgentUrl(flag.url, board.me?.link_schemes));
  // A desktop app's link (myapp://...) is handed to the OS in this tab; a web link opens a new one.
  const newTab = $derived(!!safeUrl && /^https?:/i.test(safeUrl));
  // The full task-window review badge says what to check.
  const note = $derived((full && flag.state === 'review' && item?.standing?.line) || flag.note);
  const approvalDetail = $derived(
    approval
      ? [approval.tool ? `[${approval.tool}]` : null, approval.command, approval.description]
          .filter(Boolean)
          .join(' — ')
      : null,
  );
  const tip = $derived(
    `${who}: ${label}${pct != null ? ` (${pct}%)` : ''} · ${when}` +
      (approvalDetail ? `\n${approvalDetail}` : note ? `\n${note}` : ''),
  );
</script>

<span
  class="agent-badge state-{flag.state}"
  class:needs-approval={!!approval}
  class:finished={flag.state === 'review' && flag.finished}
  class:full
  class:stale
  class:waiting-me={waitingOnMe}
  title={tip}
  data-agent-state={flag.state}
  data-agent-label={label}
  data-agent-approval={approval?.request_id}
>
  <span class="ab-row">
    <span class="dot" aria-hidden="true"></span>
    <span class="bot" aria-hidden="true"><Icon name="robot" size={12} /></span>
    <span class="who">{who}</span>
    <span class="sep">·</span>
    <span class="what">{label}{#if pct != null}&nbsp;{pct}%{/if}</span>
    {#if full}<span class="sep">·</span><span class="when">{when}</span>{:else if flag.state === 'working' && !approval}<span
        class="sep">·</span><span class="when" data-agent-age>{shortAge(flag.at, board.now)}</span>{/if}
    {#if safeUrl}<span class="sep">·</span><a
        class="open"
        href={safeUrl}
        target={newTab ? '_blank' : null}
        rel="noopener noreferrer"
        title="Open where {who} is working"
        onclick={(e) => e.stopPropagation()}>Open ↗</a
      >{/if}
  </span>
  {#if full && note}<span class="note">{note}</span>{/if}
  {#if full && item && flag.state === 'review' && flag.finished}
    <button
      class="reviewed"
      data-ok-close
      title="{who} finished this card. Close it, or leave it open while you check, ask or change something."
      onclick={(e) => {
        e.stopPropagation();
        void board.toggleComplete(item.id);
      }}>{OK_CLOSE}</button
    >
  {:else if full && item && flag.state === 'review'}
    <button
      class="reviewed"
      data-mark-reviewed
      title="You've read {who}'s answer: clear Ready for review. Changing the card's status clears it too; closing this window does not."
      onclick={(e) => {
        e.stopPropagation();
        void task.clearAgentFlag(item.id);
      }}>✓ Mark reviewed</button
    >
  {/if}
  {#if full && item && flag.state === 'blocked'}
    <button
      class="reviewed"
      data-clear-blocked
      title="Take {who}'s blocked badge off this card. On an expired run this confirms the run stopped, so {who} can pick the card up again. It does not change who the card waits on."
      onclick={(e) => {
        e.stopPropagation();
        void task.clearAgentFlag(item.id);
      }}>✕ Clear</button
    >
  {/if}
  {#if full && item && flag.state === 'blocked' && !item.waiting_on_account_id}
    <!-- Blocked and waiting on nobody (it stopped at a step limit): the next move is a run. -->
    <span class="again" data-blocked-run><RunNow {item} /></span>
  {/if}
  {#if item && flag.state === 'failed'}
    <!-- Could not run: nobody is asked anything; the next move is a run. -->
    <span class="again" data-failed-run><RunNow {item} /></span>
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
  .agent-badge.needs-approval {
    --tone: var(--prio-high);
    --ink: var(--review-ink);
    font-weight: 600;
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
  }
  .state-working:not(.stale) .dot {
    animation: pulse 1.6s ease-in-out infinite;
  }
  @keyframes pulse {
    0%,
    100% {
      box-shadow: 0 0 0 0 color-mix(in srgb, var(--tone) 70%, transparent);
    }
    50% {
      box-shadow: 0 0 0 4px color-mix(in srgb, var(--tone) 0%, transparent);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .state-working .dot {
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
