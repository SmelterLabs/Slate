// Keyboard and single-pointer reordering, status changes, and adjacent-group moves for board cards
// and list rows. Shares slot calculation (lib/slots.ts) and store mutations (board.reposition,
// board.applyDrop) with drag-and-drop, restores focus to the moved item, and announces each move
// in the polite live region.
import { tick } from 'svelte';
import { slotFor } from './slots';
import { board, type Selection } from './store.svelte';
import type { Status } from './types';
import { isManual, type Group, type ViewConfig } from './views';

export interface ReorderMeta {
  group: Group | null;
  groupIndex: number;
  /** True when manual sort is active and this item is eligible for manual reordering in this view. */
  manual: boolean;
  /** 0-based index among manually reorderable items in the item's group (-1 if not manual). */
  index: number;
  /** Total manually reorderable items in the item's group. */
  total: number;
  canMoveUp: boolean;
  canMoveDown: boolean;
  prevGroup: Group | null;
  nextGroup: Group | null;
}

/** Whether `itemId` belongs to the current list page (cross-list guardrail in items.svelte.ts). */
function ownListItem(listId: string, selection: Selection): boolean {
  return selection.kind !== 'list' || listId === selection.id;
}

/** Find the nearest adjacent group in `dir` that accepts drops (skipping non-droppable groups). */
function adjacentDroppableGroup(groups: Group[], fromIndex: number, dir: -1 | 1): Group | null {
  for (let i = fromIndex + dir; i >= 0 && i < groups.length; i += dir) {
    if (groups[i].drop !== null) return groups[i];
  }
  return null;
}

/** Compute manual reorder and adjacent-group capabilities for `itemId` in the active view. */
export function reorderMeta(
  itemId: string,
  groups: Group[],
  config: ViewConfig,
  selection: Selection,
): ReorderMeta {
  const groupIndex = groups.findIndex((g) => g.items.some((i) => i.id === itemId));
  if (groupIndex < 0) {
    return {
      group: null,
      groupIndex: -1,
      manual: false,
      index: -1,
      total: 0,
      canMoveUp: false,
      canMoveDown: false,
      prevGroup: null,
      nextGroup: null,
    };
  }
  const group = groups[groupIndex];
  const item = group.items.find((i) => i.id === itemId);
  const eligible = isManual(config.sort) && !!item && ownListItem(item.list_id, selection);
  let index = -1;
  let total = 0;
  if (eligible) {
    const ordered = group.items.filter((i) => ownListItem(i.list_id, selection));
    index = ordered.findIndex((i) => i.id === itemId);
    total = ordered.length;
  }
  return {
    group,
    groupIndex,
    manual: eligible,
    index,
    total,
    canMoveUp: eligible && index > 0,
    canMoveDown: eligible && index >= 0 && index < total - 1,
    prevGroup: groups.length > 1 ? adjacentDroppableGroup(groups, groupIndex, -1) : null,
    nextGroup: groups.length > 1 ? adjacentDroppableGroup(groups, groupIndex, 1) : null,
  };
}

/** Restore keyboard focus (and j/k highlight if active) to a moved card or row after Svelte updates. */
export async function restoreItemFocus(itemId: string, hadKbFocus = false) {
  await tick();
  if (typeof document === 'undefined') return;
  const rows = [...document.querySelectorAll<HTMLElement>('main [data-item]')].filter((el) => el.offsetParent);
  const el = rows.find((node) => node.dataset.item === itemId);
  if (!el) return;
  board.focusId = itemId;
  if (hadKbFocus) {
    for (const row of rows) row.classList.toggle('kb-focus', row === el);
  }
  el.focus({ preventScroll: true });
  el.scrollIntoView({ block: 'nearest' });
}

/** Move `itemId` up (-1) or down (+1) by one slot in manual sort. Returns true if a move occurred. */
export async function moveItemInGroup(itemId: string, dir: -1 | 1): Promise<boolean> {
  const item = board.items[itemId];
  if (!item) return false;
  const meta = reorderMeta(itemId, board.viewGroups, board.active.config, board.selection);
  if (!meta.group || !meta.manual) return false;
  if ((dir === -1 && !meta.canMoveUp) || (dir === 1 && !meta.canMoveDown)) return false;

  const hadKbFocus =
    typeof document !== 'undefined' &&
    !!document.querySelector(`main [data-item="${CSS.escape(itemId)}"].kb-focus`);

  const ordered = meta.group.items
    .filter((i) => ownListItem(i.list_id, board.selection))
    .map((i) => ({ id: i.id, position: i.position }));
  const beforeId = dir === -1 ? ordered[meta.index - 1].id : (ordered[meta.index + 2]?.id ?? null);
  const writes = slotFor(ordered, itemId, beforeId, { id: itemId, position: item.position });
  if (!writes.length) return false;

  const newPos = meta.index + dir + 1;
  const ok = await board.reposition(writes);
  if (ok) {
    board.announce(`Moved ${item.title} to position ${newPos} of ${meta.total} in ${meta.group.title}`);
    await restoreItemFocus(itemId, hadKbFocus);
  }
  return ok;
}

/** Move `itemId` to `targetGroup` via `board.applyDrop`, restoring focus and announcing the move. */
export async function moveItemToGroup(itemId: string, targetGroup: Group, fromGroupKey?: string): Promise<boolean> {
  const item = board.items[itemId];
  if (!item || !targetGroup.drop) return false;
  const hadKbFocus =
    typeof document !== 'undefined' &&
    !!document.querySelector(`main [data-item="${CSS.escape(itemId)}"].kb-focus`);

  await board.applyDrop(itemId, targetGroup.drop, fromGroupKey);
  board.announce(`Moved ${item.title} to ${targetGroup.title}`);
  await restoreItemFocus(itemId, hadKbFocus);
  return true;
}

/** Move `itemId` to the previous (-1) or next (+1) droppable group in the current view. */
export async function moveItemAcrossGroups(itemId: string, dir: -1 | 1): Promise<boolean> {
  const meta = reorderMeta(itemId, board.viewGroups, board.active.config, board.selection);
  const target = dir === -1 ? meta.prevGroup : meta.nextGroup;
  if (!meta.group || !target) return false;
  return moveItemToGroup(itemId, target, meta.group.key);
}

/** Change `itemId`'s status via `board.applyDrop`, restoring focus and announcing the change. */
export async function changeItemStatus(itemId: string, status: Status): Promise<boolean> {
  const item = board.items[itemId];
  if (!item) return false;
  if (item.status?.id === status.id) return false;
  const hadKbFocus =
    typeof document !== 'undefined' &&
    !!document.querySelector(`main [data-item="${CSS.escape(itemId)}"].kb-focus`);

  await board.applyDrop(itemId, { kind: 'status', status });
  board.announce(`Changed ${item.title} status to ${status.name}`);
  await restoreItemFocus(itemId, hadKbFocus);
  return true;
}
