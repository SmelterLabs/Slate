<script lang="ts">
  import { trapFocus } from '../lib/focustrap';
  import Shortcuts from './Shortcuts.svelte';
  let { onclose }: { onclose: () => void } = $props();
</script>

<button class="drawer-scrim" aria-label="Close shortcuts" onclick={onclose}></button>
<div class="sheet" data-surface="modal" role="dialog" aria-modal="true" aria-label="Keyboard shortcuts" use:trapFocus={{ onescape: onclose }}>
  <h3>Keyboard shortcuts</h3>
  <Shortcuts />
</div>
