<script lang="ts">
  // The sparkle beside a new-task box: on, the configured model fills in the task from the
  // words (POST /items/ai); off, the box is plain quick add. One switch for every box here.
  // While an AI add is waiting on the model, the sparkle turns and the label says Working.
  import { board } from '../lib/store.svelte';
  import Icon from './Icon.svelte';

</script>

{#if board.aiReady}
  <button
    type="button"
    class="ai-toggle"
    class:on={board.aiAddOn}
    class:working={board.aiWorking > 0}
    aria-pressed={board.aiAddOn}
    aria-busy={board.aiWorking > 0}
    title={board.aiWorking > 0
      ? 'AI is filling in your task…'
      : board.aiAddOn
        ? 'AI add is on: describe the task and AI fills in the details. Click for plain quick add.'
        : 'AI add is off. Click to let AI fill in new tasks.'}
    onclick={() => board.setAiAdd(!board.aiAddOn)}
    ><span class="ai-spark"><Icon name="sparkle" /></span><span class="ai-label"
      >{board.aiWorking > 0 ? 'Working…' : 'AI'}</span
    ></button
  >
{/if}

<style>
  .ai-toggle {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    padding: 2px 7px;
    border: 1px solid var(--line);
    border-radius: 999px;
    background: transparent;
    color: var(--muted);
    font-size: 11px;
    cursor: pointer;
    flex: none;
  }
  .ai-toggle.on {
    color: var(--accent-ink);
    border-color: var(--accent);
    background: var(--accent-soft);
  }
  .ai-label {
    font-weight: 600;
  }
  .ai-spark {
    display: inline-flex;
  }
  .ai-toggle.working {
    animation: ai-glow 1.2s ease-in-out infinite;
  }
  .ai-toggle.working .ai-spark {
    animation: ai-spin 1.2s linear infinite;
  }
  @keyframes ai-spin {
    to {
      transform: rotate(360deg);
    }
  }
  @keyframes ai-glow {
    50% {
      box-shadow: 0 0 0 3px var(--accent-soft);
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .ai-toggle.working,
    .ai-toggle.working .ai-spark {
      animation: none;
    }
  }
</style>
