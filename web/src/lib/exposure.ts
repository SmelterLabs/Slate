/** Conservative exposure: a message must remain visible and unoccluded for 500ms in a focused tab.
 * Short messages require >= 99% intersection; messages taller than their scroll container mark read
 * only after their bottom edge enters the viewport and stays visible and unoccluded for 500ms.
 */

// IntersectionObserver does not report a scrim disappearing at unchanged geometry.
// Share one event-driven observer while messages are mounted, rather than one body
// observer per message or a permanent polling loop. Batch DOM churn once per frame.
const occlusionChecks = new Set<() => void>();
let occlusionObserver: MutationObserver | undefined;
let occlusionFrame: number | undefined;
function scheduleOcclusionCheck() {
  if (occlusionFrame !== undefined) return;
  occlusionFrame = requestAnimationFrame(() => {
    occlusionFrame = undefined;
    for (const check of occlusionChecks) check();
  });
}
function watchOcclusion(check: () => void) {
  occlusionChecks.add(check);
  if (!occlusionObserver) {
    occlusionObserver = new MutationObserver(scheduleOcclusionCheck);
    occlusionObserver.observe(document.body, {
      childList: true, subtree: true, attributes: true,
      attributeFilter: ['class', 'style', 'hidden', 'open'],
    });
    document.addEventListener('transitionend', scheduleOcclusionCheck, true);
    document.addEventListener('animationend', scheduleOcclusionCheck, true);
  }
  return () => {
    occlusionChecks.delete(check);
    if (occlusionChecks.size) return;
    occlusionObserver?.disconnect();
    occlusionObserver = undefined;
    if (occlusionFrame !== undefined) cancelAnimationFrame(occlusionFrame);
    occlusionFrame = undefined;
    document.removeEventListener('transitionend', scheduleOcclusionCheck, true);
    document.removeEventListener('animationend', scheduleOcclusionCheck, true);
  };
}

function findScrollContainer(node: HTMLElement): HTMLElement | null {
  if (typeof getComputedStyle !== 'function') return null;
  let el = node.parentElement;
  while (el) {
    const oy = getComputedStyle(el).overflowY;
    if (oy === 'auto' || oy === 'scroll' || oy === 'overlay') return el;
    el = el.parentElement;
  }
  return null;
}

export function exposure(node: HTMLElement, read: () => void) {
  let intersecting = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const scrollRoot = findScrollContainer(node);

  function containerBounds(): { top: number; bottom: number; height: number } {
    const vh = typeof window !== 'undefined' && typeof window.innerHeight === 'number' && window.innerHeight > 0
      ? window.innerHeight
      : 0;
    if (scrollRoot) {
      const cr = scrollRoot.getBoundingClientRect();
      const top = Math.max(0, cr.top);
      const bottom = vh > 0 ? Math.min(vh, cr.bottom) : cr.bottom;
      return { top, bottom, height: cr.height };
    }
    return { top: 0, bottom: vh, height: vh };
  }

  function eligible() {
    if (!node.isConnected || document.visibilityState !== 'visible' || !document.hasFocus()) return false;
    const r = node.getBoundingClientRect();
    if (!r.width || !r.height) return false;
    const bounds = containerBounds();
    const tall = bounds.height > 0 && r.height > bounds.height;
    if (tall) {
      // Tall message: require the bottom edge to be inside the visible scroll viewport
      // and unoccluded near the bottom edge.
      if (r.top >= bounds.bottom || r.bottom < bounds.top || r.bottom > bounds.bottom + 1) return false;
      const minY = Math.max(r.top + 1, bounds.top + 1);
      const maxY = Math.min(r.bottom - 1, bounds.bottom - 1);
      if (minY > maxY) return false;
      const sampleY = Math.max(minY, Math.min(maxY, r.bottom - 12));
      return node.contains(document.elementFromPoint(r.left + r.width / 2, sampleY));
    }
    if (!intersecting) return false;
    return [0.2, 0.8].every(y => node.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height * y)));
  }
  function check() {
    if (!eligible()) {
      clearTimeout(timer);
      timer = undefined;
    } else if (timer === undefined) {
      // Unrelated DOM changes must not continually restart an eligible dwell.
      timer = setTimeout(() => {
        timer = undefined;
        if (eligible()) read();
      }, 500);
    }
  }
  const observer = new IntersectionObserver(([entry]) => {
    intersecting = entry.intersectionRatio >= 0.99;
    check();
  }, { threshold: [0, 0.99, 1] });
  observer.observe(node);
  const unwatchOcclusion = watchOcclusion(check);
  const scrollTarget: EventTarget = scrollRoot ?? window;
  scrollTarget.addEventListener('scroll', check, { passive: true });
  window.addEventListener('resize', check);
  window.addEventListener('focus', check);
  window.addEventListener('blur', check);
  document.addEventListener('visibilitychange', check);
  return { destroy() {
    clearTimeout(timer); observer.disconnect(); unwatchOcclusion();
    scrollTarget.removeEventListener('scroll', check);
    window.removeEventListener('resize', check);
    window.removeEventListener('focus', check); window.removeEventListener('blur', check);
    document.removeEventListener('visibilitychange', check);
  } };
}
