// Shared column drag-to-reorder and pointer-based drag-to-resize controller for TableView and
// ListLayout. Keeps pointer capture, live preview width, drop-edge calculation, and click
// suppression in one place without calling `board.setConfig` on every pointermove.

import {
  clampColumnWidth,
  reorderColumns,
  resolveColumnWidth,
  setColumnWidth,
  type ViewColumn,
} from './views';

/** Distinct MIME type for column header drags so they never collide with task row drags (`text/plain`). */
export const COLUMN_DRAG_TYPE = 'application/x-slate-column';

export interface ColumnDropTarget {
  key: string;
  position: 'before' | 'after';
}

export interface ColumnResizeState {
  key: string;
  width: number;
}

export class ColumnController {
  /** Column key currently being dragged to reorder, or null. */
  draggingKey = $state<string | null>(null);
  /** Target column header edge currently highlighted for a drop, or null. */
  dropTarget = $state<ColumnDropTarget | null>(null);
  /** Column currently being resized by pointer drag (live width), or null. */
  resizing = $state<ColumnResizeState | null>(null);

  #suppressClickUntil = 0;
  #cleanupResize: (() => void) | null = null;

  /** True right after a resize or reorder drag ends, so stray click events do not trigger sort. */
  get suppressClick(): boolean {
    return Date.now() < this.#suppressClickUntil;
  }

  /** Saved/draft widths overlaid with any in-progress live drag width. */
  effectiveWidths(saved: Record<string, number> | undefined): Record<string, number> | undefined {
    if (!this.resizing) return saved;
    return { ...(saved ?? {}), [this.resizing.key]: this.resizing.width };
  }

  /** True when a drag event belongs to a column header reorder (not an item/row drag). */
  isColumnDrag(e: DragEvent): boolean {
    if (this.draggingKey !== null) return true;
    const types = e.dataTransfer?.types;
    return !!types && [...types].includes(COLUMN_DRAG_TYPE);
  }

  onDragStart(e: DragEvent, key: string) {
    if (
      key === 'title' ||
      this.resizing !== null ||
      (e.target as HTMLElement | null)?.closest('[data-col-resize]')
    ) {
      e.preventDefault();
      return;
    }
    e.stopPropagation();
    this.draggingKey = key;
    this.dropTarget = null;
    if (e.dataTransfer) {
      e.dataTransfer.setData(COLUMN_DRAG_TYPE, key);
      e.dataTransfer.effectAllowed = 'move';
    }
  }

  onDragOver(e: DragEvent, targetKey: string) {
    if (!this.isColumnDrag(e)) return;
    if (targetKey === 'title' || targetKey === this.draggingKey) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const mid = rect.left + rect.width / 2;
    const position: 'before' | 'after' = e.clientX > mid ? 'after' : 'before';
    if (this.dropTarget?.key !== targetKey || this.dropTarget.position !== position) {
      this.dropTarget = { key: targetKey, position };
    }
  }

  onDragLeave(e: DragEvent, targetKey: string) {
    if (this.dropTarget?.key !== targetKey) return;
    const next = e.relatedTarget as Node | null;
    if (next && (e.currentTarget as HTMLElement).contains(next)) return;
    this.dropTarget = null;
  }

  onDrop(
    e: DragEvent,
    targetKey: string,
    currentOrder: readonly string[],
    onCommitOrder: (next: string[]) => void,
  ) {
    if (!this.isColumnDrag(e)) return;
    e.preventDefault();
    e.stopPropagation();
    const fromKey = this.draggingKey ?? e.dataTransfer?.getData(COLUMN_DRAG_TYPE) ?? '';
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const mid = rect.left + rect.width / 2;
    const position: 'before' | 'after' =
      this.dropTarget?.key === targetKey
        ? this.dropTarget.position
        : e.clientX > mid
          ? 'after'
          : 'before';
    this.draggingKey = null;
    this.dropTarget = null;
    this.#suppressClickUntil = Date.now() + 250;
    if (!fromKey || fromKey === targetKey || fromKey === 'title' || targetKey === 'title') return;
    const next = reorderColumns(currentOrder, fromKey, targetKey, position);
    const changed =
      next.length !== currentOrder.length || next.some((k, i) => k !== currentOrder[i]);
    if (changed) onCommitOrder(next);
  }

  onDragEnd() {
    if (this.draggingKey !== null || this.dropTarget !== null) {
      this.#suppressClickUntil = Date.now() + 250;
    }
    this.draggingKey = null;
    this.dropTarget = null;
  }

