export const COOKIE_SESSION = '@browser-session';
export const primaryDestinations = ['home', 'inbox', 'docs', 'agents', 'chat', 'everything'];
export const moreDestination = (page: string | null) => !!page && !primaryDestinations.includes(page);
export function safeWhiteboard(value: string | null | undefined): boolean {
  if (!value || /[\s\\]/.test(value)) return false;
  try { const u = new URL(value); return u.protocol === 'https:' && !!u.hostname && !u.username && !u.password; }
  catch { return false; } // malformed input is not a usable whiteboard URL
}
/** Recovery advice follows the HTTP outcome, not an error-message keyword guess. */
export function invitationRecovery(status: number | null): string {
  if (status === null) return '';
  if ([400, 403, 404, 409, 410, 422].includes(status)) {
    return 'Ask the person who invited you for a fresh invitation link for this browser. Use your own access; never borrow another person’s token.';
  }
  return 'Try again once your connection or Slate has recovered. If this keeps happening, contact the person who invited you.';
}

function decodeInviteSegment(raw: string): string {
  try {
    return decodeURIComponent(raw);
  } catch {
    return '';
  }
}

/** The invitation secret in pasted text: a whole invite link (`…#/invite?secret=…`, as sent by
 * the inviter, or legacy `…#/invite/<secret>`) or the bare `invite_…` secret. Null when the text
 * is an ordinary token. The installed app has no address bar, so this is how a guest signs it in. */
export function inviteSecretFrom(text: string): string | null {
  const t = text.trim();
  const queryLink = /#\/invite\?([^#\s]*)/.exec(t);
  if (queryLink) return new URLSearchParams(queryLink[1]).get('secret') ?? '';
  const pathLink = /#\/invite\/([^#?\s]*)/.exec(t);
  if (pathLink) return decodeInviteSegment(pathLink[1]);
  if (/^invite_[0-9A-Za-z]{12}_[A-Za-z0-9_-]{43}$/.test(t)) return t;
  return null;
}

/** Short readable device label from a browser User-Agent, or null when unrecognized. */
export function describeDevice(userAgent: string | null | undefined): string | null {
  if (!userAgent) return null;
  let browser: string | null = null;
  if (/Edg(?:A|iOS)?\//i.test(userAgent)) browser = 'Edge';
  else if (/OPR\/|Opera/i.test(userAgent)) browser = 'Opera';
  else if (/Firefox\/|FxiOS\//i.test(userAgent)) browser = 'Firefox';
  else if (/CriOS\/|Chrome\//i.test(userAgent)) browser = 'Chrome';
  else if (/Safari\//i.test(userAgent)) browser = 'Safari';

  let os: string | null = null;
  if (/iPhone/i.test(userAgent)) os = 'iPhone';
  else if (/iPad/i.test(userAgent)) os = 'iPad';
  else if (/Android/i.test(userAgent)) os = 'Android';
  else if (/Macintosh|Mac OS X/i.test(userAgent)) os = 'Mac';
  else if (/Windows/i.test(userAgent)) os = 'Windows';
  else if (/Linux/i.test(userAgent)) os = 'Linux';

  if (browser && os) return `${browser} on ${os}`;
  return browser ?? os;
}

/** Fragment only: remove the secret before rendering, never place it in a query or path. */
export function takeInvitation(): string | null {
  const hash = location.hash;
  if (!hash.startsWith('#/invite?') && !hash.startsWith('#/invite/')) return null;
  const secret = inviteSecretFrom(hash);
  history.replaceState(null, '', location.pathname + location.search + '#/home');
  return secret ?? '';
}
