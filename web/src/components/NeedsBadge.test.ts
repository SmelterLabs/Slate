// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ME, freshBoard, routes, settle, startLive, tearDown, type Board } from '../lib/board/testkit';
import { LIST, item } from '../lib/fixtures';

let board: Board;

describe('NeedsBadge', () => {
  beforeEach(async () => {
    board = await freshBoard();
    routes.set('/lists', () => [LIST]);
    routes.set('/items', () => [
      item({
        id: 'I1',
        list_id: LIST.id,
        title: 'Approve deployment',
        waiting_on_account_id: ME.account.id,
      }),
    ]);
    await startLive(board);
    await settle();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    tearDown(board);
  });

  it('traps Tab inside the Needs you popover, stops Escape from leaking, and returns focus to the pill', async () => {
    const [{ default: NeedsBadge }, { flushSync, mount, unmount }] = await Promise.all([
      import('./NeedsBadge.svelte'),
      import('svelte'),
    ]);
    vi.spyOn(HTMLElement.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
    const windowEsc = vi.fn();
    const onWindowKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') windowEsc(e);
    };
    window.addEventListener('keydown', onWindowKey);

    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(NeedsBadge, { target, props: { mode: 'float' } });
    flushSync();

    try {
      const pill = target.querySelector<HTMLButtonElement>('.nb-pill')!;
      expect(pill).not.toBeNull();
      pill.focus();
      pill.click();
      flushSync();

      const pop = target.querySelector<HTMLElement>('.nb-pop[role="dialog"]')!;
      expect(pop).not.toBeNull();
      expect(document.activeElement).toBe(pop);

      const controls = [...pop.querySelectorAll<HTMLElement>('button:not(:disabled), a[href]')];
      expect(controls.length).toBeGreaterThanOrEqual(1);
      controls.at(-1)!.focus();

      const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
      controls.at(-1)!.dispatchEvent(tab);
      expect(tab.defaultPrevented).toBe(true);
      expect(document.activeElement).toBe(controls[0]);

      const esc = new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true });
      controls[0].dispatchEvent(esc);
      flushSync();

      expect(target.querySelector('.nb-pop')).toBeNull();
      expect(document.activeElement).toBe(pill);
      expect(windowEsc).not.toHaveBeenCalled();
    } finally {
      window.removeEventListener('keydown', onWindowKey);
      unmount(app);
      target.remove();
    }
  });

  it('closes the popover and opens the card when clicking the Answer button', async () => {
    const [{ default: NeedsBadge }, { flushSync, mount, unmount }] = await Promise.all([
      import('./NeedsBadge.svelte'),
      import('svelte'),
    ]);
    const openSpy = vi.spyOn(board, 'open').mockResolvedValue();
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(NeedsBadge, { target, props: { mode: 'float' } });
    flushSync();

    try {
      target.querySelector<HTMLButtonElement>('.nb-pill')!.click();
      flushSync();
      const answerBtn = target.querySelector<HTMLButtonElement>('.nb-pop [data-need-open="answer"]')!;
      expect(answerBtn).not.toBeNull();
      expect(answerBtn.tagName).toBe('BUTTON');
      answerBtn.click();
      flushSync();
      expect(openSpy).toHaveBeenCalledWith('I1');
      expect(target.querySelector('.nb-pop')).toBeNull();
    } finally {
      openSpy.mockRestore();
      unmount(app);
      target.remove();
    }
  });
});
