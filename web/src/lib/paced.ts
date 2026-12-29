/** At most this often, however much is asked for. */
const EVERY_MS = 1000;
/** A read out this long may never be answered (a link that dropped): it holds up no other. */
const GIVE_UP_MS = 20_000;

/** A read that live events keep asking for. It starts `soon` ms after the first ask, so a burst
 * shares one, and then at most once a second, one at a time. (Waiting for the asks to stop
 * instead would never read on a busy board.) `read` handles its own failures. */
export class Paced {
  #timer: ReturnType<typeof setTimeout> | undefined;
  #started = -Infinity;
  #reading = false;

  constructor(
    private read: () => Promise<unknown>,
    private soon: number,
  ) {}

  ask() {
    if (this.#timer !== undefined) return;
    const since = performance.now() - this.#started;
    const wait = this.#reading ? GIVE_UP_MS - since : Math.max(this.soon, EVERY_MS - since);
    this.#timer = setTimeout(() => void this.start(), wait);
  }

  /** Read now, without waiting for the turn. */
  async start() {
    this.#clear();
    const started = (this.#started = performance.now());
    this.#reading = true;
    await this.read();
    if (this.#started !== started) return; // given up on, or stopped
    this.#reading = false;
    if (this.#timer === undefined) return;
    this.#clear(); // asked for again meanwhile: no need to wait until this one is given up on
    this.ask();
  }

  #clear() {
    clearTimeout(this.#timer);
    this.#timer = undefined;
  }

  stop() {
    this.#clear();
    this.#started = -Infinity;
    this.#reading = false;
  }
}
