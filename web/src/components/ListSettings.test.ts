// @vitest-environment happy-dom
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { settle } from '../lib/board/testkit';
import { LIST, item } from '../lib/fixtures';
import type { CustomField, List } from '../lib/types';

const { patchMock, putMock, postMock, delMock } = vi.hoisted(() => ({
  patchMock: vi.fn<(path: string, body: unknown) => Promise<unknown>>(),
  putMock: vi.fn<(path: string, body: unknown) => Promise<unknown>>(async () => LIST),
  postMock: vi.fn<(path: string, body: unknown) => Promise<unknown>>(),
  delMock: vi.fn<(path: string) => Promise<void>>(async () => undefined),
}));

vi.mock('../lib/api', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../lib/api')>();
  return { ...actual, get: vi.fn(async () => []), post: postMock, patch: patchMock, put: putMock, del: delMock };
});

import { board } from '../lib/store.svelte';
import ListSettings from './ListSettings.svelte';

const LIST_WITH: List = {
  ...LIST,
  note_md: 'Reading links worth keeping',
  default_assignee_id: 'me',
  default_tags: ['reading'],
  reference: false,
};

beforeEach(() => {
  vi.clearAllMocks();
  patchMock.mockImplementation(async (_path, body) => ({ ...board.lists.L1, ...(body as object) }));
  board.me = { account: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person', role: 'owner' }, token_id: 'T1', scopes: ['admin'], prefs: {} };
  board.accounts = {
    me: { id: 'me', handle: 'alex', display_name: 'Alex', kind: 'person' },
    sc: { id: 'sc', handle: 'my-agent', display_name: 'My Agent', kind: 'agent' },
  };
  board.lists = { L1: LIST_WITH };
  board.items = {};
  board.tags = [{ id: 't1', name: 'reading', color: null }];
  board.listSettingsId = 'L1';
});

let target: HTMLDivElement;
let unmountApp: (() => Promise<void>) | undefined;

function open() {
  target = document.createElement('div');
  document.body.appendChild(target);
  const app = mount(ListSettings, { target, props: { get list() { return board.lists.L1; } } });
  unmountApp = () => unmount(app);
}

async function close() {
  await unmountApp?.();
  unmountApp = undefined;
  target.remove();
}

afterEach(close);

function button(text: string) {
  return [...target.querySelectorAll('button')].find((b) => b.textContent.trim() === text)!;
}

function type(selector: string, value: string) {
  const input = target.querySelector<HTMLInputElement>(selector)!;
  input.value = value;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
  return input;
}

describe('ListSettings', () => {
  it('shows the four fields and saves them through the list patch in one round trip', async () => {
    open();

    const note = target.querySelector<HTMLTextAreaElement>('[aria-label="What belongs here"]');
    expect(note?.value).toBe('Reading links worth keeping');
    expect(target.textContent).toContain('Default owner');
    expect(target.textContent).toContain('Alex');
    expect(target.textContent).toContain('reading');
    const refBox = target.querySelector<HTMLInputElement>('[aria-label="Reference list: not counted as work"]');
    expect(refBox?.checked).toBe(false);

    type('[aria-label="What belongs here"]', 'Links and notes, filed whole');
    refBox!.click();
    flushSync();

    button('Save').click();
    await vi.waitFor(() => expect(board.listSettingsId).toBeNull());
    expect(patchMock).toHaveBeenCalledWith('/lists/L1', {
      note_md: 'Links and notes, filed whole',
      reference: true,
    });
  });

  it('keeps a live owner change when saving a local note', async () => {
    open();
    board.lists.L1 = { ...board.lists.L1, default_assignee_id: 'sc' };
    flushSync();
    expect(button('Save').disabled).toBe(true);
    type('[aria-label="What belongs here"]', 'File the whole article');
    button('Save').click();

    await vi.waitFor(() => expect(board.listSettingsId).toBeNull());
    expect(patchMock).toHaveBeenCalledWith('/lists/L1', { note_md: 'File the whole article' });
    expect(board.lists.L1.default_assignee_id).toBe('sc');
  });

  it('edits and clears the default owner and tags using their pickers', async () => {
    open();
    button('+ assign').click();
    flushSync();
    const pop = document.body.querySelector<HTMLElement>('.picker-pop.floating')!;
    expect(pop).not.toBeNull();
    expect(pop.parentElement).toBe(document.body);
    const agent = [...pop.querySelectorAll('label')].find((label) => label.textContent.includes('@my-agent'));
    agent!.querySelector('input')!.click();
    target.querySelector<HTMLButtonElement>('[aria-label="Remove tag reading"]')!.click();
    const tag = type('[aria-label="Add tag"]', 'draft');
    tag.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    flushSync();
    button('Save').click();
    await vi.waitFor(() => expect(board.listSettingsId).toBeNull());
    expect(patchMock).toHaveBeenLastCalledWith('/lists/L1', {
      default_assignee_id: 'sc',
      default_tags: ['draft'],
    });

    await close();
    board.listSettingsId = 'L1';
    open();
    target.querySelector<HTMLButtonElement>('[aria-label="Unassign my-agent"]')!.click();
    target.querySelector<HTMLButtonElement>('[aria-label="Remove tag draft"]')!.click();
    flushSync();
    button('Save').click();
    await vi.waitFor(() => expect(board.listSettingsId).toBeNull());
    expect(patchMock).toHaveBeenLastCalledWith('/lists/L1', {
      default_assignee_id: null,
      default_tags: [],
    });
  });

  it('keeps the draft open when a settings patch fails alongside a status edit', async () => {
    patchMock.mockRejectedValueOnce(new Error('Could not save list settings'));
    open();
    const note = type('[aria-label="What belongs here"]', 'File the whole article');
    type('[aria-label="Status name"]', 'Inbox');
    button('Save').click();

    await settle();
    flushSync();
    expect(button('Save').disabled).toBe(false);
    expect(patchMock).toHaveBeenCalledOnce();
    expect(putMock).not.toHaveBeenCalled();
    expect(board.listSettingsId).toBe('L1');
    expect(note.value).toBe('File the whole article');
  });

  it('leaves the reference control out of drawer settings', () => {
    board.lists.L1 = { ...board.lists.L1, kind: 'drawer', reference: true };
    open();
    expect(target.querySelector('[aria-label="Reference list: not counted as work"]')).toBeNull();
    expect(target.querySelector('[data-custom-fields-editor]')).toBeNull();
  });

  it('creates text, dropdown, number and checkbox custom fields with dropdown option editing', async () => {
    let seq = 1;
    postMock.mockImplementation(async (_path, body) => {
      const b = body as { name: string; field_type: CustomField['field_type']; options?: string[] };
      const pos = (board.lists.L1.custom_fields ?? []).length;
      return {
        id: `cf_${seq++}`,
        list_id: 'L1',
        name: b.name,
        field_type: b.field_type,
        options: b.field_type === 'dropdown' ? (b.options ?? []) : null,
        position: pos,
        created_at: '2026-10-20T00:00:00Z',
        updated_at: '2026-10-20T00:00:00Z',
      } satisfies CustomField;
    });
    open();

    // Create a Short text field
    button('+ Add custom field').click();
    flushSync();
    type('[aria-label="New field name"]', 'Client');
    button('Add field').click();
    await vi.waitFor(() => expect(board.lists.L1.custom_fields).toHaveLength(1));
    expect(postMock).toHaveBeenLastCalledWith('/lists/L1/custom-fields', {
      name: 'Client',
      field_type: 'text',
    });

    // Create a Dropdown field: add options, edit, reorder, remove
    button('+ Add custom field').click();
    flushSync();
    type('[aria-label="New field name"]', 'Stage');
    const typeSelect = target.querySelector<HTMLSelectElement>('[aria-label="New field type"]')!;
    typeSelect.value = 'dropdown';
    typeSelect.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();

    type('[data-cf-options="new"] [aria-label="Option 1"]', 'Review');
    button('+ Add option').click();
    flushSync();
    type('[data-cf-options="new"] [aria-label="Option 2"]', 'Draft');
    button('+ Add option').click();
    flushSync();
    type('[data-cf-options="new"] [aria-label="Option 3"]', 'Unused');
    // Reorder: move Option 2 ("Draft") up to position 1
    target.querySelector<HTMLButtonElement>('[data-cf-options="new"] [aria-label="Move option 2 up"]')!.click();
    flushSync();
    // Remove Option 3 ("Unused")
    target.querySelector<HTMLButtonElement>('[data-cf-options="new"] [aria-label="Remove option 3"]')!.click();
    flushSync();

    button('Add field').click();
    await vi.waitFor(() => expect(board.lists.L1.custom_fields).toHaveLength(2));
    expect(postMock).toHaveBeenLastCalledWith('/lists/L1/custom-fields', {
      name: 'Stage',
      field_type: 'dropdown',
      options: ['Draft', 'Review'],
    });
  });

  it('renames, edits dropdown options, reorders and deletes custom fields with confirmation', async () => {
    const f1: CustomField = {
      id: 'cf1',
      list_id: 'L1',
      name: 'Client',
      field_type: 'text',
      options: null,
      position: 0,
      created_at: '2026-10-20T00:00:00Z',
      updated_at: '2026-10-20T00:00:00Z',
    };
    const f2: CustomField = {
      id: 'cf2',
      list_id: 'L1',
      name: 'Stage',
      field_type: 'dropdown',
      options: ['Draft', 'Ready'],
      position: 1,
      created_at: '2026-10-20T00:00:00Z',
      updated_at: '2026-10-20T00:00:00Z',
    };
    board.lists.L1 = { ...LIST_WITH, custom_fields: [f1, f2] };
    board.items = { I1: item({ id: 'I1', list_id: 'L1', custom_fields: { cf1: 'Harbor', cf2: 'Draft' } }) };

    patchMock.mockImplementation(async (path, body) => {
      if (path.startsWith('/lists/L1/custom-fields/')) {
        const fid = path.split('/').at(-1)!;
        const cur = board.lists.L1.custom_fields!.find((f) => f.id === fid)!;
        return { ...cur, ...(body as object) };
      }
      return { ...board.lists.L1, ...(body as object) };
    });
    putMock.mockImplementation(async (path, body) => {
      if (path === '/lists/L1/custom-fields/order') {
        const ids = (body as { field_ids: string[] }).field_ids;
        const byId = new Map(board.lists.L1.custom_fields!.map((f) => [f.id, f]));
        return ids.map((id, position) => ({ ...byId.get(id)!, position }));
      }
      return LIST;
    });

    open();

    // Rename f1 on blur
    const nameInput = target.querySelector<HTMLInputElement>('[aria-label="Custom field name for Client"]')!;
    nameInput.focus();
    type('[aria-label="Custom field name for Client"]', 'Account');
    nameInput.blur();
    await vi.waitFor(() => expect(board.lists.L1.custom_fields![0].name).toBe('Account'));
    expect(patchMock).toHaveBeenLastCalledWith('/lists/L1/custom-fields/cf1', { name: 'Account' });

    // Edit dropdown options on f2
    target.querySelector<HTMLButtonElement>('[data-cf-options-toggle="cf2"]')!.click();
    flushSync();
    button('+ Add option').click();
    flushSync();
    type('[data-cf-options="cf2"] [aria-label="Option 3"]', 'Shipped');
    target.querySelector<HTMLButtonElement>('[data-cf-options="cf2"] [aria-label="Move option 3 up"]')!.click();
    flushSync();
    button('Save options').click();
    await vi.waitFor(() => expect(board.lists.L1.custom_fields![1].options).toEqual(['Draft', 'Shipped', 'Ready']));
    expect(patchMock).toHaveBeenLastCalledWith('/lists/L1/custom-fields/cf2', {
      options: ['Draft', 'Shipped', 'Ready'],
    });

    // Reorder: move f2 up
    target.querySelector<HTMLButtonElement>('[aria-label="Move Stage up"]')!.click();
    await vi.waitFor(() => expect(board.lists.L1.custom_fields!.map((f) => f.id)).toEqual(['cf2', 'cf1']));
    expect(putMock).toHaveBeenLastCalledWith('/lists/L1/custom-fields/order', { field_ids: ['cf2', 'cf1'] });

    // Delete f1 requires confirmation: cancel leaves it alone, confirm deletes it and strips item values
    target.querySelector<HTMLButtonElement>('[aria-label="Delete Account"]')!.click();
    flushSync();
    expect(target.querySelector('[data-cf-confirm="cf1"]')).not.toBeNull();
    target.querySelector<HTMLButtonElement>('[data-cf-confirm="cf1"] .link')!.click();
    flushSync();
    expect(delMock).not.toHaveBeenCalled();
    expect(board.lists.L1.custom_fields).toHaveLength(2);

    target.querySelector<HTMLButtonElement>('[aria-label="Delete Account"]')!.click();
    flushSync();
    target.querySelector<HTMLButtonElement>('[data-cf-confirm="cf1"] .danger')!.click();
    await vi.waitFor(() => expect(board.lists.L1.custom_fields!.map((f) => f.id)).toEqual(['cf2']));
    expect(delMock).toHaveBeenCalledWith('/lists/L1/custom-fields/cf1');
    expect(board.items.I1.custom_fields).toEqual({ cf2: 'Draft' });
  });
});
