// The Agents page's "Next up": the agent plan (GET /agents/plan), kept current from the board's
// events. Reading everyone's plan costs the server more with each agent, so a change to a task
// asks again only for the agents it can touch: those on the task now (the server finds them) and
// those the plan shows it under (they may have just lost it).

import { get } from './api';
import { Paced } from './paced';
import type { AgentPlan, PlanOut } from './plan';
import type { SlateEvent } from './types';

/** Time moves a plan too (a task comes within the day) and no event says so: while the board is
 * busy, everyone is read again this often. */
const WHOLE_MS = 60_000;
/** More changed tasks than this are not named one by one. */
const MAX_TASKS = 100;

/** Can the event move someone's plan, and is it about one task or about anyone's? */
function moves(ev: SlateEvent): 'task' | 'anyone' | null {
  if (/^(item|comment)\./.test(ev.type)) return ev.item_id ? 'task' : 'anyone';
  // Who there is, which lists count as work, who may see whom, and when a day's work starts.
  if (ev.type === 'items.changed' || /^(account|list|section|share)\./.test(ev.type)) return 'anyone';
  return ev.type === 'settings.changed' && ev.field === 'workspace.schedule' ? 'anyone' : null;
}

/** The server's order (`service/agents.plan`): the soonest work first, work that can start now
 * before any time, agents with nothing coming last; then by handle. */
function soonestFirst(a: AgentPlan, b: AgentPlan): number {
  const when = ({ next }: AgentPlan) => (!next.length ? Infinity : next[0].at ? Date.parse(next[0].at) : -Infinity);
  const [x, y] = [when(a), when(b)];
  return x !== y ? (x < y ? -1 : 1) : a.handle < b.handle ? -1 : 1;
}

export class NextUp {
  /** Null until the first answer. */
  plan = $state.raw<AgentPlan[] | null>(null);
  #changed = new Set<string>(); // tasks, since the last read started
  #anyone = false; // something changed that is not about one task
  #owed = true; // the last read brought nothing (yet): the next one reads everyone
  #wholeAt = 0;
  #generation = 0;
  #reads = new Paced(() => this.#read(), 400);

  /** `report` is told of a failed read. `guest`: a guest is not told what a workspace agent does,
   * so an event says too little about whom it touches; each read is of the few agents they see. */
  constructor(
    private report: (e: unknown) => void,
    private guest = false,
  ) {}

  onEvent(ev: SlateEvent) {
    const about = moves(ev);
    if (!about) return;
    if (about === 'task') this.#changed.add(ev.item_id!);
    else this.#anyone = true;
    this.#reads.ask();
  }

  load(): Promise<void> {
    return this.#reads.start();
  }

  async #read() {
    const generation = ++this.#generation;
    const at = performance.now();
    const tasks = this.#changed;
    const known = this.plan ?? [];
    const whole =
      this.guest || this.#owed || this.#anyone || tasks.size > MAX_TASKS || at - this.#wholeAt >= WHOLE_MS;
    const had = new Set(
      known.filter((a) => [...a.next, ...a.leases].some((t) => tasks.has(t.item_id))).map((a) => a.id),
    );
    this.#changed = new Set();
    this.#anyone = false;
    this.#owed = true;
    try {
      const some = `?items=${[...tasks].join(',')}&agents=${[...had].join(',')}`;
      const { agents } = await get<PlanOut>(`/agents/plan${whole ? '' : some}`);
      if (generation !== this.#generation) return;
      this.#owed = false;
      if (whole) {
        this.#wholeAt = at;
        this.plan = agents;
        return;
      }
      // One asked for by id and not in the answer is gone, or out of this account's sight.
      for (const a of agents) had.add(a.id);
      this.plan = [...known.filter((a) => !had.has(a.id)), ...agents].sort(soonestFirst);
    } catch (e) {
      if (generation !== this.#generation) return;
      this.plan = known;
      this.report(e);
    }
  }

  stop() {
    this.#reads.stop();
    this.#generation++;
  }
}
