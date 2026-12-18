// @vitest-environment happy-dom
import { mount, tick, unmount } from 'svelte';
import { expect, it, vi } from 'vitest';
import type { Section } from '../lib/types';
import AlsoShow from './AlsoShow.svelte';

const section: Section = {
  id: 'S2', name: 'Work', slug: 'work', audience: 'work', position: 0,
  created_at: '', archived_at: null, color: '#1684aa',
};

it('shows section toggles even when none are active and shows Mine / Everyone when a section is on', async () => {
  const target = document.createElement('div');
  const onchange = vi.fn();
  const options = [{ section, count: 3 }];
  const setting = { sections: [] as string[], everyone: false };
  const app = mount(AlsoShow, { target, props: { setting, options, onchange } });
  try {
    const toggle = target.querySelector('button')!;
    expect(toggle.textContent).toMatch(/Work\s+3/);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(target.textContent).not.toContain('Everyone');
    toggle.click();
    expect(onchange).toHaveBeenCalledWith({ sections: ['S2'], everyone: false });
  } finally {
    await unmount(app);
  }

  const enabled = mount(AlsoShow, { target, props: {
    setting: { sections: ['S2'], everyone: false }, options, onchange,
  } });
  try {
    await tick();
    const [toggle, mine, everyone] = target.querySelectorAll('button');
    expect(toggle.textContent).toMatch(/Work\s+3/);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(mine.textContent?.trim()).toBe('Mine');
    expect(mine.getAttribute('aria-pressed')).toBe('true');
    everyone.click();
    expect(onchange).toHaveBeenLastCalledWith({ sections: ['S2'], everyone: true });
    const hideAll = [...target.querySelectorAll('button')].find((b) => b.textContent?.trim() === 'Hide others')!;
    hideAll.click();
    expect(onchange).toHaveBeenLastCalledWith({ sections: [], everyone: false });
  } finally {
    await unmount(enabled);
  }
});

it('renders nothing without an eligible section', async () => {
  const target = document.createElement('div');
  const app = mount(AlsoShow, { target, props: {
    setting: { sections: [], everyone: false }, options: [], onchange: vi.fn(),
  } });
  expect(target.childElementCount).toBe(0);
  await unmount(app);
});

it('the page\'s own section is a pill that is on to start with and hides the list\'s own cards', async () => {
  const target = document.createElement('div');
  const onchange = vi.fn();
  const own = { section: { ...section, id: 'S1', name: 'Personal', color: '#7b68ee' }, list: 'Todo', count: 12 };
  const options = [{ section, count: 3 }];
  const off = mount(AlsoShow, { target, props: { setting: { sections: [], everyone: false }, options, own, onchange } });
  try {
    const [mine, work] = target.querySelectorAll('button');
    expect(mine.textContent).toMatch(/Personal · Todo\s+12/);
    expect(mine.getAttribute('aria-pressed')).toBe('true');
    // Nothing else is on, so hiding this list's cards would leave an empty board: it stays on.
    expect(mine.getAttribute('aria-disabled')).toBe('true');
    mine.click();
    expect(onchange).not.toHaveBeenCalled();
    expect(work.textContent).toMatch(/Work\s+3/);
  } finally {
    await unmount(off);
  }

  const on = mount(AlsoShow, { target, props: { setting: { sections: ['S2'], everyone: false }, options, own, onchange } });
  try {
    const [mine, work] = target.querySelectorAll('button');
    expect(mine.textContent).toMatch(/Personal · Todo\s+12/);
    expect(mine.getAttribute('aria-pressed')).toBe('true');
    expect(mine.getAttribute('aria-disabled')).toBeNull();
    expect(work.textContent).toMatch(/Work\s+3/);
    mine.click();
    expect(onchange).toHaveBeenLastCalledWith({ sections: ['S2'], everyone: false, hide_own: true });
  } finally {
    await unmount(on);
  }

  const hidden = mount(AlsoShow, { target, props: {
    setting: { sections: ['S2'], everyone: false, hide_own: true }, options, own, onchange,
  } });
  try {
    const [mine, work] = target.querySelectorAll('button');
    expect(mine.getAttribute('aria-pressed')).toBe('false');
    mine.click();
    expect(onchange).toHaveBeenLastCalledWith({ sections: ['S2'], everyone: false });
    // Turning the last other section off brings the list's own cards back.
    work.click();
    expect(onchange).toHaveBeenLastCalledWith({ sections: [], everyone: false });
  } finally {
    await unmount(hidden);
  }
});
