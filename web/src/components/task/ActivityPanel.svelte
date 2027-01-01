<script lang="ts">
  import type { Snippet } from 'svelte';
  // The right-hand column: comments as cards, history as small gray lines between them, all in
  // time order (ClickUp's activity). Live: the detail refreshes on every event for the item,
  // and this reloads the feed. Comments react, edit (your own), delete (your own; an admin
  // anyone's) and reply (an @mention).
  import { tick, untrack } from 'svelte';
  import {
    QUICK_REACTIONS,
    commentFiles,
    canDeleteComment,
    deleteCommentQuestion,
    entriesFrom,
    fileSize,
    highlightMentions,
    stamp,
    statusColor,
    statusInk,
    timeline,
  } from '../../lib/activity';
  import { agents } from '../../lib/agents.svelte';
  import { automationNames, automationOf } from '../../lib/automationref.svelte';
  import { agentAskStatus, collapsedChat, defaultAsk, isChat, pendingAgent, runNow, shortAge, shownProgress, unpickedAsk, unreadMidRun, updatedAgo } from '../../lib/conversation';
  import { draftKey, readDraft } from '../../lib/drafts';
  import { hasDraft, saveDraft } from '../../lib/drafts.svelte';
  import { fullStamp } from '../../lib/format';
  import { verb } from '../../lib/history';
  import { isSendKey } from '../../lib/mentions.svelte';
  import { codeCopy } from '../../lib/codecopy';
  import { liveActivity, type LiveLine } from '../../lib/liveactivity.svelte';
  import { renderMarkdown } from '../../lib/markdown';
  import { canStopRun } from '../../lib/permissions';
  import { fullText } from '../../lib/pickup';
  import { popover } from '../../lib/popover';
  import { liveRefs } from '../../lib/refs.svelte';
  import { ApiError, get } from '../../lib/api';
  import { canRevert, revertEvent, revertQuestion } from '../../lib/revert';
  import { board } from '../../lib/store.svelte';
  import { task } from '../../lib/task.svelte';
  import type { Comment, ItemDetail, SlateEvent } from '../../lib/types';
  import Avatars from '../Avatars.svelte';
  import AskQuestions from './AskQuestions.svelte';
  import Composer from './Composer.svelte';
  import Icon from '../Icon.svelte';
  import InlineApprovalCard from './InlineApprovalCard.svelte';
  import LiveActivity from './LiveActivity.svelte';
  import WatchersPicker from './WatchersPicker.svelte';

  // `actions`: how the next turn starts (Run now, Hand off), shown with the composer and its Ask
  // picker so the three sit together.
  let { item, onattach, actions }: { item: ItemDetail; onattach: () => void; actions?: Snippet } = $props();

  let feed = $state<HTMLElement>();
  let composer = $state<ReturnType<typeof Composer>>();
  let picking = $state<string | null>(null);
  let reactTrigger = $state<HTMLButtonElement | null>(null);
  let editing = $state<string | null>(null);
  let editText = $state('');

  // An edit left open when the card closed comes back open, with what was typed.
  $effect(() => {
    if (editing && item.comments.some((c) => c.id === editing)) return;
    const mine = item.comments.find((c) => c.author_id === task.me && hasDraft(draftKey.editComment(c.id)));
    if (mine) untrack(() => startEdit(mine));
  });

  function startEdit(c: Comment) {
    editing = c.id;
    editText = readDraft(draftKey.editComment(c.id)) || c.body_md;
  }

  function setEditText(c: Comment, v: string) {
    editText = v;
    saveDraft(draftKey.editComment(c.id), v === c.body_md ? '' : v);
  }

  function stopEdit(c: Comment) {
    editing = null;
    saveDraft(draftKey.editComment(c.id), '');
  }

  // Reload the feed whenever the detail refreshes (every event on the item lands here).
  $effect(() => {
    const id = item.id;
    void item.updated_at;
    void item.events.length;
    void item.events.at(-1)?.id;
    void task.loadActivity(id);
  });

  const entries = $derived(task.activity ?? entriesFrom(item.comments, item.events));
  const rows = $derived(
    timeline(entries, task.filter === 'all').filter((r) => task.filter === 'all' || (task.filter === 'comments') === (r.kind === 'comment')),
  );
  const commentCount = $derived(entries.filter((e) => e.kind === 'comment').length);

  // The card is the conversation: an agent's comments and the comments addressed to it read as
  // a chat; exchanges older than the newest start with their content clipped to a preview.
  const isAgent = (id: string | null | undefined) => !!id && board.accounts[id]?.kind === 'agent';
  const collapsed = $derived(collapsedChat(rows, isAgent));
  let opened = $state<Record<string, boolean>>({});

  // The live bubble: while an agent works, its latest note and how long ago it reported.
  const working = $derived(item.agent?.state === 'working' ? item.agent : null);
  let clock = $state(new Date());
  $effect(() => {
    if (!working) return;
    clock = new Date();
    const t = setInterval(() => (clock = new Date()), 1000);
    return () => clearInterval(t);
  });

  // The dots at the foot of the thread: an agent has the card's question, sent or started.
  const allComments = $derived(entries.flatMap((e) => (e.kind === 'comment' && e.comment ? [e.comment] : [])));
  const allEvents = $derived([...item.events, ...entries.flatMap((e) => (e.kind === 'event' && e.event ? [e.event] : []))]);
  const pending = $derived(pendingAgent(item, allComments, isAgent, allEvents));
  // The run going on now: where it began (a message sent after that is "not read yet" until the
  // agent reads it) and whether someone pressed Stop.
  const run = $derived(pending?.picked ? runNow(allEvents, pending.id) : { start: null, stopping: false });
  const canStop = $derived(
    !!pending?.picked && !!run.start && canStopRun(board.me, item.list_id, board.accounts[pending.id]),
  );
  let stopSent = $state<string | null>(null); // the run a Stop of ours is on its way to
  const stopping = $derived(run.stopping || (!!run.start && stopSent === run.start));
  async function stop() {
    if (!canStop || stopping) return;
    stopSent = run.start;
    if (!(await board.stopRun(item.id))) stopSent = null;
  }
  // An Ask nobody took within the pickup wait reads "not picked up", not "typing"; a minute tick
  // flips it without a refetch.
  let askClock = $state(new Date());
  $effect(() => {
    if (!pending || pending.picked) return;
    askClock = new Date();
    const t = setInterval(() => (askClock = new Date()), 30_000);
    return () => clearInterval(t);
  });
  const unpicked = $derived(unpickedAsk(pending, askClock));
  const full = $derived(pending && !pending.picked ? fullText(agents.entry(pending.id)) : null);
  // What the working agent is doing now, in a box under the dots: the run's lines so far when
  // the task opens mid-run, then the stream's. A run that ended takes its lines with it.
  const workingBy = $derived(pending?.picked ? pending.id : null);
  $effect(() => {
    const id = item.id;
    if (workingBy) void liveActivity.load(id);
    else liveActivity.clear(id);
  });
  const liveLines = $derived(workingBy ? (liveActivity.lines[item.id] ?? []) : []);
  const liveApproval = $derived(workingBy ? (liveActivity.approvals[item.id] ?? null) : null);
  const connectionLost = $derived(item.agent?.reconciliation_required ? item.agent : null);
  const canConfirmStopped = $derived(
    !!connectionLost &&
      board.me?.account.kind === 'person' &&
      canStopRun(board.me, item.list_id, board.accounts[connectionLost.by]),
  );
  // Who the Ask picker starts on (the card's agent, else the one you asked last).
  const askDefault = $derived(defaultAsk(item, allComments, board.pickable, lastAsk(), board.projectAgents(item.list_id)));

  function lastAsk(): string | null {
    try {
      return localStorage.getItem('slate.lastAsk');
    } catch {
      return null; // the Ask picker still works without a remembered recipient
    }
  }

  // Stay pinned to the bottom unless the reader scrolled up. Bring the viewer's newest open Ask
  // to the top once if the bottom would hide it above a long comment.
  let pinned = true;
  let askShown: string | null = null;
  $effect(() => {
    const me = task.me;
    const tail = rows.filter((r) => r.kind === 'comment' && r.comment.ask &&
      r.comment.assignee_id === me && !r.comment.resolved_at).at(-1);
    const askId = tail?.kind === 'comment' ? tail.comment.id : null;
    const viewport = feed;
    void pending;
    void (liveLines.length > 0); // the box appearing grows the feed once; its lines never do
    void liveApproval?.request_id;
    if (!pinned || !viewport) return;
    void tick().then(() => {
      if (viewport !== feed || !pinned) return;
      const bottom = viewport.scrollHeight - viewport.clientHeight;
      const ask = askId && askId !== askShown
        ? viewport.querySelector<HTMLElement>(`[data-open-ask-for-me="${askId}"]`)
        : null;
      if (ask) {
        const top = viewport.scrollTop + ask.getBoundingClientRect().top - viewport.getBoundingClientRect().top;
        if (top < bottom) {
          askShown = askId;
          pinned = false;
          viewport.scrollTop = top - 8;
          return;
        }
      }
      viewport.scrollTop = bottom;
    });
  });

  // The banner's Answer: open the comment that asks, scroll it into view, light it, focus the box.
  let lit = $state<string | null>(null);
  $effect(() => {
    const req = task.revealing;
    if (!req) return;
    untrack(() => {
      if (req.commentId) opened[req.commentId] = true;
      void tick().then(() => {
        const el = req.commentId ? feed?.querySelector<HTMLElement>(`[data-comment="${req.commentId}"]`) : null;
        if (el) {
          el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
          lit = req.commentId;
          setTimeout(() => lit === req.commentId && (lit = null), 2400);
        }
        composer?.focus(req.to);
      });
    });
  });

  const ctx = {
    name: (id: string) => board.accountName(id),
    status: (id: string) => statusName(id),
    title: (id: string) => board.items[id]?.title,
    byHandle: (handle: string) => Object.values(board.accounts).find((a) => a.handle === handle)?.display_name,
  };

  const authorName = (c: Comment) =>
    (c.author_id ? board.accountName(c.author_id) : undefined) ??
    (c.author_handle ? '@' + c.author_handle : undefined) ??
    (c.author_id === null ? 'The team' : undefined);

  function statusName(id: string): string | undefined {
    for (const l of Object.values(board.lists)) {
      const s = l.statuses.find((x) => x.id === id);
      if (s) return s.name;
    }
    return undefined;
  }

  function statusOf(id: unknown) {
    for (const l of Object.values(board.lists)) {
      const s = l.statuses.find((x) => x.id === id);
      if (s) return s;
    }
    return undefined;
  }

  function person(id: string | null | undefined) {
    const a = id ? board.accounts[id] : undefined;
    return a ? [a] : [];
  }

  // A comment names the files sent with it (`📎 <filename>` lines, written by the comment box):
  // those lines are shown as the pictures themselves (Attachments loads them), under the rest of
  // the text.
  function parts(c: Comment) {
    return commentFiles(c.body_md, item.attachments ?? []);
  }

  function body(c: Comment): string {
    return highlightMentions(
      renderMarkdown(parts(c).text, { refs: liveRefs() }),
      (h) => Object.values(board.accounts).some((a) => a.handle === h),
      board.me?.account.handle,
    );
  }

  function reactors(ids: string[]): string {
    return ids.map((id) => (id === task.me ? 'You' : (board.accountName(id) ?? 'Someone'))).join(', ');
  }

  const SOURCES: Record<string, string> = { api: 'via API', mcp: 'via MCP', system: 'automatically' };

  // What did it (an automation, Slate itself) always shows. How an agent reached Slate ("via
  // API", "via MCP") is plumbing: only the History view says it. The board itself writes
  // through the API, so for a person it says nothing anywhere.
  function showSource(ev: SlateEvent): boolean {
    if (ev.source === 'system' || automationOf(ev)) return true;
    if (task.filter !== 'events') return false;
    return ev.source === 'mcp' || (ev.source === 'api' && board.accounts[ev.actor_id]?.kind === 'agent');
  }

  // An agent's answer keeps what its run did ("6 steps"): opened in place, fetched once.
  let runOpen = $state<Record<string, boolean>>({});
  let runLogs = $state<Record<string, LiveLine[] | 'loading' | 'failed'>>({});
  async function toggleRun(c: Comment) {
    runOpen[c.id] = !runOpen[c.id];
    if (!runOpen[c.id] || Array.isArray(runLogs[c.id]) || runLogs[c.id] === 'loading') return;
    runLogs[c.id] = 'loading';
    try {
      runLogs[c.id] = (await get<{ lines: LiveLine[] }>(`/comments/${c.id}/run`)).lines;
    } catch {
      runLogs[c.id] = 'failed';
    }
  }

  function sourceLabel(ev: SlateEvent): string {
    const rule = automationOf(ev);
    if (rule) automationNames.ensure((what, e) => board.loadFailed(what, e));
    if (rule) return `by automation${automationNames.name(rule) ? ` “${automationNames.name(rule)}”` : ''}`;
    return SOURCES[ev.source];
  }

  const isGuest = $derived(board.me?.account.role === 'guest');
  const projectGuests = $derived(isGuest ? [] : (board.projectGuests?.(item.list_id) ?? []));
  const canShareAnswer = $derived(!isGuest && board.canManage);
  const shareTargetLabel = $derived(
    projectGuests.length === 1 ? projectGuests[0].display_name : 'guests',
  );

  function isWorkspaceAgentId(id: string | null | undefined): boolean {
    if (!id) return false;
    const a = board.accounts[id];
    return !!a && a.kind === 'agent' && a.role !== 'guest' && a.handle !== 'slate';
  }

  function isShareableAgentAnswer(c: Comment): boolean {
    return (
      !isGuest &&
      projectGuests.length > 0 &&
      isWorkspaceAgentId(c.author_id) &&
      !c.ask &&
      !isWorkspaceAgentId(c.assignee_id)
    );
  }

  const hiddenLatest = $derived.by((): Comment | null => {
    if (isGuest || !projectGuests.length) return null;
    const answers = allComments.filter((c) => isShareableAgentAnswer(c));
    const newest = answers.at(-1);
    return newest && !newest.shared_by_id ? newest : null;
  });

  // Open person-to-person questions addressed to the viewer on this card. Replying via a
  // question's own Reply, or posting a plain comment when it is the only open question to you,
  // marks it answered by default (with a visible "Keep it open" choice in the composer).
  const isPersonQuestion = (c: Comment) =>
    !!c.assignee_id &&
    !c.ask &&
    !isAgent(c.assignee_id) &&
    !!c.author_id &&
    !isAgent(c.author_id);

  const openPersonQuestionsToMe = $derived(
    board.me?.account.kind === 'person'
      ? allComments.filter((c) => c.assignee_id === task.me && !c.resolved_at && isPersonQuestion(c))
      : [],
  );
  let replyTargetId = $state<string | null>(null);
  let replyItemId = '';
  $effect(() => {
    if (item.id !== replyItemId) {
      replyItemId = item.id;
      replyTargetId = null;
    } else if (replyTargetId && !openPersonQuestionsToMe.some((c) => c.id === replyTargetId)) {
      replyTargetId = null;
    }
  });
  const activeAnswerQuestion = $derived.by((): Comment | null => {
    if (replyTargetId) {
      const explicit = openPersonQuestionsToMe.find((c) => c.id === replyTargetId);
      if (explicit) return explicit;
    }
    return openPersonQuestionsToMe.length === 1 ? openPersonQuestionsToMe[0] : null;
  });
  const activeAnswerAskerName = $derived(
    activeAnswerQuestion?.author_id ? (board.accountName(activeAnswerQuestion.author_id) ?? '') : '',
  );

  let sharingId = $state<string | null>(null);
  async function toggleShare(c: Comment, share: boolean) {
    if (!canShareAnswer || sharingId) return;
    sharingId = c.id;
    try {
      await (share ? task.shareComment(c.id) : task.unshareComment(c.id));
    } finally {
      sharingId = null;
    }
  }

  function eventText(ev: SlateEvent, times: number): string {
    const who =
      ev.actor_id === task.me
        ? 'You'
        : (board.accountName(ev.actor_id) ?? (ev.source === 'system' ? 'Slate' : 'Someone'));
    const what = verb(ev, { ...ctx, now: board.now });
    return `${who} ${what}${times > 1 && ev.field === 'body_md' ? ` (${times} saves)` : ''}`;
  }

  async function removeComment(c: Comment) {
    if (!window.confirm(deleteCommentQuestion(c, task.me, authorName(c)))) return;
    if (await task.deleteComment(c.id)) saveDraft(draftKey.editComment(c.id), '');
  }

  async function saveEdit(c: Comment) {
    const t = editText.trim();
    if (t && t !== c.body_md && !(await task.editComment(c.id, t))) return;
    if (t && t !== c.body_md) c.body_md = t;
    stopEdit(c);
  }

  // Revert from the log: a change someone else made goes back through POST /events/{id}/revert
  // (a new change as you). The row stays disabled with the server's reason after a 409.
  let reverting = $state<string | null>(null);
  let revertBlocked = $state<Record<string, string>>({});
  async function revert(ev: SlateEvent) {
    const who = board.accountName(ev.actor_id) ?? 'someone';
    if (!window.confirm(revertQuestion(ev, who))) return;
    reverting = ev.id;
    try {
      await revertEvent(ev.id);
      board.flash('Put back. The history keeps both changes.');
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      if (e instanceof ApiError && e.status === 409) revertBlocked[ev.id] = msg;
      board.fail(msg);
    } finally {
      reverting = null;
    }
  }
