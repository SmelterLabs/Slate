// Reactive media query for touch / no-hover devices (`hover: none`).
// Components that defer mounting menus until first hover use this to arm immediately on touch.
class PointerState {
  noHover = $state(false);
  private listening = false;
  private mq: MediaQueryList | null = null;
  private onChange = (e: MediaQueryListEvent) => {
    this.noHover = e.matches;
  };

  constructor() {
    this.sync();
  }

  /** Re-read `matchMedia('(hover: none)')` and attach the change listener (safe in SSR/tests). */
  sync() {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      this.noHover = false;
      return;
    }
    const mq = window.matchMedia('(hover: none)');
    this.noHover = mq.matches;
    if (this.mq === mq && this.listening) return;
    this.mq?.removeEventListener?.('change', this.onChange);
    this.mq = mq;
    this.listening = true;
    mq.addEventListener?.('change', this.onChange);
  }
}

export const pointer = new PointerState();
