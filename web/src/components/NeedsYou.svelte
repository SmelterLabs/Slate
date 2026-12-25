<script lang="ts">
  // The "Needs you" label on a card, List row or Table row in the viewer's Needs you: the same rule
  // as the pill and the sidebar count (board.needFor). It takes its tone from the `.needs-me`
  // element it sits in (board.css), counts the questions open for the viewer when there is more
  // than one, and says why in its tooltip.
  import { needLabel, type Need } from '../lib/attention';
  import { board } from '../lib/store.svelte';
  import type { Item } from '../lib/types';

  let { item, need }: { item: Item; need: Need } = $props();

  const questions = $derived.by(() => {
    const me = board.me?.account.id;
    const asks = (item.open_asks ?? []).filter((id) => id === me).length;
    if (!item.ask || item.waiting_on_account_id !== me) return asks;
    // The structured Ask is already one of the open comments.
    const open = item.ask.questions.filter((q) => !q.answer && q.status !== 'answered').length;
    return Math.max(0, asks - 1) + open;
  });
</script>

<span class="needs-you" title={needLabel(need, board.me?.account.display_name)} data-needs-you={need}
  >Needs you{#if questions > 1}&nbsp;· {questions} questions{/if}</span
>
