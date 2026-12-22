// Unit tests run in one fixed sample zone and locale so assertions are deterministic on any
// machine. The product defaults to UTC (from `SLATE_TIMEZONE`) and the browser's language.
import { setDisplayLocale, setWorkspaceTimezone } from './lib/timezone';

setWorkspaceTimezone('America/Chicago');
setDisplayLocale('en-US');
