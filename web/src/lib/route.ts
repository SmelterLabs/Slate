// The board's URL: `#/everything[/v/<view>]`, `#/section/<id>[/v/<view>]`, `#/list/<id>[/v/<view>]`,
// or `#/agents` (the agents page; it leaves the selected scope alone).
// `#/today` opens the seeded Agenda view of Everything. `kiosk=1` (before the hash, or as a
// query on it) turns on monitor mode.

import type { Scope } from './views';

export const AGENDA_VIEW_ID = 'vwagenda0001';

export interface Route {
  scope: Scope;
  viewId: string | null;
  page?: 'agents';
  /** `#/list/<id>/chat`, `#/section/<id>/chat`: the scope's Channel tab instead of a view. */
  chat?: boolean;
}

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, '').split('?')[0];
  if (/^\/agents(\/[^/]+)?\/?$/.test(path)) return { scope: { kind: 'everything' }, viewId: null, page: 'agents' };
  if (/^\/today\/?$/.test(path)) return { scope: { kind: 'everything' }, viewId: AGENDA_VIEW_ID };
  const m = /^\/(list|section)\/([^/]+)(?:\/v\/([^/]+))?/.exec(path);
  if (m) {
    const scope = { kind: m[1] as 'list' | 'section', id: decodeURIComponent(m[2]) };
    if (/^\/(list|section)\/[^/]+\/chat\/?$/.test(path)) return { scope, viewId: null, chat: true };
    return { scope, viewId: m[3] ?? null };
  }
  const e = /^\/everything(?:\/v\/([^/]+))?/.exec(path);
  return { scope: { kind: 'everything' }, viewId: e?.[1] ?? null };
}

/** The board's own pages outside any scope: `#/home` (My Work), `#/inbox`, `#/agents`,
 * `#/archive` (`?tab=archived|lists|trash`),
 * `#/docs[/<id>]` (the page tree, or one page; `docOf` reads the id) and
 * `#/chat[/<channel>]` (chat; `chatChannelOf` in lib/chat.ts reads the channel) and
 * `#/settings[/<category>]` (Settings, one page with a category on the left;
 * `settingsCategoryOf` reads it). `#/members` (roles and sharing, owners and admins), `#/audit`
 * (the audit log) and `#/health` (pollers, agent errors, slow calls and storage; owners and
 * admins) keep their own addresses and open as that category of Settings. */
export type Page =
  | 'home'
  | 'inbox'
  | 'agents'
  | 'archive'
  | 'docs'
  | 'chat'
  | 'members'
  | 'audit'
  | 'health'
  | 'settings';

export function pageOf(hash: string): Page | null {
  const path = hash.replace(/^#/, '').split('?')[0];
  if (/^\/home\/?$/.test(path)) return 'home';
  if (/^\/inbox\/?$/.test(path)) return 'inbox';
  if (/^\/agents(\/[^/]+)?\/?$/.test(path)) return 'agents';
  if (/^\/archive\/?$/.test(path)) return 'archive';
  if (/^\/docs(\/[^/]+)?\/?$/.test(path)) return 'docs';
  if (/^\/chat(\/[^/]+)?\/?$/.test(path)) return 'chat';
  if (/^\/members\/?$/.test(path)) return 'members';
  if (/^\/audit\/?$/.test(path)) return 'audit';
  if (/^\/health\/?$/.test(path)) return 'health';
  if (/^\/settings(\/[^/]+)?\/?$/.test(path)) return 'settings';
  return null;
}

/** The categories of the Settings page, in the order its list shows them. */
export const SETTINGS_CATEGORIES = [
  'appearance',
  'notifications',
  'shortcuts',
  'account',
  'tags',
  'workspace',
  'ai',
  'agents',
  'members',
  'health',
  'updates',
  'audit',
] as const;
export type SettingsCategory = (typeof SETTINGS_CATEGORIES)[number];

/** The category `#/settings/<category>` names (Appearance when it names none or an unknown
 * one); `#/members`, `#/health` and `#/audit` are their own categories. */
export function settingsCategoryOf(hash: string): SettingsCategory {
  const path = hash.replace(/^#/, '').split('?')[0];
  const named = (/^\/(members|health|audit)\/?$/.exec(path) ?? /^\/settings\/([^/]+)/.exec(path))?.[1];
  return SETTINGS_CATEGORIES.find((c) => c === named) ?? 'appearance';
}

/** The page id in `#/docs/<id>`, or null for `#/docs`. */
export function docOf(hash: string): string | null {
  const m = /^\/docs\/([^/?]+)/.exec(hash.replace(/^#/, ''));
  return m ? decodeURIComponent(m[1]) : null;
}

/** The agent handle in `#/agents/<handle>`, or null for `#/agents`. */
export function agentHandleOf(hash: string): string | null {
  const m = /^\/agents\/([^/?]+)/.exec(hash.replace(/^#/, ''));
  return m ? decodeURIComponent(m[1]) : null;
}

export function isKiosk(search: string, hash: string): boolean {
  const q = new URLSearchParams(search);
  const h = new URLSearchParams(hash.split('?')[1] ?? '');
  return q.get('kiosk') === '1' || h.get('kiosk') === '1';
}
