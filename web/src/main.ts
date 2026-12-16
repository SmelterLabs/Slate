import { mount } from 'svelte';
import './design.css';
import './app.css';
import './board.css';
import './subtasks.css';
import './work.css';
import './docs.css';
import './chat.css';
import './members.css';
// Bundled Inter ('Inter Variable', used by both Classic and Quiet glass) and Quiet glass sheets under <html data-style="glass">.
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
