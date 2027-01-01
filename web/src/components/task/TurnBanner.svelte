<script lang="ts">
  // The task window's "your move" banner, at the top: the card waits on the viewer (`wait`), or an
  // agent finished and asks the viewer to check its work (`review`). It carries the agent badge's
  // parts (age, Open link, Clear), so the window leaves that badge out.
  //  - One question: the question is the heading, its options answer in one tap.
  //  - Several: each question numbered, with its options as chips and a line to type in; "Send
  //    answers" submits structured per-question answers by question id once at least one question
  //    is answered; unanswered questions stay marked open rather than sent as "(no answer)".
  //  - A manual wait: who waits on the viewer and a way to reply in the thread.
  //  - A review: what to check is the heading. Approve closes the card, Send back writes to the agent,
  //    Keep open only takes the flag off (a card held for the viewer's OK stays held instead).
  import { tick } from 'svelte';
  import { safeAgentUrl } from '../../lib/conversation';
  import { keepComposerFocus } from '../../lib/focus';
  import { ago } from '../../lib/format';
  import { board } from '../../lib/store.svelte';
  import { task } from '../../lib/task.svelte';
  import type { AgentFlag, AskQuestion, ItemStanding } from '../../lib/types';
  import { APPROVE_CLOSE } from '../../lib/words';
  import Icon from '../Icon.svelte';

  type Wait = {
    structured: boolean;
    by: string | null;
    commentId: string | null;
    question: string | null;
    questions: AskQuestion[];
    /** Part of it is answered and with the agent; these are the questions still open. */
    rest?: boolean;
  };

  let {
    itemId,
    wait,
    review,
    flag,
  }: { itemId: string; wait: Wait | null; review: ItemStanding | null; flag: AgentFlag | null } = $props();

  const by = $derived(wait ? wait.by : (flag?.by ?? null));
  const who = $derived((by && board.accountName(by)) || 'Someone');
  const url = $derived(flag ? safeAgentUrl(flag.url, board.me?.link_schemes) : null);
  const several = $derived(!!wait?.structured && wait.questions.length > 1);

  // Several questions: a chip picked or a line typed per question; typing wins over a chip and
  // picking a chip clears the line. Keyed by the asking comment and question id.
  let picked = $state<Record<string, string>>({});
  let typed = $state<Record<string, string>>({});
  let sending = $state(false);
  let waitBanner = $state<HTMLDivElement>();
  const answerFocus = keepComposerFocus(() => {
    const active = document.activeElement;
    if (active instanceof HTMLInputElement && waitBanner?.contains(active) && active.classList.contains('wq-type')) {
      return active;
    }
    return waitBanner?.querySelector<HTMLInputElement>('input.wq-type') ?? null;
  });
  const qid = (q: AskQuestion, i: number) => q.id ?? `q${i + 1}`;
  const key = (q: AskQuestion, i: number) => `${wait?.commentId}:${qid(q, i)}`;
  const answerTo = (q: AskQuestion, i: number) => typed[key(q, i)]?.trim() || picked[key(q, i)] || '';
  const openCount = $derived(
    several ? wait!.questions.filter((q) => !q.answer && q.status !== 'answered').length : 0,
  );
  const ready = $derived(
    several && wait!.questions.some((q, i) => !q.answer && q.status !== 'answered' && !!answerTo(q, i)),
  );

  async function sendAnswers() {
    if (!wait || !ready) return;
    const answers: Record<string, string> = {};
    wait.questions.forEach((q, i) => {
      if (q.answer || q.status === 'answered') return;
      const val = answerTo(q, i);
      if (val) answers[qid(q, i)] = val;
    });
    if (!Object.keys(answers).length) return;
    const restore = answerFocus.capture();
    restore();
    sending = true;
    try {
      const ok = wait.commentId
        ? await task.answerQuestions(wait.commentId, answers)
        : await task.comment(
            itemId,
            wait.questions
              .map((q, i) => {
                const ans = answers[qid(q, i)];
                return ans ? `${i + 1}. ${q.question} **${ans.replace(/[\\`*_[\]~:]/g, '\\$&')}**` : null;
              })
              .filter(Boolean)
              .join('\n'),
          );
      if (ok) {
        picked = {};
        typed = {};
      }
    } finally {
      sending = false;
      await tick();
      restore();
    }
  }
</script>

{#snippet meta()}
  {#if flag}
    <span class="wq-meta" data-waiting-age>· {ago(flag.at, board.now)}</span>
    {#if url}<span class="wq-meta">·</span><a
        class="wq-open"
        data-waiting-open
        href={url}
        target={/^https?:/i.test(url) ? '_blank' : null}
        rel="noopener noreferrer"
        title="Open where the agent is working">Open ↗</a
      >{/if}
  {/if}
{/snippet}

{#if wait}
  <div class="turn waiting" data-banner="waiting" bind:this={waitBanner}>
    {#if several}
      <p class="wq-heading">{who} needs {openCount || wait.questions.length} {(openCount || wait.questions.length) === 1 ? 'answer' : 'answers'} from you</p>
      <div class="wq-head wq-sub"><Icon name="hourglass" size={13} /><span>Answer what you can, then send — unanswered questions stay open</span>{@render meta()}</div>
      <ol class="wq-list">
        {#each wait.questions as q, i}
          <li class="wq-item" data-question-id={qid(q, i)} data-question-status={q.answer ? 'answered' : (q.status ?? 'open')}>
            <p class="wq-q"><span>{i + 1}.</span> <span data-ask-question>{q.question}</span></p>
            {#if q.answer}
              <p class="wq-recorded" data-recorded-answer={qid(q, i)}>Answered: <strong>{q.answer}</strong></p>
            {:else}
              {#if q.options.length}
                <div class="wq-chips">
                  {#each q.options as option}
                    <button
                      class="wq-chip"
                      aria-pressed={picked[key(q, i)] === option && !typed[key(q, i)]?.trim()}
                      data-pick-option={option}
                      onclick={() => {
                        picked[key(q, i)] = option;
                        typed[key(q, i)] = '';
                      }}>{option}</button
                    >
                  {/each}
                </div>
              {/if}
              <input
                class="wq-type"
                aria-label="Answer to question {i + 1}"
                placeholder={q.options.length ? 'or type an answer' : 'Type an answer (leave blank to keep open)'}
                bind:value={() => typed[key(q, i)] ?? '', (v) => (typed[key(q, i)] = v)}
              />
            {/if}
          </li>
        {/each}
      </ol>
    {:else if wait.structured}
      <p class="wq-heading" data-waiting-question data-ask-question>{wait.question}</p>
      <div class="wq-head wq-sub">
        <Icon name="hourglass" size={13} />
        <span>{who} asks</span>
        {@render meta()}
      </div>
    {:else}
      <div class="wq-head">
        <Icon name="hourglass" size={13} />
        <strong>{who} is waiting on you</strong>
        {@render meta()}
      </div>
    {/if}
    <div class="wq-actions">
      {#if several}
        <button class="primary" data-send-answers disabled={!ready || sending} {...answerFocus.button} onclick={sendAnswers}>Send answers</button>
      {:else if wait.structured}
        {@const answeringOption = wait.commentId ? task.answering?.[wait.commentId] : undefined}
        {#each wait.questions[0]?.options ?? [] as option}
          <button
            class="secondary"
            data-answer-option={option}
            disabled={!!answeringOption}
            onclick={() => wait.commentId && void task.answer(wait.commentId, option)}>{#if answeringOption === option}<span class="ans-spin" aria-hidden="true"></span>{/if}{option}</button
          >
        {/each}
      {/if}
      <button class={several ? 'secondary' : 'primary'} data-answer onclick={() => task.reveal(wait.commentId)}>{several ? 'Reply in the thread' : wait.structured ? 'Answer' : 'Reply'}</button>
      {#if !wait.rest}
        <button class="link" data-not-waiting onclick={() => board.update(itemId, { waiting_on_account_id: null })}
          >Not waiting on me</button
        >
      {/if}
      {#if flag}
        <button
          class="link"
          data-clear-blocked
          title="Take the agent's blocked badge off this card. It does not change who the card waits on."
          onclick={() => task.clearAgentFlag(itemId)}>✕ Clear badge</button
        >
      {/if}
    </div>
  </div>
{:else if review}
  <div class="turn review" class:finished={flag?.finished} data-banner="review">
    <p class="wq-heading" data-review-check>{review.line}</p>
    <div class="wq-head wq-sub">
      <Icon name={flag?.finished ? 'check' : 'eye'} size={13} />
      <span>{flag?.finished ? `${who} finished. Close it when you are happy with it` : `${who} finished and asks you to check`}</span>
      {@render meta()}
    </div>
    <div class="wq-actions">
      <button class="primary" data-approve onclick={() => board.toggleComplete(itemId)}>{APPROVE_CLOSE}</button>
      <button
        class="secondary"
        data-send-back
        title="Write what {who} should change or do next. It picks the card up again when you send it."
        onclick={() => task.reveal(null, by ? board.accounts[by]?.handle : undefined)}>Send back</button
      >
      {#if !flag?.finished}
        <button
          class="link"
          data-keep-open
          title="Take Ready for review off and leave the card open. {who} does not start again by itself."
          onclick={() => task.clearAgentFlag(itemId)}>Keep open</button
        >
      {/if}
    </div>
  </div>
{/if}

<style>
  .turn {
    --tone: var(--danger);
    --ink: var(--danger-ink);
    margin-bottom: 12px;
    padding: 8px 12px;
    border: 1px solid color-mix(in srgb, var(--tone) 40%, transparent);
    border-radius: 8px;
    background: color-mix(in srgb, var(--tone) 8%, transparent);
    font-size: 13px;
  }
  .turn.review {
    --tone: var(--prio-high);
    --ink: var(--review-ink);
  }
  .turn.review.finished {
    --tone: var(--success);
    --ink: var(--done-ink);
  }
  .wq-heading {
    margin: 0 0 4px;
    font-size: 15px;
    font-weight: 700;
    color: var(--text);
    overflow-wrap: anywhere;
  }
  .wq-head {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    color: var(--ink);
  }
  .wq-sub {
    margin-bottom: 8px;
    font-size: 12.5px;
    color: var(--muted);
  }
  .wq-meta {
    color: var(--muted);
  }
  .wq-open {
    color: var(--ink);
    font-weight: 600;
    text-decoration: none;
  }
  .wq-open:hover {
    text-decoration: underline;
  }
  .wq-list {
    display: flex;
    flex-direction: column;
    gap: 12px;
    margin: 0 0 12px;
    padding: 0;
    list-style: none;
  }
  .wq-q {
    margin: 0 0 6px;
    font-size: 14px;
    font-weight: 600;
    color: var(--text);
    overflow-wrap: anywhere;
  }
  .wq-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 6px;
  }
  .wq-chip {
    min-height: 28px;
    padding: 3px 12px;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--panel);
    color: var(--text);
    font: inherit;
    font-size: 12.5px;
    cursor: pointer;
  }
  @media (pointer: coarse) {
    .wq-chip {
      min-height: 36px;
    }
  }
  .wq-chip[aria-pressed='true'] {
    border-color: var(--tone);
    background: color-mix(in srgb, var(--tone) 16%, var(--panel));
    font-weight: 600;
  }
  .wq-type {
    width: 100%;
    max-width: 420px;
    box-sizing: border-box;
    font-size: 13px;
  }
  .wq-actions {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .wq-actions button {
    min-height: 28px;
  }
  .wq-actions button[data-answer-option] {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .ans-spin {
    width: 11px;
    height: 11px;
    border-radius: 50%;
    border: 2px solid currentColor;
    border-top-color: transparent;
    animation: ans-spin 0.7s linear infinite;
  }
  @keyframes ans-spin {
    to {
      transform: rotate(360deg);
    }
  }
</style>
