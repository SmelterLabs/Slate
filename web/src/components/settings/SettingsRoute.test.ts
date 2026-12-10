import { describe, expect, it } from 'vitest';
import { pageOf, settingsCategoryOf } from '../../lib/route';

describe('settings route', () => {
  it('recognizes #/settings and its categories as the settings page', () => {
    expect(pageOf('#/settings')).toBe('settings');
    expect(pageOf('#/settings/')).toBe('settings');
    expect(pageOf('#/settings?tab=ai')).toBe('settings');
    expect(pageOf('#/settings/notifications')).toBe('settings');
  });

  it('reads the category, and opens Appearance when none or an unknown one is named', () => {
    expect(settingsCategoryOf('#/settings')).toBe('appearance');
    expect(settingsCategoryOf('#/settings/tags')).toBe('tags');
    expect(settingsCategoryOf('#/settings/updates')).toBe('updates');
    expect(settingsCategoryOf('#/settings/notifications?x=1')).toBe('notifications');
    expect(settingsCategoryOf('#/settings/nonsense')).toBe('appearance');
  });

  it('keeps the Members, Health and Audit log addresses as categories of Settings', () => {
    for (const page of ['members', 'health', 'audit'] as const) {
      expect(pageOf(`#/${page}`)).toBe(page);
      expect(settingsCategoryOf(`#/${page}`)).toBe(page);
      expect(settingsCategoryOf(`#/settings/${page}`)).toBe(page);
    }
  });
});
