// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { expect, it } from 'vitest';
import type { ChatMessage } from '../lib/chat';
import MakeTask from './chat/MakeTask.svelte';

const message = (extra: Partial<ChatMessage>): ChatMessage =>
  ({ id: 'M1', channel: 'general', body_md: 'Check the totals\nand more', ...extra }) as ChatMessage;

it("offers a message's first line as the title, and says what guests get of a hidden one", async () => {
  for (const [m, title, warned] of [
    [message({}), 'Check the totals', false],
    [message({ members_only: true }), 'Check the totals', true],
  ] as const) {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(MakeTask, { target, props: { m, onclose: () => {} } });
    try {
      flushSync();
      expect(target.querySelector<HTMLInputElement>('input[aria-label="Task title"]')!.value).toBe(title);
      expect(target.textContent!.includes('Guests cannot see this message')).toBe(warned);
    } finally {
      await unmount(app);
      target.remove();
    }
  }
});
