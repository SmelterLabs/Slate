<script lang="ts">
  // Tags: chips plus an input that autocompletes from /tags. Enter adds the highlighted
  // suggestion, or creates the typed tag (Slate creates unknown tags on PATCH). Backspace on an
  // empty input removes the last tag. Every change is one PATCH of the whole set, and the
  // chips show the set last sent (`savedSet`). The suggestions are picked with the arrow keys or
  // the mouse, never Tab stops: the list closes a moment after the input loses focus, and a
  // suggestion holding focus would vanish under it.
  import { placePopover, portal } from '../lib/popover';
  import { savedSet } from '../lib/savedset.svelte';
  import { board } from '../lib/store.svelte';
  import TagPill from './TagPill.svelte';

  let { tags, onchange, maxTags = Infinity, float = false }: {
    tags: string[];
    onchange: (tags: string[]) => void | Promise<unknown>;
    maxTags?: number;
    /** Portal the suggestion list under `<body>` so narrow/clipped Table cells never clip it. */
    float?: boolean;
  } = $props();

  let text = $state('');
  let focused = $state(false);
  let active = $state(0);
  let picked = $state(false);
  let wrap = $state<HTMLSpanElement | null>(null);
  let suggestEl = $state<HTMLUListElement | null>(null);
  let pos = $state<{ top: number; left: number } | null>(null);
  const edited = savedSet(() => tags, (next) => onchange(next));
  const shown = $derived(edited.now);

  const typed = $derived(text.trim().replace(/^#/, '').toLowerCase());
  const suggestions = $derived(
    board.tags
      .map((t) => t.name)
      .filter((n) => !shown.includes(n) && (!typed || n.includes(typed)))
      .sort((a, b) => Number(!a.startsWith(typed)) - Number(!b.startsWith(typed)) || a.localeCompare(b))
      .slice(0, 8),
  );
  const showSuggest = $derived(focused && (suggestions.length > 0 || !!typed));

  $effect(() => {
    void suggestions.length;
    void typed;
    if (!float || !showSuggest || !wrap || !suggestEl) {
      pos = null;
      return;
    }
    const anchor = wrap;
    const list = suggestEl;
    const update = () => {
      // Anchor directly to the input on phones too so the on-screen keyboard never hides it.
      pos = placePopover(anchor, list, 'left', { allowPhone: true });
    };
    update();
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(update);
    ro.observe(list);
    return () => ro.disconnect();
  });

  function add(name: string) {
    const t = name.trim().replace(/^#/, '').toLowerCase();
    if (t && shown.length < maxTags && !shown.includes(t)) void edited.set([...shown, t]);
    text = '';
    active = 0;
    picked = false;
  }

  function onKey(e: KeyboardEvent) {
    if (e.key === 'Enter') {
      e.preventDefault();
      // The typed text, unless the arrow keys picked a suggestion.
      add(picked ? (suggestions[active] ?? '') : typed);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      active = picked ? Math.min(active + 1, suggestions.length - 1) : 0;
      picked = suggestions.length > 0;
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      active = Math.max(active - 1, 0);
      picked = suggestions.length > 0;
    } else if (e.key === 'Backspace' && !text && shown.length) {
      void edited.set(shown.slice(0, -1));
    } else if (e.key === 'Escape' && text) {
      e.stopPropagation();
      text = '';
    }
  }
</script>

<div class="tag-editor">
  {#each shown as t (t)}
    <TagPill name={t}
      ><button class="x" aria-label="Remove tag {t}" onclick={() => void edited.set(shown.filter((x) => x !== t))}
        >×</button
      ></TagPill
    >
  {/each}
  <span class="autocomplete" bind:this={wrap}>
    <input
      class="tiny"
      aria-label="Add tag"
      placeholder="+ tag"
      autocomplete="off"
      bind:value={text}
      onfocus={() => {
        focused = true;
        void board.loadTags();
      }}
      onblur={() => setTimeout(() => (focused = false), 150)}
      oninput={() => {
        active = 0;
        picked = false;
      }}
      onkeydown={onKey}
    />
    {#if showSuggest}
      <ul
        class="suggest"
        class:floating={float}
        role="listbox"
        aria-label="Tag suggestions"
        bind:this={suggestEl}
        use:portal={float}
        style:top={float && pos ? `${pos.top}px` : undefined}
        style:left={float && pos ? `${pos.left}px` : undefined}
      >
        {#each suggestions as s, i (s)}
          <li role="option" aria-selected={picked && i === active}>
            <button tabindex="-1" onmousedown={(e) => e.preventDefault()} onclick={() => add(s)}>#{s}</button>
          </li>
        {/each}
        {#if typed && !suggestions.includes(typed) && !shown.includes(typed)}
          <li role="option" aria-selected={false}>
            <button tabindex="-1" onmousedown={(e) => e.preventDefault()} onclick={() => add(typed)}
              >Create #{typed}</button
            >
          </li>
        {/if}
      </ul>
    {/if}
  </span>
</div>
