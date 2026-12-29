/// <reference types="vitest/config" />
import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

const api = 'http://127.0.0.1:8000';

export default defineConfig({
  plugins: [svelte()],
  // Component unit tests mount Svelte in happy-dom: they need the browser build, not the
  // server one vitest resolves by default.
  resolve: process.env.VITEST ? { conditions: ['browser'] } : undefined,
  server: {
    proxy: {
      '/api': { target: api, changeOrigin: false },
      '/mcp': { target: api, changeOrigin: false },
    },
  },
  build: { outDir: 'dist', emptyOutDir: true },
  // The Office preview's worker loads mammoth or exceljs when it needs it; only ES workers can.
  worker: { format: 'es' },
  test: {
    include: ['src/**/*.test.ts'],
    environment: 'node',
    setupFiles: ['src/test-setup.ts'],
    // These end a test that hangs; they do not check speed (src/test-speed.ts does).
    testTimeout: 60_000,
    hookTimeout: 60_000,
    // The build the board ships: mammoth's Node build does not read an ArrayBuffer.
    alias: { mammoth: 'mammoth/mammoth.browser.js' },
  },
});