</script>

<aside class="activity" aria-label="Activity">
  <header>
    <h2>Activity</h2>
    <div class="seg" role="tablist" aria-label="Show">
      <button role="tab" aria-selected={task.filter === 'all'} onclick={() => (task.filter = 'all')}>All</button>
      <button role="tab" aria-selected={task.filter === 'comments'} onclick={() => (task.filter = 'comments')}
        >Comments{commentCount ? ` ${commentCount}` : ''}</button
      >
      <button role="tab" aria-selected={task.filter === 'events'} onclick={() => (task.filter = 'events')}>History</button>
    </div>
    <WatchersPicker itemId={item.id} watchers={item.watchers ?? []} />
  </header>

  {#if working}
    <div class="live" role="status" aria-live="polite" data-live-bubble>
      <span class="live-dot pulse-ring" aria-hidden="true"></span>
      <div class="live-body">
        <div class="live-head">
          <strong>{board.accountName(working.by) ?? 'An agent'}</strong> is working{#if shownProgress(working.progress) != null}
            · {shownProgress(working.progress)}%{/if}
          <time datetime={working.at} data-live-age>{updatedAgo(working.at, clock)}</time>
        </div>
        {#if working.note}<div class="live-note">{working.note}</div>{/if}
      </div>
    </div>
  {/if}

  <div
    class="feed"
    bind:this={feed}
    onscroll={() => feed && (pinned = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 40)}
  >
    {#each rows as r (r.key)}
      {#if r.kind === 'comment'}
        {@const c = r.comment}
        {@const foldable = collapsed.has(c.id) && editing !== c.id}
        {@const folded = foldable && !opened[c.id]}
        <article
          class="comment"
          data-comment={c.id}
          data-chat-collapsed={folded ? '' : undefined}
          class:folded
          class:lit={lit === c.id}
          class:mine={c.author_id === task.me}
          class:mentions-me={c.mentions?.includes(board.me?.account.handle ?? '')}
          class:chat={isChat(c, isAgent)}
          class:from-agent={isAgent(c.author_id)}
          data-chat={isChat(c, isAgent) ? (isAgent(c.author_id) ? 'agent' : 'person') : undefined}
        >
          <AskQuestions comment={c} />
          <div class="who">
            <Avatars people={person(c.author_id)} />
            <strong>{authorName(c)}</strong>
            <time class="muted" datetime={c.created_at} title={fullStamp(c.created_at)}>{stamp(c.created_at, board.now)}</time>
            {#if c.edited_at}<span class="muted" title="Edited {fullStamp(c.edited_at)}">(edited)</span>{/if}
            {#if c.assignee_id && !c.ask}
              {@const agentAsk = board.accounts[c.assignee_id]?.kind === 'agent' ? agentAskStatus(c, pending, allEvents, run.start) : null}
              <span
                class="ask-pill"
                class:resolved={!!c.resolved_at}
                class:working={agentAsk === 'working'}
                data-ask={c.resolved_at ? 'resolved' : 'open'}
              >
                <Avatars people={person(c.assignee_id)} />
                {#if agentAsk}
                  <!-- For an agent this is its next turn (an ask, or a reply to its question). -->
                  Sent to {board.accountName(c.assignee_id) ?? 'the agent'} · {agentAsk === 'handled' ? 'Handled' : agentAsk === 'working' ? 'Working on it' : 'Not handled yet'}
                {:else}
                  Asked {board.accountName(c.assignee_id) ?? 'someone'} · {!c.resolved_at ? 'Open' : c.resolved_reason === 'answered' ? 'Answered' : 'Resolved'}
                {/if}
              </span>
            {/if}
            {#if c.seen_at}
              <span class="seen" data-seen="yes" title="{board.accountName(c.seen_by_id ?? c.assignee_id ?? '') ?? 'The agent'} got this while it was working, {fullStamp(c.seen_at)}">
                <Icon name="check" size={12} /> {board.accountName(c.seen_by_id ?? c.assignee_id ?? '') ?? 'The agent'} got this mid-run
              </span>
            {:else if pending?.picked && unreadMidRun(c, allEvents, pending.id, run.start)}
              <span class="seen waiting" data-seen="no" title="{board.accountName(pending.id) ?? 'The agent'} is working. This reaches it during the run when its runner can pass it on; otherwise it is the agent's next turn.">
                Sending to {board.accountName(pending.id) ?? 'the agent'}…
              </span>
            {/if}
          </div>
          <div class="comment-content" inert={folded}>
            {#if editing === c.id}
              <textarea
                class="edit"
                aria-label="Edit comment"
                rows="3"
                bind:value={() => editText, (v) => setEditText(c, v)}
                onkeydown={(e) => {
                  if (isSendKey(e)) {
                    e.preventDefault();
                    void saveEdit(c);
                  }
                  if (e.key === 'Escape') {
                    e.stopPropagation();
                    stopEdit(c);
                  }
                }}
              ></textarea>
              <div class="inline small">
                <button class="primary" onclick={() => saveEdit(c)}>Save</button>
                <button class="link" onclick={() => stopEdit(c)}>Cancel</button>
              </div>
            {:else}
              {@const sent = parts(c)}
              {#if sent.text}
                {@const rendered = body(c)}
                <div class="md text" use:codeCopy={rendered}>{@html rendered}</div>
              {/if}
              {#if sent.files.length}
                <ul class="chat-files" aria-label="Files">
                  {#each sent.files as a (a.id)}
                    <li>
                      {#if task.pictures.urls[a.id]}
                        <button class="chat-file-image" title="Open {a.filename}" aria-label="Open {a.filename}" onclick={() => task.open(a)}>
                          <img src={task.pictures.urls[a.id]} alt={a.filename} loading="lazy" />
                        </button>
                      {:else}
                        <button class="chat-file" title="Open {a.filename}" aria-label="Open {a.filename}" onclick={() => task.open(a)}>
                          <Icon name="clip" size={14} />
                          <span class="chat-file-name">{a.filename}</span>
                          <span class="muted small">{fileSize(a.size)}</span>
                        </button>
                      {/if}
                    </li>
                  {/each}
                </ul>
              {/if}
            {/if}
          </div>
          {#if !folded && c.run_steps && runOpen[c.id]}
            {@const log = runLogs[c.id]}
            <div class="run-log" data-run-log>
              {#if Array.isArray(log)}
                <LiveActivity lines={log} label="What the agent did in this run" tall />
              {:else}
                <p class="muted small">{log === 'failed' ? 'Could not load what the agent did.' : 'Loading…'}</p>
              {/if}
            </div>
          {/if}
          {#if isShareableAgentAnswer(c)}
            {#if c.shared_by_id}
              <div class="guest-visibility shared" data-guest-shared={c.id}>
                <span class="gv-text">
                  <Icon name="eye" size={12} /> Shared with {shareTargetLabel}
                  {#if board.accountName(c.shared_by_id)} as {board.accountName(c.shared_by_id)}{/if}
                </span>
                {#if canShareAnswer}
                  <button
                    type="button"
                    class="gv-btn undo"
                    data-unshare-comment={c.id}
                    disabled={sharingId === c.id}
                    onclick={() => void toggleShare(c, false)}>Undo</button
                  >
                {/if}
              </div>
            {:else}
              <div class="guest-visibility hidden" data-guest-hidden={c.id}>
                <span class="gv-text"><Icon name="lock" size={12} /> Guests can't see this</span>
                {#if canShareAnswer}
                  <button
                    type="button"
                    class="gv-btn"
                    data-share-comment={c.id}
                    disabled={sharingId === c.id}
                    onclick={() => void toggleShare(c, true)}>Share with {shareTargetLabel}</button
                  >
                {/if}
              </div>
            {/if}
          {/if}
          <div class="foot" hidden={folded}>
            {#if c.run_steps}
              <button
                class="steps"
                class:open={runOpen[c.id]}
                data-run-steps
                aria-expanded={!!runOpen[c.id]}
                title={runOpen[c.id] ? 'Hide what the agent did' : 'Show the tool calls and steps behind this message'}
                onclick={() => toggleRun(c)}
              >
                <span class="chev" aria-hidden="true"></span>{c.run_steps} {c.run_steps === 1 ? 'step' : 'steps'}
              </button>
            {/if}
            {#each c.reactions ?? [] as rx (rx.emoji)}
              <button
                class="rx"
                class:on={rx.account_ids.includes(task.me)}
                title={reactors(rx.account_ids)}
                aria-label="{rx.emoji} {rx.account_ids.length}, {reactors(rx.account_ids)}"
                onclick={() => task.react(c, rx.emoji)}>{rx.emoji} {rx.account_ids.length}</button
              >
            {/each}
            <span class="react-wrap">
              <button
                class="act react-add"
                title="React"
                aria-label="Add reaction"
                onclick={(e) => {
                  reactTrigger = e.currentTarget;
                  picking = picking === c.id ? null : c.id;
                }}
                ><Icon name="smile" size={14} /></button
              >
              {#if picking === c.id}
                <span class="react-pop" role="menu" use:popover={{ close: () => (picking = null), trigger: reactTrigger }}>
                  {#each QUICK_REACTIONS as e (e)}
                    <button role="menuitem" aria-label="React {e}" onclick={() => {
                      picking = null;
                      void task.react(c, e);
                    }}>{e}</button>
                  {/each}
                </span>
              {/if}
            </span>
            {#if c.author_id && board.accounts[c.author_id]?.handle}
              <button
                class="act"
                data-reply-comment={c.id}
                onclick={() => {
                  const handle = board.accounts[c.author_id!]?.handle ?? '';
                  if (openPersonQuestionsToMe.some((q) => q.id === c.id)) {
                    replyTargetId = c.id;
                    composer?.replyToQuestion(handle);
                  } else {
                    composer?.mentionPerson(handle);
                  }
                }}>Reply</button
              >
            {/if}
            {#if c.assignee_id && !c.resolved_at && (c.assignee_id === task.me || c.author_id === task.me)}
              <button class="act" onclick={() => task.resolveComment(c.id)}>Resolve</button>
            {/if}
            {#if c.assignee_id && c.resolved_at && isPersonQuestion(c) && (c.author_id === task.me || board.canManage)}
              <button
                class="act"
                data-reopen-question={c.id}
                onclick={() => void task.reopenComment(c.id, c.assignee_id!)}>Reopen</button
              >
            {/if}
            {#if c.author_id === task.me && editing !== c.id}
              <button class="act" onclick={() => startEdit(c)}>Edit</button>
            {/if}
            {#if canDeleteComment(c, board.me) && editing !== c.id}
              <button class="act" onclick={() => removeComment(c)}>Delete</button>
            {/if}
          </div>
          {#if foldable}
            <button class="fold-toggle" type="button" aria-expanded={!folded} onclick={() => (opened[c.id] = folded)}>
              {folded ? 'Show all' : 'Show less'} <span class="chev" aria-hidden="true"></span>
            </button>
          {/if}
        </article>
      {:else}
        <div class="ev" title="{fullStamp(r.at)}{r.event.session_ref ? ` · session ${r.event.session_ref}` : ''}">
          <span class="line">
            {#if r.event.type === 'item.status_changed'}
              {@const from = statusOf(r.event.before)}
              {@const to = statusOf(r.event.after)}
              {r.event.actor_id === task.me ? 'You' : (board.accountName(r.event.actor_id) ?? (r.event.source === 'system' ? 'Slate' : 'Someone'))} changed status
              {#if from}from <span class="st" style="--c: {statusColor(from)}; --ink: {statusInk(from)}">{from.name}</span>{/if}
              to <span class="st" style="--c: {statusColor(to)}; --ink: {statusInk(to)}">{to?.name ?? '?'}</span>
            {:else}
              {eventText(r.event, r.times)}
            {/if}
            {#if showSource(r.event)}<span class="src">{sourceLabel(r.event)}</span>{/if}
          </span>
          <time datetime={r.at}>{stamp(r.at, board.now)}</time>
          {#if !isGuest && canRevert(r.event, task.me)}
            <button
              class="revert"
              data-revert={r.event.id}
              disabled={reverting === r.event.id || !!revertBlocked[r.event.id]}
              title={revertBlocked[r.event.id] ?? 'Put this change back (a new change, as you)'}
              onclick={() => revert(r.event)}>{revertBlocked[r.event.id] ? 'Changed since' : 'Revert'}</button
            >
          {/if}
        </div>
      {/if}
    {:else}
      <p class="empty muted">No {task.filter === 'comments' ? 'comments' : 'activity'} yet.</p>
    {/each}
    {#if connectionLost && task.filter !== 'events'}
      <div
        class="typing unpicked"
        role="status"
        aria-live="polite"
        data-agent-pending="lost"
        title={connectionLost.note ?? 'Connection lost — confirm the run stopped before retrying.'}
      >
        <div class="typing-head">
          <span>
            <strong>{board.accountName(connectionLost.by) ?? 'The agent'}</strong> · Connection lost
          </span>
          {#if canConfirmStopped}
            <button
              class="stop"
              data-confirm-stopped
              title="Confirm {board.accountName(connectionLost.by) ?? 'the agent'} stopped so the card can run again"
              onclick={() => void task.clearAgentFlag(item.id)}
            >
              Confirm stopped
            </button>
          {/if}
        </div>
      </div>
    {:else if pending && full && task.filter !== 'events'}
      <div class="typing" role="status" aria-live="polite" data-agent-pending="full"
        title="It starts when one of the tasks the agent is on now ends. Open Agents to see them.">
        <span>
          <strong>{board.accountName(pending.id) ?? 'The agent'}</strong>
          {full}{pending.since ? ` (asked ${shortAge(pending.since, askClock)} ago)` : ''}.
        </span>
      </div>
    {:else if pending && unpicked && task.filter !== 'events'}
      <div class="typing unpicked" role="status" aria-live="polite" data-agent-pending="unpicked"
        title="No run has started for this Ask. The agent may have no runner connected; open Agents to check, or assign the card to an agent that runs.">
        <span>
          <strong>{board.accountName(pending.id) ?? 'The agent'}</strong>
          hasn't picked this up{pending.since ? ` (asked ${shortAge(pending.since, askClock)} ago)` : ''}. Check agent status.
        </span>
      </div>
    {:else if pending && task.filter !== 'events'}
      <div class="typing" class:has-lines={liveLines.length > 0 || !!liveApproval} data-agent-pending={pending.picked ? 'working' : 'sent'}>
        <div class="typing-head" role="status" aria-live="polite">
          {#if pending.picked}
            <span class="dots" aria-hidden="true"><span></span><span></span><span></span></span>
          {/if}
          <span>
            <strong>{board.accountName(pending.id) ?? 'The agent'}</strong>
            · {pending.picked
              ? stopping
                ? 'Stop requested'
                : liveApproval && !liveApproval.decided
                  ? 'Waiting for approval'
                  : 'Working'
              : 'Sent'}
          </span>
          {#if canStop}
            <button class="stop" data-stop-run disabled={stopping}
              title={stopping ? 'Stop was sent; waiting for verified stop confirmation' : 'Stop what the agent is doing on this task'}
              onclick={stop}>
              <span class="stop-square" aria-hidden="true"></span>{stopping ? 'Stop requested' : 'Stop'}
            </button>
          {/if}
        </div>
        {#if liveApproval}
          {#key `${item.id}:${liveApproval.request_id}`}
            <InlineApprovalCard itemId={item.id} listId={item.list_id} approval={liveApproval} agent={board.accounts[pending.id]} />
          {/key}
        {/if}
        {#if liveLines.length}<LiveActivity lines={liveLines} />{/if}
      </div>
    {/if}
  </div>

  <div class="compose">
    {#if actions}{@render actions()}{/if}
    <Composer
      bind:this={composer}
      itemId={item.id}
      {askDefault}
      {onattach}
      {projectGuests}
      {hiddenLatest}
      canShareHidden={canShareAnswer}
      sharingHidden={!!hiddenLatest && sharingId === hiddenLatest.id}
      onShareHidden={() => {
        if (hiddenLatest) void toggleShare(hiddenLatest, true);
      }}
      answerQuestion={activeAnswerQuestion}
      answerAskerName={activeAnswerAskerName}
      onClearAnswerTarget={() => (replyTargetId = null)}
    />
  </div>
</aside>

<style>
  .live {
    display: flex;
    gap: 10px;
    align-items: flex-start;
    margin: 10px 16px 0;
    padding: 8px 12px;
    border-radius: 12px;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
    background: color-mix(in srgb, var(--accent) 10%, transparent);
    font-size: 13px;
  }
  .live-dot {
    flex: none;
    width: 8px;
    height: 8px;
    margin-top: 5px;
    border-radius: 50%;
    background: var(--accent);
  }
  .live-body {
    min-width: 0;
    flex: 1;
  }
  .live-head time {
    margin-left: 6px;
    color: var(--muted);
    font-size: 11.5px;
  }
  .live-note {
    color: var(--muted);
    overflow-wrap: anywhere;
  }
  .typing-head {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .typing.has-lines {
    display: block;
  }
  .typing {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-right: 24px;
    padding: 8px 12px;
    border-radius: 8px;
    background: color-mix(in srgb, var(--accent) 8%, transparent);
    font-size: 13px;
    color: var(--muted);
  }
  .typing strong {
    color: var(--text);
  }
  .stop {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin-left: auto;
    padding: 3px 10px;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: var(--panel);
    color: var(--text);
    font-size: 12px;
    cursor: pointer;
  }
  .stop:hover:not(:disabled) {
    border-color: var(--danger);
    color: var(--danger-ink);
  }
  .stop:disabled {
    cursor: default;
    color: var(--muted);
  }
  .stop-square {
    width: 8px;
    height: 8px;
    border-radius: 2px;
    background: currentColor;
  }
  .seen {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    margin-left: 6px;
    font-size: 12px;
    white-space: nowrap;
    padding: 1px 8px 1px 6px;
    border-radius: 999px;
    border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: var(--accent-ink);
  }
  .seen.waiting {
    border-color: var(--line);
    background: none;
    color: var(--muted);
  }
  .dots {
    display: inline-flex;
    gap: 3px;
  }
  .dots span {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--accent);
    animation: typing-bounce 1.2s ease-in-out infinite;
  }
  .dots span:nth-child(2) {
    animation-delay: 0.15s;
  }
  .dots span:nth-child(3) {
    animation-delay: 0.3s;
  }
  @keyframes typing-bounce {
    0%,
    60%,
    100% {
      transform: translateY(0);
      opacity: 0.45;
    }
    30% {
      transform: translateY(-4px);
      opacity: 1;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .dots span {
      animation: none;
    }
  }
  .comment.lit {
    box-shadow: 0 0 0 2px var(--danger);
    transition: box-shadow 0.3s;
  }
  .comment.chat.from-agent {
    margin-right: 24px;
  }
  .comment.chat:not(.from-agent) {
    margin-left: 24px;
    background: color-mix(in srgb, var(--accent) 6%, var(--panel));
  }
  .ask-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    margin-left: 6px;
    padding: 1px 8px 1px 2px;
    border-radius: 999px;
    font-size: 12px;
    border: 1px solid color-mix(in srgb, var(--prio-high) 45%, transparent);
    background: color-mix(in srgb, var(--prio-high) 12%, transparent);
  }
  .ask-pill.working {
    border-color: color-mix(in srgb, var(--accent) 45%, transparent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
  }
  .ask-pill.resolved {
    border-color: var(--line);
    background: none;
    color: var(--muted);
  }
  .activity {
    display: flex;
    flex-direction: column;
    min-height: 0;
    background: color-mix(in srgb, var(--bg) 60%, var(--panel));
    border-left: 1px solid var(--line);
  }
  header {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 12px 16px;
    border-bottom: 1px solid var(--line);
  }
  h2 {
    margin: 0;
    font-size: 15px;
    font-weight: 600;
    margin-right: auto;
  }
  .seg {
    display: inline-flex;
    background: var(--chip);
    border-radius: 7px;
    padding: 2px;
  }
  .seg button {
    border: 0;
    background: none;
    font-size: 12px;
    padding: 4px 8px;
    border-radius: 5px;
    color: var(--muted);
  }
  .seg button[aria-selected='true'] {
    background: var(--panel);
    color: var(--text);
    box-shadow: 0 1px 2px rgb(0 0 0 / 0.15);
  }
  .feed {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 12px 16px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .ev {
    display: flex;
    gap: 8px;
    align-items: baseline;
    font-size: 12px;
    color: var(--muted);
    padding: 2px 2px 2px 10px;
    border-left: 2px solid var(--line);
    line-height: 1.45;
  }
  .ev .line {
    flex: 1;
    min-width: 0;
    overflow-wrap: anywhere;
  }
  .ev time {
    flex: none;
    font-size: 11px;
  }
  .guest-visibility {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 6px 10px;
    margin-top: 8px;
    padding: 5px 8px;
    border-radius: 6px;
    font-size: 12px;
    color: var(--muted);
    background: var(--chip);
  }
  .guest-visibility.shared {
    background: color-mix(in srgb, var(--accent) 10%, transparent);
    color: var(--text);
  }
  .guest-visibility .gv-text {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .guest-visibility .gv-btn {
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
  .guest-visibility .gv-btn:hover:not(:disabled) {
    border-color: var(--accent);
    color: var(--accent-ink);
  }
  .ev .revert {
    flex: none;
    font: inherit;
    font-size: 11px;
    padding: 0 6px;
    border: 1px solid var(--line);
    border-radius: 4px;
    background: transparent;
    color: var(--muted);
    cursor: pointer;
  }
  .ev .revert:hover:not(:disabled) {
    color: var(--text);
    border-color: var(--accent);
  }
  .ev .revert:disabled {
    cursor: default;
    opacity: 0.6;
  }
  .src {
    margin-left: 4px;
    font-size: var(--fs-xs);
    border: 1px solid var(--line);
    border-radius: 4px;
    padding: 0 4px;
  }
  .st {
    display: inline-block;
    font-size: var(--fs-xs);
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.02em;
    color: var(--ink);
    background: var(--c);
    border-radius: 4px;
    padding: 0 5px;
  }
  .comment {
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 10px;
    padding: 10px 12px 6px;
    margin: 6px 0;
    box-shadow: 0 1px 2px rgb(0 0 0 / 0.08);
  }
  .comment.folded {
    position: relative;
  }
  .comment-content {
    display: contents;
  }
  .folded .comment-content {
    display: block;
    overflow: hidden;
    font-size: 14px;
    line-height: 1.5;
    max-block-size: 3lh;
    mask-image: linear-gradient(to bottom, black 2lh, transparent 3lh);
  }
  .fold-toggle {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    width: 100%;
    min-height: 32px;
    margin-top: 4px;
    padding: 4px 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--chip);
    color: var(--text);
    font: inherit;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
  .folded .fold-toggle::after {
    /* Extend the button's hit area over the folded card without adding another tab stop. */
    content: '';
    position: absolute;
    inset: 0;
  }
  .fold-toggle:hover {
    border-color: var(--accent);
  }
  .fold-toggle:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .fold-toggle .chev {
    transform: rotate(45deg);
  }
  .fold-toggle[aria-expanded='true'] .chev {
    transform: rotate(-135deg);
  }
  .comment.mentions-me {
    border-color: var(--accent);
  }
  .who {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 13px;
  }
  .who :global(.avatars) {
    margin-left: 0;
  }
  .who time,
  .who span {
    font-size: 11.5px;
  }
  .text {
    font-size: 14px;
    margin: 6px 0 4px;
    overflow-wrap: anywhere;
  }
  .text :global(p) {
    margin: 0 0 6px;
  }
  .text :global(.mention),
  .activity :global(.mention) {
    color: var(--accent-ink);
    background: color-mix(in srgb, var(--accent) 14%, transparent);
    border-radius: 4px;
    padding: 0 3px;
    font-weight: 500;
  }
  .text :global(.mention.me) {
    background: color-mix(in srgb, var(--accent) 28%, transparent);
  }
  .edit {
    margin: 6px 0;
  }
  .foot {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 4px;
    min-height: 26px;
  }
  .foot[hidden] {
    display: none;
  }
  .rx {
    border: 1px solid var(--line);
    background: var(--chip);
    border-radius: 999px;
    padding: 1px 8px;
    font-size: 12px;
  }
  .rx.on {
    border-color: var(--accent);
    background: color-mix(in srgb, var(--accent) 16%, transparent);
  }
  .steps {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    margin-right: 2px;
    padding: 2px 9px 2px 7px;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: none;
    color: var(--muted);
    font-size: 12px;
    cursor: pointer;
  }
  .steps:hover,
  .steps.open {
    color: var(--text);
    border-color: var(--accent);
  }
  .chev {
    width: 5px;
    height: 5px;
    border-right: 1.5px solid currentColor;
    border-bottom: 1.5px solid currentColor;
    transform: rotate(-45deg);
    transition: transform 0.12s;
  }
  .steps.open .chev {
    transform: rotate(45deg) translate(-1px, -1px);
  }
  .run-log {
    margin: 2px 0 6px;
  }
  .run-log p {
    margin: 0;
  }
  .act {
    border: 0;
    background: none;
    color: var(--muted);
    font-size: 12px;
    padding: 3px 6px;
    border-radius: 5px;
    display: inline-flex;
    align-items: center;
    opacity: 0;
  }
  .comment:hover .act,
  .act:focus-visible,
  .react-wrap:has(.react-pop) .act {
    opacity: 1;
  }
  .act:hover {
    background: var(--card-hover);
    color: var(--text);
  }
  .react-wrap {
    position: relative;
  }
  .react-pop {
    position: absolute;
    bottom: calc(100% + 4px);
    left: 0;
    display: flex;
    gap: 2px;
    padding: 4px;
    background: var(--panel);
    border: 1px solid var(--line);
    border-radius: 999px;
    box-shadow: 0 6px 20px rgb(0 0 0 / 0.25);
    z-index: 20;
  }
  .react-pop button {
    border: 0;
    background: none;
    font-size: 17px;
    padding: 2px 4px;
    border-radius: 50%;
  }
  .react-pop button:hover {
    background: var(--card-hover);
    transform: scale(1.15);
  }
  .compose {
    padding: 10px 12px 12px;
    border-top: 1px solid var(--line);
  }
  .empty {
    text-align: center;
    margin-top: 24px;
    font-size: 13px;
  }
  @media (hover: none) {
    .act {
      opacity: 1;
    }
  }
</style>
