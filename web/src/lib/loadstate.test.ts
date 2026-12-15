// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from './api';
import { formatLoadError } from './loadstate';

afterEach(() => {
  vi.restoreAllMocks();
});

describe('formatLoadError', () => {
  it('marks status 0 as offline and adapts copy to navigator.onLine', () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    const offline = formatLoadError(new ApiError(0, 'offline'));
    expect(offline).toEqual({
      kind: 'offline',
      status: 0,
      message: 'You appear to be offline. Check your connection and try again.',
    });

    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
    const unreachable = formatLoadError(new ApiError(0, 'weak connection'));
    expect(unreachable).toEqual({
      kind: 'offline',
      status: 0,
      message: 'Could not reach Slate. Check your connection and try again.',
    });
  });

  it('marks status 403 as forbidden with plain-language copy', () => {
    expect(formatLoadError(new ApiError(403, 'not allowed'))).toEqual({
      kind: 'forbidden',
      status: 403,
      message: 'You do not have access to view this.',
    });
  });

  it('formats 5xx ApiError with server detail or fallback copy', () => {
    expect(formatLoadError(new ApiError(500, 'Database is locked'))).toEqual({
      kind: 'server',
      status: 500,
      message: 'Database is locked',
    });

    expect(formatLoadError(new ApiError(503, '   '))).toEqual({
      kind: 'server',
      status: 503,
      message: 'The server did not answer in time. Try again in a moment.',
    });
  });

  it('formats plain Error and non-Error values', () => {
    expect(formatLoadError(new Error('Unexpected JSON'))).toEqual({
      kind: 'server',
      status: null,
      message: 'Unexpected JSON',
    });
    expect(formatLoadError('timed out')).toEqual({
      kind: 'server',
      status: null,
      message: 'timed out',
    });
  });
});
