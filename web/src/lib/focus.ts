// Keeps focus in a composer's text box when clicking or tapping a Send button that disables
// itself while sending or when the draft clears, so the next letters typed never fire board
// shortcuts. On touch devices (coarse pointer or touch tap), focus returns only if the text box
// was already focused before the tap, so a closed on-screen keyboard is never forced back open.

export function isTouchDevice(): boolean {
  return typeof window !== 'undefined' && !!window.matchMedia?.('(pointer: coarse)').matches;
}

export function keepComposerFocus(getInput: () => HTMLElement | null | undefined) {
  let shouldFocus = true;
  let armed = false;
  let lastTouch = false;
  let lastFocused = false;

  function onpointerdown(e: PointerEvent) {
    const input = getInput();
    lastTouch = e.pointerType === 'touch' || isTouchDevice();
    lastFocused = !!input && document.activeElement === input;
    shouldFocus = !lastTouch || lastFocused;
    armed = true;
  }

  function onmousedown(e: MouseEvent) {
    const input = getInput();
    const touch = armed ? lastTouch : isTouchDevice();
    const focused = armed ? lastFocused : !!input && document.activeElement === input;
    if (!armed) {
      shouldFocus = !touch || focused;
      armed = true;
    }
    if (!touch && focused) e.preventDefault();
  }

  function capture(): () => void {
    const input = getInput();
    const touch = isTouchDevice();
    const keep = armed ? shouldFocus : !touch || (!!input && document.activeElement === input);
    armed = false;
    shouldFocus = true;
    return () => {
      if (!keep) return;
      const el = getInput();
      if (!el || !el.isConnected) return;
      if ('disabled' in el && (el as HTMLTextAreaElement).disabled) return;
      el.focus({ preventScroll: true });
    };
  }

  return {
    button: { onpointerdown, onmousedown },
    capture,
  };
}
