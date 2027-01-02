// Shared reactive state for Slate self-update checks, channel toggle, and one-click updates.
import { SILENCE_MS, get, post, put } from './api';
import { COOKIE_SESSION } from './collaboration';
import { board } from './store.svelte';
import type { SlateEvent } from './types';

export type UpdateChannel = 'stable' | 'main';
export const REFRESH_MIN_MS = 60_000;

export interface UpdaterJobStatus {
  state: 'idle' | 'running' | 'done' | 'failed' | 'unreachable';
  stage?: string;
  ref?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  error?: string | null;
  detail?: string | null;
  log_tail?: string[];
}

export interface UpdateStatus {
  enabled: boolean;
  channel: UpdateChannel;
  current_version: string;
  current_rev: string;
  current_commit: string | null;
  commits_ahead: number | null;
  commits_behind: number | null;
  display_version: string;
  active_runs: number;
  available: boolean;
  latest_version: string | null;
  latest_title: string | null;
  notes_md: string | null;
  release_url: string | null;
  published_at: string | null;
  checked_at: string | null;
  error: string | null;
  updater_configured: boolean;
  updater_status: UpdaterJobStatus | null;
  target_ref: string | null;
  manual_command: string;
}

const STAGE_LABELS: Record<string, string> = {
  starting: 'Starting update…',
  fetching: 'Fetching new version…',
  backing_up: 'Backing up database…',
  restarting: 'Rebuilding and restarting Slate…',
  verifying: 'Waiting for Slate to come back…',
  done: 'Update complete — reloading…',
  failed: 'Update failed',
  unreachable: 'Updater helper is not responding',
};

export function stageLabel(stage?: string | null): string {
  if (!stage) return 'Updating…';
  return STAGE_LABELS[stage] ?? 'Updating…';
}

export function targetSummary(status: UpdateStatus | null): string {
  if (!status) return '';
  if (status.channel === 'main') {
    const delta =
      typeof status.commits_behind === 'number' && status.commits_behind > 0
        ? ` (${status.commits_behind} commit${status.commits_behind === 1 ? '' : 's'} behind main)`
        : '';
    return `main · ${status.latest_version ?? 'latest'}${delta}`;
  }
  return status.latest_version ?? 'latest release';
}

class UpdatesStore {
  status = $state<UpdateStatus | null>(null);
  loading = $state(false);
  checking = $state(false);
  savingChannel = $state(false);
  applying = $state(false);
  dialogOpen = $state(false);
  error = $state<string | null>(null);
  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private baselineCommit: string | null = null;
  private loadedForAccount: string | null = null;
  private lastFetchedAt = 0;

  get isRunning(): boolean {
    return this.applying || this.status?.updater_status?.state === 'running';
  }

  async load(force = false): Promise<void> {
    if (!board.canManage || this.loading) return;
    const meId = board.me?.account.id ?? null;
    if (!force && this.status && this.loadedForAccount === meId) return;
    this.loading = true;
    this.error = null;
    try {
      const data = await get<UpdateStatus>('/settings/updates');
      this.status = data;
      this.loadedForAccount = meId;
      this.lastFetchedAt = Date.now();
      if (data.updater_status?.state === 'running') {
        this.applying = true;
        this.baselineCommit = data.current_commit;
        this.schedulePoll();
      }
    } catch (e) {
      this.error = e instanceof Error ? e.message : String(e);
    } finally {
      this.loading = false;
    }
  }

  /** Re-check cached server status when returning to a tab after the client cooldown. */
  async refreshIfStale(now = Date.now()): Promise<void> {
    if (!board.canManage || this.loading || this.checking || this.isRunning) return;
    if (this.status && now - this.lastFetchedAt < REFRESH_MIN_MS) return;
    await this.load(true);
  }

  /** Apply an id-less `updates.available` SSE push from the server's background check. */
  takeEvent(ev: SlateEvent): void {
    if (!board.canManage) return;
    const next = ev.after as UpdateStatus | null | undefined;
    if (!next || typeof next !== 'object') return;
    if (this.isRunning && this.status?.updater_status && !next.updater_status) {
      this.status = { ...next, updater_status: this.status.updater_status };
    } else {
      this.status = next;
    }
    this.loadedForAccount = board.me?.account.id ?? null;
    this.lastFetchedAt = Date.now();
  }

  reset(): void {
    this.stopPolling();
    this.status = null;
    this.loading = false;
    this.checking = false;
    this.savingChannel = false;
    this.applying = false;
    this.dialogOpen = false;
    this.error = null;
    this.baselineCommit = null;
    this.loadedForAccount = null;
    this.lastFetchedAt = 0;
  }

