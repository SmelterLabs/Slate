// @vitest-environment happy-dom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Doc } from './docs';
import payloads from './server-payloads.json';
import type { SlateEvent } from './types';

const mocks = vi.hoisted(() => ({
  board: { token: 'test-only', me: { account: { id: 'Alice' } } as { account: { id: string } } | null,
    flash: vi.fn(), fail: vi.fn(), onEvent: vi.fn(() => () => {}), onSignOut: vi.fn<(fn: () => void) => void>() },
  get: vi.fn(), patch: vi.fn(), post: vi.fn(),
}));
vi.mock('./store.svelte', () => ({ board: mocks.board }));
vi.mock('./api', () => ({ ...mocks, api: vi.fn(), authHeaders: vi.fn(), SILENCE_MS: 20_000,
  ApiError: class extends Error { constructor(public status: number) { super(String(status)); } },
}));
const initial = (id = 'A', body = 'Original') => ({ id, title: 'Title', body_md: body, icon: null, revision: 1, missing_tasks: [] }) as unknown as Doc;
async function settle() { for (let i = 0; i < 12; i++) await Promise.resolve(); }
function deferred<T>() {
  let resolve!: (v: T) => void; let reject!: (e: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}
let docs: typeof import('./docs.svelte').docs;
let ApiError: typeof import('./api').ApiError;
let recordResponseHeaders: typeof import('./cursor').recordResponseHeaders;
beforeEach(async () => {
  vi.resetModules(); vi.clearAllMocks(); vi.useFakeTimers(); localStorage.clear();
  mocks.board.me = { account: { id: 'Alice' } };
  mocks.get.mockImplementation(async (p: string) => p.endsWith('/activity') ? { comments: [], events: [] } : p === '/docs' ? [] : initial(p.split('/').at(-1)));
  mocks.patch.mockImplementation(async (_: string, body: object) => ({ ...initial(), ...body, revision: 2 }));
  ({ docs } = await import('./docs.svelte'));
  ({ ApiError } = await import('./api'));
  ({ recordResponseHeaders } = await import('./cursor'));
});
afterEach(() => { docs.stop(); vi.useRealTimers(); vi.unstubAllGlobals(); });

function switchAccount() {
  // Real App's 401 -> signOut -> effect cleanup -> token sign-in lifecycle, no reload.
  mocks.board.me = null; docs.stop();
  mocks.board.me = { account: { id: 'Bob' } }; docs.start();
}

describe('document identity and asynchronous ownership', () => {
  it('returning to the index while a document is loading clears loading and ignores the old response', async () => {
    const late = deferred<Doc>(); mocks.get.mockReturnValue(late.promise);
    const opening = docs.open('A'); await settle();
    await docs.open(null); expect(docs.loading).toBe(false);
    late.resolve(initial()); await opening; expect(docs.current).toBeNull();
  });
  it('an upload finishing after signOut cannot return the departed document to the next identity', async () => {
    await docs.open('A');
    mocks.post.mockResolvedValue(initial('file'));
    const late = deferred<Response>(); vi.stubGlobal('fetch', vi.fn(() => late.promise));
    const creating = docs.createFile({}, new File(['private'], 'file.txt'), 'note'); await settle();
    switchAccount(); late.resolve(new Response(JSON.stringify({id: 'revision', revision_no: 1})));
    expect(await creating).toBeNull(); expect(mocks.post).toHaveBeenCalledTimes(1);
  });
  it('a repeated open of the current route does not invalidate its pending discussion load', async () => {
    const activity = deferred<any>();
    mocks.get.mockImplementation(async (p: string) => p.endsWith('/activity') ? activity.promise : initial());
    await docs.open('A'); await docs.open('A');
    activity.resolve({comments: [{id: 'thread'}], events: []}); await settle();
    expect(docs.comments).toEqual([{id: 'thread'}]);
  });
  it('pending create completion cannot add a previous account document to the index', async () => {
    await docs.open('A');
    const late = deferred<Doc>(); mocks.post.mockReturnValue(late.promise);
    const creating = docs.create({title: 'Private'});
    switchAccount(); late.resolve(initial('private'));
    expect(await creating).toBeNull(); expect(docs.list).toEqual([]);
  });
  it('reauthorizes the same route after 401; does not expose or re-key departing text', async () => {
    await docs.open('A'); docs.edit({ body_md: 'Alice private draft' });
    switchAccount();
    mocks.get.mockRejectedValue(new ApiError(403, 'Denied'));
    await docs.open('A');
    expect(docs.current).toBeNull(); expect(docs.draft).toBeNull();
    docs.edit({ body_md: 'Bob must not edit cached Alice content' });
    expect(localStorage.getItem('slate.doc-draft:Bob:A')).toBeNull();
    expect(JSON.parse(localStorage.getItem('slate.doc-draft:Alice:A')!).body_md).toBe('Alice private draft');
    expect(mocks.patch).not.toHaveBeenCalled();
  });
  it('invalidates synchronously before signOut clears identity (no body-bearing event)', async () => {
    await docs.open('A'); docs.edit({ body_md: 'Alice draft' });
    expect(mocks.board.onSignOut).toHaveBeenCalledOnce();
    mocks.board.onSignOut.mock.calls[0][0]();
    expect(docs.current).toBeNull(); expect(docs.list).toEqual([]);
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toContain('Alice draft');
  });
  it('ignores an obsolete failed open and its finally while the next open is pending', async () => {
    const a = deferred<Doc>(); const b = deferred<Doc>();
    mocks.get.mockImplementation(async (p: string) => p === '/docs/A' ? a.promise : p.endsWith('/activity') ? {comments: [], events: []} : b.promise);
    const first = docs.open('A'); await settle();
    const second = docs.open('B'); await settle();
    a.reject(new ApiError(404, 'Missing')); await first;
    expect(docs.loading).toBe(true); expect(docs.missing).toBe(false);
    b.resolve(initial('B')); await second;
    expect(docs.current?.id).toBe('B');
  });
  it('ignores an obsolete 404 after the next open succeeds', async () => {
    const a = deferred<Doc>();
    mocks.get.mockImplementation(async (p: string) => p === '/docs/A' ? a.promise : p.endsWith('/activity') ? {comments: [], events: []} : initial('B'));
    const first = docs.open('A'); await settle(); await docs.open('B');
    a.reject(new ApiError(404, 'Missing')); await first;
    expect(docs.current?.id).toBe('B'); expect(docs.missing).toBe(false);
  });
  it('late index, templates and activity cannot repopulate the next account', async () => {
    await docs.open('A');
    const late = deferred<any>(); mocks.get.mockReturnValue(late.promise);
    const jobs = [docs.load(), docs.loadTemplates(), docs.loadActivity('A')];
    mocks.get.mockImplementation(async (p: string) => p.endsWith('/activity') ? {comments: [], events: []} : p === '/docs' ? [] : initial('A', 'Bob text'));
    switchAccount(); await docs.open('A');
    late.resolve({ comments: [{ body_md: 'Alice secret' }], events: [] }); await Promise.all(jobs);
    expect(docs.comments).toEqual([]); expect(docs.list).toEqual([]); expect(docs.templates).toEqual([]);
  });
  it.each(['success', 'failure'] as const)('late save %s and a waiting flush cannot mutate or write as the next account', async result => {
    await docs.open('A'); docs.edit({body_md: 'Alice sent'});
    const late = deferred<Doc>(); mocks.patch.mockReturnValueOnce(late.promise);
    const saving = docs.flush(); const waiting = docs.flush();
    switchAccount(); await docs.open('A');
    docs.edit({body_md: 'Bob own draft'});
    if (result === 'success') late.resolve({...initial(), body_md: 'Alice sent', revision: 2});
    else late.reject(new ApiError(409, 'Conflict'));
    await Promise.all([saving, waiting]);
    expect(docs.current?.body_md).toBe('Original'); expect(docs.draft?.body_md).toBe('Bob own draft');
    expect(docs.phase).toBe('pending'); expect(mocks.patch).toHaveBeenCalledTimes(1);
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toContain('Alice sent');
  });
});

describe('undo and recovery', () => {
  it('removes abandoned recovery immediately when editing back to clean', async () => {
    await docs.open('A'); docs.edit({body_md: 'Abandoned'}); docs.edit({body_md: 'Original'});
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toBeNull();
    await docs.flush(); expect(mocks.patch).not.toHaveBeenCalled();
    await docs.open('B'); await docs.open('A');
    expect(docs.draft?.body_md).toBe('Original'); expect(docs.phase).toBe('idle');
  });
  it('keeps undo during an in-flight save and writes the undo against the acknowledged revision', async () => {
    await docs.open('A'); docs.edit({body_md: 'Sent edit'});
    const late = deferred<Doc>(); mocks.patch.mockReturnValueOnce(late.promise);
    const saving = docs.flush(); docs.edit({body_md: 'Original'});
    expect(JSON.parse(localStorage.getItem('slate.doc-draft:Alice:A')!).body_md).toBe('Original');
    late.resolve({...initial(), body_md: 'Sent edit', revision: 2}); await saving; await docs.flush();
    expect(mocks.patch.mock.calls[1][1]).toEqual({body_md: 'Original', base_revision: 2});
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toBeNull();
  });
});

describe('a save and its own live event', () => {
  const row = (d: Doc) => ({ id: d.id, title: d.title, revision: d.revision }) as unknown as Doc;
  /** A server answer that includes every event up to `cursor`. */
  function answer(changes: Partial<Doc>, cursor: string): Doc {
    const d = { ...initial(), ...changes };
    recordResponseHeaders(d, new Headers({ 'x-slate-cursor': cursor }));
    return d;
  }
  const event = (id: string, changes: Partial<SlateEvent> = {}) => ({
    id, type: 'doc.updated', subject_id: 'A', item_id: null, actor_id: 'Alice', source: 'ui', field: 'body_md',
    before: { version_no: 1, chars: 8 }, after: { version_no: 1, chars: 5 }, session_ref: null, at: '2026-11-04T15:00:00Z', ...changes,
  }) as SlateEvent;
  const hear = (ev: SlateEvent) => (mocks.board.onEvent.mock.calls as unknown as [(ev: SlateEvent) => void][])[0][0](ev);
  const reads = () => mocks.get.mock.calls.map(([path]) => path);
  /** The page on the server, which a read answers with from now on. */
  function serve(page: Doc, list: Doc[] = [row(page)]) {
    mocks.get.mockImplementation(async (p: string) => p.endsWith('/activity') ? { comments: [], events: [] } : p === '/docs' ? list : page);
  }
  async function start() {
    serve(initial());
    docs.start(); await docs.open('A'); await vi.advanceTimersByTimeAsync(1000);
    mocks.get.mockClear();
  }

  it.each(['before', 'after'])('reads nothing back when the event arrives %s the answer', async (when) => {
    await start();
    docs.comments = [{ id: 'C', anchor_page_revision: 1, outdated: false }, { id: 'NEW', anchor_page_revision: 2, outdated: false }] as typeof docs.comments;
    const late = deferred<Doc>(); mocks.patch.mockReturnValueOnce(late.promise);
    docs.edit({ body_md: 'Typed', title: 'Renamed' });
    const saving = docs.flush();
    const events = [event('E1', { field: 'title' }), event('E2')];
    if (when === 'before') { events.forEach(hear); await vi.advanceTimersByTimeAsync(3000); }
    late.resolve(answer({ title: 'Renamed', body_md: 'Typed', revision: 2 }, 'E2')); await saving;
    if (when === 'after') events.forEach(hear);
    await vi.advanceTimersByTimeAsync(1000);
    expect(reads()).toEqual([]);
    expect(docs.current?.revision).toBe(2); expect(docs.draft?.body_md).toBe('Typed');
    // What the reads used to bring: the index row, the activity lines and which comments are old.
    expect(docs.list).toMatchObject([{ id: 'A', title: 'Renamed', revision: 2 }]);
    expect(docs.activity.map((e) => e.id)).toEqual(['E1', 'E2']);
    expect(docs.comments.map((c) => c.outdated)).toEqual([true, false]);
  });
  it.each([
    ['another person, even one the answer’s cursor passed', { actor_id: 'Bob' }],
    ['this account through the API', { source: 'api' }],
    ['the icon, which no revision guards', { field: 'icon' }],
    ['a restored version', { type: 'doc.version_restored', field: null }],
  ] as [string, Partial<SlateEvent>][])('still reads the page after a change by %s', async (_, changes) => {
    await start();
    mocks.patch.mockResolvedValueOnce(answer({ body_md: 'Typed', revision: 2 }, 'E5'));
    docs.edit({ body_md: 'Typed' }); await docs.flush();
    serve({ ...initial(), body_md: 'Theirs', revision: 3 } as Doc);
    hear(event('E4', changes)); await vi.advanceTimersByTimeAsync(1000);
    expect(reads().sort()).toEqual(['/docs', '/docs/A', '/docs/A/activity']);
    expect(docs.draft?.body_md).toBe('Theirs');
  });
  it('still reads the page after a save in another tab of the same person', async () => {
    await start();
    mocks.patch.mockResolvedValueOnce(answer({ body_md: 'Typed', revision: 2 }, 'E1'));
    docs.edit({ body_md: 'Typed' }); await docs.flush();
    serve({ ...initial(), body_md: 'Other tab', revision: 3 } as Doc);
    hear(event('E1')); hear(event('E2')); await vi.advanceTimersByTimeAsync(1000);
    expect(reads().sort()).toEqual(['/docs', '/docs/A', '/docs/A/activity']);
    expect(docs.draft?.body_md).toBe('Other tab');
  });
  it('a save whose answer was lost reads the page and never drops what was typed', async () => {
    await start();
    const late = deferred<Doc>(); mocks.patch.mockReturnValueOnce(late.promise);
    docs.edit({ body_md: 'Typed' }); const saving = docs.flush();
    serve({ ...initial(), body_md: 'Typed', revision: 2 } as Doc);
    hear(event('E1')); docs.edit({ body_md: 'Typed more' });
    late.reject(new ApiError(0, 'Could not reach Slate')); await saving;
    await vi.advanceTimersByTimeAsync(500);
    expect(reads()).toContain('/docs/A');
    expect(docs.draft?.body_md).toBe('Typed more');
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toContain('Typed more');
  });
  it('a change by someone else during a save is read once the save is over', async () => {
    await start();
    const late = deferred<Doc>(); mocks.patch.mockReturnValueOnce(late.promise);
    docs.edit({ body_md: 'Typed' }); const saving = docs.flush();
    hear(event('E2', { actor_id: 'Bob', field: 'tags' })); await vi.advanceTimersByTimeAsync(1000);
    expect(reads()).not.toContain('/docs/A'); // an answer now would be thrown away
    serve({ ...initial(), body_md: 'Typed', revision: 2, tags: ['new'] } as Doc);
    late.resolve(answer({ body_md: 'Typed', revision: 2 }, 'E1')); await saving;
    hear(event('E1')); await vi.advanceTimersByTimeAsync(1000);
    expect(docs.current?.tags).toEqual(['new']); expect(docs.draft?.body_md).toBe('Typed');
  });
  it('a read overtaken by a save is made again, and the save’s text stays', async () => {
    await start();
    const read = deferred<Doc>();
    mocks.get.mockImplementation(async (p: string) => p === '/docs/A' ? read.promise : p === '/docs' ? [] : { comments: [], events: [] });
    hear(event('E1', { actor_id: 'Bob', field: 'icon' }));
    await vi.advanceTimersByTimeAsync(300);
    const late = deferred<Doc>(); mocks.patch.mockReturnValueOnce(late.promise);
    docs.edit({ body_md: 'Typed' }); const saving = docs.flush();
    read.resolve({ ...initial(), icon: '📌' } as Doc); await settle();
    serve({ ...initial(), body_md: 'Typed', revision: 2, icon: '📌' } as Doc);
    late.resolve(answer({ body_md: 'Typed', revision: 2, icon: '📌' } as Partial<Doc>, 'E2')); await saving;
    hear(event('E2')); await vi.advanceTimersByTimeAsync(1000);
    expect(docs.draft).toEqual({ title: 'Title', body_md: 'Typed', icon: '📌' });
  });
  it('an index that was on its way when the save landed is read again', async () => {
    await start();
    const stale = deferred<Doc[]>(); mocks.get.mockReturnValueOnce(stale.promise);
    const loading = docs.load();
    mocks.patch.mockResolvedValueOnce(answer({ title: 'Renamed', revision: 2 }, 'E1'));
    docs.edit({ title: 'Renamed' }); await docs.flush(); hear(event('E1', { field: 'title' }));
    serve({ ...initial(), title: 'Renamed', revision: 2 } as Doc);
    stale.resolve([row(initial())]); await loading; await vi.advanceTimersByTimeAsync(1000);
    expect(docs.list).toMatchObject([{ id: 'A', title: 'Renamed' }]);
  });
  it('an activity answer older than the save keeps the save’s line, once', async () => {
    await start();
    const older = deferred<any>(); mocks.get.mockReturnValueOnce(older.promise);
    const loading = docs.loadActivity('A');
    mocks.patch.mockResolvedValueOnce(answer({ body_md: 'Typed', revision: 2 }, 'E3'));
    docs.edit({ body_md: 'Typed' }); await docs.flush(); hear(event('E3'));
    older.resolve({ comments: [{ id: 'C', anchor_page_revision: 1, outdated: false }], events: [event('E2')] }); await loading;
    expect(docs.activity.map((e) => e.id)).toEqual(['E2', 'E3']);
    expect(docs.comments[0].outdated).toBe(true);
    mocks.get.mockResolvedValueOnce({ comments: [], events: [event('E2'), event('E3')] }); await docs.loadActivity('A');
    hear(event('E3')); expect(docs.activity.map((e) => e.id)).toEqual(['E2', 'E3']);
  });
});
describe('a conflict whose newer page never arrived', () => {
  const lost = () => new ApiError(0, 'Could not reach Slate');
  const theirs = (revision = 2) => ({ ...initial('A', 'Theirs'), revision }) as Doc;
  /** What each read of page A brings from now on, the last one again and again. */
  function pageReads(...answers: (() => Doc | Promise<Doc>)[]) {
    mocks.get.mockImplementation(async (p: string) => p.endsWith('/activity') ? { comments: [], events: [] }
      : p === '/docs' ? [] : p !== '/docs/A' ? initial('B') : (answers.length > 1 ? answers.shift()! : answers[0])());
  }
  const fails = () => Promise.reject(lost());
  /** Typed, refused as out of date, and the read after it goes as `first` does. */
  async function refused(first: () => Doc | Promise<Doc>, ...later: (() => Doc | Promise<Doc>)[]) {
    await docs.open('A');
    pageReads(first, ...later);
    mocks.patch.mockRejectedValueOnce(new ApiError(409, 'Conflict'));
    docs.edit({ body_md: 'Mine' });
    const saving = docs.flush(); await settle();
    expect(docs.phase).toBe('conflict'); expect(docs.remote).toBeNull();
    mocks.patch.mockClear(); mocks.get.mockClear();
    mocks.patch.mockImplementation(async (_: string, body: { base_revision: number }) => ({ ...theirs(), ...body, revision: body.base_revision + 1 }));
    return saving;
  }
  const sent = () => mocks.patch.mock.calls.map(([, body]) => body);

  it('Keep mine reads the page itself and saves over the revision it read', async () => {
    await refused(fails, () => theirs(4));
    await docs.keepMine();
    expect(sent()).toEqual([{ body_md: 'Mine', base_revision: 4 }]);
    expect(docs.phase).toBe('saved'); expect(docs.current?.revision).toBe(5);
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toBeNull();
  });
  it('Keep mine says so when that read is lost too, keeps the words, and works when pressed again', async () => {
    await refused(fails, fails, () => theirs());
    await docs.keepMine();
    expect(mocks.board.fail).toHaveBeenCalledOnce();
    expect(sent()).toEqual([]); expect(docs.phase).toBe('conflict'); expect(docs.draft?.body_md).toBe('Mine');
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toContain('Mine');
    await docs.keepMine();
    expect(sent()).toEqual([{ body_md: 'Mine', base_revision: 2 }]);
  });
  it('Take theirs says so when its read is lost, and works when pressed again', async () => {
    await refused(fails, fails, () => theirs());
    await docs.reload();
    expect(mocks.board.fail).toHaveBeenCalledOnce();
    expect(docs.phase).toBe('conflict'); expect(docs.draft?.body_md).toBe('Mine');
    await docs.reload();
    expect(docs.draft?.body_md).toBe('Theirs'); expect(docs.phase).toBe('idle'); expect(sent()).toEqual([]);
  });
  it('pressing Keep mine again while it reads saves once, and later words still save', async () => {
    const slow = [deferred<Doc>(), deferred<Doc>()];
    await refused(fails, () => slow[0].promise, () => slow[1].promise);
    const presses = [docs.keepMine(), docs.keepMine()]; await settle();
    slow[0].resolve(theirs()); await settle();
    slow[1].resolve(theirs()); await Promise.all(presses);
    expect(sent()).toEqual([{ body_md: 'Mine', base_revision: 2 }]);
    docs.edit({ body_md: 'Mine, and more' }); await docs.flush();
    expect(sent()[1]).toEqual({ body_md: 'Mine, and more', base_revision: 3 });
  });
  it('pressing it while the first read is still under way waits for that one', async () => {
    const slow = deferred<Doc>();
    const saving = refused(() => slow.promise); await settle();
    const press = docs.keepMine(); await settle();
    slow.resolve(theirs()); await Promise.all([saving, press]);
    expect(mocks.get).not.toHaveBeenCalled();
    expect(sent()).toEqual([{ body_md: 'Mine', base_revision: 2 }]);
    expect(docs.remote).toBeNull(); expect(docs.phase).toBe('saved');
  });
  it('gives these reads up when they go silent: a press waits behind them', async () => {
    await docs.open('A'); mocks.get.mockClear();
    mocks.get.mockRejectedValue(lost()); mocks.patch.mockRejectedValueOnce(new ApiError(409, 'Conflict'));
    docs.edit({ body_md: 'Mine' }); await docs.flush(); await docs.keepMine();
    expect(mocks.get.mock.calls).toEqual(Array(2).fill(['/docs/A', { giveUpAfter: 20_000 }]));
  });
  it('writes nothing when the page was left while Keep mine read it', async () => {
    const slow = deferred<Doc>();
    await refused(fails, () => slow.promise);
    const press = docs.keepMine(); await settle();
    await docs.open('B');
    slow.resolve(theirs()); await press;
    expect(sent()).toEqual([]); expect(docs.current?.id).toBe('B'); expect(docs.phase).toBe('idle');
    expect(localStorage.getItem('slate.doc-draft:Alice:A')).toContain('Mine');
  });
});
describe('agent turns on a page', () => {
  const open = payloads['GET /docs/{id} agent_turns'];
  const mention = payloads['doc.mentioned_agent'] as unknown as SlateEvent;
  const states = (id = 'PAGE') => (docs.turns[id] ?? []).map((t) => `${t.agent_id}/${t.state}`).sort();
  const page = () => ({ ...initial('PAGE'), agent_turns: open }) as Doc;
  const serve = (doc: Promise<Doc> | Doc) =>
    mocks.get.mockImplementation(async (p: string) => (p.endsWith('/activity') ? { comments: [], events: [] } : doc));

  it('opening a page mid-turn shows who is on it', async () => {
    serve(page());
    await docs.open('PAGE');
    expect(states()).toEqual(['OTHER_AGENT/waiting']);
  });
  it('an event about another page while it loads does not lose them; one about this page wins', async () => {
    let late = deferred<Doc>();
    serve(late.promise);
    let opening = docs.open('PAGE'); await settle();
    docs.applyTurn({ ...mention, subject_id: 'ELSEWHERE', after: { doc_id: 'ELSEWHERE', for: ['A1'] } });
    late.resolve(page()); await opening;
    expect(states()).toEqual(['OTHER_AGENT/waiting']);
    await docs.open(null);
    late = deferred<Doc>(); serve(late.promise);
    opening = docs.open('PAGE'); await settle();
    docs.applyTurn({ ...mention, type: 'doc.agent_turn', after: { doc_id: 'PAGE', thread_id: 'THREAD', agent: 'OTHER_AGENT', state: 'started' } });
    late.resolve(page()); await opening;
    expect(states()).toEqual(['OTHER_AGENT/working']);
  });
  it('what one agent does while the page loads does not hide another at work there', async () => {
    const turn = (agent: string, state: string) =>
      docs.applyTurn({ ...mention, type: 'doc.agent_turn', after: { doc_id: 'PAGE', thread_id: null, agent, state } });
    const late = deferred<Doc>(); serve(late.promise);
    const opening = docs.open('PAGE'); await settle();
    turn('B', 'started');
    turn('C', 'done');
    const at = (agent_id: string) => ({ agent_id, thread_id: null, state: 'working' as const });
    late.resolve({ ...initial('PAGE'), agent_turns: [at('A'), at('C')] } as Doc); await opening;
    expect(states()).toEqual(['A/working', 'B/working']); // C ended while the page was on its way
  });
  it('a turn ending in one thread leaves the same agent’s other thread alone', async () => {
    const late = deferred<Doc>(); serve(late.promise);
    const opening = docs.open('PAGE'); await settle();
    docs.applyTurn({ ...mention, type: 'doc.agent_turn', after: { doc_id: 'PAGE', thread_id: 'T1', agent: 'A', state: 'done' } });
    const at = (thread_id: string) => ({ agent_id: 'A', thread_id, state: 'working' as const });
    late.resolve({ ...initial('PAGE'), agent_turns: [at('T1'), at('T2')] } as Doc); await opening;
    expect(docs.turns.PAGE.map((t) => t.thread_id)).toEqual(['T2']);
  });
  it('opening it again keeps the notice that an agent cannot answer there', async () => {
    serve(page());
    await docs.open('PAGE');
    docs.applyTurn(mention);
    await docs.open(null);
    await docs.open('PAGE');
    expect(states()).toEqual(['MY_AGENT/unsupported', 'OTHER_AGENT/waiting']);
  });
});
