// Board preferences. Theme and style, folded columns, the last view per scope and unsaved view
// changes live on the account (`PATCH /me/prefs`), so every device shows the same; the
// quick-add list per view and the AI add switch are kept on this device.

import { patch } from '../api';
import { withStorage } from '../storage';
import { applyStyle, applyTheme, asStyle, asTheme, type Style, type Theme } from '../theme';
import type { FeatureKey, Prefs } from '../types';
import { hiddenAsFinished } from '../format';
import { alsoShowLists, alsoShowMatches, type AlsoShowSetting, type Scope } from '../views';
import { BoardState } from './state.svelte';

const QA_KEY = 'slate.quickadd.';
const AI_ADD_KEY = 'slate.aiAdd';

/** AI add is on unless this device turned it off. */
function readAiAdd(): boolean {
  return withStorage((storage) => storage.getItem(AI_ADD_KEY) !== '0', true);
}
/** Where folded columns lived per browser before they moved onto the account. */
const LEGACY_COLLAPSE_KEY = 'slate.collapsed.';

export abstract class BoardPrefs extends BoardState {
  alsoShowSaving = $state(false);

  /** Prefs from the server, keeping this device's view changes that are not saved yet
   * (the views layer, which owns the unsent drafts). */
  protected abstract takePrefs(incoming: Prefs): Prefs;

  get prefs(): Prefs {
    return this.me?.prefs ?? {};
  }

  get theme(): Theme {
    return asTheme(this.prefs.theme);
  }

  /** Merge into the account's prefs; a key set to null is removed. Shown at once, then saved. */
  async setPrefs(changes: Partial<Record<keyof Prefs, unknown>>) {
    if (!this.me) return false;
    const next: Record<string, unknown> = { ...this.me.prefs };
    for (const [k, v] of Object.entries(changes)) {
      if (v === null) delete next[k];
      else next[k] = v;
    }
    const me = this.me;
    const before = $state.snapshot(me.prefs) as Record<string, unknown>;
    this.me.prefs = next as Prefs;
    try {
      const saved = await patch<Prefs>('/me/prefs', changes);
      if (this.me) this.me.prefs = this.takePrefs(saved);
      return true;
    } catch (e) {
      this.flash(e instanceof Error ? e.message : String(e));
      // Show what is saved, unless a newer change to the same setting is on its way. A view
      // change stays: it is this device's draft, sent again with the next one.
      const now = me.prefs as Record<string, unknown>;
      for (const k of Object.keys(changes)) {
        if (this.me !== me || k === 'view_drafts' || JSON.stringify(now[k]) !== JSON.stringify(next[k])) continue;
        if (before[k] === undefined) delete now[k];
        else now[k] = before[k];
      }
      return false;
    }
  }

  setTheme(theme: Theme) {
    applyTheme(theme);
    void this.setPrefs({ theme: theme === 'auto' ? null : theme }).then((saved) => {
      if (!saved) applyTheme(asTheme(this.prefs.theme));
    });
  }

  get style(): Style {
    return asStyle(this.prefs.style);
  }

  setStyle(style: Style) {
    applyStyle(style);
    void this.setPrefs({ style: style === 'classic' ? null : style }).then((saved) => {
      if (!saved) applyStyle(asStyle(this.prefs.style));
    });
  }

  /**
   * Progressive disclosure: new workspaces get a calm default with power features hidden until
   * enabled; existing workspaces that already use a feature keep it enabled automatically unless
   * explicitly turned off in `prefs.features`.
   */
  featureEnabled(key: FeatureKey): boolean {
    const explicit = this.prefs.features?.[key];
    if (typeof explicit === 'boolean') return explicit;
    switch (key) {
      case 'favorites':
        return this.favorites.length > 0;
      case 'also_show':
        return Object.keys(this.prefs.also_show ?? {}).length > 0;
      case 'reference_lists':
        return Object.values(this.lists).some((l) => !!l.reference);
      case 'later':
        return (
          (typeof this.prefs.lead_days === 'number' && this.prefs.lead_days > 0) ||
          this.plainItems.some((i) => !!i.later) ||
          Object.values(this.items).some((i) => !!i.later)
        );
      case 'decide':
        return typeof this.prefs.sweep_weekday === 'number';
      case 'kiosk':
        return false;
    }
  }

