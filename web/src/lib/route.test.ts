import { describe, expect, it } from 'vitest';
import {
  AGENDA_VIEW_ID,
  docOf,
  isKiosk,
  isTaskHistoryState,
  linkId,
  markTaskHistoryState,
  PAGE_LABELS,
  pageOf,
  parseRoute,
  routeTitle,
  SETTINGS_CATEGORIES,
  SETTINGS_CATEGORY_LABELS,
  taskOf,
  withTaskHash,
  type Page,
} from './route';

describe('routes', () => {
  it('parses every scope with and without a view', () => {
    expect(parseRoute('')).toEqual({ scope: { kind: 'everything' }, viewId: null });
    expect(parseRoute('#/everything')).toEqual({ scope: { kind: 'everything' }, viewId: null });
    expect(parseRoute('#/everything/v/vw1')).toEqual({ scope: { kind: 'everything' }, viewId: 'vw1' });
    expect(parseRoute('#/section/S1')).toEqual({ scope: { kind: 'section', id: 'S1' }, viewId: null });
    expect(parseRoute('#/list/L1/v/vw2')).toEqual({ scope: { kind: 'list', id: 'L1' }, viewId: 'vw2' });
    expect(parseRoute('#/list/L1?kiosk=1')).toEqual({ scope: { kind: 'list', id: 'L1' }, viewId: null });
  });

  it('opens a list or section on its Chat or Docs tab', () => {
    expect(parseRoute('#/list/L1/chat')).toEqual({ scope: { kind: 'list', id: 'L1' }, viewId: null, chat: true });
    expect(parseRoute('#/section/S1/chat?thread=m1').chat).toBe(true);
    expect(parseRoute('#/section/S1/docs')).toEqual({ scope: { kind: 'section', id: 'S1' }, viewId: null, docs: true });
    expect(parseRoute('#/list/L1/docs')).toEqual({ scope: { kind: 'list', id: 'L1' }, viewId: null, docs: true });
    expect(parseRoute('#/list/L1/v/vw2').chat).toBeUndefined();
    expect(parseRoute('#/list/L1/v/vw2').docs).toBeUndefined();
  });

  it('maps the old Today page to the Agenda view', () => {
    expect(parseRoute('#/agents').page).toBe('agents');
    expect(parseRoute('#/everything').page).toBeUndefined();
    expect(parseRoute('#/today')).toEqual({ scope: { kind: 'everything' }, viewId: AGENDA_VIEW_ID });
  });

  it('kiosk from the query or the hash', () => {
    expect(isKiosk('?kiosk=1', '#/everything')).toBe(true);
    expect(isKiosk('', '#/everything?kiosk=1')).toBe(true);
    expect(isKiosk('', '#/everything')).toBe(false);
  });

  it('names the board pages', () => {
    expect(pageOf('#/home')).toBe('home');
    expect(pageOf('#/archive?tab=trash')).toBe('archive');
    expect(pageOf('#/inbox?task=x')).toBe('inbox');
    expect(pageOf('#/docs')).toBe('docs');
    expect(pageOf('#/docs/AbCdEfGhIjKl?task=x')).toBe('docs');
    expect(docOf('#/docs/AbCdEfGhIjKl?task=x')).toBe('AbCdEfGhIjKl');
    expect(docOf('#/docs')).toBeNull();
    expect(pageOf('#/chat')).toBe('chat');
    expect(pageOf('#/chat/list:L1?thread=m1')).toBe('chat');
    expect(pageOf('#/everything')).toBeNull();
    expect(pageOf('')).toBe('home');
    expect(pageOf('#')).toBe('home');
    expect(pageOf('#/')).toBe('home');
    expect(pageOf('#/rules')).toBe('rules');
  });

  it('an old automations link lands on Everything', () => {
    expect(pageOf('#/automations?list=L1')).toBeNull();
    expect(parseRoute('#/automations')).toEqual({ scope: { kind: 'everything' }, viewId: null });
  });
});

