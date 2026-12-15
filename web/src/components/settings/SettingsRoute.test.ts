import { describe, expect, it } from 'vitest';
import { pageOf, SETTINGS_CATEGORIES, settingsCategoryOf, settingsTabOf } from '../../lib/route';

describe('settings route', () => {
  it('recognizes #/settings and its categories as the settings page', () => {
    expect(pageOf('#/settings')).toBe('settings');
    expect(pageOf('#/settings/')).toBe('settings');
    expect(pageOf('#/settings?tab=ai')).toBe('settings');
    expect(pageOf('#/settings/notifications')).toBe('settings');
    expect(SETTINGS_CATEGORIES).toHaveLength(9);
  });

  it('reads the category, and opens Preferences when none or an unknown one is named', () => {
    expect(settingsCategoryOf('#/settings')).toBe('preferences');
    expect(settingsCategoryOf('#/settings/preferences')).toBe('preferences');
    expect(settingsCategoryOf('#/settings/tags')).toBe('tags');
    expect(settingsCategoryOf('#/settings/notifications?x=1')).toBe('notifications');
    expect(settingsCategoryOf('#/settings/nonsense')).toBe('preferences');
  });

  it('preserves legacy Settings routes and resolves their category and sub-tab', () => {
    expect(settingsCategoryOf('#/settings/appearance')).toBe('preferences');
    expect(settingsTabOf('#/settings/appearance')).toBeNull();

    expect(settingsCategoryOf('#/settings/workspace')).toBe('ai');
    expect(settingsTabOf('#/settings/workspace')).toBe('creation');

    expect(settingsCategoryOf('#/settings/ai')).toBe('ai');
    expect(settingsTabOf('#/settings/ai')).toBe('creation');
    expect(settingsTabOf('#/settings/ai?tab=rules')).toBe('rules');

    expect(settingsCategoryOf('#/settings/agents')).toBe('ai');
    expect(settingsTabOf('#/settings/agents')).toBe('rules');

    expect(settingsCategoryOf('#/settings/system')).toBe('system');
    expect(settingsTabOf('#/settings/system')).toBe('health');
    expect(settingsTabOf('#/settings/system?tab=updates')).toBe('updates');

    expect(settingsCategoryOf('#/settings/updates')).toBe('system');
    expect(settingsTabOf('#/settings/updates')).toBe('updates');
  });

  it('keeps the Members, Health and Audit log addresses as categories of Settings', () => {
    expect(pageOf('#/members')).toBe('members');
    expect(settingsCategoryOf('#/members')).toBe('members');
    expect(settingsCategoryOf('#/settings/members')).toBe('members');

    expect(pageOf('#/health')).toBe('health');
    expect(settingsCategoryOf('#/health')).toBe('system');
    expect(settingsCategoryOf('#/settings/health')).toBe('system');
    expect(settingsTabOf('#/health')).toBe('health');

    expect(pageOf('#/audit')).toBe('audit');
    expect(settingsCategoryOf('#/audit')).toBe('audit');
    expect(settingsCategoryOf('#/settings/audit')).toBe('audit');
  });
});
