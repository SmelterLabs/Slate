// Enhances rendered Markdown <pre> blocks with a slim top bar and a CSP-safe Copy button.
// Keeps renderMarkdown() outputting clean semantic <pre><code>...</code></pre> while giving
// comments, descriptions, chat messages and doc discussions a one-click copy control that never
// covers line 1 and stays pinned when wide blocks scroll horizontally.
//
// Important: attach `use:codeCopy={html}` only to an element whose SOLE child is `{@html ...}`.
// When `{@html}` has sibling template nodes, Svelte tracks its first/last inserted DOM nodes as
// siblings; reparenting a top-level `<pre>` into `.md-code` breaks that range removal on update.
import { copyText } from './clipboard';

const SVG_NS = 'http://www.w3.org/2000/svg';
// Same 24px-grid stroke paths as Icon.svelte (`copy` and `check`).
const COPY_PATH = 'M9 9h11v11H9zM5 15H4V4h11v1';
const CHECK_PATH = 'M20 6 9 17l-5-5';
const RESET_MS = 1800;

function makeIcon(doc: Document, d: string): { svg: SVGSVGElement; path: SVGPathElement } {
  const svg = doc.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', 'ic');
  svg.setAttribute('width', '13');
  svg.setAttribute('height', '13');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '1.8');
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');
  const path = doc.createElementNS(SVG_NS, 'path');
  path.setAttribute('d', d);
  svg.appendChild(path);
  return { svg, path };
}

function langOf(pre: HTMLElement): string {
  const code = pre.querySelector('code');
  if (!code) return '';
  for (const cls of Array.from(code.classList)) {
    if (cls.startsWith('lang-') && cls.length > 5) return cls.slice(5);
  }
  return '';
}

export function codeCopy(node: HTMLElement, _key?: unknown) {
  let destroyed = false;
  const timers = new Map<HTMLButtonElement, ReturnType<typeof setTimeout>>();
  const bindings = new Map<HTMLButtonElement, () => void>();

  function prune() {
    for (const [btn, timer] of timers) {
      if (!node.contains(btn)) {
        clearTimeout(timer);
        timers.delete(btn);
      }
    }
    for (const [btn, detach] of bindings) {
      if (!node.contains(btn)) {
        detach();
        bindings.delete(btn);
      }
    }
  }

  function enhance() {
    if (destroyed) return;
    prune();
    const doc = node.ownerDocument;
    for (const pre of Array.from(node.querySelectorAll<HTMLElement>('pre'))) {
      if (pre.parentElement?.classList.contains('md-code')) continue;

      const wrap = doc.createElement('div');
      wrap.className = 'md-code';

      const bar = doc.createElement('div');
      bar.className = 'md-code-bar';

      const lang = langOf(pre);
      if (lang) {
        const tag = doc.createElement('span');
        tag.className = 'md-code-lang';
        tag.textContent = lang;
        bar.appendChild(tag);
      }

      const btn = doc.createElement('button');
      btn.type = 'button';
      btn.className = 'md-code-copy';
      btn.setAttribute('aria-label', 'Copy text block');

      const { svg, path } = makeIcon(doc, COPY_PATH);
      const label = doc.createElement('span');
      label.textContent = 'Copy';
      btn.append(svg, label);

      const reset = () => {
        path.setAttribute('d', COPY_PATH);
        label.textContent = 'Copy';
        btn.removeAttribute('data-copied');
        btn.removeAttribute('data-copy-failed');
        btn.setAttribute('aria-label', 'Copy text block');
        timers.delete(btn);
      };

      const onClick = async (e: MouseEvent) => {
        e.stopPropagation();
        const text = pre.querySelector('code')?.textContent ?? pre.textContent ?? '';
        const ok = await copyText(text);
        if (destroyed || !btn.isConnected) return;
        const prev = timers.get(btn);
        if (prev !== undefined) clearTimeout(prev);
        if (ok) {
          path.setAttribute('d', CHECK_PATH);
          label.textContent = 'Copied';
          btn.dataset.copied = 'true';
          btn.removeAttribute('data-copy-failed');
          btn.setAttribute('aria-label', 'Copied');
        } else {
          path.setAttribute('d', COPY_PATH);
          label.textContent = 'Failed';
          btn.removeAttribute('data-copied');
          btn.dataset.copyFailed = 'true';
          btn.setAttribute('aria-label', 'Copy failed');
        }
        timers.set(btn, setTimeout(reset, RESET_MS));
      };

      // Prevent clicking non-button space on the bar from focusing an outer editable container.
      const onBarMouseDown = (e: MouseEvent) => {
        if (!(e.target as HTMLElement | null)?.closest('button')) e.preventDefault();
      };

      btn.addEventListener('click', onClick);
      bar.addEventListener('mousedown', onBarMouseDown);
      bindings.set(btn, () => {
        btn.removeEventListener('click', onClick);
        bar.removeEventListener('mousedown', onBarMouseDown);
      });

      bar.appendChild(btn);
      pre.parentNode?.insertBefore(wrap, pre);
      wrap.append(bar, pre);
    }
  }

  enhance();

  return {
    update(_next?: unknown) {
      enhance();
    },
    destroy() {
      destroyed = true;
      for (const timer of timers.values()) clearTimeout(timer);
      timers.clear();
      for (const detach of bindings.values()) detach();
      bindings.clear();
    },
  };
}
