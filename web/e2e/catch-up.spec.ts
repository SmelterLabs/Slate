// A board that was away ends up like one that never left (docs/live-stream.md "Catching a board
// up"): over a link that drops every few seconds, for the owner and for a guest. The board
// reaches the server through a small relay here, so a drop cuts real connections half way.
import { expect, test, type Page } from '@playwright/test';
import net from 'node:net';
import { BASE_URL, api, seed, signIn } from './support';

/** A relay to the server that can be cut, and slowed to so many bytes a second. */
async function relay() {
  const target = Number(new URL(BASE_URL).port);
  const open = new Set<net.Socket>();
  let up = true;
  let speed = Infinity;
  let freeAt = 0; // one link: every connection shares its speed
  const server = net.createServer((browser) => {
    if (!up) return void browser.destroy();
    const slate = net.connect(target, '127.0.0.1');
    open.add(browser);
    browser.pipe(slate);
    slate.on('data', (data) => {
      freeAt = Math.max(freeAt, Date.now()) + (data.length / speed) * 1000;
      slate.pause();
      setTimeout(() => {
        browser.write(data);
        slate.resume();
      }, Math.max(0, freeAt - Date.now()));
    });
    slate.on('end', () => browser.end());
    for (const socket of [browser, slate]) socket.on('error', () => browser.destroy());
    browser.on('close', () => {
      open.delete(browser);
      slate.destroy();
    });
  });
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
  const cut = () => {
    freeAt = 0;
    for (const socket of open) socket.destroy();
  };
  return {
    url: `http://127.0.0.1:${(server.address() as net.AddressInfo).port}`,
    cut,
    down: () => ((up = false), cut()),
    up: (bytesPerSecond: number) => ((up = true), (speed = bytesPerSecond)),
    close: () => (cut(), server.close()),
  };
}

/** Tall enough for every card here: a board builds only those near the screen. */
const TALL = { viewport: { width: 1280, height: 2400 } };

/** Every card on the page: its id, its column and its words. */
const cards = (page: Page) =>
  page.locator('.card').evaluateAll((all) =>
    all
      .map((e) => [(e as HTMLElement).dataset.item, e.closest<HTMLElement>('.column')?.dataset.status, (e as HTMLElement).innerText].join(' | '))
      .sort(),
  );

async function guest(sectionId: string): Promise<string> {
  const handle = `guest-${Date.now()}`;
  const { id } = await api<{ id: string }>('POST', '/accounts', { handle, display_name: 'Guest', kind: 'person', role: 'guest' });
  await api('PUT', '/shares', { account_id: id, scope_kind: 'section', scope_id: sectionId, level: 'edit' });
  return (await api<{ token: string }>('POST', `/accounts/${id}/tokens`, { scopes: ['write'] })).token;
}

for (const who of ['owner', 'guest'] as const) {
  test(`${who}: a board that slept catches up over a link that drops every two seconds`, async ({ browser }) => {
    test.slow();
    const run = `${who}-${Date.now()}`;
    const section = await api('POST', '/sections', { name: `Trip ${run}`, audience: 'work' });
    const list = await api('POST', '/lists', { section_id: section.id, name: `Plans ${run}` });
    const elsewhere = await api('POST', '/lists', { section_id: seed().sectionId, name: `Away ${run}` });
    const card = async (title: string, more = {}) =>
      (await api<{ id: string }>('POST', '/items', { list_id: list.id, title, ...more })).id;
    const ids: string[] = [];
    for (let n = 0; n < 12; n++) ids.push(await card(`Card ${n}`, { tags: [`before-${run}`] }));
    const kid = (await api<{ id: string }>('POST', '/items', { parent_id: ids[0], title: 'Kid' })).id;
    const token = who === 'owner' ? seed().alex : await guest(section.id);

    const link = await relay();
    const [stayed, away] = [await browser.newPage(TALL), await browser.newPage(TALL)];
    let drops: ReturnType<typeof setInterval> | undefined;
    try {
      for (const [page, base] of [[stayed, BASE_URL], [away, link.url]] as const) {
        await signIn(page, token);
        await page.goto(`${base}/#/list/${list.id}`);
        await expect(page.locator('.card')).toHaveCount(ids.length);
        await expect(page.locator('.conn-live').first()).toBeVisible();
      }

      link.down();
      const [open, done] = [list.statuses[0], list.statuses.find((s: { kind: string }) => s.kind === 'done')];
      for (let n = 0; n < 12; n++) {
        for (const priority of ['low', 'high']) await api('PATCH', `/items/${ids[n]}`, { priority });
        await api('POST', `/items/${ids[n]}/comments`, { body_md: `Note ${n}. ${'More to say. '.repeat(40)}` });
      }
      await api('PATCH', `/items/${ids[1]}`, { title: 'Renamed while away' });
      await api('POST', `/items/${ids[2]}/archive`);
      await api('POST', `/items/${ids[3]}/trash`);
      await api('DELETE', `/items/${ids[4]}`);
      await api('POST', '/items/bulk', { ids: [ids[5]], changes: { list_id: elsewhere.id } });
      await api('POST', `/items/${ids[6]}/links`, { kind: 'blocks', item_id: ids[7] });
      await api('PATCH', `/items/${ids[8]}`, { status: done.id });
      await api('PATCH', `/items/${ids[8]}`, { status: open.id });
      await api('DELETE', `/items/${kid}`);
      // Tags belong to the workspace, so a guest hears of a new name only with the card.
      if (who === 'owner') await api('PATCH', `/tags/before-${run}`, { name: `after-${run}` });
      await card('Filed while away');

      let asked = 0;
      away.on('request', (r) => {
        if (!/\/items\?ids=|\/items\/\w+$/.test(r.url())) return;
        if (++asked <= 2) setTimeout(link.cut, 30); // the answer is cut off on its way
      });
      link.up(40_000);
      drops = setInterval(link.cut, 2000);
      await expect(away.locator('.card', { hasText: 'Filed while away' })).toBeVisible({ timeout: 60_000 });
      const fresh = await browser.newPage(TALL);
      await signIn(fresh, token);
      await fresh.goto(`${BASE_URL}/#/list/${list.id}`);
      await expect(fresh.locator('.card')).toHaveCount(9);
      const right = await cards(fresh);
      await expect.poll(() => cards(away), { timeout: 60_000 }).toEqual(right);
      await expect.poll(() => cards(stayed)).toEqual(right);
      // About 50 changes to 14 cards: they come together, and again after a drop, not one by one.
      expect(asked).toBeLessThan(10);
    } finally {
      clearInterval(drops);
      await Promise.all([stayed.close(), away.close()]);
      link.close();
      // Every spec shares one workspace: these cards would fill the columns of Everything.
      await api('PATCH', `/sections/${section.id}`, { archived: true });
      await api('PATCH', `/lists/${elsewhere.id}`, { archived: true });
    }
  });
}
