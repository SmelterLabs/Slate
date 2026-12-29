// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { beyondSlop, edgeSpeed, HOLD_MS, installTouchDrag, MAX_SPEED } from './touchdrag';

describe('edgeSpeed (auto-scroll near an edge)', () => {
  it('is still in the middle and ramps up toward each edge', () => {
    expect(edgeSpeed(500, 0, 1000)).toBe(0);
    expect(edgeSpeed(50, 0, 1000)).toBeLessThan(0);
    expect(edgeSpeed(0, 0, 1000)).toBe(-MAX_SPEED);
    expect(edgeSpeed(1000, 0, 1000)).toBe(MAX_SPEED);
    expect(Math.abs(edgeSpeed(30, 0, 1000))).toBeGreaterThan(Math.abs(edgeSpeed(50, 0, 1000)));
  });
  it('keeps the zone small in a small box', () => {
    expect(edgeSpeed(50, 0, 100)).toBe(0);
    expect(edgeSpeed(10, 0, 100)).toBeLessThan(0);
  });
});

describe('beyondSlop', () => {
  it('tells a held finger from a scroll', () => {
    expect(beyondSlop(0, 0, 3, 4)).toBe(false);
    expect(beyondSlop(0, 0, 9, 0)).toBe(true);
  });
});

describe('a finger on a part of the card that is redrawn', () => {
  let card: HTMLElement;
  let mark: HTMLElement;
  let column: HTMLElement;
  let seen: string[];
  let gone: AbortController;

  beforeEach(() => {
    vi.useFakeTimers();
    installTouchDrag();
    document.body.innerHTML = '<div id="from"><div id="card" draggable="true"><i id="mark"></i>Card</div></div><div id="column"></div>';
    [card, mark, column] = ['card', 'mark', 'column'].map((id) => document.getElementById(id)!);
    document.elementFromPoint = () => column;
    seen = [];
    gone = new AbortController();
    for (const type of ['dragstart', 'dragover', 'drop', 'dragend', 'contextmenu'])
      document.body.addEventListener(type, (e) => {
        if (type === 'dragover') e.preventDefault();
        seen.push(`${type} ${(e.target as Element).id}`);
      }, { signal: gone.signal });
  });
  afterEach(() => {
    gone.abort();
    card.prepend(mark); // on the page again, so that a failed test's drag ends here too
    finger('touchcancel');
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
  });

  /** As the browser does: every event of a touch goes to the element it began on, on the page or off it. */
  function finger(type: string, x = 0, y = 0) {
    const e = new Event(type, { bubbles: true, cancelable: true });
    const up = type === 'touchend' || type === 'touchcancel';
    Object.defineProperty(e, 'touches', { value: up ? [] : [{ clientX: x, clientY: y }] });
    mark.dispatchEvent(e);
    return e;
  }
  const ghost = () => document.querySelector<HTMLElement>('.touch-ghost');

  it('the card still follows and drops', () => {
    finger('touchstart', 10, 10);
    vi.advanceTimersByTime(HOLD_MS);
    finger('touchmove', 20, 30);
    mark.remove();
    const at = ghost()!.style.transform;
    expect(finger('touchmove', 40, 90).defaultPrevented).toBe(true); // and the page does not scroll
    expect(ghost()!.style.transform).not.toBe(at);
    finger('touchend');
    expect(seen.slice(-2)).toEqual(['drop column', 'dragend card']);
    expect(ghost()).toBeNull();
    expect(card.className).toBe('');
    expect(card.getAttribute('draggable')).toBe('true');
  });
  it('letting go in place still opens the card menu', () => {
    finger('touchstart', 10, 10);
    vi.advanceTimersByTime(HOLD_MS);
    mark.remove();
    finger('touchend');
    expect(seen.at(-1)).toBe('contextmenu card');
    expect(ghost()).toBeNull();
  });
  it('a tap or a scroll that began there never lifts the card', () => {
    for (const end of [() => finger('touchend'), () => finger('touchmove', 10, 60), () => finger('touchcancel')]) {
      card.prepend(mark);
      finger('touchstart', 10, 10);
      mark.remove();
      end();
      vi.advanceTimersByTime(HOLD_MS * 2);
      expect(seen).toEqual([]);
      expect(ghost()).toBeNull();
    }
  });
  it('a move is handled once while the part is on the page, and nothing listens on it afterwards', () => {
    finger('touchstart', 10, 10);
    vi.advanceTimersByTime(HOLD_MS);
    seen.length = 0;
    finger('touchmove', 20, 30);
    expect(seen).toEqual(['dragover column']);
    finger('touchend');
    seen.length = 0;
    mark.remove();
    finger('touchmove', 40, 90);
    finger('touchend');
    expect(seen).toEqual([]);
  });
});
