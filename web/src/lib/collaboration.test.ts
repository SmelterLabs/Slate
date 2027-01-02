import { afterEach, describe, expect, it, vi } from 'vitest';
import { placeSection } from './structure';
import { describeDevice, invitationRecovery, inviteSecretFrom, moreDestination, primaryDestinations, safeWhiteboard, takeInvitation } from './collaboration';

describe('pasted invitation links', () => {
  const secret = `invite_Ab12Cd34Ef56_${'x'.repeat(43)}`;
  it('finds the secret in query and legacy path invite links, with or without the origin', () => {
    expect(inviteSecretFrom(`https://slate.example.com:8448/#/invite?secret=${secret}`)).toBe(secret);
    expect(inviteSecretFrom(`  #/invite?secret=${encodeURIComponent(secret)}\n`)).toBe(secret);
    expect(inviteSecretFrom(`https://slate.example.com/#/invite/${secret}`)).toBe(secret);
    expect(inviteSecretFrom(`  #/invite/${encodeURIComponent(secret)}\n`)).toBe(secret);
  });
  it('accepts the bare secret and reports an incomplete or malformed link as empty', () => {
    expect(inviteSecretFrom(secret)).toBe(secret);
    expect(inviteSecretFrom('https://slate.example.com/#/invite?secret=')).toBe('');
    expect(inviteSecretFrom('https://slate.example.com/#/invite?x=1')).toBe('');
    expect(inviteSecretFrom('https://slate.example.com/#/invite/')).toBe('');
    expect(inviteSecretFrom('https://slate.example.com/#/invite/%E0%A4%A')).toBe('');
  });
  it('leaves ordinary tokens and other links alone', () => {
    expect(inviteSecretFrom(`slate_Ab12Cd34Ef56_${'x'.repeat(43)}`)).toBeNull();
    expect(inviteSecretFrom('https://slate.example.com/#/section/Ab12Cd34Ef56')).toBeNull();
    expect(inviteSecretFrom('invite_short')).toBeNull();
    expect(inviteSecretFrom('')).toBeNull();
  });
});

describe('takeInvitation', () => {
  const secret = `invite_Ab12Cd34Ef56_${'y'.repeat(43)}`;
  afterEach(() => {
    vi.unstubAllGlobals();
  });
  function stubHash(hash: string) {
    const replaceState = vi.fn();
    vi.stubGlobal('location', { hash, pathname: '/', search: '' });
    vi.stubGlobal('history', { replaceState });
    return replaceState;
  }
  it('extracts the secret from emailed #/invite?secret= links and scrubs the URL', () => {
    const replaceState = stubHash(`#/invite?secret=${encodeURIComponent(secret)}`);
    expect(takeInvitation()).toBe(secret);
    expect(replaceState).toHaveBeenCalledWith(null, '', '/#/home');
  });
  it('extracts the secret from legacy #/invite/<secret> links and scrubs the URL', () => {
    const replaceState = stubHash(`#/invite/${encodeURIComponent(secret)}`);
    expect(takeInvitation()).toBe(secret);
    expect(replaceState).toHaveBeenCalledWith(null, '', '/#/home');
  });
  it('returns empty string and still scrubs incomplete invite fragments', () => {
    for (const hash of ['#/invite?secret=', '#/invite/', '#/invite/%E0%A4%A']) {
      const replaceState = stubHash(hash);
      expect(takeInvitation()).toBe('');
      expect(replaceState).toHaveBeenCalledWith(null, '', '/#/home');
    }
  });
  it('ignores non-invitation hashes without touching history', () => {
    for (const hash of ['', '#/home', '#/invite', '#/section/Ab12Cd34Ef56']) {
      const replaceState = stubHash(hash);
      expect(takeInvitation()).toBeNull();
      expect(replaceState).not.toHaveBeenCalled();
    }
  });
});

describe('invitation recovery', () => {
  it('gives a fresh-link route for an invalid, expired, revoked or used invitation', () => {
    for (const status of [400, 403, 404, 409, 410, 422]) {
      expect(invitationRecovery(status)).toContain('fresh invitation link');
      expect(invitationRecovery(status)).toContain('own access');
    }
  });
  it('does not pretend a network, rate-limit or server failure needs a new invitation', () => {
    for (const status of [0, 408, 429, 500, 502, 503]) {
      expect(invitationRecovery(status)).toContain('Try again');
      expect(invitationRecovery(status)).not.toContain('fresh invitation');
    }
    expect(invitationRecovery(null)).toBe('');
  });
});

describe('device labels from user agents', () => {
  it('turns browser user agents into short device labels and ignores unknown clients', () => {
    expect(
      describeDevice(
        'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1',
      ),
    ).toBe('Safari on iPhone');
    expect(
      describeDevice(
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
      ),
    ).toBe('Chrome on Windows');
    expect(
      describeDevice(
        'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0',
      ),
    ).toBe('Firefox on Mac');
    expect(describeDevice('python-httpx/0.27.0')).toBeNull();
    expect(describeDevice(null)).toBeNull();
  });
});

describe('project navigation', () => {
  it('keeps primary destinations promoted and leaves secondary items under More', () => {
    expect(primaryDestinations).toEqual(['home', 'inbox', 'docs', 'agents', 'chat', 'everything']);
    expect(moreDestination('agents')).toBe(false);
    expect(moreDestination('docs')).toBe(false);
    expect(moreDestination('archive')).toBe(true);
    expect(moreDestination(null)).toBe(false);
  });
  it('permits only credential-free HTTPS whiteboards', () => {
    expect(safeWhiteboard('https://example.com/board')).toBe(true);
    for (const url of ['javascript:alert(1)', 'http://example.com', 'https://user:pass@example.com', '//example.com', 'https://x\n.com']) expect(safeWhiteboard(url)).toBe(false);
  });
  it('places sections before or after targets without changing containers', () => {
    const rows = [{ id: 'a', position: 0 }, { id: 'b', position: 1 }, { id: 'c', position: 2 }];
    expect(placeSection(rows, 'c', 'a', false)).toEqual([{ id: 'c', position: 0 }, { id: 'a', position: 1 }, { id: 'b', position: 2 }]);
    expect(placeSection(rows, 'a', 'c', true)).toEqual([{ id: 'b', position: 0 }, { id: 'c', position: 1 }, { id: 'a', position: 2 }]);
    expect(placeSection(rows, 'a', 'a', true)).toEqual([]);
    expect(placeSection(rows, 'unknown', 'a', false)).toEqual([]);
    expect(placeSection(rows, 'a', 'unknown', false)).toEqual([]);
  });
});
