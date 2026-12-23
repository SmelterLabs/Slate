// @vitest-environment happy-dom
import * as ExcelJS from 'exceljs';
import { readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { columnLetter, OFFICE_TIME_MS, officeKind, readWorkbook, renderDocx, sanitizeDocHtml } from './office';
import { checkOfficeBounds, formatCell, parseDocx, parseRange, parseWorkbook, SHEET_COLS, TooLargeToPreview } from './officeparse';

describe('officeKind', () => {
  it('knows Word and Excel by type, then by name; not the old binary formats', () => {
    expect(officeKind('application/vnd.openxmlformats-officedocument.wordprocessingml.document', 'x')).toBe('docx');
    expect(officeKind('application/octet-stream', 'Scope.DOCX')).toBe('docx');
    expect(officeKind('application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'q')).toBe('xlsx');
    expect(officeKind('', 'quote.xlsm')).toBe('xlsx');
    expect(officeKind('application/msword', 'old.doc')).toBeNull();
    expect(officeKind('application/vnd.ms-excel', 'old.xls')).toBeNull();
    expect(officeKind('application/vnd.openxmlformats-officedocument.presentationml.presentation', 'deck.pptx')).toBeNull();
  });
});

describe('sanitizeDocHtml', () => {
  it('keeps document structure and drops scripts, handlers and styles', () => {
    const html = '<h1 style="color:red" onclick="x()">Scope</h1><p>Hi <strong>there</strong><script>alert(1)</script></p><style>p{}</style>';
    expect(sanitizeDocHtml(html)).toBe('<h1>Scope</h1><p>Hi <strong>there</strong></p>');
  });
  it('keeps safe links and inline images only', () => {
    const html = '<p><a href="javascript:alert(1)">bad</a> <a href="https://example.com/q">ok</a></p><img src="data:image/png;base64,AAAA" alt="logo"><img src="https://evil/track.png">';
    expect(sanitizeDocHtml(html)).toBe(
      '<p><a>bad</a> <a href="https://example.com/q" target="_blank" rel="noopener noreferrer">ok</a></p><img src="data:image/png;base64,AAAA" alt="logo">',
    );
  });
  it('keeps table spans and unwraps unknown boxes', () => {
    const html = '<section><table><tr><td colspan="2" id="x">a</td></tr></table></section>';
    expect(sanitizeDocHtml(html)).toBe('<table><tbody><tr><td colspan="2">a</td></tr></tbody></table>');
  });
});

describe('formatCell', () => {
  it('formats numbers roughly as the cell format says', () => {
    expect(formatCell(1234.5, '#,##0.00')).toBe('1,234.50');
    expect(formatCell(1234.5, '0')).toBe('1234.5');
    expect(formatCell(0.125, '0.0%')).toBe('12.5%');
    expect(formatCell(-42, '"$"#,##0.00')).toBe('-$42.00');
    expect(formatCell(7, '')).toBe('7');
  });
  it('formats dates, booleans, rich text, formulas and errors', () => {
    expect(formatCell(new Date(Date.UTC(2026, 10, 2)), 'm/d/yyyy')).toBe('11/2/2026');
    expect(formatCell(new Date(Date.UTC(2026, 10, 2, 14, 30)), 'm/d/yyyy h:mm')).toBe('11/2/2026, 2:30 PM');
    expect(formatCell(true)).toBe('TRUE');
    expect(formatCell({ richText: [{ text: 'Example ' }, { text: 'Project' }] })).toBe('Example Project');
    expect(formatCell({ formula: 'A1*2', result: 10 }, '0.00')).toBe('10.00');
    expect(formatCell({ error: '#DIV/0!' })).toBe('#DIV/0!');
    expect(formatCell(null)).toBe('');
  });
});

/** A zip with the given entries, stored or deflated (no CRCs: nothing here reads them). */
async function zip(entries: Record<string, string>, deflate = false): Promise<ArrayBuffer> {
  const enc = new TextEncoder();
  const parts: Uint8Array[] = [];
  const central: Uint8Array[] = [];
  let offset = 0;
  for (const [name, text] of Object.entries(entries)) {
    const n = enc.encode(name);
    const raw = enc.encode(text);
    const data = deflate
      ? new Uint8Array(await new Response(new Blob([raw]).stream().pipeThrough(new CompressionStream('deflate-raw'))).arrayBuffer())
      : raw;
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(8, deflate ? 8 : 0, true);
    local.setUint32(18, data.length, true);
    local.setUint32(22, raw.length, true);
    local.setUint16(26, n.length, true);
    const cd = new DataView(new ArrayBuffer(46));
    cd.setUint32(0, 0x02014b50, true);
    cd.setUint16(10, deflate ? 8 : 0, true);
    cd.setUint32(20, data.length, true);
    cd.setUint32(24, raw.length, true);
    cd.setUint16(28, n.length, true);
    cd.setUint32(42, offset, true);
    parts.push(new Uint8Array(local.buffer), n, data);
    central.push(new Uint8Array(cd.buffer), n);
    offset += 30 + n.length + data.length;
  }
  const cdSize = central.reduce((s, p) => s + p.length, 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, Object.keys(entries).length, true);
  end.setUint16(10, Object.keys(entries).length, true);
  end.setUint32(12, cdSize, true);
  end.setUint32(16, offset, true);
  return new Blob([...parts, ...central, new Uint8Array(end.buffer)] as BlobPart[]).arrayBuffer();
}

/** A workbook of these sheets, each the XML inside `<worksheet>`. */
function book(sheets: string[], more: { shared?: string; names?: string; path?: string } = {}): Promise<ArrayBuffer> {
  const each = (xml: (n: number) => string) => sheets.map((_, i) => xml(i + 1)).join('');
  return zip(
    {
      'xl/workbook.xml': `<workbook><sheets>${each((n) => `<sheet name="S${n}" sheetId="${n}" r:id="r${n}"/>`)}</sheets>${more.names ?? ''}</workbook>`,
      'xl/_rels/workbook.xml.rels': `<Relationships>${each((n) => `<Relationship Id="r${n}" Target="worksheets/sheet${n}.xml"/>`)}</Relationships>`,
      'xl/sharedStrings.xml': `<sst>${more.shared ?? ''}</sst>`,
      ...Object.fromEntries(sheets.map((xml, i) => [`${more.path ?? 'xl/worksheets/'}sheet${i + 1}.xml`, `<worksheet>${xml}</worksheet>`])),
    },
    true,
  );
}
const ONE = '<sheetData><row r="1"><c r="A1"><v>7</v></c></row></sheetData>';
const merge = (...refs: string[]) => `${ONE}<mergeCells>${refs.map((m) => `<mergeCell ref="${m}"/>`).join('')}</mergeCells>`;
const EVERY = 'A1:XFD1048576';

/** One paragraph per item, as a minimal .docx. */
const docx = (body: string, more: Record<string, string> = {}) =>
  zip(
    {
      '[Content_Types].xml':
        '<Types><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
      '_rels/.rels':
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
      'word/document.xml': `<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>${body}</w:body></w:document>`,
      ...more,
    },
    true,
  );

// Import ExcelJS and build the inputs during collection. The tests then wait only for the
// workbook reader, without racing cold module loading and a separate ZIP write.
const bytes = (b: Uint8Array | ExcelJS.Buffer) => Uint8Array.from(new Uint8Array(b as ArrayBuffer)).buffer;
const gridWorkbook = new ExcelJS.Workbook();
const grid = gridWorkbook.addWorksheet('Quote');
grid.getCell('A1').value = 'first';
grid.getCell('C5').value = 'last';
const gridFile = bytes(await gridWorkbook.xlsx.writeBuffer());

const wideWorkbook = new ExcelJS.Workbook();
const wide = wideWorkbook.addWorksheet('Wide');
wide.getCell(1, SHEET_COLS + 50).value = 'far';
wide.mergeCells(1, SHEET_COLS - 1, 3, SHEET_COLS + 10);
const wideFile = bytes(await wideWorkbook.xlsx.writeBuffer());

describe('parseWorkbook', () => {
  it('shows every row and column up to the last one used, blank spacers included', async () => {
    const [sheet] = await parseWorkbook(gridFile);
    expect(sheet.rows).toHaveLength(5);
    expect(sheet.widths).toHaveLength(3);
    expect(sheet.rows[4][2].text).toBe('last');
    expect(sheet.truncated).toBe(0);
  });

  it('keeps the grid to the shown window and clips merges to it', async () => {
    const [sheet] = await parseWorkbook(wideFile);
    expect(sheet.widths).toHaveLength(SHEET_COLS);
    expect(sheet.truncatedCols).toBe(50);
    expect(sheet.rows[0]).toHaveLength(SHEET_COLS - 1);
    expect(sheet.rows[0][SHEET_COLS - 2].colspan).toBe(2);
  });

  it('reads a workbook as Excel shows it: widths, merges, formats, tabs', async () => {
    const [quote, notes] = await parseWorkbook(bytes(readFileSync('e2e/fixtures/quote.xlsx')));
    expect(quote).toMatchObject({ name: 'Quote', widths: [201, 75, 103], truncated: 0, truncatedCols: 0 });
    expect(quote.rows[0]).toEqual([{ text: 'Example Project quote', colspan: 3, rowspan: 1, right: false, bold: true }]);
    expect(quote.rows[2].map((c) => [c.text, c.right])).toEqual([['Banner, 12 ft', false], ['1', true], ['$480.00', true]]);
    expect(notes.rows[0][1].text).toBe('11/20/2026');
  });

  it('shows a formula that comes to zero, and a number that is a link', async () => {
    const xml = '<sheetData><row r="1"><c r="A1"><f>B1</f><v>0</v></c><c r="B1"><v>12</v></c></row></sheetData><hyperlinks><hyperlink ref="B1" r:id="r1"/></hyperlinks>';
    const [sheet] = await parseWorkbook(await book([xml]));
    expect(sheet.rows[0].map((c) => c.text)).toEqual(['0', '12']);
  });

  it('refuses merged cells past the limit, however the file writes them', async () => {
    const refused = async (sheet: string, more = {}) =>
      expect(parseWorkbook(await book([sheet], more))).rejects.toThrow('too many merged cells');
    await refused(merge(EVERY));
    await refused(merge(...Array.from({ length: 30 }, (_, i) => `A${i * 100 + 1}:Z${i * 100 + 200}`)));
    await refused(`${ONE}<mergeCells><mergeCell ref='${EVERY}'/></mergeCells>`);
    await refused(`${ONE}<mergeCells><mergeCell${' '.repeat(1_000_000)}ref="${EVERY}"/></mergeCells>`);
    const [fine] = await parseWorkbook(await book([merge('A1:B2', 'C3:D40')]));
    expect(fine.rows).toHaveLength(40);
    expect(fine.rows[0][0]).toMatchObject({ text: '7', colspan: 2, rowspan: 2 });
  });

  it('refuses them in a sheet stored under a path only the library normalises', async () => {
    const zipped = await zip({
      'xl/workbook.xml': '<workbook><sheets><sheet name="S" sheetId="1" r:id="r1"/></sheets></workbook>',
      'xl/_rels/workbook.xml.rels': '<Relationships><Relationship Id="r1" Target="worksheets/sheet1.xml"/></Relationships>',
      './xl/worksheets/sheet1.xml': `<worksheet>${merge(EVERY)}</worksheet>`,
    });
    await expect(parseWorkbook(zipped)).rejects.toBeInstanceOf(TooLargeToPreview);
  });

  it('writes out no range the sheet only refers to', async () => {
    const files = await Promise.all([
      book([`${ONE}<dataValidations><dataValidation sqref="${EVERY}"/></dataValidations>`]),
      book([ONE], { names: '<definedNames><definedName name="all">S1!$A$1:$XFD$1048576</definedName></definedNames>' }),
      book([`<cols><col min="1" max="4000000000" width="9"/></cols>${ONE}`]),
    ]);
    for (const file of files) expect((await parseWorkbook(file))[0].rows.map((r) => r.map((c) => c.text))).toEqual([['7']]);
  });

  it('reads a sheet of unclosed merge tags without going over it again and again', async () => {
    await expect(parseWorkbook(await book([`${ONE}${'<mergeCell '.repeat(500_000)}`]))).rejects.toThrow();
  });

  it('keeps blank places small and refuses a workbook made of them', async () => {
    const far = '<sheetData><row r="2000"><c r="GR2000"><v>1</v></c></row></sheetData>';
    const [sheet] = await parseWorkbook(await book([far]));
    expect(sheet.rows[1999][199].text).toBe('1');
    expect(new Set(sheet.rows.flat()).size).toBe(2);
    await expect(parseWorkbook(await book(Array(40).fill(far)))).rejects.toThrow('too many cells');
    await expect(parseWorkbook(await book(Array(1001).fill('')))).rejects.toThrow('too many sheets');
  });

  it('cuts a cell to the text Excel keeps, and refuses a workbook that repeats it past the limit', async () => {
    const shared = `<si><r><t>${'a'.repeat(1_000_000)}</t></r><r><t>b</t></r></si>`;
    const cells = (n: number) => `<sheetData>${Array.from({ length: n }, (_, y) => `<row r="${y + 1}"><c r="A${y + 1}" t="s"><v>0</v></c></row>`).join('')}</sheetData>`;
    const [sheet] = await parseWorkbook(await book([cells(2)], { shared }));
    expect(sheet.rows[1][0].text).toHaveLength(32_767);
    await expect(parseWorkbook(await book([cells(2000)], { shared }))).rejects.toThrow('too much text');
  });
}, 30_000);

describe('parseDocx', () => {
  it('reads a document', async () => {
    const { html } = await parseDocx(bytes(readFileSync('e2e/fixtures/scope.docx')));
    expect(html).toContain('<strong>phase 1 deliverables</strong>');
  });

  it('refuses one with more elements than a page can draw', async () => {
    const paragraphs = (n: number) => docx('<w:p><w:r><w:t>a</w:t></w:r></w:p>'.repeat(n));
    expect((await parseDocx(await paragraphs(50))).html).toBe('<p>a</p>'.repeat(50));
    await expect(parseDocx(await paragraphs(301_000))).rejects.toThrow('too much to draw');
    await expect(parseDocx(await docx('<w:p/>'.repeat(4_100_000)))).rejects.toThrow('inflates past');
  });

  it('leaves out a picture placed more often than its bytes allow', async () => {
    const drawing =
      '<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><a:graphic><a:graphicData><pic:pic><pic:blipFill><a:blip r:embed="i1"/></pic:blipFill></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>';
    const picture = {
      'word/media/i.png': 'x'.repeat(9_000_000),
      'word/_rels/document.xml.rels':
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="i1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/i.png"/></Relationships>',
    };
    const { html, warnings } = await parseDocx(await docx(drawing.repeat(40), picture));
    expect(html.split('<img').length - 1).toBe(8);
    expect(warnings).toEqual(['too many pictures to show']);
  });
}, 60_000);

describe('checkOfficeBounds', () => {
  it('counts the bytes and tags of every part', async () => {
    const file = await zip({ 'word/document.xml': '<w:document/>', 'word/styles.xml': '<a>'.repeat(50_000) }, true);
    await expect(checkOfficeBounds(file, 100_000, 100_000)).rejects.toBeInstanceOf(TooLargeToPreview);
    await expect(checkOfficeBounds(file, 40_000, 1_000_000)).rejects.toBeInstanceOf(TooLargeToPreview);
    await expect(checkOfficeBounds(file, 100_000, 1_000_000)).resolves.toBeUndefined();
  });

  it('refuses a zip whose directory is not where, or not what, its end says', async () => {
    const file = await zip({ 'a.xml': '<a/>', 'b.xml': '<b/>' });
    await expect(checkOfficeBounds(file, 100)).resolves.toBeUndefined();
    const moved = new Uint8Array(file.byteLength + 1);
    moved.set(new Uint8Array(file), 1);
    const miscounted = file.slice(0);
    new DataView(miscounted).setUint16(file.byteLength - 12, 1, true);
    const none = file.slice(0);
    new DataView(none).setUint32(file.byteLength - 6, 0, true);
    for (const bad of [moved.buffer, miscounted, none]) await expect(checkOfficeBounds(bad, 100)).rejects.toThrow('unreadable zip directory');
    await expect(checkOfficeBounds(new ArrayBuffer(10), 100)).rejects.toThrow('not a zip file');
  });
});

describe('the worker', () => {
  let made: { onmessage?: (e: { data: unknown }) => void; ended: number; asked: unknown[] }[] = [];
  class FakeWorker {
    ended = 0;
    asked: unknown[] = [];
    constructor() {
      made.push(this);
    }
    postMessage(m: unknown) {
      this.asked.push(m);
    }
    terminate() {
      this.ended++;
    }
  }
  const started = async (run: Promise<unknown>) => {
    run.catch(() => {});
    await vi.waitFor(() => expect(made[0]?.asked).toHaveLength(1));
    return made[0];
  };
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
    made = [];
  });

  it('is ended after its answer, and its refusal stays a refusal', async () => {
    vi.stubGlobal('Worker', FakeWorker);
    const page = renderDocx(new Blob(['x']));
    const w = await started(page);
    w.onmessage!({ data: { parts: { html: '<p onclick="x()">Hi</p>', warnings: [] } } });
    expect(await page).toEqual({ html: '<p>Hi</p>', warnings: [] });
    expect(w.ended).toBe(1);

    made = [];
    const refused = readWorkbook(new Blob(['x']));
    (await started(refused)).onmessage!({ data: { tooLarge: 'too many cells' } });
    await expect(refused).rejects.toBeInstanceOf(TooLargeToPreview);
  });

  it('is ended when it takes too long or the preview closes', async () => {
    vi.stubGlobal('Worker', FakeWorker);
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    const slow = readWorkbook(new Blob(['x']));
    slow.catch(() => {});
    while (!made[0]?.asked.length) await new Promise((r) => setImmediate(r));
    vi.advanceTimersByTime(OFFICE_TIME_MS);
    await expect(slow).rejects.toBeInstanceOf(TooLargeToPreview);
    expect(made[0].ended).toBe(1);
    vi.useRealTimers();

    made = [];
    const closed = new AbortController();
    const gone = readWorkbook(new Blob(['x']), closed.signal);
    const w = await started(gone);
    closed.abort();
    await expect(gone).rejects.toThrow();
    expect(w.ended).toBe(1);
  });
});

describe('ranges', () => {
  it('reads merge ranges and names columns', () => {
    expect(parseRange('B2:D3')).toEqual({ top: 2, left: 2, bottom: 3, right: 4 });
    expect(parseRange('nope')).toBeNull();
    expect(columnLetter(1)).toBe('A');
    expect(columnLetter(27)).toBe('AA');
    expect(columnLetter(702)).toBe('ZZ');
  });
});
