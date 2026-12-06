// How the board looks: a theme (light, dark, or follow the system) and a style (Classic, or
// Quiet glass). Both belong to the account (prefs.theme and prefs.style on /me), so every device
// shows the same board. They are drawn on <html>: data-theme when a theme is picked, data-style
// for Quiet glass, and data-scheme, which is always the light or dark actually on screen (the
// Quiet glass palettes in themes/ key off it). localStorage only remembers the last values for
// the first paint, before /me answers. ClickUp is light, so a monitor across the room can match it.

export type Theme = 'auto' | 'light' | 'dark';
export type Style = 'classic' | 'glass';
const KEY = 'slate.theme';
const STYLE_KEY = 'slate.style';
const systemLight = () => matchMedia('(prefers-color-scheme: light)').matches;

export function asTheme(t: unknown): Theme {
  return t === 'light' || t === 'dark' ? t : 'auto';
}

export function asStyle(s: unknown): Style {
  return s === 'glass' ? 'glass' : 'classic';
}

/** Light or dark, as it is on screen: 'auto' follows the system. */
export function schemeOf(theme: Theme): 'light' | 'dark' {
  if (theme === 'auto') return systemLight() ? 'light' : 'dark';
  return theme;
}

function remember(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch {
    // private mode: the account still has it
  }
}

function cached(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null; // local storage is blocked: draw the defaults until /me answers
  }
}

let theme: Theme = 'auto';
let following = false;

/** Draw `theme` and remember it for the next first paint. */
export function applyTheme(next: Theme = asTheme(cached(KEY))) {
  const root = document.documentElement;
  theme = next;
  if (theme === 'auto') delete root.dataset.theme;
  else root.dataset.theme = theme;
  root.dataset.scheme = schemeOf(theme);
  remember(KEY, theme === 'auto' ? null : theme);
  if (!following) {
    // 'auto' changes with the system; keep data-scheme in step with what the CSS shows.
    following = true;
    matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
      document.documentElement.dataset.scheme = schemeOf(theme);
    });
  }
}

/** Draw `style` and remember it for the next first paint. */
export function applyStyle(style: Style = asStyle(cached(STYLE_KEY))) {
  const root = document.documentElement;
  if (style === 'classic') delete root.dataset.style;
  else root.dataset.style = style;
  remember(STYLE_KEY, style === 'classic' ? null : style);
}

/** Draw the account's theme and style. */
export function applyLook(prefs: { theme?: unknown; style?: unknown }) {
  applyTheme(asTheme(prefs.theme));
  applyStyle(asStyle(prefs.style));
}
