// Shared helpers for the browser tests: call the API, sign in, open More in the left menu,
// take optional screenshots. Every spec imports these instead of carrying its own copy.
import { expect, test, type Locator, type Page } from '@playwright/test';
import { mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { BASE_URL, calendarNow, seed } from './seed';

export { BASE_URL, seed, SEED_FILE, type Seed } from './seed';

// Calendar specs share the seed's date without freezing timers or elapsed-time specs.
export const calendarTest = test.extend({
  page: async ({ page }, use) => {
    await page.clock.setFixedTime(calendarNow());
    await use(page);
  },
});

/**
 * Call the Slate API as `token` (Alex by default) and return the JSON body (`undefined` for
 * 204 No Content). A response that is not 2xx fails the test with its status and body.
 */
export async function api<T = any>(method: string, path: string, body?: unknown, token = seed().alex): Promise<T> {
  const res = await fetch(`${BASE_URL}/api/v1${path}`, {
    method,
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  expect(res.ok, `${method} ${path} -> ${res.status} ${res.ok ? '' : await res.text()}`).toBe(true);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** POST raw bytes (a file, an image) to `path` as `contentType` and return the JSON reply. */
export async function upload<T = any>(
  path: string,
  body: BodyInit,
  contentType: string,
  token = seed().alex,
): Promise<T> {
  const res = await fetch(`${BASE_URL}/api/v1${path}`, {
    method: 'POST',
    headers: { 'Content-Type': contentType, Authorization: `Bearer ${token}` },
    body,
  });
  expect(res.ok, `POST ${path} -> ${res.status} ${res.ok ? '' : await res.text()}`).toBe(true);
  return (await res.json()) as T;
}

/** Upload a new revision of the file document `docId`. */
export function addRevision(
  docId: string,
  filename: string,
  body: BodyInit,
  { note = '', type = 'text/plain', token = seed().alex }: { note?: string; type?: string; token?: string } = {},
): Promise<{ revision_no: number }> {
  const query = new URLSearchParams(note ? { filename, note } : { filename });
  return upload(`/docs/${docId}/revisions?${query}`, body, type, token);
}

const exchangedCookies = new Map<string, string>();

async function exchangeCookie(token: string): Promise<string | null> {
  const cached = exchangedCookies.get(token);
  if (cached) {
    const check = await fetch(`${BASE_URL}/api/v1/me`, {
      headers: { Cookie: `slate_session=${cached}` },
    });
    if (check.ok) return cached;
    exchangedCookies.delete(token);
  }
  const res = await fetch(`${BASE_URL}/api/v1/session/exchange`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Slate-Client': 'browser' },
    body: JSON.stringify({ token }),
  });
  if (!res.ok) return null;
  const setCookie = res.headers.get('set-cookie') ?? '';
  const match = /slate_session=([^;]+)/.exec(setCookie);
  if (!match) return null;
  exchangedCookies.set(token, match[1]);
  return match[1];
}

/** Sign `page` in as `token` (Alex by default) by exchanging once per token for an HttpOnly
 * `slate_session` cookie and storing the `@browser-session` marker before the next `goto`.
 * Invalid tokens fall back to writing the raw string so negative sign-in tests keep working. */
export async function signIn(page: Page, token = seed().alex): Promise<void> {
  const cookieVal = await exchangeCookie(token);
  if (cookieVal) {
    const { hostname } = new URL(BASE_URL);
    await page.context().addCookies([
      {
        name: 'slate_session',
        value: cookieVal,
        domain: hostname,
        path: '/api/v1',
        httpOnly: true,
        sameSite: 'Strict',
      },
    ]);
    await page.addInitScript(() => localStorage.setItem('slate.token', '@browser-session'));
    return;
  }
  await page.addInitScript((t) => localStorage.setItem('slate.token', t), token);
}

/** Open the sign-in screen's API-token form (folded by default); returns its field and button. */
export async function tokenForm(page: Page): Promise<{ field: Locator; submit: Locator }> {
  const fold = page.locator('details.token-guest-help');
  await expect(fold).toBeVisible();
  if ((await fold.getAttribute('open')) === null) await fold.locator('summary').click();
  return {
    field: page.getByLabel('API token or invitation link', { exact: true }),
    submit: page.getByRole('button', { name: 'Sign in with token', exact: true }),
  };
}

/**
 * Sign in and open `path`. With `ready`, also wait until the left menu shows Everything, the
 * sign that the board has loaded the workspace. With `live`, wait for the live stream too.
 */
export async function signedIn(
  page: Page,
  path = '/',
  { token = seed().alex, ready = false, live = false }: { token?: string; ready?: boolean; live?: boolean } = {},
): Promise<void> {
  await signIn(page, token);
  await page.goto(path);
  if (ready) await expect(page.getByRole('link', { name: /^Everything/ }).first()).toBeVisible();
  if (live) await streamLive(page);
}

/**
 * Wait until the board's live stream is open, so a change made through the API from now on
 * reaches this page (the server has subscribed it before the stream reports open).
 */
export async function streamLive(page: Page): Promise<void> {
  await expect(page.locator('.conn-live').first()).toBeVisible();
}

/**
 * Scroll through the board, list or table until it has built `target`, a card or row that may be
 * far down a column other specs have filled: only the cards near the screen are built, and a long
 * column holds the rest behind "Show more".
 */
export async function scrollToCard(page: Page, target: Locator): Promise<void> {
  const unbuilt = page.locator('main [data-rest]').first();
  const more = page.getByRole('button', { name: /^Show \d+ more of/ }).first();
  await expect(async () => {
    if (!(await target.count())) {
      if (await unbuilt.count()) await unbuilt.evaluate((el) => el.scrollIntoView(), undefined, { timeout: 250 });
      else if (await more.count()) await more.click({ timeout: 1000 });
    }
    await expect(target).toBeAttached({ timeout: 250 });
  }).toPass();
  await target.scrollIntoViewIfNeeded();
}

/**
 * Watch `within` from now on, and return a wait for it to show `text`, or for `selector` to match in
 * it. For what goes away by itself ("Saved", "Copied", a highlight): the page notes it as it
 * appears, so it counts however late the test looks.
 */
export async function watchFor(within: Locator, look: { text: string } | { selector: string }): Promise<() => Promise<void>> {
  const watch = await within.evaluateHandle((el, look) => {
    const shown = new Promise<void>((done) => {
      const check = () => {
        if ('text' in look ? el.textContent?.includes(look.text) : el.querySelector(look.selector)) done();
      };
      new MutationObserver(check).observe(el, { subtree: true, childList: true, characterData: true, attributeFilter: ['class'] });
      check();
    });
    return { shown };
  }, look);
  return () => watch.evaluate((w) => w.shown);
}

/**
 * Count the requests the page sends from now on with `method` to a path ending in `suffix`
 * (matched decoded, so `/channels/section:abc/read` works). A request is counted as the page
 * sends it, so a check made after the page has handled an input sees what that input sent;
 * a test proves something was NOT sent by waiting for its trigger to finish, then reading 0.
 */
export function countRequests(page: Page, method: string, suffix: string): () => number {
  let n = 0;
  page.on('request', (r) => {
    if (r.method() === method && decodeURIComponent(new URL(r.url()).pathname).endsWith(suffix)) n++;
  });
  return () => n;
}

/**
 * Open the More group of the left menu (in `scope`, the page by default) if it is closed. The
 * board remembers More per account, so a blind click could close it instead.
 */
export async function openMore(scope: Page | Locator, { tap = false } = {}): Promise<void> {
  const more = scope.locator('button[aria-controls="nav-more"]').first();
  await expect(more).toBeVisible();
  if ((await more.getAttribute('aria-expanded')) !== 'true') {
    if (tap) await more.tap();
    else await more.click();
  }
  await expect(more).toHaveAttribute('aria-expanded', 'true');
}

export interface ShotOptions {
  /** Colour scheme for this capture; the page goes back to the default afterwards. */
  scheme?: 'dark' | 'light';
  fullPage?: boolean;
  clip?: { x: number; y: number; width: number; height: number };
  /** Capture only the element this CSS selector finds instead of the page. */
  selector?: string;
}

const DOCS_IMG = join(dirname(fileURLToPath(import.meta.url)), '..', '..', 'docs', 'img');

/**
 * Where a spec's screenshots go, or null when they are off (the default). `SLATE_SCREENSHOTS=1`
 * writes the documentation images into docs/img/; a spec's own variable names a folder.
 */
export function shotsDir(variable = 'SLATE_SCREENSHOTS'): string | null {
  const value = process.env[variable];
  if (!value) return null;
  const dir = variable === 'SLATE_SCREENSHOTS' ? DOCS_IMG : value;
  mkdirSync(dir, { recursive: true });
  return dir;
}

/**
 * A `shot(page, name)` that saves `<name>.png` into `shotsDir(variable)`, or does nothing when
 * screenshots are off. `defaults` apply to every capture. Animations are finished first, so a
 * capture needs no pause for a transition to settle.
 */
export function screenshots(variable = 'SLATE_SCREENSHOTS', defaults: ShotOptions = {}) {
  const dir = shotsDir(variable);
  return async (page: Page, name: string, options: ShotOptions = {}): Promise<void> => {
    if (!dir) return;
    const { scheme, fullPage, clip, selector } = { ...defaults, ...options };
    if (scheme) await page.emulateMedia({ colorScheme: scheme });
    const path = join(dir, `${name}.png`);
    if (selector) await page.locator(selector).screenshot({ path, animations: 'disabled' });
    else await page.screenshot({ path, fullPage, clip, animations: 'disabled' });
    if (scheme) await page.emulateMedia({ colorScheme: null });
  };
}
