<script lang="ts">
  // Settings → Appearance: the theme (light, dark, or follow the system) and the style (Classic
  // or Quiet glass). Both are saved on the account, so every device shows the same. Each style
  // is picked from a small picture of itself, drawn here in fixed colours on purpose: the
  // picture has to show a style the board is not wearing.
  import { board } from '../../lib/store.svelte';
  import type { Style, Theme } from '../../lib/theme';
  import type { FeatureKey } from '../../lib/types';

  const FEATURES: { key: FeatureKey; name: string; about: string }[] = [
    { key: 'favorites', name: 'Favorites bar', about: 'Pin lists, sections, views and tasks into the top header bar.' },
    { key: 'also_show', name: 'Cross-section cards (Also show)', about: 'Pull cards from other sections onto a list board.' },
    { key: 'decide', name: 'Weekly Decide sweep', about: 'Review aging overdue tasks on My Work with a weekly sweep panel.' },
    { key: 'later', name: 'Later group', about: 'Fold far-out tasks into a separate Later group on boards and lists.' },
    { key: 'reference_lists', name: 'Reference lists', about: 'Mark lists as non-work reference material excluded from open/overdue counts.' },
    { key: 'kiosk', name: 'Monitor (kiosk) mode', about: 'Read-only wallboard mode (?kiosk=1) available from the command palette.' },
  ];

  const THEMES: [Theme, string][] = [
    ['auto', 'Auto'],
    ['light', 'Light'],
    ['dark', 'Dark'],
  ];
  const STYLES: { key: Style; name: string; about: string }[] = [
    { key: 'classic', name: 'Classic', about: 'Solid panels, drawn borders and bold colour chips.' },
    { key: 'glass', name: 'Quiet glass', about: 'See-through rounded panes on a softly lit page, with frosted menus.' },
  ];
</script>

