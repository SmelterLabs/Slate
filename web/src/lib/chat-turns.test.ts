// @vitest-environment happy-dom
// The chat store's agent turns ("Agent is working…"): seeded from GET /channels, kept by the
// turn events, and never undone by a channel list fetched before an event. `fetch` is faked.
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Channel } from './chat';
import { chat } from './chat.svelte';
import payloads from './server-payloads.json';
import type { SlateEvent } from './types';

const channel = (over: Partial<Channel> = {}): Channel => ({
  key: 'list:L1',
  kind: 'list',
  name: 'Todo',
  list_id: 'L1',
  section_id: 'S1',
  position: 1,
  unread: 0,
  mentions: 0,
  last_message_id: null,
  last_message_at: null,
  agent_turns: [],
  ...over,
});

const ev = (type: string, after: Record<string, unknown>): SlateEvent => ({
  id: `E${Math.random()}`,
  type,
  item_id: null,
  subject_id: 'M1',
  actor_id: 'A1',
  source: 'api',
  field: null,
  before: null,
  after: { channel: 'list:L1', thread_id: null, ...after },
  session_ref: null,
  at: '2026-11-04T15:00:00Z',
});

function serve(body: unknown) {
  let release!: () => void;
  const gate = new Promise<void>((r) => (release = r));
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => {
      await gate;
      return new Response(JSON.stringify(body), { status: 200, headers: { 'content-type': 'application/json' } });
    }),
  );
  return release;
}

afterEach(() => {
  vi.unstubAllGlobals();
  chat.turns = {};
});

