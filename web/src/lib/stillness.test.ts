// @vitest-environment happy-dom
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { installStillness } from './stillness';

const still = () => document.documentElement.hasAttribute('data-still');
const send = (type: string) => window.dispatchEvent(new Event(type));
let inFront = true;
let remove: () => void = () => {};

beforeEach(() => {
  vi.useFakeTimers();
  inFront = true;
  vi.spyOn(document, 'hasFocus').mockImplementation(() => inFront);
});
afterEach(() => {
  remove();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

function leave() {
  inFront = false;
  send('blur');
}

it('rests when the window is no longer in front, and moves again at the first sign of a person', () => {
  remove = installStillness();
  expect(still()).toBe(false);
  for (const sign of ['pointermove', 'pointerdown', 'keydown', 'wheel', 'focus']) {
    leave();
    expect(still(), `before ${sign}`).toBe(true);
    send(sign);
    expect(still(), `after ${sign}`).toBe(false);
  }
});

it('rests a minute after the last input, not before', () => {
  remove = installStillness();
  vi.advanceTimersByTime(40_000);
  send('keydown');
  vi.advanceTimersByTime(59_000);
  expect(still()).toBe(false);
  vi.advanceTimersByTime(1_000);
  expect(still()).toBe(true);
});

it('rests again after a pointer crossed a board that is not in front', () => {
  remove = installStillness();
  leave();
  send('pointermove');
  expect(still()).toBe(false);
  vi.advanceTimersByTime(60_000);
  expect(still()).toBe(true);
});

it('starts at rest in a window that opens behind another', () => {
  inFront = false;
  remove = installStillness();
  expect(still()).toBe(true);
});

it('keeps moving when the focus only went into a frame on the page', () => {
  remove = installStillness();
  send('blur'); // the window loses the focus, the document does not
  expect(still()).toBe(false);
});

it('sees input that a component keeps to itself', () => {
  remove = installStillness();
  const box = document.body.appendChild(document.createElement('div'));
  box.addEventListener('keydown', (e) => e.stopPropagation());
  leave();
  box.dispatchEvent(new Event('keydown', { bubbles: true }));
  expect(still()).toBe(false);
  box.remove();
});

it('costs nothing: a thousand moves set no timer and touch no element, and a board at rest has no timer', () => {
  remove = installStillness();
  const timers = vi.spyOn(globalThis, 'setTimeout');
  const cleared = vi.spyOn(globalThis, 'clearTimeout');
  const touched = [vi.spyOn(Element.prototype, 'toggleAttribute'), vi.spyOn(Element.prototype, 'setAttribute'), vi.spyOn(Element.prototype, 'removeAttribute')];
  for (let i = 0; i < 1000; i++) send('pointermove');
  expect(timers).not.toHaveBeenCalled();
  expect(cleared).not.toHaveBeenCalled();
  for (const t of touched) expect(t).not.toHaveBeenCalled();
  expect(vi.getTimerCount()).toBe(1);
  vi.advanceTimersByTime(60_000);
  expect(still()).toBe(true);
  expect(vi.getTimerCount()).toBe(0);
  leave();
  expect(vi.getTimerCount()).toBe(0);
});
