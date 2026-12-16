import { describe, expect, it } from 'vitest';
import { bars, shortDay, handleFrom, HANDLE_RE, scopeText, snippets, sourceShare, type Usage } from './agentkit';

describe('handleFrom', () => {
  it('slugs a display name into a valid handle', () => {
    expect(handleFrom('Research Bot')).toBe('research-bot');
    expect(handleFrom('  Agent!! ')).toBe('agent');
    expect(handleFrom('3D Render Agent')).toBe('d-render-agent');
    expect(handleFrom('Ü')).toBe('');
    for (const n of ['Research Bot', 'Agent', 'a'.repeat(60)]) {
      const h = handleFrom(n);
      if (h) expect(h).toMatch(HANDLE_RE);
    }
  });
});

describe('snippets', () => {
  const token = 'slate_xxxxxxxxxxxxxxxx';
  const all = snippets('https://slate.example:8448/', token, 'my-agent');

  it('fills in the board address and uses read-only checks without auto-completing tasks', () => {
    const claude = all.find((s) => s.key === 'claude')!;
    expect(claude.code).toContain('https://slate.example:8448/mcp');
    expect(claude.code).toContain('Bearer $SLATE_TOKEN');

    const py = all.find((s) => s.key === 'python')!.code;
    expect(py).toContain('Slate("https://slate.example:8448", os.environ["SLATE_TOKEN"], session_ref="my-agent")');
    expect(py).toContain('slate.me()');
    expect(py).toContain('slate.checkin()');
    expect(py).not.toContain('Done: <link');
    expect(py).not.toMatch(/^\s*slate\.work_forever\(/m);

    const ts = all.find((s) => s.key === 'typescript')!.code;
    expect(ts).toContain("new Slate('https://slate.example:8448', process.env.SLATE_TOKEN!, { sessionRef: 'my-agent' })");
    expect(ts).toContain('slate.me()');
    expect(ts).toContain('slate.checkin()');
    expect(ts).not.toContain('Done: <link');
    expect(ts).not.toMatch(/^\s*await slate\.workForever\(/m);

    const curl = all.find((s) => s.key === 'curl')!.code;
    expect(curl).toContain('https://slate.example:8448/api/v1/checkin');
    expect(curl).toContain('Bearer $SLATE_TOKEN');
  });

  it('never embeds the live token in any copy-paste snippet code or hint', () => {
    for (const s of all) {
      expect(s.code).not.toContain(token);
      expect(s.hint).not.toContain(token);
    }
    const json = all.find((s) => s.key === 'mcp-json')!;
    const parsed = JSON.parse(json.code);
    expect(parsed.mcpServers.slate).toMatchObject({ type: 'http', url: 'https://slate.example:8448/mcp' });
    expect(parsed.mcpServers.slate.headers.Authorization).toBe('Bearer ${SLATE_TOKEN}');
  });
});

describe('usage helpers', () => {
  const days: Usage['days'] = [
    { day: '2026-10-22', events: 0, by_source: {} },
    { day: '2026-10-23', events: 4, by_source: { api: 3, mcp: 1 } },
    { day: '2026-10-24', events: 2, by_source: { mcp: 2 } },
  ];

  it('scales bars to the busiest day', () => {
    expect(bars(days).map((b) => b.h)).toEqual([0, 1, 0.5]);
    expect(bars([{ day: '2026-10-24', events: 0, by_source: {} }])[0].h).toBe(0);
  });

  it('splits events by source', () => {
    expect(sourceShare(days)).toEqual([
      ['api', 0.5],
      ['mcp', 0.5],
    ]);
    expect(sourceShare([])).toEqual([]);
  });

  it('labels a local day without shifting it', () => {
    expect(shortDay('2026-10-24')).toBe('Sat 24');
  });

  it('names the strongest scope', () => {
    expect(scopeText(['read'])).toBe('Read');
    expect(scopeText(['read', 'write'])).toBe('Write');
    expect(scopeText(['admin'])).toBe('Admin');
  });
});
