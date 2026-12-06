import { mount } from 'svelte';
import './app.css';
import './board.css';
import './subtasks.css';
import './design.css';
import './work.css';
import './docs.css';
import './chat.css';
import './members.css';
// Quiet glass: its bundled Inter (the family 'Inter Variable', which Classic never names), one shape sheet and a palette per scheme, drawn only under <html data-style="glass">.
import '@fontsource-variable/inter';
import './themes/glass.css';
import './themes/glass-dark.css';
import './themes/glass-light.css';
import App from './App.svelte';
import { applyStyle, applyTheme } from './lib/theme';
import { installTouchDrag } from './lib/touchdrag';
import { installKeyboardInset } from './lib/viewport';

applyTheme();
applyStyle();
installTouchDrag();
installKeyboardInset();

const app = mount(App, { target: document.getElementById('app')! });

// Installable app: the service worker caches the shell only (public/sw.js). Not in dev, where
// Vite serves unhashed modules that a cache would only get in the way of.
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* the board still loads without the installable shell cache */ });
  });
}

export default app;
