// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { freshBoard, ME, routes, settle, startLive, tearDown, type Board } from '../../lib/board/testkit';
import { LIST, item } from '../../lib/fixtures';
import { inbox } from '../../lib/inbox.svelte';

let board: Board;
let target: HTMLDivElement;
let svelte: typeof import('svelte');
let app: ReturnType<typeof import('svelte').mount>;

describe('InboxPage', () => {
  beforeEach(async () => {
    board = await freshBoard();
    svelte = await import('svelte');
    routes.set('/lists', () => [LIST]);
    routes.set('/items', () => [
      item({
        id: 'I_WAIT',
        list_id: LIST.id,
        title: 'Confirm release notes',
        waiting_on_account_id: ME.account.id,
      }),
    ]);
    await startLive(board);
    await settle();
    inbox.loaded = true;
    inbox.entries = [];
    inbox.unread = 0;

    target = document.createElement('div');
    document.body.appendChild(target);
    const { default: InboxPage } = await import('./InboxPage.svelte');
    app = svelte.mount(InboxPage, { target });
    svelte.flushSync();
  });

  afterEach(async () => {
    await svelte.unmount(app);
    target.remove();
    tearDown(board);
  });

  it('omits NeedsPanel, links to #/home in a one-line banner when items need you, and labels read-all as Mark inbox read', () => {
    expect(target.querySelector('section.needs')).toBeNull();

    const banner = target.querySelector<HTMLAnchorElement>('.inbox-needs-banner');
    expect(banner).not.toBeNull();
    expect(banner!.getAttribute('href')).toBe('#/home');
    expect(banner!.textContent).toContain('1 item needs you in My Work');

    const buttons = [...target.querySelectorAll<HTMLButtonElement>('.work-head button')];
    expect(buttons.some((b) => b.textContent?.trim() === 'Mark inbox read')).toBe(true);
    expect(buttons.some((b) => b.textContent?.trim() === 'Mark all read')).toBe(false);
  });
});
