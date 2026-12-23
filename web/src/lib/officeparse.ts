// The worker's side of the Office preview (lib/office): a file's bytes to HTML (mammoth) or to
// sheets of cells (exceljs), each library loaded on first use. The worker is ended when it takes
// too long; the limits here are for memory, which can run out sooner. They bound what the
// libraries are given (checkOfficeBounds) and what goes back to the page to be drawn.

/** Rows shown per sheet; a note says when there are more. */
export const SHEET_ROWS = 2000;
/** Columns shown per sheet; a note says when there are more. */
export const SHEET_COLS = 200;

/** The file is too big to preview in the tab; DocumentPreview offers the download instead. */
export class TooLargeToPreview extends Error {
  constructor(why: string) {
    super(why);
    this.name = 'TooLargeToPreview';
  }
}

export interface DocHtml {
  html: string;
  warnings: string[];
}

export interface SheetCell {
  text: string;
  colspan: number;
  rowspan: number;
  /** Numbers and dates sit right, like Excel. */
  right: boolean;
  bold: boolean;
}

export interface Sheet {
  name: string;
  /** Column widths in px, from the sheet's own widths (Excel's unit is characters). */
  widths: number[];
  /** The first cell of a merged block draws; the others are left out of its rows. */
  rows: SheetCell[][];
  /** Rows the sheet has beyond SHEET_ROWS. */
  truncated: number;
  /** Columns the sheet has beyond SHEET_COLS. */
  truncatedCols: number;
}

// --- Word -------------------------------------------------------------------------------------

/** The page draws every element and character of a Word file. Pictures count apart: one picture can
 * be placed many times, and each place carries its bytes. */
const DOC_ELEMENTS = 300_000;
const DOC_CHARS = 20_000_000;
const DOC_PICTURES = 100_000_000;

/** The .docx as mammoth's HTML, not yet sanitized. */
export async function parseDocx(buf: ArrayBuffer): Promise<DocHtml> {
  await checkOfficeBounds(buf, DOCX_TAGS);
  const mammoth = await import('mammoth');
  let pictures = 0;
  const convertImage = mammoth.images.imgElement(async (image) => {
    const data = pictures > DOC_PICTURES ? '' : await image.readAsBase64String();
    pictures += data.length;
    // mammoth leaves out a picture that throws, and says so in its messages.
    if (pictures > DOC_PICTURES) throw new Error('too many pictures to show');
    return { src: `data:${image.contentType};base64,${data}` };
  });
  const { value: html, messages } = await mammoth.convertToHtml({ arrayBuffer: buf }, { convertImage });
  let elements = 0;
  for (let at = html.indexOf('<'); at >= 0; at = html.indexOf('<', at + 1)) if (html[at + 1] !== '/') elements++;
  if (elements > DOC_ELEMENTS || html.length - pictures > DOC_CHARS) throw new TooLargeToPreview('too much to draw');
  return { html, warnings: messages.map((m) => m.message) };
}

// --- Excel ------------------------------------------------------------------------------------

const grouped = new Intl.NumberFormat('en-US', { maximumFractionDigits: 10 });
const dateFmt = new Intl.DateTimeFormat('en-US', { timeZone: 'UTC', year: 'numeric', month: 'numeric', day: 'numeric' });
const dateTimeFmt = new Intl.DateTimeFormat('en-US', {
  timeZone: 'UTC',
  year: 'numeric',
  month: 'numeric',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
});

/** A cell's value as Excel would roughly show it: dates as dates (with the time when the
 * format has one), percent and currency formats honoured, decimals as the format says,
 * thousands grouped when the format groups them. Not a number-format engine; a preview. */
