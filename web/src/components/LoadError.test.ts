// @vitest-environment happy-dom
import { flushSync, mount, unmount, type ComponentProps } from 'svelte';
import { describe, expect, it, vi } from 'vitest';
import LoadError from './LoadError.svelte';

function render(props: ComponentProps<typeof LoadError>) {
  const target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(LoadError, { target, props });
  flushSync();
  return {
    target,
    cleanup: () => {
      unmount(app);
      target.remove();
    },
  };
}

describe('LoadError', () => {
  it('renders an alert with title, reason, and Try again button', () => {
    const onretry = vi.fn();
    const { target, cleanup } = render({
      title: 'Could not load this task',
      reason: 'The server did not answer in time.',
      onretry,
    });
    try {
      const alert = target.querySelector('[role="alert"]');
      expect(alert).not.toBeNull();
      expect(alert?.textContent).toContain('Could not load this task');
      expect(alert?.textContent).toContain('The server did not answer in time.');
      const buttons = [...target.querySelectorAll('button')];
      expect(buttons.map((b) => b.textContent?.trim())).toEqual(['Try again']);
      buttons[0].click();
      expect(onretry).toHaveBeenCalledTimes(1);
    } finally {
      cleanup();
    }
  });

  it('adds Reload Slate when offline and supports compact styling', () => {
    const { target, cleanup } = render({
      title: 'Could not load settings',
      reason: 'You appear to be offline.',
      offline: true,
      compact: true,
      onretry: vi.fn(),
    });
    try {
      const alert = target.querySelector('[role="alert"]');
      expect(alert?.classList.contains('compact')).toBe(true);
      const labels = [...target.querySelectorAll('button')].map((b) => b.textContent?.trim());
      expect(labels).toEqual(['Try again', 'Reload Slate']);
    } finally {
      cleanup();
    }
  });
});
