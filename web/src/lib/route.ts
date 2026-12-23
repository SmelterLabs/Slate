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
  /** `#/list/<id>/chat`, `#/section/<id>/chat`: the scope's Chat tab instead of a view. */
  chat?: boolean;
  /** `#/section/<id>/docs`, `#/list/<id>/docs`: the scope's Docs tab instead of a view. */
  docs?: boolean;
}

/** An id or channel key (`list:<id>`) out of the address, or null for anything else. The address
 * is whatever link someone clicked, and an id becomes part of an API path: `../trash/empty?` as a
 * task id would send the signed-in person's own request somewhere else. */
export function linkId(raw: string | null | undefined): string | null {
  if (!raw) return null;
  let id = raw;
  try {
    id = decodeURIComponent(raw);
  } catch {
    return null;
  }
  return /^[\w:-]+$/.test(id) ? id : null;
}

export function parseRoute(hash: string): Route {
  const path = hash.replace(/^#/, '').split('?')[0];
  if (/^\/agents\/?$/.test(path)) return { scope: { kind: 'everything' }, viewId: null, page: 'agents' };
  if (/^\/today\/?$/.test(path)) return { scope: { kind: 'everything' }, viewId: AGENDA_VIEW_ID };
  const m = /^\/(list|section)\/([^/]+)(?:\/v\/([^/]+))?/.exec(path);
  const scopeId = linkId(m?.[2]);
  if (m && scopeId) {
    const scope = { kind: m[1] as 'list' | 'section', id: scopeId };
    if (/^\/(list|section)\/[^/]+\/chat\/?$/.test(path)) return { scope, viewId: null, chat: true };
    if (/^\/(list|section)\/[^/]+\/docs\/?$/.test(path)) return { scope, viewId: null, docs: true };
    return { scope, viewId: linkId(m[3]) };
  }
  const e = /^\/everything(?:\/v\/([^/]+))?/.exec(path);
  return { scope: { kind: 'everything' }, viewId: linkId(e?.[1]) };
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
  | 'rules'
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
  if (path === '' || path === '/') return 'home';
  if (/^\/home\/?$/.test(path)) return 'home';
  if (/^\/inbox\/?$/.test(path)) return 'inbox';
  if (/^\/rules\/?$/.test(path)) return 'rules';
  if (/^\/agents\/?$/.test(path)) return 'agents';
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
  return linkId(m?.[1]);
}

export function isKiosk(search: string, hash: string): boolean {
  const q = new URLSearchParams(search);
  const h = new URLSearchParams(hash.split('?')[1] ?? '');
  return q.get('kiosk') === '1' || h.get('kiosk') === '1';
}

/** The display name of each top-level page (used in the topbar and browser tab title). */
export const PAGE_LABELS: Record<Page, string> = {
  home: 'My Work',
  inbox: 'Inbox',
  rules: 'Repeating',
  agents: 'Agents',
  archive: 'Archive',
  docs: 'Docs',
  chat: 'Chat',
  members: 'Members',
  audit: 'Audit log',
  health: 'Health',
  settings: 'Settings',
};

/** The display name of each Settings category (matches SettingsPage). */
export const SETTINGS_CATEGORY_LABELS: Record<SettingsCategory, string> = {
  appearance: 'Appearance',
  notifications: 'Notifications',
  shortcuts: 'Shortcuts',
  account: 'Account',
  tags: 'Tags',
  workspace: 'General',
  ai: 'AI task creation',
  agents: 'Agent rules',
  members: 'Members',
  health: 'Health',
  updates: 'Updates',
  audit: 'Audit log',
};

/** The task id in `?task=<id>` on a hash route, or null when absent or empty. */
export function taskOf(hash: string): string | null {
  const idx = hash.indexOf('?');
  if (idx < 0) return null;
  return linkId(new URLSearchParams(hash.slice(idx + 1)).get('task'));
}

/** Add, replace, or remove `?task=<id>` on a hash while preserving unrelated query parameters
 * (`?tab=`, `?chat=`, `?thread=`, `?kiosk=1`, etc.). */
export function withTaskHash(hash: string, taskId: string | null): string {
  const idx = hash.indexOf('?');
  const path = idx >= 0 ? hash.slice(0, idx) : hash;
  const q = new URLSearchParams(idx >= 0 ? hash.slice(idx + 1) : '');
  if (taskId) {
    q.set('task', taskId);
    const base = !path || path === '#' ? '#/home' : path;
    return `${base}?${q}`;
  }
  q.delete('task');
  const rest = q.toString();
  return rest ? `${path}?${rest}` : path;
}

const TASK_HISTORY_FLAG = 'slateTaskModal';

/** Tag a `history.state` object to mark an entry pushed when opening `TaskModal` in-app. */
export function markTaskHistoryState(state: unknown): Record<string, unknown> {
  const base = state && typeof state === 'object' ? (state as Record<string, unknown>) : {};
  return { ...base, [TASK_HISTORY_FLAG]: true };
}

/** True when `history.state` was pushed by opening `TaskModal` in-app (vs a direct deep link). */
export function isTaskHistoryState(state: unknown): boolean {
  return !!state && typeof state === 'object' && (state as Record<string, unknown>)[TASK_HISTORY_FLAG] === true;
}

let pendingTaskBackId: string | null = null;

/** Record that `TaskModal` just called `history.back()` to pop its in-app history entry. */
export function beginTaskHistoryBack(taskId: string): void {
  pendingTaskBackId = taskId;
}

/** True while a `TaskModal` `history.back()` navigation for the current `?task=` is still in flight. */
export function isTaskHistoryBackPending(hash: string = typeof location !== 'undefined' ? location.hash : ''): boolean {
  return pendingTaskBackId !== null && taskOf(hash) === pendingTaskBackId;
}

/** Consume and return whether a `TaskModal` `history.back()` navigation was pending. */
export function consumeTaskHistoryBack(): boolean {
  const was = pendingTaskBackId !== null;
  pendingTaskBackId = null;
  return was;
}

export interface RouteTitleContext {
  page: Page | null;
  taskTitle?: string | null;
  scopeName?: string | null;
  scopeChat?: boolean;
  scopeDocs?: boolean;
  docTitle?: string | null;
  chatChannelName?: string | null;
  chatChannelKind?: 'general' | 'list' | 'section' | 'agent' | null;
  settingsCategory?: SettingsCategory | null;
}

/** Contextual browser tab label (the part before ` · Slate`): prefers an open task's title,
 * falling back to the active page, document, chat channel, settings category, or scope name. */
export function routeTitle(ctx: RouteTitleContext): string | null {
  const openTask = ctx.taskTitle?.trim();
  if (openTask) return openTask;
  if (ctx.page === 'docs') {
    const doc = ctx.docTitle?.trim();
    return doc || PAGE_LABELS.docs;
  }
  if (ctx.page === 'chat') {
    const ch = ctx.chatChannelName?.trim();
    if (!ch) return PAGE_LABELS.chat;
    if (ctx.chatChannelKind === 'agent') return `${ch} · Chat`;
    return ch.startsWith('#') ? ch : `#${ch}`;
  }
  if (ctx.page === 'settings') {
    const cat = ctx.settingsCategory ? SETTINGS_CATEGORY_LABELS[ctx.settingsCategory] : null;
    return cat ? `${cat} · ${PAGE_LABELS.settings}` : PAGE_LABELS.settings;
  }
  if (ctx.page) return PAGE_LABELS[ctx.page];
  const scope = ctx.scopeName?.trim();
  if (!scope) return null;
  if (ctx.scopeChat) return `#${scope}`;
  if (ctx.scopeDocs) return `${scope} · ${PAGE_LABELS.docs}`;
  return scope;
}
