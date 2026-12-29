// A dot that pulses, however small, makes the browser draw the page at the screen's full rate for as
// long as it is on screen, which can be days. While nobody is at the board the dots hold still where
// they are: `data-still` on <html>, and one rule in design.css that names them. Nobody is there when
// the window is not in front, or after a minute without input; the next input sets them going again.
const AWAY_MS = 60_000;

/** Returns what takes it away again. */
export function installStillness(): () => void {
  const root = document.documentElement;
  let last = 0;
  // Running while someone is at the board; none while the dots hold still.
  let timer: ReturnType<typeof setTimeout> | undefined;

  function rest() {
    clearTimeout(timer);
    timer = undefined;
    root.dataset.still = '';
  }
  function watch() {
    const left = last + AWAY_MS - performance.now();
    if (left > 0) timer = setTimeout(watch, left);
    else rest();
  }
  // Runs on every pointer move, so it only notes the time: the timer reads it when it ends.
  function here() {
    last = performance.now();
    if (timer !== undefined) return;
    delete root.dataset.still;
    watch();
  }
  // The window also loses the focus to a frame on the page (a PDF); the board is still in front then.
  function away() {
    if (!document.hasFocus()) rest();
  }

  const controller = new AbortController();
  const { signal } = controller;
  for (const input of ['pointermove', 'pointerdown', 'keydown', 'wheel'])
    window.addEventListener(input, here, { capture: true, passive: true, signal });
  window.addEventListener('focus', here, { signal });
  window.addEventListener('blur', away, { signal });
  here();
  away();
  return () => {
    controller.abort();
    clearTimeout(timer);
    delete root.dataset.still;
  };
}