export function formatCell(value: unknown, numFmt = ''): string {
  if (value === null || value === undefined) return '';
  if (value instanceof Date) {
    if (Number.isNaN(value.getTime())) return '';
    return /[hs]|AM\/PM/i.test(numFmt) ? dateTimeFmt.format(value) : dateFmt.format(value);
  }
  if (typeof value === 'boolean') return value ? 'TRUE' : 'FALSE';
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return '';
    const fmt = numFmt.split(';')[0];
    const decimals = /0\.(0+)/.exec(fmt)?.[1].length;
    if (fmt.includes('%')) return `${(value * 100).toFixed(decimals ?? 0)}%`;
    const currency = /\$|\[\$/.test(fmt) ? '$' : '';
    const negative = value < 0 && currency ? '-' : '';
    const abs = currency ? Math.abs(value) : value;
    const text =
      decimals !== undefined
        ? fmt.includes(',')
          ? abs.toLocaleString('en-US', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
          : abs.toFixed(decimals)
        : fmt.includes(',')
          ? grouped.format(abs)
          : String(abs);
    return `${negative}${currency}${text}`;
  }
  if (typeof value === 'object') {
    const v = value as { richText?: { text: string }[]; text?: string; result?: unknown; error?: string; hyperlink?: string };
    if (Array.isArray(v.richText)) return v.richText.map((r) => r.text).join('');
    if (v.error) return v.error;
    if ('result' in v) return formatCell(v.result, numFmt);
    if (typeof v.text === 'string') return v.text;
  }
  return String(value);
}

/** Excel's column letters as a 1-based index: A -> 1, AA -> 27. */
const columnNumber = (s: string) => [...s.toUpperCase()].reduce((n, ch) => n * 26 + (ch.charCodeAt(0) - 64), 0);

/** "A1:C3" -> rows and columns, 1-based inclusive. */
export function parseRange(ref: string): { top: number; left: number; bottom: number; right: number } | null {
  const m = /^([A-Z]+)(\d+):([A-Z]+)(\d+)$/i.exec(ref.replace(/\$/g, ''));
  if (!m) return null;
  const [y1, y2, x1, x2] = [Number(m[2]), Number(m[4]), columnNumber(m[1]), columnNumber(m[3])];
  return { top: Math.min(y1, y2), left: Math.min(x1, x2), bottom: Math.max(y1, y2), right: Math.max(x1, x2) };
}

/** Merged cells, summed over a workbook, beyond which the preview is refused. */
export const MERGE_LIMIT = 50_000;
/** Characters Excel keeps in one cell. */
const CELL_CHARS = 32_767;
/** Characters, and places in the grid, over all the sheets of a workbook. A cell's text can come
 * from one shared string that a million cells point at. */
const BOOK_CHARS = 30_000_000;
const BOOK_CELLS = 10_000_000;
const BOOK_SHEETS = 1_000;

/** The parts of exceljs's parsed file that are drawn. */
interface ParsedCell {
  address?: string;
  type: number;
  value?: unknown;
  result?: unknown;
  style?: { numFmt?: string; font?: { bold?: boolean }; alignment?: { horizontal?: string } };
}
interface ParsedSheet {
  id: number;
  name?: string;
  state?: string;
  cols?: { min: number; max: number; width?: number }[];
  rows: { number: number; cells: ParsedCell[] }[];
  mergeCells?: string[];
}
interface ParsedBook {
  sheets?: { id: number }[];
  worksheets: ParsedSheet[];
}

/** Sheet parts the preview does not draw. exceljs writes out a validated range cell by cell. */
const UNUSED = ['dataValidations', 'conditionalFormatting', 'extLst', 'hyperlinks', 'drawing', 'picture', 'tableParts'];

/** Blank places share one cell, so a sheet with one far cell stays small. */
const BLANK: SheetCell = { text: '', colspan: 1, rowspan: 1, right: false, bold: false };

/** The workbook's sheets as rows of formatted cells. Hidden sheets are left out; an empty sheet is
 * one empty row so its tab still shows. */
export async function parseWorkbook(buf: ArrayBuffer): Promise<Sheet[]> {
  await checkOfficeBounds(buf, XLSX_TAGS);
  const ExcelJS = await import('exceljs');
  const types = ExcelJS.ValueType;
  const wb = new ExcelJS.Workbook();
  // exceljs hands the parsed file to `workbook.model`, which makes an object for every cell of
  // every merged range, named range and column range, however large. The parsed file itself holds
  // all that is drawn, so it is taken here instead.
  let book: ParsedBook = { worksheets: [] };
  Object.defineProperty(wb, 'model', { set: (parsed: ParsedBook) => (book = parsed) });
  await wb.xlsx.load(buf, { ignoreNodes: UNUSED });

  const byId = new Map(book.worksheets.map((ws) => [ws.id, ws]));
  const visible = [...new Set(book.sheets?.map((s) => byId.get(s.id)))].filter((ws) => ws && (ws.state ?? 'visible') === 'visible');
  if (visible.length > BOOK_SHEETS) throw new TooLargeToPreview('too many sheets');

  let chars = 0;
  let places = 0;
  let merged = 0;
  const richText = new Map<unknown, string>(); // joined once, however many cells use it
  const draw = (c: ParsedCell): SheetCell => {
    const value = c.type === types.Formula ? c.result : c.value;
    const text = richText.get(value) ?? formatCell(value, c.style?.numFmt).slice(0, CELL_CHARS);
    if (c.type === types.RichText) richText.set(value, text);
    chars += text.length;
    if (chars > BOOK_CHARS) throw new TooLargeToPreview('too much text');
    const align = c.style?.alignment?.horizontal;
    const numeric = c.type === types.Number || c.type === types.Date || (c.type === types.Formula && (typeof value === 'number' || value instanceof Date));
    return { ...BLANK, text, right: align ? align === 'right' : numeric, bold: !!c.style?.font?.bold };
  };
  const key = (y: number, x: number) => y * (SHEET_COLS + 1) + x;

  return visible.map((sheet) => {
    const ws = sheet!;
    // A sheet reaches to its last row, and to the last column of the rows that hold a value; blank
    // ones between are included.
    let total = 1;
    let allCols = 1;
    const merges = (ws.mergeCells ?? []).map(parseRange).filter((r) => r !== null);
    for (const r of merges) {
      merged += (r.bottom - r.top + 1) * (r.right - r.left + 1);
      if (merged > MERGE_LIMIT) throw new TooLargeToPreview('too many merged cells');
      total = Math.max(total, r.bottom);
      allCols = Math.max(allCols, r.right);
    }
    const found = new Map<number, SheetCell>();
    let y = 0;
    for (const row of ws.rows) {
      y = row.number || y + 1;
      total = Math.max(total, y);
      let x = 0;
      let last = 0;
      for (const c of row.cells) {
        // A cell without an address follows the one before it.
        x = c.address ? columnNumber(/^[A-Z]*/.exec(c.address)![0]) : x + 1;
        if (c.type === types.Merge) continue; // no value and no style
        last = Math.max(last, x);
        if (y <= SHEET_ROWS && x <= SHEET_COLS) found.set(key(y, x), draw(c));
      }
      if (row.cells.some((c) => c.type !== types.Merge && c.type !== types.Null)) allCols = Math.max(allCols, last);
    }
    const cols = Math.min(allCols, SHEET_COLS);
    const shown = Math.min(total, SHEET_ROWS);
    places += shown * cols;
    if (places > BOOK_CELLS) throw new TooLargeToPreview('too many cells');

    // Merges are clipped to the window shown.
    const covered = new Set<number>();
    for (const r of merges) {
      if (r.top > shown || r.left > cols) continue;
      const bottom = Math.min(r.bottom, shown);
      const right = Math.min(r.right, cols);
      for (let my = r.top; my <= bottom; my++) for (let mx = r.left; mx <= right; mx++) covered.add(key(my, mx));
      const first = key(r.top, r.left);
      covered.delete(first);
      found.set(first, { ...(found.get(first) ?? BLANK), colspan: right - r.left + 1, rowspan: bottom - r.top + 1 });
    }

    // Of two ranges over one column the first counts, so it is written last.
    const widths = Array.from({ length: cols }, () => 8.43);
    for (const c of (ws.cols ?? []).sort((a, b) => a.min - b.min).reverse()) {
      widths.fill((c.width ?? 9) > 0 ? (c.width ?? 9) : 8.43, Math.max(0, c.min - 1), Math.max(0, c.max));
    }

    const rows = Array.from({ length: shown }, (_, i) => {
      const cells: SheetCell[] = [];
      for (let x = 1; x <= cols; x++) {
        const at = key(i + 1, x);
        if (!covered.has(at)) cells.push(found.get(at) ?? BLANK);
      }
      return cells;
    });
    return {
      name: ws.name ?? '',
      widths: widths.map((w) => Math.round(w * 7 + 5)),
      rows,
      truncated: total - shown,
      truncatedCols: allCols - cols,
    };
  });
}

// --- Bounds ------------------------------------------------------------------------------------
// Before either library sees a file, a cheap pass reads the zip's directory and inflates every part,
// streamed, counting bytes and tags. A small file can inflate to any size, and each tag becomes
// objects in the library's memory.

/** Bytes a file may inflate to. */
const INFLATE_LIMIT = 100 * 1024 * 1024;
/** Tags a file may hold. */
const XLSX_TAGS = 12_000_000;
const DOCX_TAGS = 4_000_000;

interface ZipEntry {
  method: number;
  compressed: number;
  local: number;
}

/** The files a zip's directory lists. The libraries' own zip reader makes the best of a directory
 * that is out of place or miscounted, so one that is not exactly where and what the end of the
 * file says is refused: anything else would let it read files that were not counted here. */
function zipEntries(buf: ArrayBuffer): ZipEntry[] {
  const v = new DataView(buf);
  let end = buf.byteLength - 22;
  const first = Math.max(0, end - 0xffff);
  while (end >= first && v.getUint32(end, true) !== 0x06054b50) end--;
  if (end < first) throw new Error('not a zip file');
  const out: ZipEntry[] = [];
  let p = v.getUint32(end + 16, true);
  while (p + 46 <= end && v.getUint32(p, true) === 0x02014b50) {
    const compressed = v.getUint32(p + 20, true);
    const local = v.getUint32(p + 42, true);
    if (compressed === 0xffffffff || local === 0xffffffff) throw new TooLargeToPreview('zip64 entry');
    out.push({ method: v.getUint16(p + 10, true), compressed, local });
    p += 46 + v.getUint16(p + 28, true) + v.getUint16(p + 30, true) + v.getUint16(p + 32, true);
  }
  if (p !== end || out.length !== v.getUint16(end + 10, true)) throw new TooLargeToPreview('unreadable zip directory');
  return out;
}

/** One entry's inflated bytes, in chunks. */
function inflated(buf: ArrayBuffer, e: ZipEntry): ReadableStream<Uint8Array<ArrayBuffer>> {
  const v = new DataView(buf);
  const start = e.local + 30 + v.getUint16(e.local + 26, true) + v.getUint16(e.local + 28, true);
  const raw = new Blob([new Uint8Array(buf, start, e.compressed)]).stream();
  return e.method === 8 ? raw.pipeThrough(new DecompressionStream('deflate-raw')) : raw;
}

/** Throws TooLargeToPreview when the file would cost too much memory to parse. */
export async function checkOfficeBounds(buf: ArrayBuffer, tags: number, bytes = INFLATE_LIMIT): Promise<void> {
  for (const e of zipEntries(buf)) {
    const reader = inflated(buf, e).getReader();
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      bytes -= part.value.byteLength;
      for (let at = part.value.indexOf(60); at >= 0; at = part.value.indexOf(60, at + 1)) tags--; // 60 is `<`
      if (bytes < 0 || tags < 0) {
        void reader.cancel();
        throw new TooLargeToPreview('inflates past the preview limit');
      }
    }
  }
}
