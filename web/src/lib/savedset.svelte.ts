// A set that is saved whole (tags, assignees) and edited faster than it is saved. The saved set
// trails the save, so the next edit starts from the set last sent. The saves run one at a time: a
// slower first write must not land last and undo the second.

/** `saved()` is the set as the board has it. `save` returns a promise of something truthy when it
 *  was saved, or nothing when it only changes a form's draft. Call it while a component is set up. */
export function savedSet(saved: () => string[], save: (next: string[]) => unknown) {
  // Null once `saved()` has caught up with the set we sent.
  let ahead = $state<string[] | null>(null);
  let queued: string[] | null = null;
  let sending = false;

  $effect(() => {
    if (!ahead) return;
    const have = new Set(saved());
    if (ahead.length === have.size && ahead.every((x) => have.has(x))) ahead = null;
  });

  return {
    get now() {
      return ahead ?? saved();
    },
    async set(next: string[]) {
      ahead = queued = next;
      if (sending) return;
      sending = true;
      try {
        while (queued) {
          const sent = save(queued);
          queued = null;
          // Refused, or a draft that has changed already: `saved()` is right as it is.
          if (!(sent && (await sent)) && !queued) ahead = null;
        }
      } catch (e) {
        // `save` broke. Later edits were built on this one, so go back to what is saved.
        ahead = queued = null;
        throw e;
      } finally {
        sending = false;
      }
    },
  };
}
