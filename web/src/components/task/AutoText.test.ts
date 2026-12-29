// @vitest-environment happy-dom
// The box that saves itself sends each text once: a second save of the same text would be the
// change Undo takes back, and undoing it changes nothing.
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { deferred } from '../../lib/board/testkit';
import AutoText from './AutoText.svelte';

const answers: ReturnType<typeof deferred<boolean>>[] = [];
const onsave = vi.fn((_text: string) => {
  const answer = deferred<boolean>();
  answers.push(answer);
  return answer.promise;
});
const sent = () => onsave.mock.calls.map(([text]) => text);
let app: ReturnType<typeof mount> | null;
let area: HTMLTextAreaElement;

const type = (text: string) => {
  area.value = text;
  area.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
};
const leave = () => {
  area.dispatchEvent(new FocusEvent('blur'));
  flushSync();
};
const close = () => {
  if (app) void unmount(app);
  app = null;
};

beforeEach(() => {
  vi.useFakeTimers();
  answers.length = 0;
  onsave.mockClear();
  document.body.innerHTML = '';
  app = mount(AutoText, { target: document.body, props: { value: '', label: 'Description', onsave } });
  flushSync();
  area = document.querySelector('textarea')!;
});
afterEach(() => {
  close();
  vi.useRealTimers();
});

describe('AutoText', () => {
  it('closing while the text is being saved does not send it again', () => {
    type('Two coats');
    leave();
    close();
    expect(sent()).toEqual(['Two coats']);
  });

  it('leaving the box while its text is being saved does not send it again', async () => {
    type('Two coats');
    await vi.advanceTimersByTimeAsync(1200);
    leave();
    expect(sent()).toEqual(['Two coats']);
  });

  it('closing sends what was typed since the save under way began', async () => {
    type('Two coats');
    await vi.advanceTimersByTimeAsync(1200);
    type('Two coats, both sides');
    close();
    expect(sent()).toEqual(['Two coats', 'Two coats, both sides']);
  });

  it('a save that failed is sent again on closing', async () => {
    type('Two coats');
    leave();
    answers[0].resolve(false);
    await vi.advanceTimersByTimeAsync(0);
    close();
    expect(sent()).toEqual(['Two coats', 'Two coats']);
  });
});
