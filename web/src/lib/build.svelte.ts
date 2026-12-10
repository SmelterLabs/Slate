// Which build this board talks to: the version next to the brand (`v0.2.0` on a tagged release,
// or `v0.2.0+3` when ahead on main) and the full `v0.2.0+3 · <sha>` in its tooltip and Settings.
// Read from /healthz on start and whenever freshness.ts checks for a new deploy.

export interface BuildInfo {
  version: string;
  rev: string;
  commit: string | null;
  commits_ahead: number | null;
}

class Build {
  version = $state('');
  rev = $state('');
  commit = $state<string | null>(null);
  commitsAhead = $state<number | null>(null);

  /** Take the fields from a /healthz body; anything unreadable leaves it as it was. */
  take(body: unknown) {
    if (!body || typeof body !== 'object') return;
    const b = body as Partial<BuildInfo>;
    if (typeof b.version === 'string' && b.version) this.version = b.version;
    if (typeof b.rev === 'string' && b.rev) this.rev = b.rev;
    this.commit = typeof b.commit === 'string' && b.commit ? b.commit : null;
    this.commitsAhead =
      typeof b.commits_ahead === 'number' && Number.isInteger(b.commits_ahead) && b.commits_ahead >= 0
        ? b.commits_ahead
        : null;
  }

  /** Compact version for the sidebar: `v0.2.0` on a tag, `v0.2.0+3` when ahead on main. */
  get label(): string {
    if (!this.version) return '';
    const base = `v${this.version.replace(/^v/, '')}`;
    return this.commitsAhead && this.commitsAhead > 0 ? `${base}+${this.commitsAhead}` : base;
  }

  /** Full version for tooltips and Settings: `v0.2.0` or `v0.2.0+3 · 47fa165`. */
  get fullLabel(): string {
    const base = this.label;
    if (!base) return '';
    if (this.commitsAhead && this.commitsAhead > 0 && this.commit) {
      return `${base} · ${this.commit}`;
    }
    return base;
  }
}

export const build = new Build();