  setFeature(key: FeatureKey, on: boolean) {
    const next = { ...(this.prefs.features ?? {}), [key]: on };
    void this.setPrefs({ features: next });
  }

  setAllFeatures(on: boolean) {
    const next: Record<FeatureKey, boolean> = {
      decide: on,
      later: on,
      reference_lists: on,
      also_show: on,
      favorites: on,
      kiosk: on,
    };
    void this.setPrefs({ features: next });
  }

  collapsedFor(viewKey: string): Record<string, boolean> {
    return this.prefs.collapsed?.[viewKey] ?? {};
  }

  setCollapsed(viewKey: string, state: Record<string, boolean>) {
    const all = { ...this.prefs.collapsed };
    if (Object.keys(state).length) all[viewKey] = state;
    else delete all[viewKey];
    void this.setPrefs({ collapsed: Object.keys(all).length ? all : null });
  }

  alsoShowFor(listId: string): AlsoShowSetting {
    const saved = this.prefs.also_show?.[listId];
    if (!saved?.sections.length) return { sections: [], everyone: false };
    const eligible = new Set(alsoShowLists(listId, this.lists, this.sections).values());
    const sections = saved.sections.filter((id) => eligible.has(id));
    const setting: AlsoShowSetting = { sections, everyone: sections.length > 0 && saved.everyone === true };
    if (sections.length && saved.hide_own === true) setting.hide_own = true;
    return setting;
  }

  /** The list's own section, its name and how many of its own cards a board shows: its pill in
   *  the Also show bar. */
  alsoShowOwn(listId: string) {
    const list = this.lists[listId];
    const section = this.sections.find((s) => s.id === list?.section_id);
    if (!list || !section) return undefined;
    let count = 0;
    for (const item of this.plainItems) {
      if (item.list_id === listId && !item.archived_at && !item.parent_id && !hiddenAsFinished(item, this.now)) count++;
    }
    return { section, list: list.name, count };
  }

  alsoShowOptions(listId: string) {
    const lists = alsoShowLists(listId, this.lists, this.sections);
    if (!lists.size) return [];
    const counts = new Map([...lists.values()].map((id) => [id, 0]));
    const me = this.me?.account ?? null;
    const saved = this.prefs.also_show?.[listId];
    const everyone = saved?.everyone === true && saved.sections.some((id) => counts.has(id));
    for (const item of this.plainItems) {
      const section = lists.get(item.list_id);
      // What the board would bring in: top-level cards, open or finished today (the board hides
      // subtasks and earlier finished work unless the view asks for them).
      if (section !== undefined && !item.archived_at && !item.parent_id && !hiddenAsFinished(item, this.now) && alsoShowMatches(item, everyone, me)) {
        counts.set(section, counts.get(section)! + 1);
      }
    }
    return this.sections.flatMap((section) => {
      const count = counts.get(section.id);
      return count === undefined ? [] : [{ section, count }];
    });
  }

  async setAlsoShow(listId: string, setting: AlsoShowSetting) {
    if (!this.me || this.alsoShowSaving) return;
    const all = { ...this.me.prefs.also_show };
    if (setting.sections.length) all[listId] = setting;
    else delete all[listId];
    this.alsoShowSaving = true;
    await this.setPrefs({ also_show: Object.keys(all).length ? all : null });
    this.alsoShowSaving = false;
  }

