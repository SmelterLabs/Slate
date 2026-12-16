<script lang="ts">
  // Chat wrapper around the shared AgentTurnStatus component: wires Clear, Retry, and Dismiss
  // to the chat store for one channel (or one of its threads).
  import type { AgentTurn } from '../../lib/chat';
  import { chat } from '../../lib/chat.svelte';
  import AgentTurnStatus from '../AgentTurnStatus.svelte';

  let { turns, channel }: { turns: AgentTurn[]; channel: string } = $props();
</script>

<AgentTurnStatus
  {turns}
  onclear={(t) => chat.clearTurn(channel, t.thread_id, t.agent_id)}
  onretry={(t, who) => chat.retryTurn(channel, t.thread_id, who, t.state === 'expired')}
  ondismiss={(t) => chat.dismissTurn(channel, t.thread_id, t.agent_id)}
/>
