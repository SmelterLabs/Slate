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

const THEME_COLORS: Record<Style, Record<'dark' | 'light', string>> = {
  classic: { dark: '#1c1d22', light: '#f8f9fb' },
  glass: { dark: '#15141d', light: '#e9ebf3' },
};

let theme: Theme = 'auto';
let currentStyle: Style = 'classic';
let following = false;

/** Keep the PWA / browser chrome theme-color meta tag aligned with the active style and scheme. */
function syncThemeColor() {
  if (typeof document.querySelectorAll !== 'function' || !document.head) return;
  const color = THEME_COLORS[currentStyle][schemeOf(theme)];
  const metas = [...document.querySelectorAll<HTMLMetaElement>('meta[name="theme-color"]')];
  let meta = metas[0];
  if (!meta) {
    meta = document.createElement('meta');
    meta.name = 'theme-color';
    document.head.appendChild(meta);
  }
  meta.removeAttribute('media');
  meta.content = color;
  for (let i = 1; i < metas.length; i++) metas[i].remove();
}

/** Draw `theme` and remember it for the next first paint. */
export function applyTheme(next: Theme = asTheme(cached(KEY))) {
  const root = document.documentElement;
  theme = next;
  if (theme === 'auto') delete root.dataset.theme;
  else root.dataset.theme = theme;
  root.dataset.scheme = schemeOf(theme);
  remember(KEY, theme === 'auto' ? null : theme);
  syncThemeColor();
  if (!following) {
    // 'auto' changes with the system; keep data-scheme and theme-color in step with what the CSS shows.
    following = true;
    matchMedia('(prefers-color-scheme: light)').addEventListener('change', () => {
      document.documentElement.dataset.scheme = schemeOf(theme);
      syncThemeColor();
    });
  }
}

/** Draw `style` and remember it for the next first paint. */
export function applyStyle(style: Style = asStyle(cached(STYLE_KEY))) {
  const root = document.documentElement;
  currentStyle = style;
  if (style === 'classic') delete root.dataset.style;
  else root.dataset.style = style;
  remember(STYLE_KEY, style === 'classic' ? null : style);
  syncThemeColor();
}

/** Draw the account's theme and style. */
export function applyLook(prefs: { theme?: unknown; style?: unknown }) {
  applyTheme(asTheme(prefs.theme));
  applyStyle(asStyle(prefs.style));
}
