// @vitest-environment happy-dom
import { expect, it } from 'vitest';
import { saveControl } from './control';

function box(checked: boolean): HTMLInputElement {
  const el = document.createElement('input');
  el.type = 'checkbox';
  el.checked = checked;
  return el;
}

it('a refused save puts the checkbox back to what is saved', async () => {
  const el = box(true);
  await saveControl(el, () => false, async () => false);
  expect(el.checked).toBe(false);
});

it('a save that worked keeps the new value', async () => {
  const el = box(true);
  let saved = false;
  await saveControl(el, () => saved, async () => {
    saved = true;
  });
  expect(el.checked).toBe(true);
});

it('a select goes back too, even when the save throws', async () => {
  const el = document.createElement('select');
  el.innerHTML = '<option value="member">Member</option><option value="owner">Owner</option>';
  el.value = 'owner';
  const save = async () => {
    throw new Error('refused');
  };
  await expect(saveControl(el, () => 'member', save)).rejects.toThrow('refused');
  expect(el.value).toBe('member');
});
