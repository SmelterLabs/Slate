// A checkbox or select bound one way (`checked={saved}`) that saves on change. Svelte writes the
// saved value to the element only when that value changes, and a refused save changes nothing:
// without this the control would go on showing what was never saved.
import { tick } from 'svelte';

/** Run `save`, then show what is really saved, whether or not it worked. */
export async function saveControl(
  el: HTMLInputElement | HTMLSelectElement,
  saved: () => string | boolean,
  save: () => unknown,
) {
  try {
    await save();
  } finally {
    await tick();
    const value = saved();
    if (typeof value === 'boolean') (el as HTMLInputElement).checked = value;
    else el.value = value;
  }
}
