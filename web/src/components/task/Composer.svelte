<script lang="ts">
  // The comment box at the foot of the activity column. Enter sends (Shift+Enter for a new
  // line); `@` opens a picker of people and agents; files can be attached from here too:
  // the paperclip, or paste a screenshot (or drop a file) on the box. It becomes a file on the
  // task and waits above the box as a thumbnail; Send adds a `📎 <filename>` line per file to
  // the comment, which the activity column shows as the picture (lib/activity `commentFiles`)
  // and an agent reads as the name of the file meant.
  import { untrack } from 'svelte';
  import { fileLine, fileSize } from '../../lib/activity';
  import { askFor, offerAskPerson } from '../../lib/conversation';
  import { draftKey } from '../../lib/drafts';
  import { persisted } from '../../lib/drafts.svelte';
  import { keepComposerFocus } from '../../lib/focus';
  import { isSendKey, MentionPicker } from '../../lib/mentions.svelte';
  import { board } from '../../lib/store.svelte';
  import { task } from '../../lib/task.svelte';
  import type { Account, Attachment, Comment } from '../../lib/types';
  import Avatars from '../Avatars.svelte';
  import Icon from '../Icon.svelte';

  let {
    itemId,
    onattach,
    askDefault = '',
    projectGuests = [],
    hiddenLatest = null,
    canShareHidden = false,
    sharingHidden = false,
    onShareHidden,
    answerQuestion = null,
    answerAskerName = '',
    onClearAnswerTarget,
  }: {
    itemId: string;
    onattach: () => void;
    askDefault?: string;
    projectGuests?: Account[];
    hiddenLatest?: Comment | null;
    canShareHidden?: boolean;
    sharingHidden?: boolean;
    onShareHidden?: () => void;
    answerQuestion?: Comment | null;
    answerAskerName?: string;
    onClearAnswerTarget?: () => void;
  } = $props();

  const draft = persisted(() => draftKey.comment(itemId));
  let area = $state<HTMLTextAreaElement>();
  let sending = $state(false);
  const composerFocus = keepComposerFocus(() => area);
  const picker = new MentionPicker(() => board.pickable);
  /** Ask: the handle this comment is addressed to ('' = a plain comment). */
  let ask = $state('');
  /** The viewer picked someone (or "no one") by hand: the default stops following the card. */
  let picked = $state(false);
  /** The viewer chose "Keep it open" for the open person-to-person question this reply would answer. */
  let keepOpen = $state(false);
  // When there is an open person-to-person question addressed to the viewer on this card,
  // prefer answering it (no agent Ask target) unless the viewer picks an Ask target by hand
  // or @mentions an agent in the draft.
  const effectiveAskDefault = $derived(answerQuestion ? '' : askDefault);

  let shownItem = '';
  let shownAnswerId = '';
  $effect(() => {
    if (itemId !== shownItem) {
      shownItem = itemId;
      picked = false;
      keepOpen = false;
    }
    const qid = answerQuestion?.id ?? '';
    if (qid !== shownAnswerId) {
      shownAnswerId = qid;
      keepOpen = false;
    }
    // An agent @mentioned in the text is who the question is for ("@my-agent can you…"); a
    // comment that @mentions only people is a plain comment, not an Ask to the default agent.
    if (!picked) ask = askFor(draft.value, askable, effectiveAskDefault);
  });
  // Asking yourself is never what you mean: the picker lists everyone else.
  const askable = $derived(board.pickable.filter((a) => a.id !== board.me?.account.id));
  const askName = $derived(board.pickable.find((a) => a.handle === ask)?.display_name ?? ask);
  // Answering a person-to-person question applies when not addressing this comment as a new Ask.
  const willAnswer = $derived(!!answerQuestion && !ask);
  // Typing @name of one person with a `?` offers "Ask Name"; never sends a question by itself.
  const askOffer = $derived(offerAskPerson(draft.value, askable, ask));

  // Warn before sending when writing to or asking a guest while the latest workspace-agent
  // answer above is still hidden from them, with the same one-click Share action.
  const addressedGuest = $derived.by((): Account | null => {
    if (!hiddenLatest || !projectGuests.length) return null;
    if (ask) {
      const hit = projectGuests.find((g) => g.handle === ask);
      if (hit) return hit;
    }
    const handles = new Set<string>();
    for (const m of draft.value.matchAll(/(^|[^\w@])@([a-z][a-z0-9_-]{1,31})/gi)) {
      handles.add(m[2].toLowerCase());
    }
    if (handles.size) {
      const hit = projectGuests.find((g) => handles.has(g.handle.toLowerCase()));
      if (hit) return hit;
    }
    return null;
  });
  const shareTargetLabel = $derived(
    projectGuests.length === 1 ? projectGuests[0].display_name : 'guests',
  );

  /** Put "@handle " in the box (Reply on a comment uses this). */
  export function mentionPerson(handle: string) {
    const prefix = draft.value && !/\s$/.test(draft.value) ? `${draft.value} ` : draft.value;
    draft.value = `${prefix}@${handle} `;
    queueMicrotask(() => {
      area?.focus();
      area?.setSelectionRange(draft.value.length, draft.value.length);
      autosize();
    });
  }

  /** Reply to a specific open person-to-person question: mark it answered by default and focus. */
  export function replyToQuestion(handle: string) {
    keepOpen = false;
    ask = '';
    picked = false;
    if (handle) {
      mentionPerson(handle);
    } else {
      area?.focus();
    }
  }

  /** Focus the box; with `to` (a handle), what is typed next goes to that account. */
  export function focus(to?: string) {
    if (to) {
      ask = to;
      picked = true;
    }
    area?.focus();
  }

  // A restored draft (or a switch to another card's draft) sizes the box to fit it.
  $effect(() => {
    void draft.value;
    autosize();
  });

  function autosize() {
    if (!area) return;
    area.style.height = 'auto';
    area.style.height = `${Math.min(area.scrollHeight + 2, 240)}px`;
  }

  function track() {
    if (area) picker.track(draft.value, area.selectionStart);
  }

  function pick(a: Account) {
    const out = area && picker.insert(draft.value, area.selectionStart, a);
    if (!out) return;
    draft.value = out.text;
    queueMicrotask(() => {
      area?.focus();
      area?.setSelectionRange(out.caret, out.caret);
    });
  }

  let attaching = $state(0);
  /** Files pasted or dropped here, already on the task, that go with the next comment. */
  let pending = $state<Attachment[]>([]);
  // Another card in the same window: its box starts with nothing waiting. (Compared by value:
  // the card's detail is replaced on every refresh, which is not another card.)
  let pendingFor = untrack(() => itemId);
  $effect.pre(() => {
    if (itemId === pendingFor) return;
    pendingFor = itemId;
    pending = [];
  });
  $effect(() => {
    for (const a of pending) void task.pictures.load(a);
  });

  /** Attach pasted or dropped files to the task; they wait above the box until Send. */
  async function attach(files: File[]) {
    const at = itemId;
    attaching += 1;
    const done = await task.upload(itemId, files);
    attaching -= 1;
    if (at === itemId) pending = [...pending, ...done];
    area?.focus();
  }

  /** Take a waiting file back: off the comment and off the task. */
  function unattach(a: Attachment) {
    pending = pending.filter((x) => x.id !== a.id);
    void task.removeAttachment(a.id);
  }

  // A screenshot on the clipboard arrives as a file with no text; text pastes as ever.
  function paste(e: ClipboardEvent) {
    const files = [...(e.clipboardData?.files ?? [])];
    if (!files.length) return;
    e.preventDefault();
    void attach(files);
  }

  function drop(e: DragEvent) {
    const files = [...(e.dataTransfer?.files ?? [])];
    if (!files.length) return;
    e.preventDefault();
    e.stopPropagation(); // the task window's own drop would attach them a second time
    void attach(files);
  }

  const ready = $derived(!attaching && (!!draft.value.trim() || pending.length > 0));

  async function send() {
    const text = draft.value.trim();
    if (!ready || sending) return;
    const restore = composerFocus.capture();
    const body = [text, ...pending.map((a) => fileLine(a.filename))].filter(Boolean).join('\n');
    const answersId = willAnswer && !keepOpen ? answerQuestion!.id : null;
    restore();
    sending = true;
    try {
      if (await task.comment(itemId, body, ask || null, answersId)) {
        pending = [];
        if (ask && board.pickable.some((a) => a.handle === ask && a.kind === 'agent')) {
          try {
            localStorage.setItem('slate.lastAsk', ask);
          } catch {
            // private mode: the default just falls back
          }
        }
        draft.value = '';
        picked = false;
        keepOpen = false;
        ask = effectiveAskDefault;
        onClearAnswerTarget?.();
        queueMicrotask(autosize);
      }
    } finally {
      sending = false;
      restore();
    }
  }

  function keys(e: KeyboardEvent) {
    if (picker.keydown(e, pick)) return;
    if (isSendKey(e)) {
      e.preventDefault();
      void send();
    } else if (e.key === 'Escape' && draft.value) {
      e.stopPropagation();
      area?.blur();
    }
  }
