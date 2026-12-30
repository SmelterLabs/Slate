// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderMarkdown } from './markdown';

vi.mock('./clipboard', () => ({
  copyText: vi.fn(),
}));

import { copyText } from './clipboard';
import { codeCopy } from './codecopy';

const mockedCopy = vi.mocked(copyText);

function host(html: string): HTMLDivElement {
  const el = document.createElement('div');
  el.className = 'md';
  el.innerHTML = html;
  document.body.append(el);
  return el;
}

beforeEach(() => {
  document.body.innerHTML = '';
  mockedCopy.mockReset();
  mockedCopy.mockResolvedValue(true);
  vi.useFakeTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('codeCopy', () => {
  it('wraps each pre block with a top bar and copy button, showing language when present', () => {
    const md = 'Intro\n\n```\nplain line 1\nplain line 2\n```\n\n```ts\nconst x = 1;\n```';
    const el = host(renderMarkdown(md));
    const action = codeCopy(el, md);

    const blocks = el.querySelectorAll('.md-code');
    expect(blocks).toHaveLength(2);

    const [plain, typed] = Array.from(blocks);
    expect(plain.firstElementChild?.className).toBe('md-code-bar');
    expect(plain.lastElementChild?.tagName).toBe('PRE');
    expect(plain.querySelector('.md-code-lang')).toBeNull();

    const plainBtn = plain.querySelector<HTMLButtonElement>('button.md-code-copy');
    expect(plainBtn).not.toBeNull();
    expect(plainBtn?.type).toBe('button');
    expect(plainBtn?.getAttribute('aria-label')).toBe('Copy text block');
    expect(plainBtn?.textContent).toBe('Copy');
    expect(plainBtn?.querySelector('svg path')?.getAttribute('d')).toBe('M9 9h11v11H9zM5 15H4V4h11v1');

    expect(typed.querySelector('.md-code-lang')?.textContent).toBe('ts');
    expect(typed.querySelector<HTMLButtonElement>('button.md-code-copy')?.textContent).toBe('Copy');

    action.destroy();
  });

  it('is idempotent on repeat updates and wraps newly rendered pre blocks', () => {
    const first = renderMarkdown('```\none\n```');
    const el = host(first);
    const action = codeCopy(el, first);

    expect(el.querySelectorAll('.md-code')).toHaveLength(1);
    action.update(first);
    expect(el.querySelectorAll('.md-code')).toHaveLength(1);
    expect(el.querySelectorAll('.md-code-bar')).toHaveLength(1);

    const second = renderMarkdown('```bash\necho two\n```\n\n```\nthree\n```');
    el.innerHTML = second;
    action.update(second);

    expect(el.querySelectorAll('.md-code')).toHaveLength(2);
    expect(el.querySelectorAll('.md-code-bar')).toHaveLength(2);
    expect(el.querySelector('.md-code-lang')?.textContent).toBe('bash');

    action.destroy();
  });

  it('copies exact block text, shows Copied state with check icon, and resets after 1.8s', async () => {
    const md = '```\nfirst block\n```\n\n```json\n{"ok": true}\n```';
    const el = host(renderMarkdown(md));
    const action = codeCopy(el, md);

    const buttons = el.querySelectorAll<HTMLButtonElement>('button.md-code-copy');
    buttons[1].click();
    await Promise.resolve();

    expect(mockedCopy).toHaveBeenCalledTimes(1);
    expect(mockedCopy).toHaveBeenCalledWith('{"ok": true}');
    expect(buttons[1].dataset.copied).toBe('true');
    expect(buttons[1].getAttribute('aria-label')).toBe('Copied');
    expect(buttons[1].textContent).toBe('Copied');
    expect(buttons[1].querySelector('svg path')?.getAttribute('d')).toBe('M20 6 9 17l-5-5');
    // The other block's button stays unchanged.
    expect(buttons[0].textContent).toBe('Copy');
    expect(buttons[0].dataset.copied).toBeUndefined();

    vi.advanceTimersByTime(1799);
    expect(buttons[1].textContent).toBe('Copied');

    vi.advanceTimersByTime(1);
    expect(buttons[1].textContent).toBe('Copy');
    expect(buttons[1].dataset.copied).toBeUndefined();
    expect(buttons[1].getAttribute('aria-label')).toBe('Copy text block');
    expect(buttons[1].querySelector('svg path')?.getAttribute('d')).toBe('M9 9h11v11H9zM5 15H4V4h11v1');

    action.destroy();
  });

  it('falls back to pre.textContent when there is no code child', async () => {
    const el = host('<pre>raw pre text</pre>');
    const action = codeCopy(el);

    el.querySelector<HTMLButtonElement>('button.md-code-copy')!.click();
    await Promise.resolve();

    expect(mockedCopy).toHaveBeenCalledWith('raw pre text');
    action.destroy();
  });

  it('shows Failed briefly without throwing when copyText returns false', async () => {
    mockedCopy.mockResolvedValue(false);
    const el = host(renderMarkdown('```\nhello\n```'));
    const action = codeCopy(el);
    const btn = el.querySelector<HTMLButtonElement>('button.md-code-copy')!;

    btn.click();
    await Promise.resolve();

    expect(btn.textContent).toBe('Failed');
    expect(btn.dataset.copied).toBeUndefined();
    expect(btn.dataset.copyFailed).toBe('true');
    expect(btn.getAttribute('aria-label')).toBe('Copy failed');

    vi.advanceTimersByTime(1800);
    expect(btn.textContent).toBe('Copy');
    expect(btn.dataset.copyFailed).toBeUndefined();
    expect(btn.getAttribute('aria-label')).toBe('Copy text block');

    action.destroy();
  });

  it('stops click propagation so parent click handlers do not fire', async () => {
    const el = host(renderMarkdown('```\nsnippet\n```'));
    const parentClick = vi.fn();
    el.addEventListener('click', parentClick);
    const action = codeCopy(el);

    el.querySelector<HTMLButtonElement>('button.md-code-copy')!.click();
    await Promise.resolve();

    expect(parentClick).not.toHaveBeenCalled();
    expect(mockedCopy).toHaveBeenCalledWith('snippet');

    action.destroy();
  });

  it('cleans up listeners and pending reset timers on destroy', async () => {
    const el = host(renderMarkdown('```\ncleanup\n```'));
    const action = codeCopy(el);
    const btn = el.querySelector<HTMLButtonElement>('button.md-code-copy')!;

    btn.click();
    await Promise.resolve();
    expect(btn.textContent).toBe('Copied');

    action.destroy();

    // Timer was cleared, so advancing time does not mutate the button.
    vi.advanceTimersByTime(5000);
    expect(btn.textContent).toBe('Copied');

    // Listener was removed, so further clicks do not invoke copyText.
    mockedCopy.mockClear();
    btn.click();
    await Promise.resolve();
    expect(mockedCopy).not.toHaveBeenCalled();
  });
});