  /** Before prefs lived on the account, each browser kept its own theme and folds. Hand any it
   *  still has to the account once, where the account has none, then forget them here. */
  protected async adoptLocalPrefs() {
    const me = this.me;
    if (!me) return;
    const changes: Partial<Record<keyof Prefs, unknown>> = {};
    const stale: string[] = [];
    const read = withStorage((storage) => {
      const theme = storage.getItem('slate.theme');
      if (!me.prefs.theme && (theme === 'light' || theme === 'dark')) changes.theme = theme;
      const folds: Record<string, Record<string, boolean>> = {};
      for (let i = 0; i < storage.length; i++) {
        const key = storage.key(i);
        if (!key?.startsWith(LEGACY_COLLAPSE_KEY)) continue;
        stale.push(key);
        const state = JSON.parse(storage.getItem(key) ?? '{}');
        if (state && typeof state === 'object' && Object.keys(state).length) {
          folds[key.slice(LEGACY_COLLAPSE_KEY.length)] = state;
        }
      }
      if (!me.prefs.collapsed && Object.keys(folds).length) changes.collapsed = folds;
      return true;
    }, false);
    if (!read) return; // no readable preferences to migrate
    if (Object.keys(changes).length) await this.setPrefs(changes);
    for (const key of stale) withStorage((storage) => storage.removeItem(key), undefined);
  }

  /** The workspace's default filing list (inbox_list_id when editable, else first non-reference
   * editable task list in section order). */
  workspaceInboxList(): string | null {
    const editable = this.sortedLists.filter((l) => this.levelOn(l.id) === 'edit');
    const inbox = this.me?.inbox_list_id;
    if (inbox && editable.some((l) => l.id === inbox)) return inbox;
    const ordered = this.sections.flatMap((s) => editable.filter((l) => l.section_id === s.id));
    return ordered.find((l) => !l.reference)?.id ?? ordered[0]?.id ?? editable[0]?.id ?? null;
  }

  /** Default destination within a scope: inbox list when inside scope, else first work list. */
  defaultInboxList(scope: Scope): string | null {
    if (scope.kind === 'list') return scope.id;
    const candidates = this.sortedLists.filter(
      (l) =>
        (scope.kind === 'everything' || l.section_id === scope.id) &&
        this.levelOn(l.id) === 'edit',
    );
    const inbox = this.me?.inbox_list_id;
    if (inbox && candidates.some((l) => l.id === inbox)) return inbox;
    const ordered = this.sections.flatMap((s) => candidates.filter((l) => l.section_id === s.id));
    return ordered.find((l) => !l.reference)?.id ?? ordered[0]?.id ?? candidates[0]?.id ?? null;
  }

  /** The list quick add files into in a wide scope: remembered per view, else the default list. */
  quickAddList(viewKey: string, scope: Scope): string | null {
    if (scope.kind === 'list') return scope.id;
    const remembered = withStorage((storage) => storage.getItem(QA_KEY + viewKey), null);
    const candidates = this.sortedLists.filter(
      (l) =>
        (scope.kind === 'everything' || l.section_id === scope.id) &&
        this.levelOn(l.id) === 'edit',
    );
    if (remembered && candidates.some((l) => l.id === remembered)) return remembered;
    return this.defaultInboxList(scope);
  }

  rememberQuickAddList(viewKey: string, listId: string) {
    withStorage((storage) => storage.setItem(QA_KEY + viewKey, listId), undefined);
  }

  // --- AI add switch (this device) --------------------------------------------------------

  /** AI add is on for this device (default on); the switch shows only when `aiReady`. */
  aiAddOn = $state(readAiAdd());

  /** The server has AI add set up (`GET /me` `ai_add`): the configured model fills tasks in. */
  get aiReady(): boolean {
    return !!this.me?.ai_add;
  }

  setAiAdd(on: boolean) {
    this.aiAddOn = on;
    withStorage((storage) => storage.setItem(AI_ADD_KEY, on ? '1' : '0'), undefined);
  }
}
