// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { commentMock, boardState } = vi.hoisted(() => ({
  commentMock: vi.fn(async () => true),
  boardState: {
    pickable: [
      { id: 'A1', handle: 'alex', display_name: 'Alex', kind: 'person' as const, created_at: '' },
      { id: 'A2', handle: 'sam', display_name: 'Sam', kind: 'person' as const, created_at: '' },
      { id: 'B1', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' as const, created_at: '' },
    ],
    me: { account: { id: 'A2', handle: 'sam', display_name: 'Sam', kind: 'person' as const } },
  },
}));

vi.mock('../../lib/store.svelte', () => ({ board: boardState }));
vi.mock('../../lib/task.svelte', () => ({
  task: {
    comment: commentMock,
    upload: vi.fn(async () => []),
    removeAttachment: vi.fn(async () => true),
    pictures: { urls: {}, load: vi.fn() },
  },
}));

import Composer from './Composer.svelte';

function mockCoarsePointer(coarse: boolean) {
  vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) =>
      ({
        matches: query.includes('pointer: coarse') ? coarse : false,
        media: query,
        onchange: null,
        addListener: vi.fn(),
        removeListener: vi.fn(),
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        dispatchEvent: vi.fn(() => false),
      }) as unknown as MediaQueryList,
  );
}

beforeEach(() => {
  localStorage.clear();
  commentMock.mockReset();
  commentMock.mockResolvedValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Composer focus after clicking Send', () => {
  it('returns focus to the comment box after clicking Send on success and on failure', async () => {
    mockCoarsePointer(false);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Composer, {
      target,
      props: { itemId: 'I1', onattach: () => {} },
    });
    try {
      const area = target.querySelector<HTMLTextAreaElement>('textarea[aria-label="Add comment"]')!;
      const send = target.querySelector<HTMLButtonElement>('button.send')!;

      // Success: simulate clicking Send moving focus to the button, then disabling it.
      area.value = 'First note';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      send.focus();
      send.click();
      flushSync();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();
      expect(commentMock).toHaveBeenCalledTimes(1);
      expect(document.activeElement).toBe(area);

      // Failure: focus still returns to the comment box.
      commentMock.mockResolvedValueOnce(false);
      area.value = 'Will fail';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      send.focus();
      send.click();
      flushSync();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();
      expect(commentMock).toHaveBeenCalledTimes(2);
      expect(document.activeElement).toBe(area);
    } finally {
      await unmount(app);
      target.remove();
    }
  });

  it('does not force focus back open on a phone when the keyboard was closed before tapping Send', async () => {
    mockCoarsePointer(true);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(Composer, {
      target,
      props: { itemId: 'I2', onattach: () => {} },
    });
    try {
      const area = target.querySelector<HTMLTextAreaElement>('textarea[aria-label="Add comment"]')!;
      const send = target.querySelector<HTMLButtonElement>('button.send')!;

      area.value = 'Phone note';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      // Keyboard closed: blur the textarea before tapping Send.
      area.blur();
      send.dispatchEvent(new PointerEvent('pointerdown', { pointerType: 'touch', bubbles: true }));
      send.click();
      flushSync();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();
      expect(commentMock).toHaveBeenCalledTimes(1);
      expect(document.activeElement).not.toBe(area);
    } finally {
      await unmount(app);
      target.remove();
    }
  });

  it('lets Escape propagate to close the task window when the box is empty, and blurs without propagating while drafting', async () => {
    mockCoarsePointer(false);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const escaped = vi.fn();
    const onWinKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') escaped();
    };
    window.addEventListener('keydown', onWinKey);
    const app = mount(Composer, {
      target,
      props: { itemId: 'I4', onattach: () => {} },
    });
    try {
      const area = target.querySelector<HTMLTextAreaElement>('textarea[aria-label="Add comment"]')!;
      // While drafting, Escape blurs the box and does not propagate to window (where trapFocus listens).
      area.focus();
      area.value = 'Draft text';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      area.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(escaped).not.toHaveBeenCalled();
      expect(document.activeElement).not.toBe(area);

      // When empty (e.g. right after clicking Send), Escape propagates to window so the window closes.
      area.value = '';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      area.focus();
      area.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      expect(escaped).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener('keydown', onWinKey);
      await unmount(app);
      target.remove();
    }
  });
});

describe('Composer person-question answering on agent cards', () => {
  it('prefers answering a lone open person question over an agent askDefault, unless the viewer explicitly asks the agent', async () => {
    mockCoarsePointer(false);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const q = {
      id: 'C1',
      item_id: 'I3',
      author_id: 'A1',
      assignee_id: 'A2',
      body_md: 'Oak or maple?',
      created_at: '2026-12-31T10:00:00Z',
      edited_at: null,
      resolved_at: null,
    };
    const app = mount(Composer, {
      target,
      props: {
        itemId: 'I3',
        onattach: () => {},
        askDefault: 'my-agent',
        answerQuestion: q,
        answerAskerName: 'Alex',
      },
    });
    try {
      flushSync();
      // Shows the answering bar instead of defaulting to Ask My Agent.
      expect(target.querySelector('[data-answer-bar="answering"]')?.textContent).toContain(
        "Answers Alex's question",
      );
      const area = target.querySelector<HTMLTextAreaElement>('textarea[aria-label="Add comment"]')!;
      const send = target.querySelector<HTMLButtonElement>('button.send')!;
      expect(send.textContent).toContain('Comment');

      // Plain reply answers Alex's question (assignee=null, answersCommentId='C1').
      area.value = 'Maple works great.';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      send.click();
      flushSync();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();
      expect(commentMock).toHaveBeenLastCalledWith('I3', 'Maple works great.', null, 'C1');

      // Mentioning @my-agent explicitly switches to asking the agent (not answering Alex's question).
      area.value = '@my-agent check inventory';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(target.querySelector('[data-answer-bar]')).toBeNull();
      expect(send.textContent).toContain('Ask My Agent');
      send.click();
      flushSync();
      await Promise.resolve();
      await Promise.resolve();
      flushSync();
      expect(commentMock).toHaveBeenLastCalledWith('I3', '@my-agent check inventory', 'my-agent', null);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
