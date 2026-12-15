// Plain-language error formatting for inline view load failures. Distinguishes offline
// (status 0), access refused (status 403), and server/other non-404 errors so views can
// exit their loading state and offer in-place recovery without duplicate toasts.
import { ApiError } from './api';

export type LoadErrorKind = 'offline' | 'forbidden' | 'server';

export interface LoadErrorInfo {
  kind: LoadErrorKind;
  message: string;
  status: number | null;
}

function isOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false;
}

export function formatLoadError(e: unknown): LoadErrorInfo {
  if (e instanceof ApiError) {
    if (e.status === 0) {
      return {
        kind: 'offline',
        status: 0,
        message: isOffline()
          ? 'You appear to be offline. Check your connection and try again.'
          : 'Could not reach Slate. Check your connection and try again.',
      };
    }
    if (e.status === 403) {
      return {
        kind: 'forbidden',
        status: 403,
        message: 'You do not have access to view this.',
      };
    }
    return {
      kind: 'server',
      status: e.status,
      message: e.detail.trim() || 'The server did not answer in time. Try again in a moment.',
    };
  }
  if (e instanceof Error) {
    return {
      kind: 'server',
      status: null,
      message: e.message.trim() || 'Something went wrong while loading. Try again in a moment.',
    };
  }
  const text = String(e ?? '').trim();
  return {
    kind: 'server',
    status: null,
    message: text || 'Something went wrong while loading. Try again in a moment.',
  };
}
