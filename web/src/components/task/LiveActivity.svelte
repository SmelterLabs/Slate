<script lang="ts">
  // What the agent is doing right now, under "is typing…": its run's latest lines in a box of a
  // fixed height that scrolls only itself, so a new line never moves the comments above. It
  // follows the newest line unless the reader scrolled back inside it.
  import { tick } from 'svelte';
  import { lineTime, type LiveLine } from '../../lib/liveactivity.svelte';

  // `tall` + `label`: the same box under an agent's answer, for a run that is over (its whole
  // log, a little taller, starting at the top).
  let { lines, label = 'What the agent is doing now', tall = false }: { lines: LiveLine[]; label?: string; tall?: boolean } =
    $props();

  const linesId = $props.id();
  let box = $state<HTMLElement>();
  let following = $state(true);
  let wrapped = $state<boolean | null>(null);
  let expanded = $state(false);
  const isWrapped = $derived(wrapped ?? tall);

  let jumping = false;
  let jumpTimer: ReturnType<typeof setTimeout> | undefined;

  $effect(() => {
    void lines.length;
    void lines.at(-1)?.at;
    void isWrapped;
    void expanded;
    if (following && !tall) void tick().then(() => box && (box.scrollTop = box.scrollHeight));
  });

  $effect(() => () => clearTimeout(jumpTimer));

  function onScroll() {
    if (!box) return;
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 12;
    if (jumping) {
      if (atBottom) {
        jumping = false;
        clearTimeout(jumpTimer);
      }
      return;
    }
    following = atBottom;
  }

  function jumpToLatest() {
    following = true;
    if (!box) return;
    const reduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!reduced && typeof box.scrollTo === 'function') {
      jumping = true;
      clearTimeout(jumpTimer);
      jumpTimer = setTimeout(() => (jumping = false), 500);
      box.scrollTo({ top: box.scrollHeight, behavior: 'smooth' });
    } else {
      box.scrollTop = box.scrollHeight;
    }
  }
</script>

<div class="live-box">
  <div class="live-toolbar">
    <span class="live-title">{tall ? 'Run log' : 'Live output'}</span>
    <div class="live-controls">
      <button
        type="button"
        class="live-btn"
        class:on={isWrapped}
        aria-pressed={isWrapped}
        data-live-wrap
        onclick={() => (wrapped = !isWrapped)}>Wrap</button
      >
      <button
        type="button"
        class="live-btn"
        class:on={expanded}
        aria-expanded={expanded}
        aria-controls={linesId}
        data-live-expand
        onclick={() => (expanded = !expanded)}>{expanded ? 'Collapse' : 'Expand'}</button
      >
    </div>
  </div>
  <div class="live-viewport">
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (a scrolling region must be reachable by keyboard) -->
    <div
      id={linesId}
      class="live-lines"
      class:tall
      class:wrap={isWrapped}
      class:expanded
      data-live-activity
      role="region"
      aria-label={label}
      tabindex="0"
      bind:this={box}
      onscroll={onScroll}
    >
      {#each lines as l, i (i + l.at + l.text)}
        <div class="line" title={l.text}><time datetime={l.at}>{lineTime(l.at)}</time><span>{l.text}</span></div>
      {/each}
    </div>
    {#if !tall && !following}
      <button type="button" class="live-jump" data-live-jump onclick={jumpToLatest}>
        <span aria-hidden="true">↓</span> Jump to latest
      </button>
    {/if}
  </div>
</div>

<style>
  .live-box {
    margin-top: 8px;
    border: 1px solid var(--line);
    border-radius: 6px;
    background: var(--card);
    overflow: hidden;
  }
  .live-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 4px 8px;
    border-bottom: 1px solid var(--line);
    background: color-mix(in srgb, var(--panel) 65%, var(--card));
    font-size: 11px;
    color: var(--muted);
  }
  .live-title {
    font-weight: 600;
    letter-spacing: 0.01em;
  }
  .live-controls {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .live-btn {
    padding: 1px 7px;
    border: 1px solid var(--line);
    border-radius: 4px;
    background: var(--card);
    color: var(--muted);
    font-size: 11px;
    font-weight: 500;
    line-height: 1.45;
  }
  .live-btn:hover {
    color: var(--text);
    border-color: var(--line-strong);
  }
  .live-btn.on {
    border-color: color-mix(in srgb, var(--accent) 55%, transparent);
    background: var(--accent-soft);
    color: var(--accent-ink);
  }
  .live-viewport {
    position: relative;
  }
  .live-lines {
    /* About four times the typing line, whatever the number of lines: the feed never jumps. */
    height: 104px;
    padding: 6px 8px;
    overflow-y: auto;
    overscroll-behavior: contain;
    overflow-anchor: none;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    font-size: 11.5px;
    line-height: 1.55;
    color: var(--muted);
  }
  .live-lines.expanded {
    height: 260px;
  }
  .live-lines.tall {
    height: auto;
    max-height: 220px;
  }
  .live-lines.tall.expanded {
    height: auto;
    max-height: 440px;
  }
  .live-lines.wrap .line span {
    white-space: normal;
    overflow-wrap: anywhere;
    text-overflow: clip;
  }
  .live-lines.tall .line:last-child span {
    color: inherit;
  }
  .line {
    display: flex;
    gap: 8px;
    min-width: 0;
  }
  .line time {
    flex: none;
    opacity: 0.7;
    font-variant-numeric: tabular-nums;
  }
  .line span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .line:last-child span {
    color: var(--text);
  }
  .live-jump {
    position: absolute;
    right: 10px;
    bottom: 8px;
    z-index: 2;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 10px;
    border-radius: 999px;
    background: var(--accent-fill);
    color: var(--on-accent-fill);
    font-size: 11px;
    font-weight: 600;
    line-height: 1.4;
    box-shadow: var(--shadow-sm);
  }
  .live-jump:hover {
    background: var(--accent-fill-hover);
  }
</style>
