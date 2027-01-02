<script lang="ts">
  // Right-edge column resize handle shared by TableView and ListLayout.
  import type { ColumnController } from '../lib/columns.svelte';
  import {
    COLUMN_WIDTH_MAX,
    COLUMN_WIDTH_MIN,
    resolveColumnWidth,
    type ViewColumn,
  } from '../lib/views';

  let {
    ctrl,
    col,
    label,
    widths,
    freezeSiblings = false,
    oncommit,
  }: {
    ctrl: ColumnController;
    col: ViewColumn | 'title';
    label: string;
    widths: Record<string, number> | undefined;
    freezeSiblings?: boolean;
    oncommit: (next: Record<string, number> | undefined) => void;
  } = $props();

  const key = $derived(col === 'title' ? 'title' : col.key);
  const currentWidth = $derived(resolveColumnWidth(col, ctrl.effectiveWidths(widths)).width);
</script>

<span
  class="col-resize-handle"
  class:active={ctrl.resizing?.key === key}
  role="slider"
  tabindex="0"
  aria-orientation="horizontal"
  aria-label="Resize {label} column"
  aria-valuemin={COLUMN_WIDTH_MIN}
  aria-valuemax={COLUMN_WIDTH_MAX}
  aria-valuenow={currentWidth}
  title="Drag to resize; double-click to reset"
  data-col-resize={key}
  draggable="false"
  onpointerdown={(e) => ctrl.startResize(e, col, widths, oncommit, { freezeSiblings })}
  onclick={(e) => {
    e.preventDefault();
    e.stopPropagation();
  }}
  ondblclick={(e) => ctrl.resetWidth(e, key, widths, oncommit)}
  onkeydown={(e) => ctrl.onResizeKeydown(e, col, widths, oncommit)}
  ondragstart={(e) => {
    e.preventDefault();
    e.stopPropagation();
  }}
></span>