<section class="work-page appearance" aria-label="Appearance">
  <header class="work-head">
    <div>
      <h1>Appearance</h1>
      <p class="muted">How Slate looks for you, on every device you sign in on.</p>
    </div>
  </header>

  <div class="set-group">
    <h2>Theme</h2>
    <p class="muted small">Auto follows your device's light or dark setting.</p>
    <div class="seg" role="group" aria-label="Theme">
      {#each THEMES as [t, label] (t)}
        <button class:on={board.theme === t} aria-pressed={board.theme === t} onclick={() => board.setTheme(t)}>{label}</button>
      {/each}
    </div>
  </div>

  <div class="set-group">
    <h2>Style</h2>
    <p class="muted small">Both styles come in light and dark.</p>
    <div class="styles" role="group" aria-label="Style">
      {#each STYLES as s (s.key)}
        <button
          class="style-pick"
          class:on={board.style === s.key}
          aria-pressed={board.style === s.key}
          aria-label={s.name}
          aria-describedby="style-about-{s.key}"
          onclick={() => board.setStyle(s.key)}
        >
          <span class="shot shot-{s.key}" aria-hidden="true">
            <span class="shot-side"><i></i><i></i><i></i></span>
            <span class="shot-col"><b></b><b></b></span>
            <span class="shot-col"><b></b></span>
          </span>
          <span class="style-name">{s.name}</span>
          <span class="muted small" id="style-about-{s.key}">{s.about}</span>
        </button>
      {/each}
    </div>
  </div>
  <div class="set-group">
    <div class="feat-head">
      <div>
        <h2>Workspace features</h2>
        <p class="muted small">Keep the board calm by default, or turn on power workflows as you need them.</p>
      </div>
      <div class="feat-bulk">
        <button type="button" class="link small" onclick={() => board.setAllFeatures(true)}>Enable all</button>
        <button type="button" class="link small" onclick={() => board.setAllFeatures(false)}>Calm defaults</button>
      </div>
    </div>
    <div class="feat-list" role="group" aria-label="Workspace features">
      {#each FEATURES as f (f.key)}
        {@const on = board.featureEnabled(f.key)}
        <label class="feat-row" data-feature={f.key}>
          <input
            type="checkbox"
            role="switch"
            checked={on}
            onchange={(e) => board.setFeature(f.key, e.currentTarget.checked)}
          />
          <span class="feat-text">
            <span class="feat-name">{f.name}</span>
            <span class="muted small">{f.about}</span>
          </span>
        </label>
      {/each}
    </div>
  </div>
</section>

<style>
  .appearance {
    display: flex;
    flex-direction: column;
    gap: 22px;
    max-width: 640px;
  }
  .set-group {
    display: flex;
    flex-direction: column;
    gap: 8px;
    align-items: flex-start;
  }
  .set-group h2 {
    font-size: var(--fs-lg);
  }
  .set-group p {
    margin: 0;
  }
  .styles {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 12px;
    width: 100%;
  }
  .style-pick {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding: 10px;
    text-align: left;
    border: 2px solid var(--line);
    border-radius: var(--radius-lg);
    background: var(--card);
  }
  .style-pick:hover {
    border-color: var(--line-strong);
  }
  .style-pick.on {
    border-color: var(--accent);
  }
  .style-name {
    font-weight: 600;
  }
  .feat-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    width: 100%;
    flex-wrap: wrap;
  }
  .feat-bulk {
    display: inline-flex;
    gap: 10px;
    align-items: center;
  }
  .feat-list {
    display: flex;
    flex-direction: column;
    gap: 8px;
    width: 100%;
  }
  .feat-row {
    display: flex;
    align-items: flex-start;
    gap: 10px;
    padding: 10px 12px;
    border: var(--border-card);
    border-radius: var(--radius);
    background: var(--surface-card);
    cursor: pointer;
  }
  .feat-row input {
    margin-top: 2px;
    flex: none;
  }
  .feat-text {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .feat-name {
    font-weight: 600;
  }

  /* The picture: a sidebar and two columns of cards, in the style it stands for. */
  .shot {
    display: grid;
    grid-template-columns: 26% 1fr 1fr;
    gap: 7px;
    height: 104px;
    padding: 8px;
    border-radius: 9px;
    overflow: hidden;
  }
  .shot-side,
  .shot-col {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .shot-side {
    margin: -8px 0 -8px -8px;
    padding: 10px 7px;
  }
  .shot-side i {
    height: 6px;
    border-radius: 3px;
  }
  .shot-side i:first-child {
    width: 70%;
  }
  .shot-col b {
    height: 30px;
  }
  .shot-col b:nth-child(2) {
    height: 22px;
  }

  .shot-classic {
    background: #16171b;
  }
  .shot-classic .shot-side {
    background: #1c1d22;
    border-right: 1px solid #2f3138;
  }
  .shot-classic .shot-side i {
    background: #3b3e46;
  }
  .shot-classic .shot-side i:first-child {
    background: #8b7cf8;
  }
  .shot-classic .shot-col b {
    background: #24262c;
    border: 1px solid #3b3e46;
    border-left: 3px solid #ff9f43;
    border-radius: 4px;
  }
  .shot-glass {
    background:
      radial-gradient(90% 120% at 0% 0%, rgb(144 128 248 / 0.45), transparent 75%),
      radial-gradient(80% 100% at 100% 100%, rgb(111 155 255 / 0.3), transparent 75%), #15141d;
  }
  .shot-glass .shot-side {
    background: rgb(255 255 255 / 0.05);
  }
  .shot-glass .shot-side i {
    background: rgb(255 255 255 / 0.14);
  }
  .shot-glass .shot-side i:first-child {
    background: rgb(144 128 248 / 0.7);
  }
  .shot-glass .shot-col b {
    background: rgb(255 255 255 / 0.1);
    box-shadow: inset 0 1px 0 rgb(255 255 255 / 0.2);
    border-radius: 8px;
  }
  :global(:root[data-scheme='light']) .shot-classic {
    background: #ffffff;
  }
  :global(:root[data-scheme='light']) .shot-classic .shot-side {
    background: #f8f9fb;
    border-right-color: #e3e5e9;
  }
  :global(:root[data-scheme='light']) .shot-classic .shot-side i {
    background: #d0d4da;
  }
  :global(:root[data-scheme='light']) .shot-classic .shot-side i:first-child {
    background: #7b68ee;
  }
  :global(:root[data-scheme='light']) .shot-classic .shot-col b {
    background: #ffffff;
    border-color: #d0d4da;
    border-left-color: #ff9f43;
  }
  :global(:root[data-scheme='light']) .shot-glass {
    background:
      radial-gradient(90% 120% at 0% 0%, rgb(123 104 238 / 0.42), transparent 75%),
      radial-gradient(80% 100% at 100% 100%, rgb(76 141 255 / 0.36), transparent 75%), #e9ebf3;
  }
  :global(:root[data-scheme='light']) .shot-glass .shot-side {
    background: rgb(255 255 255 / 0.4);
  }
  :global(:root[data-scheme='light']) .shot-glass .shot-side i {
    background: rgb(31 35 41 / 0.14);
  }
  :global(:root[data-scheme='light']) .shot-glass .shot-side i:first-child {
    background: rgb(123 104 238 / 0.75);
  }
  :global(:root[data-scheme='light']) .shot-glass .shot-col b {
    background: rgb(255 255 255 / 0.6);
    box-shadow:
      inset 0 1px 0 #ffffff,
      0 4px 10px -6px rgb(40 40 90 / 0.35);
  }
</style>
