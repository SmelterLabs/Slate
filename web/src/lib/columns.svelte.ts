// Shared pointer-based column drag-to-reorder and edge drag-to-resize controller for TableView
// and ListLayout. Using pointer events for both gestures avoids native HTML5 drag-and-drop
// collisions with task rows and lets sortable `<button>` column headers drag cleanly in every browser.

import {
  COLUMN_WIDTH_MAX,
  clampColumnWidth,
  reorderColumns,
  resolveColumnWidth,
  setColumnWidth,
  type ViewColumn,
} from './views';

export interface ColumnDropTarget {
  key: string;
  position: 'before' | 'after';
}

export interface ColumnResizeState {
  key: string;
  width: number;
  /** Transient measured widths for sibling headers during a Table resize drag so unresized
   *  columns do not collapse and shift the dragged edge away from the pointer. */
  frozen?: Record<string, number>;
}

const DRAG_THRESHOLD_PX = 5;

export class ColumnController {
  /** Column key currently being dragged to reorder, or null. */
  draggingKey = $state<string | null>(null);
  /** Target column header edge currently highlighted for a drop, or null. */
  dropTarget = $state<ColumnDropTarget | null>(null);
  /** Column currently being resized by pointer drag (live width), or null. */
  resizing = $state<ColumnResizeState | null>(null);
  /** Unsaved measured widths for sibling Table columns held across a resize release so other
   *  columns do not jump sideways while the view stays open. Cleared when all custom widths clear
   *  and when another view opens. */
  heldWidths = $state<Record<string, number> | null>(null);

  #suppressClickUntil = 0;
  #cleanupResize: (() => void) | null = null;
  #cleanupReorder: (() => void) | null = null;

  /** True right after a resize or reorder drag ends, so stray click events do not trigger sort. */
  get suppressClick(): boolean {
    return Date.now() < this.#suppressClickUntil;
  }

  /** Saved/draft widths overlaid with any held sibling widths and in-progress live drag width. */
  effectiveWidths(saved: Record<string, number> | undefined): Record<string, number> | undefined {
    const hasSaved = !!saved && Object.keys(saved).length > 0;
    if (this.resizing) {
      return {
        ...(this.heldWidths ?? {}),
        ...(this.resizing.frozen ?? {}),
        ...(saved ?? {}),
        [this.resizing.key]: this.resizing.width,
      };
    }
    if (hasSaved && this.heldWidths) {
      return { ...this.heldWidths, ...saved };
    }
    return saved;
  }

  /** Begin a pointer-based column reorder gesture on a field header (never Title/Name). */
  startReorder(
    e: PointerEvent,
    key: string,
    getCurrentOrder: () => readonly string[],
    onCommitOrder: (next: string[]) => void,
  ) {
    if (e.button !== 0 || key === 'title' || this.resizing !== null) return;
    if ((e.target as HTMLElement | null)?.closest('[data-col-resize]')) return;

    this.#stopReorder();
    const headerEl = e.currentTarget as HTMLElement;
    const rowEl = headerEl.parentElement;
    if (!rowEl) return;

    const startX = e.clientX;
    const startY = e.clientY;
    const pointerId = e.pointerId;
    let active = false;

    const computeTarget = (clientX: number): ColumnDropTarget | null => {
      const headers = [...rowEl.querySelectorAll<HTMLElement>('[data-col]')];
      if (!headers.length) return null;
      let targetEl: HTMLElement | null = null;
      let position: 'before' | 'after' = 'before';
      for (const el of headers) {
        const r = el.getBoundingClientRect();
        if (clientX >= r.left && clientX <= r.right) {
          targetEl = el;
          position = clientX > r.left + r.width / 2 ? 'after' : 'before';
          break;
        }
      }
      if (!targetEl) {
        const firstRect = headers[0].getBoundingClientRect();
        const lastRect = headers[headers.length - 1].getBoundingClientRect();
        if (clientX < firstRect.left) {
          targetEl = headers[0];
          position = 'before';
        } else if (clientX > lastRect.right) {
          targetEl = headers[headers.length - 1];
          position = 'after';
        } else {
          // Pointer landed inside the gap between two headers: pick the nearest header edge.
          let bestDist = Number.POSITIVE_INFINITY;
          for (const el of headers) {
            const r = el.getBoundingClientRect();
            const dLeft = Math.abs(clientX - r.left);
            const dRight = Math.abs(clientX - r.right);
            if (dLeft < bestDist) {
              bestDist = dLeft;
              targetEl = el;
              position = 'before';
            }
            if (dRight < bestDist) {
              bestDist = dRight;
              targetEl = el;
              position = 'after';
            }
          }
        }
      }
      const targetKey = targetEl?.getAttribute('data-col');
      if (!targetKey || targetKey === key || targetKey === 'title') return null;
      return { key: targetKey, position };
    };

    const onMove = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      if (!active) {
        if (Math.hypot(ev.clientX - startX, ev.clientY - startY) < DRAG_THRESHOLD_PX) return;
        active = true;
        this.draggingKey = key;
        window.getSelection?.()?.removeAllRanges?.();
      }
      const next = computeTarget(ev.clientX);
      if (this.dropTarget?.key !== next?.key || this.dropTarget?.position !== next?.position) {
        this.dropTarget = next;
      }
    };

