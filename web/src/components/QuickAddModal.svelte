<script lang="ts">
  // Global Quick Add modal: opened by `c` or Command Palette "New task" from any page
  // (My Work, Inbox, Chat, Docs, or any board/list/table).
  import { trapFocus } from '../lib/focustrap';
  import { board } from '../lib/store.svelte';
  import Icon from './Icon.svelte';
  import QuickAddBar from './QuickAddBar.svelte';

  let { onclose }: { onclose: () => void } = $props();
</script>

<button class="palette-scrim" aria-label="Close quick add" tabindex="-1" onclick={onclose}></button>
<div
  class="qa-modal"
  role="dialog"
  aria-modal="true"
  aria-label="New task"
  use:trapFocus={{ onescape: onclose }}
>
  <header class="qa-modal-head">
    <h2>New task</h2>
    <button type="button" class="icon small" aria-label="Close" title="Close (Esc)" onclick={onclose}>
      <Icon name="x" size={16} />
    </button>
  </header>
  <QuickAddBar scope={board.selection} viewKey={board.active.key} autofocus modal onsubmitdone={onclose} />
</div>

<style>
  .qa-modal {
    position: fixed;
    top: min(16vh, 130px);
    left: 50%;
    transform: translateX(-50%);
    width: min(620px, calc(100vw - 24px));
    background: var(--panel);
    border: 1px solid var(--line-strong, var(--line));
    border-radius: 12px;
    box-shadow: var(--shadow-modal);
    padding: 14px 16px 16px;
    z-index: 65;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .qa-modal-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .qa-modal-head h2 {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
    color: var(--text);
  }
</style>
