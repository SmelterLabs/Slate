import { describe, expect, it, vi } from 'vitest';
import { Slate } from '../../../clients/typescript/slate';

describe('TypeScript SDK Slate client workForever and attempts', () => {
  it('sends idempotent claim_id, forwards steering messages as seen, and finishes answered on stop', async () => {
    const calls: { method: string; path: string; body: unknown }[] = [];
    let nextCount = 0;

    const fakeFetch: typeof fetch = vi.fn(async (input, init) => {
      const url = new URL(String(input));
      const method = init?.method ?? 'GET';
      const path = url.pathname.replace(/^\/api\/v1/, '');
      const body = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ method, path, body });

      if (path === '/work/next') {
        nextCount += 1;
        if (nextCount === 1) {
          return new Response(
            JSON.stringify({
              work_kind: 'task',
              item: { id: 'I1', title: 'Draft update' },
              lease: {
                run_id: 'run-ts-1',
                item_id: 'I1',
                account_id: 'ag1',
                claimed_at: '2026-10-29T12:00:00Z',
                until: '2026-10-29T12:15:00Z',
              },
              why: 'assigned',
              asks: [],
              reply: null,
              unanswered_ask: false,
              last_failure: null,
              thread: null,
              list_note: null,
              context: [],
              remaining: 0,
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return new Response(JSON.stringify({ work_kind: null, item: null, lease: null, remaining: 0 }), {
          status: 200,
          headers: { 'content-type': 'application/json' } },
        );
      }

      if (path === '/work/I1/heartbeat') {
        return new Response(
          JSON.stringify({
            lease: {
              run_id: 'run-ts-1',
              item_id: 'I1',
              account_id: 'ag1',
              claimed_at: '2026-10-29T12:00:00Z',
              until: '2026-10-29T12:15:00Z',
            },
            messages: [
              {
                id: 'M1',
                item_id: 'I1',
                author_id: 'alex',
                body_md: 'Shorten the intro',
                created_at: '2026-10-29T12:01:00Z',
              },
            ],
            stop: { event_id: 'EV9', by: 'alex', at: '2026-10-29T12:01:05Z' },
            approvals: [],
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }

      if (path === '/work/I1/finish') {
        return new Response(JSON.stringify({ item: { id: 'I1', title: 'Draft update' } }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }

      if (path === '/items/I1/report') {
        return new Response(JSON.stringify({ id: 'I1', title: 'Draft update' }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        });
      }

      if (path === '/work/attempts') {
        return new Response(
          JSON.stringify([
            {
              kind: 'task',
              key: 'I1',
              state: 'working',
              run_digest: 'abc123',
              item_id: 'I1',
              channel: null,
              doc_id: null,
              thread_id: null,
              claimed_at: '2026-10-29T12:00:00Z',
              until: '2026-10-29T12:15:00Z',
              reconciliation_required: false,
            },
          ]),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }

      return new Response('{}', { status: 200 });
    }) as unknown as typeof fetch;

    const slate = new Slate('https://slate.example.com', 'tok', { fetch: fakeFetch });
    const attempts = await slate.attempts();
    expect(attempts).toHaveLength(1);
    expect(attempts[0].run_digest).toBe('abc123');

    const seenBodies: string[] = [];
    await slate.workForever(
      async (liveTask) => {
        await new Promise((stopped) => liveTask.signal.addEventListener('abort', stopped));
        expect(liveTask.stop?.by).toBe('alex');
        expect(liveTask.signal.aborted).toBe(true);
        return 'Stopped cleanly after reading steering';
      },
      {
        once: true,
        wait: 0,
        heartbeatMs: 10,
        onMessage: (m) => {
          seenBodies.push(m.body_md ?? '');
        },
      },
    );

    expect(seenBodies).toEqual(['Shorten the intro']);
    const nextCall = calls.find((c) => c.path === '/work/next')!;
    expect((nextCall.body as { claim_id?: string }).claim_id).toBeTruthy();

    const finishCall = calls.find((c) => c.path === '/work/I1/finish')!;
    expect(finishCall.body).toMatchObject({
      outcome: 'answered',
      run_id: 'run-ts-1',
    });

    // Empty review summary stays in review without throwing locally.
    await slate.review('I1', 'Drafted', '   ');
    const reportCall = calls.find((c) => c.path === '/items/I1/report')!;
    expect(reportCall.body).toEqual({ state: 'review', note: 'Drafted' });
  });
});
