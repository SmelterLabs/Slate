import { mount } from 'svelte';
import './app.css';
import './board.css';
import './subtasks.css';
import './design.css';
import './work.css';
import App from './App.svelte';
import { applyStyle, applyTheme } from './lib/theme';
import { installTouchDrag } from './lib/touchdrag';
import { installKeyboardInset } from './lib/viewport';

applyTheme();
const glass = applyStyle();
installTouchDrag();
installKeyboardInset();

const boot = () => mount(App, { target: document.getElementById('app')! });
if (glass) void glass.finally(boot);
else boot();

// Installable app: the service worker caches the shell only (public/sw.js). Not in dev, where
// Vite serves unhashed modules that a cache would only get in the way of.
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => { /* the board still loads without the installable shell cache */ });
  });
}