    const finish = (commit: boolean) => {
      const target = this.dropTarget;
      const wasActive = active;
      this.#stopReorder();
      this.draggingKey = null;
      this.dropTarget = null;
      if (!wasActive) return;

      this.#suppressClickUntil = Date.now() + 250;
      const swallow = (clickEv: MouseEvent) => {
        clickEv.preventDefault();
        clickEv.stopPropagation();
      };
      window.addEventListener('click', swallow, { capture: true, once: true });
      setTimeout(() => window.removeEventListener('click', swallow, { capture: true }), 50);

      if (commit && target && target.key !== key) {
        const currentOrder = getCurrentOrder();
        const next = reorderColumns(currentOrder, key, target.key, target.position);
        const changed =
          next.length !== currentOrder.length || next.some((k, i) => k !== currentOrder[i]);
        if (changed) onCommitOrder(next);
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

    this.#cleanupReorder = () => {
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
      window.removeEventListener('keydown', onKeyDown);
    };
  }

  /** Begin pointer-captured column edge resize; updates `resizing` live only after the pointer
   *  moves and commits once on release. Never shrinks a column wider than `COLUMN_WIDTH_MAX` on a
   *  rightward drag. */
  startResize(
    e: PointerEvent,
    col: ViewColumn | 'title',
    savedWidths: Record<string, number> | undefined,
    onCommitWidths: (next: Record<string, number> | undefined) => void,
    options?: { freezeSiblings?: boolean },
  ) {
    if (e.button !== 0) return;
    e.preventDefault();
    e.stopPropagation();
    this.#stopReorder();
    this.#stopResize();

    const key = col === 'title' ? 'title' : col.key;
    const handle = e.currentTarget as HTMLElement;
    const header = handle.closest<HTMLElement>('[data-col-head]') ?? handle.parentElement;
    const measured = header ? Math.round(header.getBoundingClientRect().width) : 0;
    const startWidth = measured > 0 ? measured : resolveColumnWidth(col, savedWidths).width;
    const startX = e.clientX;
    const pointerId = e.pointerId;
    let moved = false;

    let frozen: Record<string, number> | undefined;
    if (options?.freezeSiblings && header?.parentElement) {
      const snap: Record<string, number> = { ...(this.heldWidths ?? {}) };
      delete snap[key];
      for (const el of header.parentElement.querySelectorAll<HTMLElement>('[data-col-head]')) {
        const k = el.getAttribute('data-col-head');
        if (!k || k === key || (savedWidths && k in savedWidths)) continue;
        const w = Math.round(el.getBoundingClientRect().width);
        if (w > 0) snap[k] = w;
      }
      if (Object.keys(snap).length) frozen = snap;
    }

    if (e.isTrusted && typeof handle.setPointerCapture === 'function') {
      handle.setPointerCapture(pointerId);
    }

    const onMove = (ev: PointerEvent) => {
      if (ev.pointerId !== pointerId) return;
      const dx = ev.clientX - startX;
      if (!moved && Math.abs(dx) < 2) return;
      const nextWidth = clampColumnWidth(startWidth + dx);
      // If the column already rendered wider than the max (e.g. a flexible List Title > 800px),
      // dragging right to widen must never snap it narrower to 800px.
      if (dx > 0 && startWidth > COLUMN_WIDTH_MAX && nextWidth <= startWidth) {
        if (this.resizing) this.resizing = null;
        return;
      }
      moved = true;
      if (this.resizing?.width !== nextWidth) {
        this.resizing = { key, width: nextWidth, frozen };
      }
    };

    const finish = (commit: boolean) => {
      const finalWidth = this.resizing?.width ?? null;
      const finalFrozen = this.resizing?.frozen;
      this.#stopResize();
      this.resizing = null;
      if (moved) this.#suppressClickUntil = Date.now() + 250;
      if (commit && moved && finalWidth !== null) {
        if (finalFrozen && Object.keys(finalFrozen).length) {
          this.heldWidths = finalFrozen;
        }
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
      const next = setColumnWidth(savedWidths, key, null);
      if (!next) {
        this.heldWidths = null;
      } else if (this.heldWidths && key in this.heldWidths) {
        const rest = { ...this.heldWidths };
        delete rest[key];
        this.heldWidths = Object.keys(rest).length ? rest : null;
      }
      onCommitWidths(next);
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
        const next = setColumnWidth(savedWidths, key, null);
        if (!next) this.heldWidths = null;
        onCommitWidths(next);
      }
    }
  }

  #stopResize() {
    this.#cleanupResize?.();
    this.#cleanupResize = null;
  }

  #stopReorder() {
    this.#cleanupReorder?.();
    this.#cleanupReorder = null;
  }

  destroy() {
    this.#stopResize();
    this.#stopReorder();
    this.resizing = null;
    this.heldWidths = null;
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
