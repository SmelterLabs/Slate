<script lang="ts">
  // The agents answering on a page: one line each, with Clear, Retry and Dismiss wired to that
  // page. Above the page while the discussion panel is closed, and inside the panel's threads.
  import type { AgentTurn } from '../../lib/chat';
  import { docs } from '../../lib/docs.svelte';
  import AgentTurnStatus from '../AgentTurnStatus.svelte';

  let { docId, turns }: { docId: string; turns: AgentTurn[] } = $props();
</script>

<AgentTurnStatus
  {turns}
  onclear={(t) => docs.clearTurn(docId, t.thread_id, t.agent_id)}
  onretry={(t, who) => docs.retryTurn(docId, t.thread_id, who, t.state === 'expired')}
  ondismiss={(t) => docs.dismissTurn(docId, t.thread_id, t.agent_id)}
/>
