import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { Paced } from './paced';

beforeEach(() => void vi.useFakeTimers());
afterEach(() => void vi.useRealTimers());

it('one ask is one read, soon; a burst shares it', async () => {
  const read = vi.fn(async () => {});
  const paced = new Paced(read, 300);
  for (let i = 0; i < 50; i++) paced.ask();
  await vi.advanceTimersByTimeAsync(299);
  expect(read).toHaveBeenCalledTimes(0);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(60_000);
  expect(read).toHaveBeenCalledTimes(1);
});

it('asks that never stop are answered about once a second, not put off and not each', async () => {
  const read = vi.fn(async () => {});
  const paced = new Paced(read, 300);
  for (let ms = 0; ms < 10_000; ms += 50) {
    paced.ask();
    await vi.advanceTimersByTimeAsync(50);
  }
  expect(read).toHaveBeenCalledTimes(10);
});

it('one read at a time: what is asked for meanwhile is one more read after it', async () => {
  let answer!: () => void;
  const read = vi.fn(() => new Promise<void>((done) => (answer = done)));
  const paced = new Paced(read, 300);
  paced.ask();
  await vi.advanceTimersByTimeAsync(300);
  for (let i = 0; i < 100; i++) {
    paced.ask();
    await vi.advanceTimersByTimeAsync(50);
  }
  expect(read).toHaveBeenCalledTimes(1);
  answer();
  await vi.advanceTimersByTimeAsync(300);
  expect(read).toHaveBeenCalledTimes(2);
  answer();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(read).toHaveBeenCalledTimes(2);
});

it('a read that is never answered holds up the next for 20 s, and its late end changes nothing', async () => {
  const answers: (() => void)[] = [];
  const read = vi.fn(() => new Promise<void>((done) => answers.push(done)));
  const paced = new Paced(read, 300);
  paced.ask();
  await vi.advanceTimersByTimeAsync(300);
  paced.ask();
  await vi.advanceTimersByTimeAsync(19_999);
  expect(read).toHaveBeenCalledTimes(1);
  await vi.advanceTimersByTimeAsync(1);
  expect(read).toHaveBeenCalledTimes(2);
  answers[0]();
  paced.ask();
  await vi.advanceTimersByTimeAsync(5_000);
  expect(read).toHaveBeenCalledTimes(2); // the second is still out
  answers[1]();
  await vi.advanceTimersByTimeAsync(1_000);
  expect(read).toHaveBeenCalledTimes(3);
});

it('stop drops what was asked for', async () => {
  let answer!: () => void;
  const read = vi.fn(() => new Promise<void>((done) => (answer = done)));
  const paced = new Paced(read, 300);
  paced.ask();
  paced.stop();
  await vi.advanceTimersByTimeAsync(5_000);
  expect(read).toHaveBeenCalledTimes(0);
  paced.ask();
  await vi.advanceTimersByTimeAsync(300);
  paced.ask();
  paced.stop();
  answer();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(read).toHaveBeenCalledTimes(1);
});
