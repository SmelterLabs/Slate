// @vitest-environment happy-dom
import { flushSync, mount, tick, unmount } from 'svelte';
import { describe, expect, it } from 'vitest';
import LiveActivity from './LiveActivity.svelte';

const sampleLines = [
  { at: '2026-10-29T12:00:01Z', text: 'terminal: uv run pytest -q tests/test_very_long_command_output_path.py' },
  { at: '2026-10-29T12:00:02Z', text: 'read_file: web/src/components/task/LiveActivity.svelte' },
];

describe('LiveActivity', () => {
  it('uses role=region with aria-label and omits conflicting role=log and aria-live=off', async () => {
    const target = document.createElement('div');
    const app = mount(LiveActivity, { target, props: { lines: sampleLines } });
    const region = target.querySelector<HTMLElement>('[data-live-activity]')!;
    expect(region.getAttribute('role')).toBe('region');
    expect(region.getAttribute('aria-label')).toBe('What the agent is doing now');
    expect(region.getAttribute('aria-live')).toBeNull();
    await unmount(app);
  });

  it('toggles line wrapping and expanded height with accessible button states', async () => {
    const target = document.createElement('div');
    const app = mount(LiveActivity, { target, props: { lines: sampleLines } });
    const region = target.querySelector<HTMLElement>('[data-live-activity]')!;
    const wrapBtn = target.querySelector<HTMLButtonElement>('[data-live-wrap]')!;
    const expandBtn = target.querySelector<HTMLButtonElement>('[data-live-expand]')!;

    expect(wrapBtn.getAttribute('aria-pressed')).toBe('false');
    expect(region.classList.contains('wrap')).toBe(false);
    wrapBtn.click();
    flushSync();
    expect(wrapBtn.getAttribute('aria-pressed')).toBe('true');
    expect(region.classList.contains('wrap')).toBe(true);

    expect(expandBtn.getAttribute('aria-expanded')).toBe('false');
    expect(expandBtn.getAttribute('aria-controls')).toBe(region.id);
    expect(region.classList.contains('expanded')).toBe(false);
    expandBtn.click();
    flushSync();
    expect(expandBtn.getAttribute('aria-expanded')).toBe('true');
    expect(region.classList.contains('expanded')).toBe(true);

    await unmount(app);
  });

  it('reveals Jump to latest when scrolled up and resumes follow on click', async () => {
    const target = document.createElement('div');
    document.body.appendChild(target);
    const app = mount(LiveActivity, { target, props: { lines: sampleLines } });
    await tick();
    const region = target.querySelector<HTMLElement>('[data-live-activity]')!;

    Object.defineProperty(region, 'scrollHeight', { value: 400, configurable: true });
    Object.defineProperty(region, 'clientHeight', { value: 104, configurable: true });
    Object.defineProperty(region, 'scrollTop', { value: 0, writable: true, configurable: true });

    expect(target.querySelector('[data-live-jump]')).toBeNull();

    region.dispatchEvent(new Event('scroll'));
    flushSync();

    const jumpBtn = target.querySelector<HTMLButtonElement>('[data-live-jump]');
    expect(jumpBtn).not.toBeNull();
    expect(jumpBtn?.textContent).toContain('Jump to latest');

    jumpBtn!.click();
    flushSync();
    expect(target.querySelector('[data-live-jump]')).toBeNull();

    await unmount(app);
    target.remove();
  });
});