  /** Begin pointer-captured column edge resize; updates `resizing` live and commits once on release. */
  startResize(
    e: PointerEvent,
    col: ViewColumn | 'title',
    savedWidths: Record<string, number> | undefined,
    onCommitWidths: (next: Record<string, number> | undefined) => void,
  ) {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    this.#stopResize();

    const key = col === 'title' ? 'title' : col.key;
    const handle = e.currentTarget as HTMLElement;
    const header = handle.closest<HTMLElement>('[data-col-head]') ?? handle.parentElement;
    const measured = header ? Math.round(header.getBoundingClientRect().width) : 0;
    const startWidth = measured > 0 ? measured : resolveColumnWidth(col, savedWidths).width;
    const startX = e.clientX;
    const pointerId = e.pointerId;
    let moved = false;

    this.resizing = { key, width: clampColumnWidth(startWidth) };

    if (e.isTrusted && typeof handle.setPointerCapture === 'function') {
      handle.setPointerCapture(pointerId);
    }

    const onMove = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      const dx = ev.clientX - startX;
      if (!moved && Math.abs(dx) >= 2) moved = true;
      const nextWidth = clampColumnWidth(startWidth + dx);
      if (this.resizing?.width !== nextWidth) {
        this.resizing = { key, width: nextWidth };
      }
    };

    const finish = (commit: boolean) => {
      const finalWidth = this.resizing?.width ?? null;
      this.#stopResize();
      this.resizing = null;
      this.#suppressClickUntil = Date.now() + 250;
      if (commit && moved && finalWidth !== null) {
        onCommitWidths(setColumnWidth(savedWidths, key, finalWidth));
      }
    };

    const onUp = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      finish(true);
    };

    const onCancel = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      finish(false);
    };

    const onKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === 'Escape') {
        ev.preventDefault();
        finish(false);
      }
    };

    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    window.addEventListener('keydown', onKeyDown);

    this.#cleanupResize = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      window.removeEventListener('keydown', onKeyDown);
      if (
        typeof handle.hasPointerCapture === 'function' &&
        handle.hasPointerCapture(pointerId)
      ) {
        handle.releasePointerCapture(pointerId);
      }
    };
  }

  /** Double-click on a resize handle resets that column to its default width. */
  resetWidth(
    e: MouseEvent,
    key: string,
    savedWidths: Record<string, number> | undefined,
    onCommitWidths: (next: Record<string, number> | undefined) => void,
  ) {
    e.preventDefault();
    e.stopPropagation();
    this.#stopResize();
    this.resizing = null;
    this.#suppressClickUntil = Date.now() + 250;
    if (savedWidths && key in savedWidths) {
      onCommitWidths(setColumnWidth(savedWidths, key, null));
    }
  }

  /** Keyboard resize on a focused resize handle: ArrowLeft/ArrowRight adjust by 16px; Delete/Backspace reset. */
  onResizeKeydown(
    e: KeyboardEvent,
    col: ViewColumn | 'title',
    savedWidths: Record<string, number> | undefined,
    onCommitWidths: (next: Record<string, number> | undefined) => void,
  ) {
    const key = col === 'title' ? 'title' : col.key;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
      e.preventDefault();
      e.stopPropagation();
      const cur = resolveColumnWidth(col, this.effectiveWidths(savedWidths)).width;
      const step = e.shiftKey ? 40 : 16;
      const next = clampColumnWidth(cur + (e.key === 'ArrowRight' ? step : -step));
      onCommitWidths(setColumnWidth(savedWidths, key, next));
    } else if (e.key === 'Backspace' || e.key === 'Delete' || e.key === '0') {
      e.preventDefault();
      e.stopPropagation();
      if (savedWidths && key in savedWidths) {
        onCommitWidths(setColumnWidth(savedWidths, key, null));
      }
    }
  }

  #stopResize() {
    this.#cleanupResize?.();
    this.#cleanupResize = null;
  }

  destroy() {
    this.#stopResize();
    this.resizing = null;
    this.draggingKey = null;
    this.dropTarget = null;
  }
}

/** Default CSS grid track and min-width (px) for a List layout column when no custom width is set. */
export function defaultListTrack(col: ViewColumn): { track: string; min: number } {
  switch (col.kind) {
    case 'list':
      return { track: '120px', min: 120 };
    case 'status':
      return { track: '110px', min: 110 };
    case 'assignees':
      return { track: '78px', min: 78 };
    case 'due':
      return { track: '145px', min: 145 };
    case 'start':
      return { track: '120px', min: 120 };
    case 'priority':
      return { track: '76px', min: 76 };
    case 'tags':
      return { track: 'minmax(80px, 1fr)', min: 80 };
    case 'description':
      return { track: 'minmax(160px, 1.5fr)', min: 160 };
    case 'latest_comment':
      return { track: 'minmax(160px, 1.5fr)', min: 160 };
    case 'custom':
      if (col.field?.field_type === 'checkbox') return { track: '76px', min: 76 };
      if (col.field?.field_type === 'number') return { track: '92px', min: 92 };
      if (col.field?.field_type === 'dropdown') return { track: '116px', min: 116 };
      return { track: 'minmax(110px, 150px)', min: 110 };
  }
}