  async checkNow(): Promise<void> {
    if (!board.canManage || this.checking) return;
    this.checking = true;
    this.error = null;
    try {
      this.status = await post<UpdateStatus>('/settings/updates/check');
      this.loadedForAccount = board.me?.account.id ?? null;
      this.lastFetchedAt = Date.now();
    } catch (e) {
      this.error = e instanceof Error ? e.message : String(e);
      board.fail(this.error);
    } finally {
      this.checking = false;
    }
  }

  async setChannel(ch: UpdateChannel): Promise<void> {
    if (!board.canManage || this.savingChannel || this.status?.channel === ch) return;
    this.savingChannel = true;
    this.error = null;
    try {
      this.status = await put<UpdateStatus>('/settings/updates', { channel: ch });
      this.loadedForAccount = board.me?.account.id ?? null;
      this.lastFetchedAt = Date.now();
      board.flash(ch === 'main' ? 'Switched updates to main branch.' : 'Switched updates to stable releases.');
    } catch (e) {
      this.error = e instanceof Error ? e.message : String(e);
      board.fail(this.error);
    } finally {
      this.savingChannel = false;
    }
  }

  async openDialog(): Promise<void> {
    if (!board.canManage) return;
    this.dialogOpen = true;
    // Refresh against remote before confirming an update so commit counts & active runs are fresh.
    if (!this.isRunning) {
      await this.checkNow();
    }
  }

  closeDialog(): void {
    this.dialogOpen = false;
  }

  /** Whether the server asks for the person's password before an update: it does unless this is a
   * direct browser session (not exchanged from a copied API token), or an account that has none. */
  get needsPassword(): boolean {
    const needsStepUp =
      board.token !== null &&
      (board.token !== COOKIE_SESSION || board.me?.session_exchanged === true);
    return needsStepUp && board.me?.has_password !== false;
  }

  /** Start the update. `password` goes out in this one request and is kept nowhere. Returns why
   * it did not start, or null; with a password the dialog says it, else a toast does. */
  async apply(password?: string): Promise<string | null> {
    if (!board.canManage || this.applying || this.checking) return null;
    this.applying = true;
    this.error = null;
    this.baselineCommit = this.status?.current_commit ?? null;
    const last = this.status?.updater_status ?? null; // the helper's word on the try before this
    if (this.status) this.status = { ...this.status, updater_status: { state: 'running', stage: 'starting' } };
    try {
      const job = await post<UpdaterJobStatus>('/settings/updates/apply', {
        ref: this.status?.target_ref ?? undefined,
        ...(password ? { confirm_password: password } : {}),
      });
      if (this.status) {
        this.status = { ...this.status, updater_status: job };
      }
      this.schedulePoll();
      return null;
    } catch (e) {
      this.applying = false;
      if (this.status) this.status = { ...this.status, updater_status: last };
      this.error = e instanceof Error ? e.message : String(e);
      if (!password) board.fail(this.error);
      return this.error;
    }
  }

  stopPolling(): void {
    if (this.pollTimer !== null) {
      clearTimeout(this.pollTimer);
      this.pollTimer = null;
    }
  }

  private schedulePoll(): void {
    this.stopPolling();
    this.pollTimer = setTimeout(() => void this.pollOnce(), 2500);
  }

  private async pollOnce(): Promise<void> {
    if (!this.applying) return;
    // First probe /healthz so we detect the new container even while the API session resets.
    try {
      const h = await fetch('/healthz', { cache: 'no-store', signal: AbortSignal.timeout(SILENCE_MS) });
      if (h.ok) {
        const body = (await h.json()) as { commit?: string | null };
        if (this.baselineCommit && body.commit && body.commit !== this.baselineCommit) {
          this.applying = false;
          this.stopPolling();
          board.flash('Slate updated — reloading…');
          setTimeout(() => location.reload(), 600);
          return;
        }
      }
    } catch {
      // Container is likely restarting right now; keep waiting.
      if (this.status) {
        this.status = {
          ...this.status,
          updater_status: {
            ...(this.status.updater_status ?? { state: 'running' }),
            state: 'running',
            stage: 'restarting',
          },
        };
      }
      this.schedulePoll();
      return;
    }

    try {
      const fresh = await get<UpdateStatus>('/settings/updates', { giveUpAfter: SILENCE_MS });
      this.status = fresh;
      const job = fresh.updater_status;
      if (job?.state === 'done') {
        this.applying = false;
        this.stopPolling();
        board.flash('Slate updated — reloading…');
        setTimeout(() => location.reload(), 600);
        return;
      }
      if (job?.state === 'failed') {
        this.applying = false;
        this.stopPolling();
        this.error = job.error ?? 'Update failed.';
        board.fail(this.error);
        return;
      }
    } catch {
      // Transient error during restart; keep polling.
    }
    this.schedulePoll();
  }
}

export const updates = new UpdatesStore();
