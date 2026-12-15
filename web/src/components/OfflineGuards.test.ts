// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { item, LIST } from '../lib/fixtures';
import { board } from '../lib/store.svelte';
import { chat } from '../lib/chat.svelte';
import BulkBar from './BulkBar.svelte';
import ChatComposer from './chat/ChatComposer.svelte';

beforeEach(() => {
  localStorage.clear();
  board.online = true;
  board.lists = { [LIST.id]: LIST };
  board.items = { I1: item({ id: 'I1', list_id: LIST.id }) };
  board.clearSelection();
});

afterEach(() => {
  board.online = true;
  board.clearSelection();
  localStorage.clear();
  vi.restoreAllMocks();
});

describe('offline write guards', () => {
  it('ChatComposer disables send and attach while offline and preserves the local draft', async () => {
    const sendSpy = vi.spyOn(chat, 'send').mockResolvedValue(true);
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(ChatComposer, { target, props: { channel: 'general' } });
    flushSync();

    try {
      const area = target.querySelector<HTMLTextAreaElement>('textarea')!;
      const sendBtn = target.querySelector<HTMLButtonElement>('button.send')!;
      const attachBtn = target.querySelector<HTMLButtonElement>('button[aria-label="Attach a file"]')!;

      area.value = 'Draft message while offline';
      area.dispatchEvent(new Event('input', { bubbles: true }));
      flushSync();
      expect(sendBtn.disabled).toBe(false);

      board.online = false;
      flushSync();

      expect(sendBtn.disabled).toBe(true);
      expect(attachBtn.disabled).toBe(true);
      expect(area.value).toBe('Draft message while offline');
      expect(target.textContent).toContain('Editing paused while offline');

      area.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
      expect(sendSpy).not.toHaveBeenCalled();
      expect(area.value).toBe('Draft message while offline');
    } finally {
      await unmount(app);
      target.remove();
    }
  });

  it('BulkBar disables bulk edit dropdowns and destructive buttons while offline', async () => {
    board.selected.add('I1');
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(BulkBar, { target });
    flushSync();

    try {
      const buttons = () => [...target.querySelectorAll<HTMLButtonElement>('.bb-group button.bb-btn')];
      expect(buttons().length).toBeGreaterThanOrEqual(8);
      expect(buttons().every((b) => !b.disabled)).toBe(true);

      board.online = false;
      flushSync();
      expect(buttons().every((b) => b.disabled)).toBe(true);
    } finally {
      await unmount(app);
      target.remove();
    }
  });
});
