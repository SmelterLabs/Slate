// An endless animation runs for as long as its element is on screen, which can be all day. The
// browser moves, scales and fades a finished picture without the page's help; any other property
// (box-shadow, background-position, color...) makes it restyle and repaint on every frame.
import { readFileSync, readdirSync } from 'node:fs';
import { join } from 'node:path';
import { expect, it } from 'vitest';

const SRC = join(__dirname, '..');
const FREE = new Set(['opacity', 'transform', 'translate', 'scale', 'rotate', 'animation-timing-function']);

// The endless animations that do repaint, each with the reason it may.
const ALLOWED: Record<string, string> = {
  'components/AiToggle.svelte: ai-glow animates box-shadow':
    'runs only while an AI add waits for its answer, and scaling a pill cannot draw its even ring',
};

/** The animations `css` declares: keyframe name -> the properties it animates. */
function keyframes(css: string): Map<string, string[]> {
  const blocks = css.matchAll(/@keyframes\s+(?:-global-)?([\w-]+)\s*\{((?:[^{}]*\{[^{}]*\})*)\s*\}/g);
  return new Map(
    [...blocks].map(([, name, stops]) => [name, [...new Set([...stops.matchAll(/([\w-]+)\s*:[^;{}]*/g)].map((m) => m[1]))]]),
  );
}

/** What is wrong with the endless animations in `css`, whose keyframes are its own or `shared`. */
function painted(css: string, shared = new Map<string, string[]>()): string[] {
  const known = new Map([...shared, ...keyframes(css)]);
  return [...css.matchAll(/[\s;{](animation[\w-]*)\s*:([^;{}]*\binfinite\b[^;{}]*)/g)].flatMap(([, property, value]) => {
    if (property !== 'animation') return [`${property}: write an endless animation as one "animation" line`];
    // Commas inside cubic-bezier(...) do not separate animations.
    const endless = value.split(/,(?![^(]*\))/).filter((one) => /\binfinite\b/.test(one));
    return endless.flatMap((one) => {
      const name = one.trim().split(/\s+/).find((word) => known.has(word));
      if (!name) return [`no @keyframes found for "${one.trim()}"`];
      return known.get(name)!.filter((p) => !FREE.has(p)).map((p) => `${name} animates ${p}`);
    });
  });
}

it('finds an endless animation of a painted property, however it is written', () => {
  const ring = '@keyframes ring { 0%, 100% { opacity: 1; } 50% { box-shadow: 0 0 0 4px red; } }';
  const spin = '@keyframes spin { to { rotate: 360deg; } }';
  expect(painted(`${ring} .a { animation: ring 1s infinite; }`)).toEqual(['ring animates box-shadow']);
  expect(painted(`${ring}${spin} .a{animation:spin 1s cubic-bezier(0, 0, 1, 1) infinite,\n infinite 1s ring}`)).toEqual([
    'ring animates box-shadow',
  ]);
  expect(painted(`@media (width > 1px) { .a { animation: ring 1s infinite; } }`, keyframes(ring))).toHaveLength(1);
  expect(painted('.a { animation: gone 1s infinite; }')).toEqual(['no @keyframes found for "gone 1s infinite"']);
  expect(painted(`${ring} .a { animation-name: ring; animation-iteration-count: infinite; }`)).toHaveLength(1);
  // One that ends may repaint, and an endless one may move, scale and fade.
  expect(painted(`${ring}${spin} .a { animation: ring 1s 3, spin 1s linear infinite; }`)).toEqual([]);
});

it('no endless animation in the board repaints the page', () => {
  const files = (readdirSync(SRC, { recursive: true }) as string[]).filter((f) => /\.(css|svelte)$/.test(f));
  const sheets = files.map((file) => {
    const raw = readFileSync(join(SRC, file), 'utf8');
    const css = file.endsWith('.css') ? raw : (/<style[^>]*>([\s\S]*?)<\/style>/.exec(raw)?.[1] ?? '');
    return { file: file.replaceAll('\\', '/'), css: css.replace(/\/\*[\s\S]*?\*\//g, '') };
  });
  const shared = new Map(sheets.filter((s) => s.file.endsWith('.css')).flatMap((s) => [...keyframes(s.css)]));
  const found = sheets.flatMap(({ file, css }) => painted(css, shared).map((problem) => `${file}: ${problem}`));
  expect(found).toEqual(Object.keys(ALLOWED));
});