describe('task hash helpers', () => {
  it('extracts ?task= from any route and returns null when absent or empty', () => {
    expect(taskOf('')).toBeNull();
    expect(taskOf('#/everything')).toBeNull();
    expect(taskOf('#/archive?tab=trash')).toBeNull();
    expect(taskOf('#/archive?task=')).toBeNull();
    expect(taskOf('#/list/L1?task=I1')).toBe('I1');
    expect(taskOf('#/archive?tab=trash&task=I2')).toBe('I2');
    expect(taskOf('#/docs/D1?chat=general&thread=M1&task=I3')).toBe('I3');
    expect(taskOf('#/agents?task=I4')).toBe('I4');
    expect(taskOf('#/members?task=I5')).toBe('I5');
    expect(taskOf('#/audit?task=I6')).toBe('I6');
    expect(taskOf('#/health?task=I7')).toBe('I7');
    expect(taskOf('#/settings/notifications?task=I8')).toBe('I8');
  });

  it('adds, replaces, and removes ?task= without losing unrelated query parameters', () => {
    expect(withTaskHash('', 'I1')).toBe('#/home?task=I1');
    expect(withTaskHash('#', 'I1')).toBe('#/home?task=I1');
    expect(withTaskHash('#/list/L1', 'I1')).toBe('#/list/L1?task=I1');
    expect(withTaskHash('#/archive?tab=trash', 'I1')).toBe('#/archive?tab=trash&task=I1');
    expect(withTaskHash('#/docs/D1?chat=general&thread=M1&kiosk=1', 'I1')).toBe(
      '#/docs/D1?chat=general&thread=M1&kiosk=1&task=I1',
    );
    expect(withTaskHash('#/archive?tab=trash&task=I1', 'I2')).toBe('#/archive?tab=trash&task=I2');
    expect(withTaskHash('#/archive?tab=trash&task=I1', null)).toBe('#/archive?tab=trash');
    expect(withTaskHash('#/list/L1?task=I1', null)).toBe('#/list/L1');
    expect(withTaskHash('#/list/L1?chat=list:L1&task=I1&thread=M2', null)).toBe('#/list/L1?chat=list%3AL1&thread=M2');
    expect(withTaskHash('#/list/L1', null)).toBe('#/list/L1');
  });

  it('tags and detects TaskModal history state while preserving existing fields', () => {
    expect(isTaskHistoryState(null)).toBe(false);
    expect(isTaskHistoryState(undefined)).toBe(false);
    expect(isTaskHistoryState({})).toBe(false);
    const tagged = markTaskHistoryState({ existing: 42 });
    expect(tagged).toEqual({ existing: 42, slateTaskModal: true });
    expect(isTaskHistoryState(tagged)).toBe(true);
    expect(isTaskHistoryState(markTaskHistoryState(null))).toBe(true);
  });
});

describe('routeTitle', () => {
  it('formats all eleven top-level Page routes', () => {
    const pages: Page[] = [
      'home',
      'inbox',
      'rules',
      'agents',
      'archive',
      'docs',
      'chat',
      'members',
      'audit',
      'health',
      'settings',
    ];
    for (const page of pages) {
      expect(routeTitle({ page })).toBe(PAGE_LABELS[page]);
    }
  });

  it('formats scopes, scope chat tabs, and scope docs tabs', () => {
    expect(routeTitle({ page: null, scopeName: 'Everything' })).toBe('Everything');
    expect(routeTitle({ page: null, scopeName: 'Work' })).toBe('Work');
    expect(routeTitle({ page: null, scopeName: 'Home' })).toBe('Home');
    expect(routeTitle({ page: null, scopeName: 'Home', scopeChat: true })).toBe('#Home');
    expect(routeTitle({ page: null, scopeName: 'Home', scopeDocs: true })).toBe('Home · Docs');
    expect(routeTitle({ page: null, scopeName: '' })).toBeNull();
  });

  it('formats docs, chat channels, and every settings category', () => {
    expect(routeTitle({ page: 'docs', docTitle: 'Architecture' })).toBe('Architecture');
    expect(routeTitle({ page: 'docs', docTitle: '   ' })).toBe('Docs');
    expect(routeTitle({ page: 'chat', chatChannelName: 'General', chatChannelKind: 'general' })).toBe('#General');
    expect(routeTitle({ page: 'chat', chatChannelName: 'Todo', chatChannelKind: 'list' })).toBe('#Todo');
    expect(routeTitle({ page: 'chat', chatChannelName: 'My Agent', chatChannelKind: 'agent' })).toBe('My Agent · Chat');
    expect(routeTitle({ page: 'chat', chatChannelName: null })).toBe('Chat');
    for (const cat of SETTINGS_CATEGORIES) {
      expect(routeTitle({ page: 'settings', settingsCategory: cat })).toBe(
        `${SETTINGS_CATEGORY_LABELS[cat]} · Settings`,
      );
    }
  });

  it('prefers the open task title and falls back to the active page or scope while loading', () => {
    expect(routeTitle({ page: 'inbox', taskTitle: 'Replace garage door opener' })).toBe('Replace garage door opener');
    expect(routeTitle({ page: 'inbox', taskTitle: null })).toBe('Inbox');
    expect(routeTitle({ page: null, scopeName: 'Garage', taskTitle: '' })).toBe('Garage');
    expect(routeTitle({ page: 'docs', docTitle: 'Runbook', taskTitle: 'Audit backups' })).toBe('Audit backups');
  });
});

describe('ids from a link', () => {
  it('drops anything that is not an id, so a link cannot aim a request elsewhere', () => {
    for (const bad of ['../trash/empty?', 'I1/archive?', '..', 'I1#x', '%2e%2e', 'a b', 'I1\\x']) {
      const raw = encodeURIComponent(bad);
      expect(linkId(raw)).toBeNull();
      expect(taskOf(`#/home?task=${raw}`)).toBeNull();
      expect(docOf(`#/docs/${raw}`)).toBeNull();
      expect(parseRoute(`#/list/${raw}`).scope).toEqual({ kind: 'everything' });
    }
    expect(docOf('#/docs/%E0%A4%A')).toBeNull();
    expect(linkId('list%3AL1')).toBe('list:L1');
    expect(taskOf('#/home?task=AbCdEfGhIjKl')).toBe('AbCdEfGhIjKl');
  });
});