describe('chat store agent turns', () => {
  it('seeds from the channel list, then follows the events', async () => {
    const release = serve([channel({ agent_turns: [{ agent_id: 'A1', thread_id: null, state: 'working' }] })]);
    release();
    await chat.refreshChannels();
    expect(chat.turns['list:L1']).toEqual([{ agent_id: 'A1', thread_id: null, state: 'working' }]);

    const done = ev('message.agent_turn', { agent: 'A1', state: 'done', pending: false });
    chat.applyTurn(done);
    chat.applyTurn(done);
    expect(chat.turns['list:L1']).toEqual([]);

    const wake = ev('message.mentioned_agent', { for: ['A1'], queued: [] });
    chat.applyTurn(wake);
    chat.applyTurn(wake);
    expect(chat.turns['list:L1'].map((t) => t.state)).toEqual(['waiting']);
    chat.applyTurn(ev('message.agent_turn', { agent: 'A1', state: 'started' }));
    expect(chat.turns['list:L1'].map((t) => t.state)).toEqual(['working']);
  });

  it('the channel list fetched after a mention does not take away "can’t answer here"', async () => {
    chat.applyTurn({ ...ev('message.mentioned_agent', {}), after: { ...payloads['message.mentioned_agent'].after, channel: 'list:L1' } });
    const open = [{ agent_id: 'OTHER_AGENT', thread_id: null, state: 'waiting' as const }];
    serve([channel({ agent_turns: open })])();
    await chat.refreshChannels();
    expect(chat.turns['list:L1'].map((t) => [t.agent_id, t.state]).sort()).toEqual([
      ['MY_AGENT', 'unsupported'],
      ['OTHER_AGENT', 'waiting'],
    ]);
  });

  it('what one agent does while the list loads does not hide another at work', async () => {
    const at = (agent_id: string) => ({ agent_id, thread_id: null, state: 'working' as const });
    const release = serve([channel({ agent_turns: [at('A1'), at('A3')] })]);
    const refresh = chat.refreshChannels();
    chat.applyTurn(ev('message.agent_turn', { agent: 'A2', state: 'started' }));
    chat.applyTurn(ev('message.agent_turn', { agent: 'A3', state: 'done' }));
    release();
    await refresh;
    expect(chat.turns['list:L1'].map((t) => t.agent_id)).toEqual(['A1', 'A2']);
  });

  describe('a notice cleared while the list loads', () => {
    const mention = () =>
      chat.applyTurn({ ...ev('message.mentioned_agent', {}), after: { ...payloads['message.mentioned_agent'].after, channel: 'list:L1' } });
    const clear = async () => chat.dismissTurn('list:L1', null, 'MY_AGENT');
    const retry = () => chat.retryTurn('list:L1', null, { id: 'MY_AGENT', handle: 'my-agent' }, false);
    const seen = () => chat.turns['list:L1'].map((t) => `${t.agent_id}/${t.state}`).sort();
    const others = ['A3/working', 'OTHER_AGENT/waiting'];

    /** A list that is on its way, answered only by `land`; a message posted meanwhile is taken at once. */
    function refreshing() {
      const release = serve([channel({
        agent_turns: [
          { agent_id: 'OTHER_AGENT', thread_id: null, state: 'waiting' },
          { agent_id: 'A3', thread_id: null, state: 'working' },
        ],
      })]);
      const list = fetch;
      vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) =>
        init?.method === 'POST' ? Promise.resolve(new Response(JSON.stringify({ id: 'M2', channel: 'list:L1' }))) : list(url, init)));
      const refresh = chat.refreshChannels();
      return async () => (release(), await refresh);
    }

    it.each([['Clear', clear], ['Retry', retry]])('%s: it stays gone, the others stay, and a new mention shows again', async (_, press) => {
      const land = refreshing();
      mention();
      expect(seen()).toContain('MY_AGENT/unsupported');
      await press();
      expect(seen()).not.toContain('MY_AGENT/unsupported');
      await land();
      expect(seen()).toEqual(others);
      mention();
      expect(seen()).toEqual([...others, 'MY_AGENT/unsupported'].sort());
    });

    it.each([['Clear', clear], ['Retry', retry]])('%s: a mention after it, still before the list lands, shows', async (_, press) => {
      const land = refreshing();
      mention();
      await press();
      mention();
      await land();
      expect(seen()).toEqual([...others, 'MY_AGENT/unsupported'].sort());
    });
  });

  // One agent in one thread: what the list says of it, against what happened while the list was on
  // its way (docs/chat.md, "Race"). Clear and Retry take away a notice, which no list carries, so
  // what the list says shows. A turn event is newer than the list, so it wins.
  describe('one agent’s line once the list lands', () => {
    const me = { agent_id: 'MY_AGENT', thread_id: null };
    const mention = () =>
      chat.applyTurn({ ...ev('message.mentioned_agent', {}), after: { ...payloads['message.mentioned_agent'].after, channel: 'list:L1' } });
    const turn = (state: string) => chat.applyTurn(ev('message.agent_turn', { agent: 'MY_AGENT', state }));
    const clear = () => chat.dismissTurn('list:L1', null, 'MY_AGENT');
    const retry = () => chat.retryTurn('list:L1', null, { id: 'MY_AGENT', handle: 'my-agent' }, false);
    const listed = ['nothing', 'waiting', 'working', 'expired'] as const;
    const asListed = [...listed];
    /** What happened, whether the notice was there before the list was asked for, the line expected
     * for each of `listed`; null where the rules do not say (a notice and an open turn at once). */
    const table: [string, boolean, () => unknown, (string | null)[]][] = [
      ['Clear', true, clear, asListed],
      ['Retry on the notice', true, retry, asListed],
      ['a mention it cannot take, then Clear', false, () => (mention(), clear()), asListed],
      ['a mention it cannot take, then Retry', false, () => (mention(), retry()), asListed],
      ['a mention it cannot take, twice, then Clear', false, () => (mention(), mention(), clear()), asListed],
      ['a mention it cannot take', false, mention, ['unsupported', null, null, null]],
      ['started', false, () => turn('started'), ['working', 'working', 'working', 'working']],
      ['expired', false, () => turn('expired'), ['expired', 'expired', 'expired', 'expired']],
      ['finished', false, () => turn('done'), ['nothing', 'nothing', 'nothing', 'nothing']],
    ];
    const pairs = table.flatMap(([what, before, act, lines]) =>
      listed.flatMap((says, i) => (lines[i] ? [[what, says, lines[i], before, act] as const] : [])));

    it.each(pairs)('%s, and the list says %s: %s', async (_what, says, line, before, act) => {
      if (before) mention();
      const release = serve([channel({ agent_turns: says === 'nothing' ? [] : [{ ...me, state: says }] })]);
      const list = fetch;
      vi.stubGlobal('fetch', vi.fn((url: string, init?: RequestInit) =>
        init?.method === 'POST' ? Promise.resolve(new Response(JSON.stringify({ id: 'M2', channel: 'list:L1' }))) : list(url, init)));
      const refresh = chat.refreshChannels();
      await act();
      release();
      await refresh;
      const mine = chat.turns['list:L1'].filter((t) => t.agent_id === 'MY_AGENT');
      expect(mine.map((t) => t.state)).toEqual(line === 'nothing' ? [] : [line]);
    });
  });

  it('a channel list fetched before a turn event does not undo it', async () => {
    const release = serve([channel({ agent_turns: [{ agent_id: 'A1', thread_id: null, state: 'waiting' }] })]);
    const refresh = chat.refreshChannels();
    chat.applyTurn(ev('message.agent_turn', { agent: 'A1', state: 'started' }));
    release();
    await refresh;
    expect(chat.turns['list:L1'].map((t) => t.state)).toEqual(['working']);
  });
});
