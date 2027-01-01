<script lang="ts">
  // A date with an optional time on the board's clock. Quick picks apply at once. A bare date is
  // sent as YYYY-MM-DD (flagged date-only) and shows no time; a time is sent as its instant, typed
  // naturally ("930a", "2:30pm", "14:30") or picked with one click.
  import { workspaceDay } from '../lib/quickadd';
  import { isPhoneViewport, placePopover, popover, portal } from '../lib/popover';
  import { board } from '../lib/store.svelte';
  import { asStart, isCompleteDate, joinWhen, longDay, MAX_DATE, MIN_DATE, quickPicks, splitWhen, timeLabel } from '../lib/when';
  import TimePicker from './TimePicker.svelte';

  let {
    label,
    value,
    dateOnly,
    emptyLabel = 'Set date',
    float = false,
    onchange,
  }: {
    label: string;
    value: string | null;
    /** The item's `due_date_only` (a due date); start dates leave it out. */
    dateOnly?: boolean;
    emptyLabel?: string;
    /** Portal the picker under `<body>` so narrow/clipped containers (e.g. resized Table cells) never clip it. */
    float?: boolean;
    onchange: (when: string | null) => void;
  } = $props();

  let open = $state(false);
  let root = $state<HTMLDivElement | null>(null);
  let trigger = $state<HTMLButtonElement | null>(null);
  let panel = $state<HTMLDivElement | null>(null);
  let pos = $state<{ top: number; left: number } | null>(null);
  const waitingPos = $derived(float && open && !pos && !isPhoneViewport());

  $effect(() => {
    if (!float || !open || !root || !panel) {
      pos = null;
      return;
    }
    const anchor = root;
    const box = panel;
    const update = () => {
      pos = placePopover(anchor, box, 'left');
    };
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(update);
    ro.observe(box);
    return () => ro.disconnect();
  });
  const parts = $derived(splitWhen(value, dateOnly));
  const picks = $derived(quickPicks(board.now, value, dateOnly));

  const shown = $derived(
    parts.date ? `${longDay(parts.date)}${parts.time ? ` · ${timeLabel(parts.time)}` : ''}` : '',
  );

  function set(date: string, time: string) {
    const next = joinWhen(date, time);
    if (next !== joinWhen(parts.date, parts.time)) onchange(dateOnly === undefined ? asStart(next) : next);
  }

  function setTime(time: string) {
    const day = parts.date || workspaceDay(board.now);
    set(day, time);
  }
</script>

<div class="datepick" bind:this={root}>
  <button
    class="datepick-value"
    bind:this={trigger}
    class:empty={!shown}
    aria-label="{label}: {shown || 'none'}"
    aria-expanded={open}
    onclick={() => (open = !open)}>{shown || emptyLabel}</button
  >
  {#if open}
    <!-- Close on bubble `click` (not `pointerdown`) so collapsing this inline panel never shifts
         a control below it out from under the pointer mid-click. -->
    <div
      class="datepick-pop"
      class:floating={float}
      role="group"
      aria-label="{label} picker"
      bind:this={panel}
      use:portal={float}
      use:popover={{ close: () => (open = false), trigger, root, portal: float, outside: 'click', nav: false }}
      style:top={float && pos ? `${pos.top}px` : undefined}
      style:left={float && pos ? `${pos.left}px` : undefined}
      style:visibility={waitingPos ? 'hidden' : undefined}
    >
      <div class="inline wrap">
        {#each picks as p (p.label)}
          <button
            class="pick"
            class:on={p.date === parts.date}
            onclick={() => {
              set(p.date, parts.time);
              open = false;
            }}>{p.label}</button
          >
        {/each}
        {#if value}
          <button
            class="pick"
            onclick={() => {
              onchange(null);
              open = false;
            }}>Clear</button
          >
        {/if}
      </div>
      <div class="datepick-row">
        <input
          type="date"
          aria-label="{label} date"
          min={MIN_DATE}
          max={MAX_DATE}
          value={parts.date}
          onchange={(e) => {
            const v = e.currentTarget.value;
            if (v === '') {
              if (!e.currentTarget.validity?.badInput) set('', parts.time);
              return;
            }
            if (isCompleteDate(v)) set(v, parts.time);
          }}
          onblur={(e) => {
            const v = e.currentTarget.value;
            if ((v && !isCompleteDate(v)) || (!v && e.currentTarget.validity?.badInput)) {
              e.currentTarget.value = parts.date;
            }
          }}
        />
        <button class="link small" onclick={() => (open = false)}>Done</button>
      </div>
      <TimePicker {label} value={parts.time} onchange={setTime} />
    </div>
  {/if}
</div>

<style>
  .datepick-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
</style>
