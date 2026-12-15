import { beforeEach, describe, expect, it, vi } from 'vitest';

const board = vi.hoisted(() => ({
  focusId: null as string | null,
  selected: new Set<string>(),
  open: vi.fn(),
  toggleSelect: vi.fn(),
}));
const reorder = vi.hoisted(() => ({
  moveItemInGroup: vi.fn(async () => true),
  moveItemAcrossGroups: vi.fn(async () => true),
}));
vi.mock('./store.svelte', () => ({ board }));
vi.mock('./reorder', () => reorder);

import { rowHandlers } from './itemrow';

const hooks = () => ({ arm: vi.fn(), menu: vi.fn(), drag: vi.fn() });
const mouse = (over: Partial<MouseEvent> = {}) => ({ shiftKey: false, preventDefault: vi.fn(), ...over }) as unknown as MouseEvent;

beforeEach(() => {
  board.focusId = null;
  board.selected.clear();
  board.open.mockClear();
  board.toggleSelect.mockClear();
  reorder.moveItemInGroup.mockClear();
  reorder.moveItemAcrossGroups.mockClear();
});

describe('rowHandlers (a card and a list row)', () => {
  it('a click opens the item; with Shift, or while a selection is going, it selects instead', () => {
    const h = rowHandlers('I1', hooks());
    h.onclick(mouse());
    expect(board.open).toHaveBeenCalledWith('I1');
    h.onclick(mouse({ shiftKey: true }));
    expect(board.toggleSelect).toHaveBeenLastCalledWith('I1', true);
    board.selected.add('I2');
    h.onclick(mouse());
    expect(board.toggleSelect).toHaveBeenLastCalledWith('I1', false);
    expect(board.open).toHaveBeenCalledTimes(1);
  });

  it('Enter opens only when the row itself has focus, not a control inside it', () => {
    const h = rowHandlers('I1', hooks());
    const row = {};
    h.onkeydown({ key: 'Enter', target: row, currentTarget: row } as unknown as KeyboardEvent);
    h.onkeydown({ key: 'Enter', target: {}, currentTarget: row } as unknown as KeyboardEvent);
    h.onkeydown({ key: ' ', target: row, currentTarget: row } as unknown as KeyboardEvent);
    expect(board.open).toHaveBeenCalledTimes(1);
  });

  it('Alt+Arrow keys reorder in-group or move across groups when the row itself has focus', () => {
    const h = rowHandlers('I1', hooks());
    const row = {};
    const makeKey = (key: string, over: Partial<KeyboardEvent> = {}) =>
      ({
        key,
        altKey: true,
        ctrlKey: false,
        metaKey: false,
        shiftKey: false,
        target: row,
        currentTarget: row,
        preventDefault: vi.fn(),
        stopPropagation: vi.fn(),
        ...over,
      }) as unknown as KeyboardEvent;

    const up = makeKey('ArrowUp');
    h.onkeydown(up);
    expect(reorder.moveItemInGroup).toHaveBeenLastCalledWith('I1', -1);
    expect(up.preventDefault).toHaveBeenCalled();
    expect(up.stopPropagation).toHaveBeenCalled();

    h.onkeydown(makeKey('ArrowDown'));
    expect(reorder.moveItemInGroup).toHaveBeenLastCalledWith('I1', 1);

    h.onkeydown(makeKey('ArrowLeft'));
    expect(reorder.moveItemAcrossGroups).toHaveBeenLastCalledWith('I1', -1);

    h.onkeydown(makeKey('ArrowRight'));
    expect(reorder.moveItemAcrossGroups).toHaveBeenLastCalledWith('I1', 1);

    // Non-Alt arrow or event from a child button does nothing.
    reorder.moveItemInGroup.mockClear();
    h.onkeydown(makeKey('ArrowDown', { altKey: false }));
    h.onkeydown(makeKey('ArrowDown', { target: {} as EventTarget }));
    expect(reorder.moveItemInGroup).not.toHaveBeenCalled();
  });

  it('hover and focus make it the card the shortcuts act on, and arm its menus', () => {
    const k = hooks();
    const h = rowHandlers('I1', k);
    h.onmouseenter();
    expect(board.focusId).toBe('I1');
    h.onfocusin();
    expect(k.arm).toHaveBeenCalledTimes(2);
    expect(k.menu).not.toHaveBeenCalled();
  });

  it('leaving a hovered row clears focusId unless it holds keyboard focus or moved elsewhere', () => {
    const h = rowHandlers('I1', hooks());
    h.onmouseenter();
    expect(board.focusId).toBe('I1');
    h.onmouseleave(mouse({ currentTarget: { classList: { contains: () => false } } as unknown as EventTarget }));
    expect(board.focusId).toBeNull();

    board.focusId = 'I1';
    h.onmouseleave(mouse({ currentTarget: { classList: { contains: (c: string) => c === 'kb-focus' } } as unknown as EventTarget }));
    expect(board.focusId).toBe('I1');

    board.focusId = 'I2';
    h.onmouseleave(mouse({ currentTarget: { classList: { contains: () => false } } as unknown as EventTarget }));
    expect(board.focusId).toBe('I2');
  });

  it("a right-click opens the row's menu instead of the browser's", () => {
    const k = hooks();
    const e = mouse();
    rowHandlers('I1', k).oncontextmenu(e);
    expect(e.preventDefault).toHaveBeenCalled();
    expect(k.arm).toHaveBeenCalled();
    expect(k.menu).toHaveBeenCalled();
    expect(board.focusId).toBe('I1');
  });

  it("a drag carries the item's id as a move, and says when it starts and ends", () => {
    const k = hooks();
    const h = rowHandlers('I1', k);
    const data = { setData: vi.fn(), effectAllowed: 'all' };
    h.ondragstart({ dataTransfer: data } as unknown as DragEvent);
    expect(data.setData).toHaveBeenCalledWith('text/plain', 'I1');
    expect(data.effectAllowed).toBe('move');
    h.ondragend();
    expect(k.drag.mock.calls).toEqual([[true], [false]]);
  });
});