</script>

<div class="composer">
  {#if picker.open}
    <ul class="mentions" role="listbox" aria-label="Mention someone">
      {#each picker.people as a, i (a.id)}
        <li role="option" aria-selected={i === picker.active}>
          <!-- Arrow keys or the mouse, not Tab: the list closes a moment after the box loses focus. -->
          <button tabindex="-1" onmousedown={(e) => e.preventDefault()} onclick={() => pick(a)}>
            <Avatars people={[a]} />
            <span>{a.display_name}</span>
            <span class="muted small">@{a.handle}{a.kind === 'agent' ? ' · agent' : ''}</span>
          </button>
        </li>
      {/each}
    </ul>
  {/if}
  {#if pending.length || attaching}
    <ul class="chat-attach" aria-label="Files to send">
      {#each pending as a (a.id)}
        <li class:image={!!task.pictures.urls[a.id]}>
          {#if task.pictures.urls[a.id]}
            <img src={task.pictures.urls[a.id]} alt={a.filename} title={a.filename} />
          {:else}
            <Icon name="clip" size={14} />
            <span class="chat-attach-name" title={a.filename}>{a.filename}</span>
            <span class="muted small">{fileSize(a.size)}</span>
          {/if}
          <button class="chat-attach-x" type="button" aria-label="Remove {a.filename}" title="Remove" onclick={() => unattach(a)}
            ><Icon name="x" size={12} /></button
          >
        </li>
      {/each}
      {#if attaching}<li class="chat-attach-busy muted small" role="status">Uploading…</li>{/if}
    </ul>
  {/if}
  {#if willAnswer && answerQuestion}
    <div class="composer-answer-bar" class:kept={keepOpen} role="status" data-answer-bar={keepOpen ? 'kept' : 'answering'}>
      {#if !keepOpen}
        <span>Answers {answerAskerName ? `${answerAskerName}'s` : 'this'} question</span>
        <button
          type="button"
          class="composer-inline-btn"
          data-keep-question-open
          onclick={() => (keepOpen = true)}>Keep it open</button
        >
      {:else}
        <span>Keeping {answerAskerName ? `${answerAskerName}'s` : 'this'} question open</span>
        <button
          type="button"
          class="composer-inline-btn"
          data-mark-question-answered
          onclick={() => (keepOpen = false)}>Mark answered</button
        >
      {/if}
    </div>
  {/if}
  {#if askOffer}
    <div class="composer-ask-offer" role="status" data-ask-offer>
      <span>Make this an open question for {askOffer.display_name}?</span>
      <button
        type="button"
        class="composer-inline-btn"
        data-offer-ask={askOffer.handle}
        onclick={() => {
          ask = askOffer.handle;
          picked = true;
        }}>Ask {askOffer.display_name}</button
      >
    </div>
  {/if}
  {#if addressedGuest && hiddenLatest}
    <div class="composer-guest-warn" role="status" data-composer-hidden-warn>
      <span>{addressedGuest.display_name} can't see the latest answer above.</span>
      {#if canShareHidden && onShareHidden}
        <button
          type="button"
          class="composer-share-btn"
          data-composer-share
          disabled={sharingHidden}
          onclick={() => onShareHidden()}>Share with {shareTargetLabel}</button
        >
      {/if}
    </div>
  {/if}
  <textarea
    bind:this={area}
    bind:value={draft.value}
    rows="2"
    aria-label="Add comment"
    placeholder="Comment, or @mention someone. Enter to send · Shift+Enter for new line"
    oninput={() => {
      track();
      autosize();
    }}
    onclick={track}
    onkeydown={keys}
    onpaste={paste}
    ondrop={drop}
    onkeyup={(e) => (e.key === 'ArrowLeft' || e.key === 'ArrowRight') && track()}
    onblur={() => setTimeout(() => picker.close(), 150)}
  ></textarea>
  <div class="bar">
    <button class="icon" type="button" title="Mention someone" aria-label="Mention someone" onclick={() => {
      draft.value = `${draft.value}${draft.value && !/\s$/.test(draft.value) ? ' ' : ''}@`;
      queueMicrotask(() => {
        area?.focus();
        area?.setSelectionRange(draft.value.length, draft.value.length);
        track();
      });
    }}>@</button>
    <button class="icon" type="button" title="Attach a file" aria-label="Attach a file" onclick={onattach}><Icon name="clip" size={15} /></button>
    <select
      class="ask"
      aria-label="Ask"
      title="Ask someone: the comment stays open in their queue until they answer"
      bind:value={ask}
      onchange={() => (picked = true)}
    >
      <option value="">No one (comment)</option>
      {#each askable as a (a.id)}
        <option value={a.handle}>{a.display_name}{a.kind === 'agent' ? ' 🤖' : ''}</option>
      {/each}
    </select>
    <button class="send" disabled={!ready || sending} {...composerFocus.button} onclick={send}
      ><Icon name="send" size={14} /><span class="send-label">{ask ? `Ask ${askName}` : 'Comment'}</span></button
    >
  </div>
</div>

<style>
  .composer {
    position: relative;
    border: 1px solid var(--line);
    border-radius: 10px;
    background: var(--panel);
    padding: 6px;
  }
  .composer-guest-warn {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 6px 8px;
    margin-bottom: 4px;
    border-radius: 6px;
    background: color-mix(in srgb, var(--prio-high) 12%, transparent);
    border: 1px solid color-mix(in srgb, var(--prio-high) 35%, transparent);
    font-size: 12px;
    color: var(--text);
  }
  .composer-share-btn {
    border: 1px solid var(--line);
    background: var(--panel);
    color: var(--text);
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }
  .composer-share-btn:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent-ink);
  }
  .composer-answer-bar,
  .composer-ask-offer {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 5px 8px;
    margin-bottom: 4px;
    border-radius: 6px;
    background: var(--accent-soft);
    border: 1px solid color-mix(in srgb, var(--accent) 30%, transparent);
    font-size: 12px;
    color: var(--text);
  }
  .composer-answer-bar.kept {
    background: var(--card-hover);
    border-color: var(--line);
    color: var(--muted);
  }
  .composer-inline-btn {
    border: 1px solid var(--line);
    background: var(--panel);
    color: var(--text);
    border-radius: 6px;
    padding: 2px 8px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }
  .composer-inline-btn:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent-ink);
  }
  .composer:focus-within {
    border-color: var(--accent);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 18%, transparent);
  }
  textarea {
    border: 0;
    background: none;
    resize: none;
    padding: 6px;
    min-height: 44px;
    font-size: 14px;
    line-height: 1.45;
  }
  textarea:focus {
    outline: none;
  }
  .bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 2px;
    min-width: 0;
  }
  .bar .icon {
    border: 0;
    background: none;
    color: var(--muted);
    width: 28px;
    height: 28px;
    border-radius: 6px;
    display: inline-grid;
    place-items: center;
    padding: 0;
    font-weight: 600;
  }
  .bar .icon:hover {
    background: var(--card-hover);
    color: var(--text);
  }
  .ask {
    margin-left: auto;
    margin-right: 4px;
    flex: 0 1 auto;
    min-width: 0;
    max-width: 100%;
    font-size: 12px;
    padding: 4px 8px;
  }
  .send {
    flex: 0 1 auto;
    max-width: 100%;
    min-width: 0;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border: 0;
    border-radius: 6px;
    padding: 6px 12px;
    background: var(--accent-fill);
    color: var(--on-accent-fill);
    font-weight: 600;
    white-space: nowrap;
    font-size: 13px;
  }
  .send :global(svg) {
    flex: none;
  }
  .send-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }
  @media (pointer: coarse) {
    .ask {
      font-size: 16px;
    }
  }
  .send:disabled {
    opacity: 0.45;
    cursor: default;
  }
  .mentions {
    position: absolute;
    bottom: calc(100% + 6px);
    left: 0;
    right: 0;
    margin: 0;
    padding: 4px;
    list-style: none;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 8px;
    box-shadow: 0 8px 24px rgb(0 0 0 / 0.25);
    z-index: 30;
  }
  .mentions button {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    border: 0;
    background: none;
    padding: 6px 8px;
    border-radius: 6px;
    text-align: left;
  }
  .mentions li[aria-selected='true'] button,
  .mentions button:hover {
    background: var(--card-hover);
  }
</style>
