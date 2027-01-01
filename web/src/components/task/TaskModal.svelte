<script lang="ts">
  // The task window: a large centered window over the board (ClickUp's task view). Left: status,
  // title, the field grid, description (autosaving), subtasks, checklists and files. Right: the
  // activity column, comments interleaved with history, with the composer and the ways the next
  // turn starts (Ask, Run now, Hand off) together at its foot. Esc or the scrim closes it; the
  // URL carries `?task=<id>` so a link opens it again. Under 760px it fills the screen and stacks.
  // Its size and place are remembered (lib/taskwindow.ts): the corner grip resizes the centered
  // window about its center, the grip on the activity column's edge widens it leftward, and the
  // dock button parks the whole window on the right third or quarter of the screen (no scrim
  // then: the board beside it stays usable) or back in the center.
  // On a card an agent is on, the conversation is the action: the reference fields (assignees,
  // dates, tags, list, repeats, dependencies) fold into one Details line once any is
  // set, and on the phone the thread comes straight after the title instead of under them.
  import { onDestroy, tick, untrack } from 'svelte';
  import { api, get } from '../../lib/api';
  import { stamp } from '../../lib/activity';
  import { isMyMove } from '../../lib/attention';
  import { purgeLabel } from '../../lib/archive';
  import { copyText } from '../../lib/clipboard';
  import { chat } from '../../lib/chat.svelte';
  import { chatPanel } from '../../lib/chatpanel.svelte';
  import { docs } from '../../lib/docs.svelte';
  import type { DocSummary } from '../../lib/docs';
  import { extractTaskSources } from '../../lib/task-source';
  import {
    beginTaskHistoryBack,
    isTaskHistoryBackPending,
    isTaskHistoryState,
    markTaskHistoryState,
    taskOf,
    withTaskHash,
  } from '../../lib/route';
  import { saveControl } from '../../lib/control';
  import type { Reminder } from '../../lib/reminders';
  import { board } from '../../lib/store.svelte';
  import { task } from '../../lib/task.svelte';
  import { taskWindow } from '../../lib/taskwindow.svelte';
  import { clampActivity, DOCK_LABELS, DOCKS, STACK_BELOW, windowWidth, type Dock } from '../../lib/taskwindow';
  import type { CustomFieldValue, Item, LinkKind, Priority } from '../../lib/types';
  import AgentBadge from '../AgentBadge.svelte';
  import StalledBadge from '../StalledBadge.svelte';
  import StandingLine from '../StandingLine.svelte';
  import AssigneePicker from '../AssigneePicker.svelte';
  import HandOff from './HandOff.svelte';
  import ThreadLinks from './ThreadLinks.svelte';
  import RunNow from '../RunNow.svelte';
  import Reminders from './Reminders.svelte';
  import DatePicker from '../DatePicker.svelte';
  import DependenciesPanel from '../DependenciesPanel.svelte';
  import Menu, { type MenuEntry } from '../Menu.svelte';
  import Dropdown from '../Dropdown.svelte';
  import MovePicker from '../MovePicker.svelte';
  import RecurrenceEditor from '../RecurrenceEditor.svelte';
  import TagEditor from '../TagEditor.svelte';
  import ActivityPanel from './ActivityPanel.svelte';
  import Attachments from './Attachments.svelte';
  import AutoText from './AutoText.svelte';
  import Checklists from './Checklists.svelte';
  import CustomFields from './CustomFields.svelte';
  import Icon from '../Icon.svelte';
  import { dateInput, fullStamp, isOpen, openBlockers, whenDate } from '../../lib/format';
  import { scheduleTimezone, workspaceDate } from '../../lib/timezone';
  import { addDays, isCompleteDate, MAX_DATE } from '../../lib/when';
  import { DEPENDS_ON, LEAVES, PUT_AWAY, waitingOn } from '../../lib/words';
  import { replied, waitingContext } from '../../lib/conversation';
  import PriorityPicker from '../PriorityPicker.svelte';
  import StatusPicker from './StatusPicker.svelte';
  import Subtasks from './Subtasks.svelte';
  import TurnBanner from './TurnBanner.svelte';
  import { trapFocus } from '../../lib/focustrap';

  const d = $derived(board.detail);
  // Blocked follows the board's row (item.blocked / item.unblocked land there live).
  const blockedNow = $derived(
    !!d && !d.archived_at && isOpen(d) && (board.items[d.id]?.blocked ?? d.blocked),
  );
  const waitsOn = $derived(d ? openBlockers(board.items[d.id] ?? d, board.items) : []);
  const list = $derived(d ? board.lists[d.list_id] : undefined);
  const customFields = $derived(
    [...(list?.custom_fields ?? [])].sort((a, b) => a.position - b.position),
  );
  const customValues = $derived<Record<string, CustomFieldValue>>(
    d ? ((d.id in board.items ? board.items[d.id].custom_fields : undefined) ?? d.custom_fields ?? {}) : {},
  );
  const section = $derived(list ? board.sections.find((s) => s.id === list.section_id) : undefined);
  // "Move to…" in the header; subtasks live in their parent's list, so they have none.
  let moveOpen = $state(false);
  const canMove = $derived(!!d && !d.parent_id && !d.trashed_at);
  function moveTo(listId: string) {
    moveOpen = false;
    if (d) void board.moveItem(d.id, listId);
  }
  const parent = $derived(d?.parent_id ? board.items[d.parent_id] : undefined);
  // Subtasks nest four deep (service/items.py MAX_DEPTH): the parent, grandparent... nearest
  // first, from the board's items (a missing ancestor ends the trail), and this task's depth.
  const ancestors = $derived.by(() => {
    const out: Item[] = [];
    const seen = new Set<string>(d ? [d.id] : []);
    let cur = parent;
    while (cur && !seen.has(cur.id)) {
      out.push(cur);
      seen.add(cur.id);
      cur = cur.parent_id ? board.items[cur.parent_id] : undefined;
    }
    return out;
  });
  const MAX_DEPTH = 4;
  const canNest = $derived(!!d && ancestors.length < MAX_DEPTH && !(d.parent_id && !parent));
  const rule = $derived(d?.recurrence_id ? board.recurrences[d.recurrence_id] : undefined);
  // The live copy on the board follows item.reported events; the detail is a fetched snapshot.
  const agentFlag = $derived(
    d ? (d.id in board.items ? (board.items[d.id].agent ?? null) : (d.agent ?? null)) : null,
  );
  const standing = $derived(
    d
      ? d.id in board.items && board.items[d.id].standing !== undefined
        ? board.items[d.id].standing
        : (d.standing ?? null)
      : null,
  );
  const live = $derived(d ? { ...(board.items[d.id] ?? d), standing } : null);
  const stalled = $derived(
    d && isOpen(d)
      ? d.id in board.items && board.items[d.id].stalled !== undefined
        ? !!board.items[d.id].stalled
        : !!d.stalled
      : false,
  );
  // The agents' sessions for this card: the live row's (kept current by item.reported), else
  // the detail snapshot's.
  const agentThreads = $derived(
    d ? ((d.id in board.items ? board.items[d.id].agent_threads : undefined) ?? d.agent_threads ?? []) : [],
  );
  const accounts = $derived(
    [...board.pickable]
      .sort((a, b) => a.display_name.localeCompare(b.display_name)),
  );
  // An agent is on this card: it reported, worked it before, or is assigned.
  const agentOn = $derived(
    !!d &&
      (!!agentFlag || agentThreads.length > 0 || d.assignees.some((a) => board.accounts[a.id]?.kind === 'agent')),
  );
  // Waiting on me: who asked and what, pulled up from the thread so the question is never just
  // the last line of a long comment (the "Needs you" pill's Answer lands here).
  const waitQ = $derived.by(() => {
    if (!d || !task.me) return null;
    const current = board.items[d.id] ?? d;
    if (current.waiting_on_account_id !== task.me) {
      // Answered in part: the card went on to the agent, and the rest is still asked of the viewer.
      const part = d.comments
        .filter((c) => c.assignee_id === task.me && !c.resolved_at && c.ask?.questions.some((q) => q.answer))
        .at(-1);
      if (!part?.ask || !isOpen(current)) return null;
      const { question, questions } = part.ask;
      return { structured: true, by: part.author_id, commentId: part.id, question, questions, rest: true };
    }
    const ask = current.ask !== undefined ? current.ask : d.waiting_on_account_id === task.me ? d.ask : null;
    if (ask) return { structured: true, by: ask.by_id, commentId: ask.comment_id, question: ask.question, questions: ask.questions };
    const feed = task.activity ?? [];
    const comments = [...d.comments, ...feed.flatMap((e) => (e.comment ? [e.comment] : []))];
    const events = [...d.events, ...feed.flatMap((e) => (e.event ? [e.event] : []))];
    const context = waitingContext(current, comments, events, task.me);
    return context ? { structured: false, ...context, question: null, questions: [] } : null;
  });

  // The agent that asked is still flagged blocked: its badge would say the banner's sentence a
  // second time, so the banner carries the badge's parts (age, link, Clear) and the badge is
  // left out. Any other flag (working, review, another agent's) says something else and stays.
  const waitFlag = $derived(
    waitQ && agentFlag?.state === 'blocked' && agentFlag.by === waitQ.by ? agentFlag : null,
  );
  // An agent finished and the next move is the viewer's: check its work. The banner says what to
  // check (the standing line) and carries the review badge's parts, so the badge is left out.
  const reviewMine = $derived(
    !waitQ && standing && agentFlag?.state === 'review' && live && isMyMove(live, task.me, board.needFor(live)) ? standing : null,
  );

  let reminders = $state<Reminder[]>([]);
  const depTotal = $derived.by(() => {
    if (!d) return 0;
    const live = board.items[d.id] ?? d;
    return (
      (live.blocked_by?.length ?? 0) +
      (live.blocking?.length ?? 0) +
      (live.related?.length ?? 0) +
      (live.duplicate_of?.length ?? 0) +
      (live.duplicated_by?.length ?? 0)
    );
  });

  // Concise summary tokens for populated secondary fields while Details is collapsed.
  const refSummary = $derived.by((): string[] => {
    if (!d) return [];
    const out: string[] = [];
    if (d.waiting_on_account_id) out.push(waitingOn(board.accounts[d.waiting_on_account_id]));
    if (d.parked_until) out.push(`Parked until ${whenDate(d.parked_until, board.now)}`);
    if (depTotal) out.push(`${depTotal} link${depTotal > 1 ? 's' : ''}`);
    return out;
  });
  let refsOpen = $state(false);
  let depAdding = $state<LinkKind | null>(null);
  let waitingMode = $state<'person' | 'external'>('person');
  const canUndoCreate = $derived(
    !!d && d.created_by === task.me && board.now.getTime() - new Date(d.created_at).getTime() < 10 * 60_000,
  );

  let title = $state('');
  let titleArea = $state<HTMLTextAreaElement>();
  let addingSubtask = $state(false);
  let picker = $state<HTMLInputElement>();
  let dropping = $state(false);
  let showDone = $state(false);
  let parkNote = $state('');
  let parkDate = $state('');
  const minParkDate = $derived(addDays(workspaceDate(board.now, scheduleTimezone()), 1));
  const canPark = $derived(!!parkNote.trim() && isCompleteDate(parkDate) && parkDate >= minParkDate);
  // Doc pages that embed or link this task, so a task filed from a meeting note leads back to it.
  let inDocs = $state<DocSummary[]>([]);
  const taskSources = $derived(
    d
      ? extractTaskSources(d, {
          docsById: docs.byId,
          inDocs,
          channels: chat.channels,
        })
      : [],
  );
  const detailId = $derived(d?.id);
  async function loadReminders(id: string) {
    try {
      const rows = await get<Reminder[]>(`/items/${id}/reminders`);
      if (board.detail?.id === id) reminders = rows;
    } catch (e) {
      if (board.detail?.id === id) board.loadFailed('refresh task reminders', e);
    }
  }
  $effect(() => {
    const id = detailId;
    inDocs = [];
    reminders = [];
    if (!id) return;
    void loadReminders(id);
    void docs
      .embedding(id)
      .then((r) => {
        if (board.detail?.id === id) inDocs = r;
      })
      .catch((e) => {
        if (board.detail?.id === id) board.loadFailed('load linked documents', e);
      });
  });
  const offReminders = board.onEvent((ev) => {
    if (detailId && ev.item_id === detailId && ev.type.startsWith('item.reminder')) {
      void loadReminders(detailId);
    }
  });
  onDestroy(offReminders);

  // A different task opened: what the last one held goes at once, so its downloads do not hold up
  // the new one, and before (`pre`) the new one's own parts ask for anything.
  $effect.pre(() => {
    void board.openId;
    untrack(() => task.reset());
  });

  // Opened from Needs you's Reply / Answer button: once the task has rendered, place the cursor
  // in the answer box for that question (the first open question input for a multi-question ask,
  // or the comment composer with the asking comment scrolled into view).
  $effect(() => {
    const req = task.pendingAnswer;
    const current = d;
    if (!req || !current || req.itemId !== current.id) return;
    const wq = waitQ;
    untrack(() => {
      task.pendingAnswer = null;
      void tick().then(() => {
        if (board.detail?.id !== current.id) return;
        if (wq?.structured && wq.questions.length > 1) {
          const input = dialog?.querySelector<HTMLInputElement>('[data-banner="waiting"] input.wq-type');
          if (input) {
            input.scrollIntoView({ block: 'nearest' });
            input.focus();
            return;
          }
        }
        const commentId =
          req.commentId ??
          wq?.commentId ??
          current.comments.filter((c) => c.assignee_id === task.me && !c.resolved_at).at(-1)?.id ??
          null;
        task.reveal(commentId);
      });
    });
  });

  // Take the new task's title and fields; the title also follows a rename made elsewhere.
  let shownId = '';
  $effect(() => {
    if (!d) return;
    if (d.id !== shownId) {
      shownId = d.id;
      addingSubtask = false;
      showDone = !!d.acceptance_md;
      refsOpen = false;
      depAdding = null;
      waitingMode = (d.parked_until || d.parked_note) && !d.waiting_on_account_id ? 'external' : 'person';
    }
    if (document.activeElement !== titleArea) title = d.title;
    parkNote = d.parked_note ?? '';
    parkDate = dateInput(d.parked_until ?? null);
  });

  // The URL names the open task, so reload, copy-link, and browser Back all agree.
  $effect(() => {
    const id = board.openId;
    if (!id) return;
    if (isTaskHistoryBackPending()) return;
    const current = taskOf(location.hash);
    if (current === id) return;
    const next = withTaskHash(location.hash, id);
    if (current) {
      // Switching to another task while the modal is already open updates the current entry so
      // closing or pressing Back returns directly to the page behind the modal.
      history.replaceState(history.state, '', next);
    } else {
      history.pushState(markTaskHistoryState(history.state), '', next);
    }
  });
  onDestroy(() => {
    // Closing the task with the title still being typed keeps the new title.
    if (titleFor) {
      const t = title.replace(/\s+/g, ' ').trim();
      if (t && t !== titleFor.was) void board.update(titleFor.id, { title: t });
    }
    const hashTask = taskOf(location.hash);
    if (hashTask) {
      if (isTaskHistoryState(history.state)) {
        beginTaskHistoryBack(hashTask);
        history.back();
      } else {
        history.replaceState(history.state, '', withTaskHash(location.hash, null));
      }
    }
    task.reset();
  });

  // The title box grows to fit its text. Measure again whenever the text changes, the box
  // changes width (window resized, docked, side panel opened) or the heading font finishes
  // loading: a height measured once, before the window settled, cut long titles off.
  function fitTitle() {
    if (!titleArea) return;
    titleArea.style.height = 'auto';
    // The box is border-box, so its height has to hold the border as well as the text.
    titleArea.style.height = `${titleArea.scrollHeight + titleArea.offsetHeight - titleArea.clientHeight}px`;
  }
  $effect(() => {
    void title;
    fitTitle();
  });
  $effect(() => {
    const el = titleArea;
    if (!el) return;
    let width = el.clientWidth;
    const ro = new ResizeObserver(() => {
      if (el.clientWidth === width) return; // our own height change, not a new width
      width = el.clientWidth;
      fitTitle();
    });
    ro.observe(el);
    void document.fonts?.ready.then(fitTitle);
    return () => ro.disconnect();
  });

  function save(changes: Record<string, unknown>): Promise<boolean> {
    return d ? board.update(d.id, changes) : Promise.resolve(false);
  }

  /** The task whose title is being typed, and its title before (d is gone by the time we close). */
  let titleFor: { id: string; was: string } | null = null;

  function saveTitle() {
    titleFor = null;
    const t = title.replace(/\s+/g, ' ').trim();
    if (!d) return;
    if (!t) title = d.title;
    else if (t !== d.title) {
      const id = d.id;
      void save({ title: t }).then((ok) => {
        // Refused: show the title it still has, not the one that was not saved.
        if (!ok && d?.id === id && !titleFor) title = d.title;
      });
    }
  }

  let idCopied = $state(false);
  let idCopiedTimer: ReturnType<typeof setTimeout> | undefined;

  $effect(() => {
    void d?.id;
    idCopied = false;
    clearTimeout(idCopiedTimer);
    return () => clearTimeout(idCopiedTimer);
  });

  async function copy(text: string, what: string) {
    if (await copyText(text)) board.flash(`${what} copied`);
    else board.flash(text);
  }

  async function copyId() {
    if (!d) return;
    if (!(await copyText(d.id))) return board.flash(d.id);
    idCopied = true;
    clearTimeout(idCopiedTimer);
    idCopiedTimer = setTimeout(() => (idCopied = false), 1400);
  }

  async function remove() {
    if (!d || !confirm(`Delete “${d.title}”? This is the undo for a task you just made.`)) return;
    try {
      await api('DELETE', `/items/${d.id}`);
      board.close();
    } catch (e) {
      board.fail(e);
    }
  }

  const menu = $derived.by((): MenuEntry[] => {
    if (!d) return [];
    const out: MenuEntry[] = [
      { label: 'Copy link', onselect: () => copy(task.link(d.id), 'Link') },
      { label: 'Copy ID', onselect: () => copy(d.id, 'ID') },
      { label: 'Copy as Markdown', onselect: () => copy(`- [${d.status?.kind === 'done' ? 'x' : ' '}] ${d.title} (${task.link(d.id)})`, 'Markdown') },
      { label: 'Attach files', onselect: () => picker?.click() },
      { label: 'Add checklist', onselect: () => void task.addChecklist(d.id) },
      ...(board.me?.account.role === 'guest'
        ? []
        : [
            {
              label: 'Save as template',
              onselect: () => {
                void api('POST', `/templates/from-item/${d.id}`, { name: d.title, shared: false })
                  .then(() => board.flash(`Saved "${d.title}" as a template`))
                  .catch((e) => board.fail(e));
              },
            },
          ]),
    ];
    if (canMove) out.push({ label: 'Move to…', onselect: () => (moveOpen = true) });
    if (parent) out.push({ label: 'Open parent task', onselect: () => board.open(parent.id) });
    if (d.trashed_at) {
      out.push({ label: 'Restore from trash', onselect: () => void board.restore(d.id) });
    } else {
      out.push(
        d.archived_at
          ? { label: 'Bring back', onselect: () => board.unarchive(d.id) }
          : { label: PUT_AWAY, title: LEAVES.putAway, danger: true, onselect: () => board.archive(d.id) },
        { label: 'Move to trash', title: LEAVES.trash, danger: true, onselect: () => board.trash(d.id) },
      );
    }
    if (canUndoCreate) out.push({ label: 'Delete (undo create)', danger: true, onselect: remove });
    return out;
  });

  function onDrop(e: DragEvent) {
    e.preventDefault();
    dropping = false;
    const files = [...(e.dataTransfer?.files ?? [])];
    if (d && files.length) void task.upload(d.id, files);
  }

  function hasFiles(e: DragEvent): boolean {
    return [...(e.dataTransfer?.types ?? [])].includes('Files');
  }

  function goToList() {
    if (!list) return;
    board.close();
    location.hash = board.href({ kind: 'list', id: list.id });
  }

  // A modal dialog (lib/focustrap): focus moves into the window when it opens, Tab cycles
  // inside it, and the control that opened it (a card, a favorite chip) gets focus back when it
  // closes. Docked, the window is not modal: Tab moves on to the board beside it. Escape stays
  // with App, which closes whatever is on top of the window first.
  let dialog = $state<HTMLDivElement>();

  // Size and place. `innerWidth` is bound so a dock's share and the stacking decision follow
  // the screen; the phone layout (<= 760px) is the same stacked body as a narrow dock.
  let innerWidth = $state(typeof window === 'undefined' ? 1920 : window.innerWidth);
  let phone = $derived(innerWidth <= 760);
  let docked = $derived(!phone && taskWindow.docked);
  let shown = $derived(windowWidth(taskWindow.state, innerWidth));
  let stacked = $derived(phone || shown < STACK_BELOW);
  let dockOpen = $state(false);
  function setDock(dock: Dock) {
    dockOpen = false;
    taskWindow.setDock(dock);
  }
  // The grips: pointer capture so a fast drag past the edge still follows; arrows nudge; a
  // double-click resets. The corner grip moves the centered window's edge, and since the window
  // stays centered the width grows by twice the pointer's distance from the center.
  let sizing = $state(false);
  let activitySizing = $state(false);
  function grabCorner(e: PointerEvent) {
    if (e.button !== 0) return;
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    sizing = true;
  }
  function dragCorner(e: PointerEvent) {
    if (!sizing || !dialog) return;
    const r = dialog.getBoundingClientRect();
    taskWindow.resize(2 * (e.clientX - (r.left + r.width / 2)), 2 * (e.clientY - (r.top + r.height / 2)));
  }
  function releaseCorner(e: PointerEvent) {
    if (!sizing) return;
    sizing = false;
    (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
  }
  function cornerKey(e: KeyboardEvent) {
    const w = taskWindow.width;
    const h = taskWindow.height;
    if (e.key === 'ArrowRight') taskWindow.resize(w + 48, h);
    else if (e.key === 'ArrowLeft') taskWindow.resize(w - 48, h);
    else if (e.key === 'ArrowDown') taskWindow.resize(w, h + 48);
    else if (e.key === 'ArrowUp') taskWindow.resize(w, h - 48);
    else if (e.key === 'Home') taskWindow.resetSize();
    else return;
    e.preventDefault();
  }
  function grabActivity(e: PointerEvent) {
    if (e.button !== 0) return;
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    activitySizing = true;
  }
  function dragActivity(e: PointerEvent) {
    if (!activitySizing || !dialog) return;
    taskWindow.resizeActivity(dialog.getBoundingClientRect().right - e.clientX);
  }
  function releaseActivity(e: PointerEvent) {
    if (!activitySizing) return;
    activitySizing = false;
    (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
  }
  function activityKey(e: KeyboardEvent) {
    if (e.key === 'ArrowLeft') taskWindow.resizeActivity(taskWindow.activity + 24);
    else if (e.key === 'ArrowRight') taskWindow.resizeActivity(taskWindow.activity - 24);
    else if (e.key === 'Home') taskWindow.resetActivity();
    else return;
    e.preventDefault();
  }
  // The activity column never squeezes the main column below its keep (a window docked to a
  // quarter after the activity was widened in the center).
  let activityWidth = $derived(clampActivity(taskWindow.activity, shown));
</script>

<svelte:window bind:innerWidth />

{#if !docked}
  <button class="tw-scrim" aria-label="Close task" tabindex="-1" onclick={() => board.close()}></button>
{/if}
<div
  bind:this={dialog}
  use:trapFocus={{ enabled: !docked }}
  class="tw"
  class:docked
  class:stacked
  class:sizing={sizing || activitySizing}
  data-dock={taskWindow.dock}
  style="--tw-w: {taskWindow.width}px; --tw-h: {taskWindow.height}px; --tw-activity: {activityWidth}px"
  role="dialog"
  aria-modal={!docked}
  aria-label={d ? `Task: ${d.title}` : 'Task'}
  tabindex="-1"
  ondragover={(e) => {
    if (!hasFiles(e)) return;
    e.preventDefault();
    dropping = true;
  }}
  ondragleave={(e) => e.currentTarget === e.target && (dropping = false)}
  ondrop={onDrop}
>
  <header class="tw-top">
    <nav class="crumbs" aria-label="Where this task lives">
      {#if section}<span class="muted">{section.name}</span><Icon name="chevron" size={12} />{/if}
      {#if list}<button class="crumb" onclick={goToList}>{list.name}</button>{/if}
      {#each [...ancestors].reverse() as a, i (a.id)}
        <Icon name="chevron" size={12} />
        <button class="crumb" title={i === ancestors.length - 1 ? 'Open parent task' : 'Open this task'} onclick={() => board.open(a.id)}>{a.title}</button>
      {/each}
      {#if d}
        <button
          type="button"
          class="id"
          class:copied={idCopied}
          aria-label={idCopied ? 'Copied task ID' : 'Copy task ID'}
          title={idCopied ? 'Copied!' : `Copy ID ${d.id}`}
          onclick={copyId}
        >
          <span class="id-text">#{d.id}</span>
          {#if idCopied}<span class="id-copied" role="status"><Icon name="check" size={11} />Copied</span>{/if}
        </button>
      {/if}
    </nav>
    <div class="top-actions">
      {#if d}
        <span class="meta muted" title={fullStamp(d.created_at)}>
          Created {stamp(d.created_at, board.now)}{#if d.created_by}{' '}by {d.created_by === task.me ? 'you' : (board.accountName(d.created_by) ?? 'someone')}{/if}
        </span>
        <button
          class="ghost fav-star"
          class:on={!!board.favoriteOf('item', d.id)}
          title={board.favoriteOf('item', d.id) ? 'Remove from favorites (s)' : 'Add to favorites (s)'}
          aria-label={board.favoriteOf('item', d.id) ? 'Remove from favorites' : 'Add to favorites'}
          aria-pressed={!!board.favoriteOf('item', d.id)}
          onclick={() => board.toggleFavorite('item', d.id)}><Icon name="star" fill={!!board.favoriteOf('item', d.id)} size={16} /></button
        >
        <button class="ghost" title="Copy link" aria-label="Copy link" onclick={() => copy(task.link(d.id), 'Link')}
          ><Icon name="link" size={16} /></button
        >
        {#if canMove}
          <Dropdown float title="Move to another list" cls="ghost tw-move" align="right" bind:open={moveOpen}>
            {#snippet label()}<Icon name="folder" size={16} /><span class="tw-move-text">Move</span>{/snippet}
            <div class="menu card-menu" role="menu">
              <MovePicker current={d.list_id} onpick={moveTo} />
            </div>
          </Dropdown>
        {/if}
        <Menu label="Task actions" entries={menu} />
      {/if}
      {#if !phone}
        <Dropdown float title="Where the window sits" cls="ghost tw-dock" align="right" bind:open={dockOpen}>
          {#snippet label()}<Icon name={taskWindow.docked ? 'dockRight' : 'dockCenter'} size={16} />{/snippet}
          <div class="menu card-menu tw-dock-menu" role="menu" aria-label="Window position">
            {#each DOCKS as dock (dock)}
              <button role="menuitemradio" aria-checked={taskWindow.dock === dock} class:active={taskWindow.dock === dock} onclick={() => setDock(dock)}>
                <Icon name={dock === 'center' ? 'dockCenter' : 'dockRight'} size={14} />
                {DOCK_LABELS[dock]}
                {#if taskWindow.dock === dock}<Icon name="check" size={14} />{/if}
              </button>
            {/each}
          </div>
        </Dropdown>
      {/if}
      <button class="ghost" aria-label="Close" title="Close (Esc)" onclick={() => board.close()}><Icon name="x" size={18} /></button>
    </div>
  </header>

  {#if !d}
    <p class="muted loading">Loading…</p>
  {:else}
    <div class="tw-body" class:agent-first={agentOn}>
      <div class="main">
        <div class="tw-head">
        {#if d.trashed_at}
          <div class="banner trashed">
            This task is in the trash. {purgeLabel(d.purge_at, board.now)}.
            <button class="link" onclick={() => board.restore(d.id)}>Restore</button>
          </div>
        {:else if d.archived_at}
          <div class="banner">
            This task was put away {stamp(d.archived_at, board.now)}: off the board, history kept.
            <button class="link" onclick={() => board.unarchive(d.id)}>Bring back</button>
          </div>
        {/if}

        {#if blockedNow}
          <div class="banner blocked" data-banner="blocked">
            <Icon name="alert" size={13} /> {DEPENDS_ON}
            {#each waitsOn as b, i (b.id)}{i ? ', ' : ' '}<button class="link" onclick={() => board.open(b.id)}>{b.title}</button>{/each}{waitsOn.length ? '' : ' an open task'}.
            It moves on by itself when {waitsOn.length > 1 ? 'they are' : 'that is'} done.
          </div>
        {/if}

        {#if waitQ || reviewMine}
          <TurnBanner itemId={d.id} wait={waitQ} review={reviewMine} flag={waitQ ? waitFlag : agentFlag} />
        {/if}

        {#if agentFlag && !waitFlag && !reviewMine}
          <div class="agent-now"><AgentBadge flag={agentFlag} item={d} full /></div>
        {/if}

        {#if stalled}
          <div class="agent-now"><StalledBadge item={d} full /></div>
        {/if}

        <!-- The full review badge already says what to check. Keep its next mover visible. Once a
             reply is with the agent, its badge says all there is. -->
        {#if live && standing && !reviewMine && !replied(live) && (agentFlag?.state === 'review' || !waitQ?.structured)}
          <StandingLine item={live} {standing} full moveOnly={agentFlag?.state === 'review'} />
        {/if}

        <div class="status-row">
          <StatusPicker item={d} />
          {#if board.repeats(d)}<span class="badge" title="Repeats"><Icon name="repeat" size={13} /> Repeats</span>{/if}
        </div>
        <ThreadLinks threads={agentThreads} flag={agentFlag} />

        <textarea
          bind:this={titleArea}
          class="title"
          aria-label="Title"
          rows="1"
          bind:value={title}
          onfocus={() => d && (titleFor = { id: d.id, was: d.title })}
          onblur={saveTitle}
          onkeydown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              titleArea?.blur();
            }
            if (e.key === 'Escape') {
              e.stopPropagation();
              title = d.title;
              titleArea?.blur();
            }
          }}
        ></textarea>
        </div>

        <div class="tw-rest">
        <div class="prop-strip" data-prop-strip>
          <div class="prop-item prop-assignees" data-tw-assignees>
            {#if d.assigned_hidden}<span class="chip team-pill" data-assigned-hidden>With the team</span>{/if}
            <AssigneePicker assignees={d.assignees} onchange={(handles) => save({ assignees: handles })} />
          </div>
          <div class="prop-item prop-priority" data-tw-priority>
            <PriorityPicker value={d.priority} emptyLabel="Priority" onchange={(p: Priority | null) => save({ priority: p })} />
          </div>
          <div class="prop-item prop-dates">
            <span class="prop-icon"><Icon name="calendar" size={14} /></span>
            <DatePicker label="Start" emptyLabel="Start" value={d.start_at} onchange={(when) => save({ start_at: when })} />
            <span class="muted arrow">→</span>
            <span class="prop-due" data-tw-due>
              <DatePicker label="Due" emptyLabel="Due" value={d.due_at} dateOnly={d.due_date_only} onchange={(when) => save({ due_at: when })} />
            </span>
          </div>
          <div class="prop-item prop-tags">
            <TagEditor tags={d.tags} onchange={(tags) => save({ tags })} />
          </div>
          <div class="prop-item prop-reminders" data-tw-reminders>
            <Reminders item={d} bind:list={reminders} managed />
          </div>
          {#if !d.parent_id || d.recurrence_id}
            <div class="prop-item prop-repeat" data-tw-repeat>
              <RecurrenceEditor item={d} {rule} />
            </div>
          {/if}
          <button
            type="button"
            class="refs-toggle"
            class:open={refsOpen}
            aria-expanded={refsOpen}
            data-refs-toggle
            onclick={() => (refsOpen = !refsOpen)}
          >
            {#if !refsOpen && refSummary.length}
              <span class="refs-chips" data-refs-summary>
                {#each refSummary as token (token)}
                  <span class="refs-chip">{token}</span>
                {/each}
              </span>
            {/if}
            <span class="refs-label">Details</span>
            <span class="caret" class:open={refsOpen}><Icon name="chevronRight" size={13} /></span>
          </button>
        </div>

        {#if customFields.length}
          <CustomFields
            itemId={d.id}
            fields={customFields}
            values={customValues}
            readonly={board.levelOn(d.list_id) !== 'edit'}
            onsave={(patch) => save({ custom_fields: patch })}
          />
        {/if}

        <section class="desc" aria-label="Description">
          <h2 class="sec-label">Description</h2>
          <AutoText
            big
            label="Description"
            placeholder="Add a description. Markdown works; - [ ] makes a tick box."
            value={d.body_md}
            onsave={(t) => save({ body_md: t })}
            onpaste={(files) => void task.upload(d.id, files)}
          />
        </section>

        {#if showDone}
          <section class="done-means" aria-label="Done means">
            <h2 class="sec-label"><Icon name="target" size={14} /> Done means</h2>
            <AutoText
              label="What done means"
              placeholder="What has to be true for this to be done?"
              value={d.acceptance_md ?? ''}
              onsave={(t) => save({ acceptance_md: t || null })}
            />
          </section>
        {/if}

        <div class="adders">
          {#if canNest}
            <button onclick={() => (addingSubtask = true)}><Icon name="subtask" size={14} /> Subtask</button>
          {/if}
          <button onclick={() => task.addChecklist(d.id)}><Icon name="checklist" size={14} /> Checklist</button>
          <button onclick={() => picker?.click()}><Icon name="clip" size={14} /> Attach</button>
          {#if !showDone}
            <button onclick={() => (showDone = true)}><Icon name="target" size={14} /> Done means</button>
          {/if}
          {#if depTotal === 0}
            <button
              data-add-dependency
              onclick={() => {
                refsOpen = true;
                depAdding = 'blocked_by';
              }}><Icon name="link" size={14} /> + Dependency</button
            >
          {/if}
        </div>

        {#if refsOpen}
        <div class="details-drawer" data-details-drawer>
          <div class="fields">
            <div class="field wide">
              <span class="label"><Icon name="wait" size={16} /> Waiting</span>
              <div class="value waiting-ctrl" data-waiting-control>
                <div class="waiting-modes" role="tablist" aria-label="Waiting type">
                  <button
                    type="button"
                    role="tab"
                    class="mode-btn"
                    class:active={waitingMode === 'person'}
                    aria-selected={waitingMode === 'person'}
                    data-waiting-mode="person"
                    onclick={() => (waitingMode = 'person')}
                  >
                    Person or agent
                    {#if d.waiting_on_account_id}<span class="mode-dot" aria-hidden="true"></span>{/if}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    class="mode-btn"
                    class:active={waitingMode === 'external'}
                    aria-selected={waitingMode === 'external'}
                    data-waiting-mode="external"
                    onclick={() => (waitingMode = 'external')}
                  >
                    External date
                    {#if d.parked_until || d.parked_note}<span class="mode-dot" aria-hidden="true"></span>{/if}
                  </button>
                </div>
                {#if waitingMode === 'person'}
                  <select
                    class="bare"
                    aria-label="Waiting on"
                    value={d.waiting_on_account_id ?? ''}
                    onchange={(e) => {
                      const el = e.currentTarget;
                      const saved = () => board.detail?.waiting_on_account_id ?? '';
                      void saveControl(el, saved, () => save({ waiting_on_account_id: el.value || null }));
                    }}
                  >
                    <option value="">Nobody</option>
                    {#each accounts as a (a.id)}<option value={a.id}>{a.display_name}{a.kind === 'agent' ? ' 🤖' : ''}</option>{/each}
                  </select>
                {:else}
                  <div class="park-row">
                    <input
                      type="text"
                      aria-label="Waiting on note"
                      maxlength="140"
                      placeholder="Who or what it waits for"
                      bind:value={parkNote}
                    />
                    <input
                      type="date"
                      aria-label="Waiting until date"
                      min={minParkDate}
                      max={MAX_DATE}
                      bind:value={parkDate}
                    />
                    <button
                      class="secondary"
                      data-park-save
                      disabled={!canPark}
                      onclick={() => void save({ parked_note: parkNote.trim(), parked_until: parkDate })}>Park</button
                    >
                    {#if d.parked_until || d.parked_note}
                      <button
                        class="link"
                        data-park-clear
                        onclick={() => void save({ parked_note: null, parked_until: null })}>Clear</button
                      >
                    {/if}
                  </div>
                {/if}
              </div>
            </div>
          </div>
          <div class="panels">
            <DependenciesPanel item={d} bind:adding={depAdding} />
          </div>
        </div>
        {/if}

        {#if canNest || d.subtasks.length}<Subtasks item={d} bind:adding={addingSubtask} canAdd={canNest} />{/if}
        <Checklists item={d} />
        <Attachments item={d} bind:picker />
        {#if taskSources.length}
          <p class="task-docs" data-task-sources>
            <span class="muted">Origin</span>
            {#each taskSources as src (src.href)}
              <a
                class="chip"
                href={src.href}
                title={src.quote ? `“${src.quote}”` : undefined}
                onclick={(e) => {
                  if (src.kind === 'chat' && src.channel && chatPanel.fits && !e.metaKey && !e.ctrlKey && !e.shiftKey && e.button === 0) {
                    e.preventDefault();
                    chatPanel.show(src.channel, src.threadId ?? null);
                  }
                }}
              >
                {#if src.kind === 'chat'}
                  <Icon name="chat" size={12} /> {src.label}
                {:else}
                  {src.icon ?? '📄'} {src.label}
                {/if}
              </a>
            {/each}
          </p>
        {/if}
        </div>
      </div>

      {#if !stacked}
        <button
          type="button"
          class="tw-activity-grip"
          aria-label="Resize activity column"
          title="Drag to widen the activity column. Double-click to reset."
          onpointerdown={grabActivity}
          onpointermove={dragActivity}
          onpointerup={releaseActivity}
          onpointercancel={releaseActivity}
          ondblclick={() => taskWindow.resetActivity()}
          onkeydown={activityKey}
        ></button>
      {/if}
      <ActivityPanel item={d} onattach={() => picker?.click()}>
        {#snippet actions()}
          <div class="turn-actions" data-turn-actions>
            <RunNow item={d} />
            {#if !agentFlag}<HandOff item={d} />{/if}
          </div>
        {/snippet}
      </ActivityPanel>
    </div>
  {/if}

  {#if !phone && !docked}
    <button
      type="button"
      class="tw-corner-grip"
      aria-label="Resize window"
      title="Drag to resize. Double-click to reset."
      onpointerdown={grabCorner}
      onpointermove={dragCorner}
      onpointerup={releaseCorner}
      onpointercancel={releaseCorner}
      ondblclick={() => taskWindow.resetSize()}
      onkeydown={cornerKey}
    ></button>
  {/if}

  {#if dropping}
    <div class="dropzone" aria-hidden="true"><Icon name="clip" size={28} /> Drop files to attach</div>
  {/if}
</div>

<style>
  .tw-scrim {
    position: fixed;
    inset: 0;
    z-index: 40;
    border: 0;
    padding: 0;
    background: rgb(10 12 16 / 0.55);
    cursor: default;
  }
  .tw {
    position: fixed;
    z-index: 41;
    /* --kb: the on-screen keyboard's height (lib/viewport.ts), so the composer stays above it. */
    top: calc((100dvh - var(--kb, 0px)) / 2);
    left: 50%;
    translate: -50% -50%;
    width: min(var(--tw-w, 1280px), calc(100vw - 48px));
    height: min(var(--tw-h, 900px), calc(100dvh - var(--kb, 0px) - 48px));
    display: flex;
    flex-direction: column;
    background: var(--panel);
    color: var(--text);
    border: 1px solid var(--line);
    border-radius: 12px;
    box-shadow: 0 24px 64px rgb(0 0 0 / 0.45);
    overflow: hidden;
  }
  .tw:focus {
    outline: none;
  }
  /* Docked: the right third or quarter of the screen, full height, the board beside it live. */
  .tw.docked {
    top: 0;
    left: auto;
    right: 0;
    translate: none;
    height: calc(100dvh - var(--kb, 0px));
    border-radius: 0;
    border-top: 0;
    border-right: 0;
    border-bottom: 0;
    box-shadow: -12px 0 40px rgb(0 0 0 / 0.3);
  }
  .tw.docked[data-dock='third'] {
    width: calc(100vw / 3);
  }
  .tw.docked[data-dock='quarter'] {
    width: calc(100vw / 4);
  }
  .tw.sizing {
    user-select: none;
  }
  .tw.sizing .main,
  .tw.sizing :global(.activity) {
    pointer-events: none; /* the content under a fast drag must not grab the pointer */
  }
  .tw-corner-grip {
    all: unset;
    position: absolute;
    right: 0;
    bottom: 0;
    width: 24px;
    height: 24px;
    cursor: nwse-resize;
    z-index: 2;
    touch-action: none;
  }
  .tw-corner-grip::after {
    content: '';
    position: absolute;
    right: 4px;
    bottom: 4px;
    width: 8px;
    height: 8px;
    border-right: 2px solid var(--muted);
    border-bottom: 2px solid var(--muted);
    border-radius: 0 0 2px 0;
    opacity: 0.6;
    transition: opacity var(--dur-2) var(--ease), border-color var(--dur-2) var(--ease);
  }
  .tw-corner-grip:hover::after,
  .tw-corner-grip:focus-visible::after,
  .tw.sizing .tw-corner-grip::after {
    opacity: 1;
    border-color: var(--accent);
  }
  .tw-corner-grip:focus-visible {
    outline: none;
  }
  .tw-activity-grip {
    all: unset;
    position: absolute;
    top: 0;
    bottom: 0;
    right: calc(var(--tw-activity, 420px) - 12px);
    width: 24px;
    cursor: col-resize;
    z-index: 1;
    touch-action: none;
  }
  .tw-activity-grip::after {
    content: '';
    position: absolute;
    top: 0;
    bottom: 0;
    left: 11px;
    width: 2px;
    background: var(--accent);
    opacity: 0;
    transition: opacity var(--dur-2) var(--ease);
  }
  .tw-activity-grip:hover::after,
  .tw-activity-grip:focus-visible::after,
  .tw.sizing .tw-activity-grip::after {
    opacity: 1;
  }
  .tw-activity-grip:focus-visible {
    outline: none;
  }
  .tw-dock-menu button {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .tw-dock-menu button > :global(svg:last-child) {
    margin-left: auto;
    color: var(--accent-ink);
  }
  .tw-top {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 14px 10px 20px;
    border-bottom: 1px solid var(--line);
    min-height: 50px;
  }
  .crumbs {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    flex: 1;
    overflow: hidden;
    font-size: 13px;
    color: var(--muted);
    white-space: nowrap;
  }
  .crumb {
    border: 0;
    background: none;
    padding: 2px 4px;
    min-height: 24px;
    border-radius: 4px;
    color: var(--text);
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: 260px;
    min-width: 3.5em; /* the list name never shrinks to a sliver on a phone */
  }
  .crumbs > .muted {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .crumb:hover {
    background: var(--card-hover);
  }
  .id {
    flex: 0 1 auto;
    display: inline-grid;
    place-items: center;
    min-width: 0;
    min-height: 24px;
    overflow: hidden;
    margin-left: 6px;
    border: 1px solid var(--line);
    border-radius: 5px;
    background: none;
    color: var(--muted);
    font-size: var(--fs-xs);
    padding: 1px 6px;
    cursor: copy;
    transition:
      background 0.12s,
      border-color 0.12s,
      color 0.12s;
  }
  .id:hover {
    background: var(--card-hover);
    color: var(--text);
  }
  .id.copied {
    color: var(--done-ink);
    background: color-mix(in srgb, var(--success) 14%, transparent);
    border-color: color-mix(in srgb, var(--success) 40%, transparent);
  }
  .id-text,
  .id-copied {
    grid-area: 1 / 1;
    min-width: 0;
  }
  .id-text {
    font-family: ui-monospace, monospace;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .id.copied .id-text {
    visibility: hidden;
  }
  .id-copied {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    font-weight: 600;
    white-space: nowrap;
  }
  .top-actions {
    flex: none;
    display: flex;
    align-items: center;
    gap: 4px;
  }
  .meta {
    font-size: 12px;
    margin-right: 8px;
  }
  .ghost {
    border: 0;
    background: none;
    color: var(--muted);
    width: 32px;
    height: 32px;
    border-radius: 6px;
    display: inline-grid;
    place-items: center;
    padding: 0;
  }
  .ghost:hover {
    background: var(--card-hover);
    color: var(--text);
  }
  .panels {
    display: grid;
    gap: 12px;
    margin: 4px 0 18px;
  }
  .fav-star {
    font-size: 17px;
  }
  .fav-star.on {
    color: var(--fav-star);
  }
  .top-actions :global(.menu-button) {
    width: 32px;
    height: 32px;
  }
  .tw-body {
    position: relative;
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template-columns: minmax(0, 1fr) var(--tw-activity, 420px);
    grid-template-rows: minmax(0, 1fr);
  }
  .main {
    overflow-y: auto;
    padding: 20px 32px 40px;
  }
  .loading {
    padding: 32px;
  }
  .banner {
    background: color-mix(in srgb, var(--prio-high) 15%, transparent);
    border: 1px solid color-mix(in srgb, var(--prio-high) 40%, transparent);
    border-radius: 8px;
    padding: 8px 12px;
    margin-bottom: 12px;
    font-size: 13px;
  }
  .banner.blocked {
    background: color-mix(in srgb, var(--overdue) 10%, transparent);
    border-color: color-mix(in srgb, var(--overdue) 35%, transparent);
  }
  .banner.trashed {
    background: color-mix(in srgb, var(--danger) 12%, transparent);
    border-color: color-mix(in srgb, var(--danger) 40%, transparent);
  }
  .agent-now {
    margin-bottom: 10px;
  }
  /* Run now and Hand off, at the composer (ActivityPanel's `actions`). */
  .turn-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;
  }
  .turn-actions:not(:has(*)) {
    display: none;
  }
  .prop-strip {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 8px;
    padding: 2px 0 14px;
    margin-bottom: 16px;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 70%, transparent);
  }
  .prop-item {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    min-width: 0;
  }
  .prop-icon {
    display: inline-flex;
    color: var(--muted);
    margin-right: 2px;
  }
  .prop-dates {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 2px 6px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: color-mix(in srgb, var(--chip) 50%, transparent);
  }
  .prop-dates :global(.datepick) {
    position: relative;
  }
  .prop-dates :global(.datepick-value) {
    display: inline-flex;
    align-items: center;
    min-height: 24px;
    border: 0;
    background: transparent;
    padding: 2px 4px;
    border-radius: 4px;
    font-size: var(--fs-sub);
    line-height: 1.3;
  }
  .prop-dates :global(.datepick-value:hover) {
    background: var(--card-hover);
  }
  .prop-dates :global(.datepick-pop) {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    z-index: 30;
    min-width: 248px;
    background: var(--raised);
    box-shadow: var(--shadow-pop);
  }
  .prop-priority :global(.prio .value) {
    font-size: var(--fs-sub);
    padding: 3px 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: color-mix(in srgb, var(--chip) 50%, transparent);
  }
  .prop-priority :global(.prio[data-priority='urgent'] .value) {
    background: color-mix(in srgb, var(--prio-urgent) 12%, transparent);
    border-color: color-mix(in srgb, var(--prio-urgent) 35%, transparent);
    color: var(--prio-urgent-ink);
  }
  .prop-priority :global(.prio[data-priority='high'] .value) {
    background: color-mix(in srgb, var(--prio-high) 12%, transparent);
    border-color: color-mix(in srgb, var(--prio-high) 35%, transparent);
    color: var(--prio-high-ink);
  }
  .prop-priority :global(.prio[data-priority='normal'] .value) {
    background: color-mix(in srgb, var(--prio-normal) 12%, transparent);
    border-color: color-mix(in srgb, var(--prio-normal) 35%, transparent);
    color: var(--prio-normal-ink);
  }
  .prop-priority :global(.prio[data-priority='low'] .value) {
    background: color-mix(in srgb, var(--prio-low) 12%, transparent);
    border-color: color-mix(in srgb, var(--prio-low) 35%, transparent);
  }
  .prop-tags :global(.tag-editor) {
    gap: 5px;
  }
  .prop-tags :global(.tag-editor .tiny) {
    width: 54px;
    min-height: 24px;
    padding: 2px 6px;
    font-size: 12px;
  }
  .prop-tags :global(.tag-editor .tiny:focus) {
    width: 96px;
  }
  @media (pointer: coarse) {
    .prop-dates :global(.datepick-value),
    .prop-tags :global(.tag-editor .tiny) {
      min-height: 44px;
    }
  }
  .refs-toggle {
    margin-left: auto;
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
    min-width: 0;
    padding: 4px 8px;
    border: 1px solid transparent;
    border-radius: 6px;
    background: none;
    color: var(--muted);
    font: inherit;
    font-size: var(--fs-sub);
    cursor: pointer;
  }
  .refs-toggle:hover,
  .refs-toggle.open {
    background: var(--card-hover);
    color: var(--text);
    border-color: var(--line);
  }
  .refs-toggle .caret {
    display: inline-flex;
    color: var(--muted);
    transition: rotate 0.12s;
  }
  .refs-toggle .caret.open {
    rotate: 90deg;
  }
  .refs-label {
    font-weight: 500;
    flex: none;
  }
  .refs-chips {
    display: inline-flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 4px;
    min-width: 0;
  }
  .refs-chip {
    display: inline-flex;
    align-items: center;
    padding: 1px 7px;
    border-radius: 999px;
    background: var(--chip);
    color: var(--text);
    font-size: var(--fs-xs);
    font-weight: 500;
    white-space: nowrap;
  }
  .sec-label {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin: 0 0 6px;
    font-size: var(--fs-xs);
    font-weight: 600;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--muted);
  }
  .done-means {
    margin: 10px 0 8px;
  }
  .desc :global(.autotext),
  .done-means :global(.autotext) {
    margin: 0 -12px;
  }
  .details-drawer {
    margin: 4px 0 18px;
    padding: 12px 14px;
    border: 1px solid var(--line);
    border-radius: 10px;
    background: color-mix(in srgb, var(--chip) 35%, var(--panel));
  }
  .details-drawer .fields {
    grid-template-columns: 1fr;
    margin-bottom: 12px;
  }
  .details-drawer .panels {
    margin: 0;
  }
  .waiting-ctrl {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .waiting-modes {
    display: inline-flex;
    align-self: flex-start;
    padding: 2px;
    border: 1px solid var(--line);
    border-radius: 7px;
    background: var(--panel);
    gap: 2px;
  }
  .mode-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    border: 0;
    border-radius: 5px;
    background: transparent;
    color: var(--muted);
    font-size: 12px;
    font-weight: 500;
    padding: 4px 10px;
    cursor: pointer;
  }
  .mode-btn:hover {
    color: var(--text);
  }
  .mode-btn.active {
    background: var(--card-hover);
    color: var(--text);
    font-weight: 600;
  }
  .mode-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: var(--accent);
  }
  .status-row {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 10px;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    font-size: 12px;
    color: var(--muted);
    border: 1px solid var(--line);
    border-radius: 5px;
    padding: 2px 7px;
  }
  .title {
    width: 100%;
    font-size: 26px;
    font-weight: 700;
    line-height: 1.25;
    border: 1px solid transparent;
    border-radius: 8px;
    background: transparent;
    padding: 4px 8px;
    margin: 0 -8px 12px;
    resize: none;
    overflow: hidden;
  }
  .title:hover {
    border-color: var(--line);
  }
  .title:focus {
    outline: none;
    border-color: var(--accent);
    background: var(--panel);
  }
  .fields {
    display: grid;
    grid-template-columns: 1fr 1fr;
    column-gap: 28px;
    row-gap: 2px;
    margin-bottom: 18px;
  }
  .field {
    display: grid;
    grid-template-columns: 128px minmax(0, 1fr);
    align-items: start;
    min-height: 38px;
    padding: 4px 0;
    border-bottom: 1px solid color-mix(in srgb, var(--line) 50%, transparent);
  }
  .field.wide {
    grid-column: 1 / -1;
    grid-template-columns: 128px minmax(0, 1fr);
  }
  .label {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    color: var(--muted);
    font-size: 13px;
    padding-top: 6px;
  }
  .value {
    min-width: 0;
    padding-top: 2px;
    font-size: var(--fs-md);
  }
  .park-row {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .park-row input[type='text'] {
    flex: 1;
    min-width: 140px;
  }
  .arrow {
    padding: 0 2px;
  }
  .bare {
    border: 0;
    background: transparent;
    padding: 4px 6px;
    border-radius: 6px;
    max-width: 100%;
  }
  .bare:hover {
    background: var(--card-hover);
  }
  .desc {
    margin: 0 0 8px;
  }
  .adders {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin: 4px 0 18px;
  }
  .adders button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border: 1px dashed var(--line);
    background: none;
    color: var(--muted);
    border-radius: 6px;
    padding: 5px 10px;
    font-size: var(--fs-sub);
  }
  .adders button:hover {
    border-style: solid;
    color: var(--text);
    background: var(--card-hover);
  }
  .dropzone {
    position: absolute;
    inset: 8px;
    border: 2px dashed var(--accent);
    border-radius: 10px;
    background: color-mix(in srgb, var(--accent) 12%, var(--panel));
    display: grid;
    place-content: center;
    justify-items: center;
    gap: 8px;
    font-size: 16px;
    font-weight: 600;
    color: var(--accent-ink);
    pointer-events: none;
    z-index: 50;
  }

  /* Shared by the task window's sections (subtasks, checklists, attachments). */
  @media (max-width: 1024px) {
    .fields {
      grid-template-columns: 1fr;
    }
    .meta {
      display: none;
    }
  }
  /* A narrow window (a dock under 760px, the phone): the activity stacks under the task. */
  .tw.stacked .tw-body {
    display: block;
    overflow-y: auto;
  }
  .tw.stacked .main {
    overflow: visible;
    padding: 0;
  }
  .tw.stacked .tw-head {
    padding: 16px 16px 0;
  }
  .tw.stacked .tw-rest {
    padding: 0 16px 8px;
  }
  /* An agent is on the card: the thread and its composer come straight after the title. The
     head, the conversation and the rest are siblings for the column, in that order. */
  .tw.stacked .tw-body.agent-first {
    display: flex;
    flex-direction: column;
  }
  .tw.stacked .agent-first .main {
    display: contents;
  }
  .tw.stacked .agent-first .tw-head,
  .tw.stacked .agent-first .tw-rest,
  .tw.stacked .agent-first :global(.activity) {
    flex: none;
  }
  .tw.stacked .agent-first .tw-head {
    order: 0;
  }
  .tw.stacked .agent-first :global(.activity) {
    order: 1;
    min-height: 0;
    border-bottom: 1px solid var(--line);
  }
  .tw.stacked .agent-first .tw-rest {
    order: 2;
    padding-top: 14px;
  }
  .tw.stacked .tw-body :global(.activity) {
    border-left: 0;
    border-top: 1px solid var(--line);
    min-height: 60dvh;
  }
  .tw.stacked .field,
  .tw.stacked .field.wide {
    grid-template-columns: 110px minmax(0, 1fr);
  }
  .tw.stacked .fields {
    grid-template-columns: 1fr;
  }
  .tw.stacked .title {
    font-size: 21px;
  }
  .tw.stacked .crumb {
    max-width: 140px;
  }
  .tw.stacked .meta,
  .tw.stacked .id {
    display: none; /* Copy ID is in the ⋯ menu */
  }
  /* Phone and installed app: the window is the screen. */
  @media (max-width: 760px) {
    .tw {
      top: 0;
      left: 0;
      translate: none;
      width: 100vw;
      height: calc(100dvh - var(--kb, 0px));
      border: 0;
      border-radius: 0;
      padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom)
        env(safe-area-inset-left);
    }
    /* The keyboard covers the home indicator: no bottom inset while it is up. */
    :global(html.keyboard-open) .tw {
      padding-bottom: 0;
    }
  }
</style>
