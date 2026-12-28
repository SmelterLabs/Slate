<script lang="ts">
  import { safeColor } from '../lib/mdcore';
  import type { Section } from '../lib/types';
  import type { AlsoShowSetting } from '../lib/views';

  // The bar under a list page's toolbar that says where the cards on the board come from: the
  // list's own section first (on to start with; off hides the list's own cards, which it can be
  // only while another section is on, or the board would be empty), then every other section.
  let { options, own, setting, saving = false, onchange }: {
    /** A null count is not known yet. */
    options: { section: Section; count: number | null }[];
    own?: { section: Section; list: string; count: number | null };
    setting: AlsoShowSetting;
    saving?: boolean;
    onchange: (setting: AlsoShowSetting) => void;
  } = $props();

  function toggle(id: string) {
    const sections = setting.sections.includes(id)
      ? setting.sections.filter((section) => section !== id)
      : [...setting.sections, id];
    if (!saving) onchange(sections.length ? { ...setting, sections } : { sections, everyone: setting.everyone });
  }
  const anyOn = $derived(setting.sections.length > 0);
  const ownOn = $derived(!setting.hide_own);
  function toggleOwn() {
    if (saving || !anyOn) return;
    const { hide_own: _, ...rest } = setting;
    onchange(ownOn ? { ...rest, hide_own: true } : rest);
  }
</script>

{#if options.length}
  <div class="also-show" role="group" aria-label="Also show">
    <span class="label">Show cards from</span>
    {#if own}
      <button
        type="button"
        aria-pressed={ownOn}
        aria-disabled={saving || !anyOn || undefined}
        class="chip own"
        style:--chip={safeColor(own.section.color, 'var(--accent)')}
        title={!anyOn
          ? `${own.list}'s own cards. Switch on another section to be able to hide them.`
          : ownOn
            ? `Showing ${own.list}'s own cards. Click to hide them.`
            : `${own.list}'s own cards are hidden. Click to show them.`}
        onclick={toggleOwn}
      >
        {#if ownOn}<span class="tick" aria-hidden="true">✓</span>{:else}<span class="dot" aria-hidden="true"></span>{/if}
        {own.section.name} · {own.list} <span class="count">{own.count ?? '…'}</span>
      </button>
    {/if}
    {#each options as { section, count } (section.id)}
      {@const pressed = setting.sections.includes(section.id)}
      <button
        type="button"
        aria-pressed={pressed}
        aria-disabled={saving || undefined}
        disabled={!pressed && setting.sections.length >= 100}
        class="chip"
        style:--chip={safeColor(section.color, 'var(--accent)')}
        title={pressed ? `Showing ${section.name} here. Click to hide it.` : `Show ${section.name} cards on this board${count === null ? '' : ` (${count} open)`}`}
        onclick={() => toggle(section.id)}
      >
        {#if pressed}<span class="tick" aria-hidden="true">✓</span>{:else}<span class="dot" aria-hidden="true"></span>{/if}
        {section.name} <span class="count">{count ?? '…'}</span>
      </button>
    {/each}
    {#if setting.sections.length}
      <div class="audience" role="group" aria-label="Whose cards">
        <button
          type="button"
          aria-pressed={!setting.everyone}
          aria-disabled={saving || undefined}
          onclick={() => !saving && setting.everyone && onchange({ ...setting, everyone: false })}
        >Mine</button>
        <button
          type="button"
          aria-pressed={setting.everyone}
          aria-disabled={saving || undefined}
          onclick={() => !saving && !setting.everyone && onchange({ ...setting, everyone: true })}
        >Everyone</button>
      </div>
      <button type="button" class="clear" aria-disabled={saving || undefined} onclick={() => !saving && onchange({ sections: [], everyone: setting.everyone })}
        >Hide others</button
      >
    {/if}
  </div>
{/if}

<style>
  .also-show {
    display: flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.45rem;
    min-width: 0;
    overflow-x: auto;
    padding: 0.4rem 0.6rem;
    border: 1px solid var(--line);
    border-radius: 0.55rem;
    background: var(--panel);
    white-space: nowrap;
    font-size: 0.85rem;
  }
  .label {
    margin-inline-end: 0.2rem;
    font-weight: 600;
    color: var(--text);
  }
  .count {
    color: var(--muted);
  }
  button {
    display: inline-flex;
    flex: 0 0 auto;
    align-items: center;
    gap: 0.35rem;
    min-height: 1.9rem;
    padding: 0.15rem 0.6rem;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: transparent;
    color: var(--text);
    cursor: pointer;
  }
  /* Off: an outlined chip with the section's dot. On: filled with the section's colour. */
  .chip[aria-pressed='true'] {
    border-color: var(--chip);
    background: color-mix(in srgb, var(--chip) 24%, var(--panel));
    font-weight: 600;
  }
  .chip[aria-pressed='true'] .count {
    color: var(--text);
  }
  .tick {
    color: var(--chip);
    font-weight: 700;
  }
  .audience button[aria-pressed='true'] {
    border-color: var(--accent);
    background: var(--accent-soft);
    font-weight: 600;
  }
  button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -2px;
  }
  button:disabled {
    cursor: default;
    opacity: 0.6;
  }
  .dot {
    width: 0.6rem;
    height: 0.6rem;
    border-radius: 50%;
    background: var(--chip);
  }
  .audience {
    display: flex;
    gap: 0.2rem;
    padding-inline-start: 0.5rem;
    border-inline-start: 1px solid var(--line);
  }
  .clear {
    border-color: transparent;
    color: var(--muted);
    text-decoration: underline;
  }
</style>
