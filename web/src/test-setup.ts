// Unit tests run in one fixed sample zone and locale so assertions are deterministic on any
// machine. The product defaults to UTC (from `SLATE_TIMEZONE`) and the browser's language.
import { vi } from 'vitest';
import { setDisplayLocale, setWorkspaceTimezone } from './lib/timezone';

setWorkspaceTimezone('America/Chicago');
setDisplayLocale('en-US');

// How long to wait for something that must come. Each wait ends when it does, so this only bounds
// one that never comes: Vitest's own second is less than a busy machine can pause for.
const { waitFor } = vi;
vi.waitFor = (check, options) =>
  waitFor(check, { timeout: 20_000, ...(typeof options === 'number' ? { timeout: options } : options) });
