// The full-screen file viewer shows a whole picture or video whatever its shape: an upright
// video or a very tall image is scaled to the window, never cut off by it.
import { expect, test } from '@playwright/test';
import { api, seed, signIn, upload } from './support';

const FILES = [
  {
    // A 48x64 clip.
    name: 'upright.webm',
    type: 'video/webm',
    tag: 'video',
    data: 'GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAIHEU2bdLpNu4tTq4QVSalmU6yBoU27i1OrhBZUrmtTrIHYTbuMU6uEElTDZ1OsggElTbuMU6uEHFO7a1OsggHx7AEAAAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsirXsYMPQkBNgI1MYXZmNjIuMTIuMTAxV0GNTGF2ZjYyLjEyLjEwMUSJiEBpAAAAAAAAFlSua8iuAQAAAAAAAD/XgQFzxYj23/g7FlfRG5yBACK1nIN1bmSIgQCGhVZfVlA4g4EBI+ODhAvrwgDgkLCBMLqBQJqBAlWwhFW5gQESVMNn/HNzoGPAgGfImkWjh0VOQ09ERVJEh41MYXZmNjIuMTIuMTAxc3PWY8CLY8WI9t/4OxZX0RtnyKFFo4dFTkNPREVSRIeUTGF2YzYyLjI4LjEwMSBsaWJ2cHhnyKFFo4hEVVJBVElPTkSHkzAwOjAwOjAwLjIwMDAwMDAwMAAfQ7Z1xueBAKPBgQAAgFADAJ0BKjAAQAAARwiFhYiFhIgCAgJ1qgP4AgcI1WeZjzfSAP7/TRL//FhX8WFfxYV/8WFf/PzO7cX85gAcU7trkbuPs4EAt4r3gQHxggGm8IED',
  },
  {
    // 400x3000, plain white.
    name: 'tall.png',
    type: 'image/png',
    tag: 'img',
    data: 'iVBORw0KGgoAAAANSUhEUgAAAZAAAAu4AQAAAADnS9N0AAAB10lEQVR42u3LMQ0AAAwDoPo33WrYu8BPehZFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFURRFUZSPZTGUyDr4kpxQAAAAAElFTkSuQmCC',
  },
];

test('an upright video and a tall image fit the viewer, on a desktop and a phone', async ({ page }) => {
  const item = await api<{ id: string }>('POST', '/items', { list_id: seed().listId, title: 'Tall files' });
  for (const f of FILES) {
    await upload(`/items/${item.id}/attachments?filename=${f.name}`, Buffer.from(f.data, 'base64'), f.type);
  }
  await signIn(page);
  await page.goto(`/#/list/${seed().listId}?task=${item.id}`);

  for (const size of [
    { width: 1280, height: 720 },
    { width: 390, height: 844 },
  ]) {
    await page.setViewportSize(size);
    for (const f of FILES) {
      await page.getByRole('button', { name: `Open ${f.name}` }).click();
      const viewer = page.getByRole('dialog', { name: `Viewing ${f.name}` });
      const media = viewer.locator(`.stage ${f.tag}`);
      // Its own size is known once it has loaded; only then is its place on the screen final.
      await expect
        .poll(() => media.evaluate((el: any) => el.videoHeight || el.naturalHeight || 0))
        .toBeGreaterThan(0);
      const box = (await media.boundingBox())!;
      const header = (await viewer.locator('header').boundingBox())!;
      const where = `${f.name} at ${size.width}x${size.height}`;
      expect(box.height, where).toBeGreaterThan(100);
      expect(box.y, where).toBeGreaterThanOrEqual(header.y + header.height - 1);
      expect(box.y + box.height, where).toBeLessThanOrEqual(size.height);
      expect(box.x, where).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width, where).toBeLessThanOrEqual(size.width);
      await page.keyboard.press('Escape');
      await expect(viewer).toBeHidden();
    }
  }
});
