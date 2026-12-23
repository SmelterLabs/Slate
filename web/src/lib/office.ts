// Word and Excel files shown in the board itself: a .docx as a page of HTML (mammoth), a workbook
// as sheets of cells (exceljs). Both are parsed in the browser from the fetched blob, in a worker
// (office.worker.ts, lib/officeparse.ts) that is ended when it takes too long, so a file made to
// be slow costs its reader a wait and never the tab. The server stores bytes and knows nothing
// about either format (rule 8: no converter service). This file is the page's side: the kind, the
// worker, and the sanitizer, which needs the page's DOM. DocumentPreview.svelte renders.

import type { ViewerKind } from './docs';
import { TooLargeToPreview, type DocHtml, type Sheet } from './officeparse';

export { TooLargeToPreview, type Sheet };

/** Larger than this is offered as a download. */
export const OFFICE_LIMIT = 25 * 1024 * 1024;

const DOCX_TYPES = new Set([
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.template',
]);
const XLSX_TYPES = new Set([
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  'application/vnd.openxmlformats-officedocument.spreadsheetml.template',
]);

/** `docx` or `xlsx` for the Office formats the board can show, by content type then filename
 * (uploads from some apps arrive as application/octet-stream). Old binary .doc/.xls, and
 * PowerPoint, are not read: they download. */
export function officeKind(contentType: string, filename: string): 'docx' | 'xlsx' | null {
  const ct = (contentType || '').toLowerCase();
  if (DOCX_TYPES.has(ct) || /\.(docx|docm|dotx)$/i.test(filename)) return 'docx';
  if (XLSX_TYPES.has(ct) || /\.(xlsx|xlsm|xltx)$/i.test(filename)) return 'xlsx';
  return null;
}

/** Whether a viewer kind is a document DocumentPreview draws (not the browser's own PDF or
 * image rendering). */
export function isDocumentKind(kind: ViewerKind): kind is 'docx' | 'xlsx' | 'table' | 'text' {
  return kind === 'docx' || kind === 'xlsx' || kind === 'table' || kind === 'text';
}

// --- Word -------------------------------------------------------------------------------------

const ALLOWED_TAGS = new Set([
  'p', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'ul', 'ol', 'li', 'strong', 'em', 'b', 'i', 'u', 's',
  'sup', 'sub', 'br', 'a', 'img', 'table', 'thead', 'tbody', 'tr', 'th', 'td', 'blockquote',
  'pre', 'code', 'span', 'div', 'hr', 'figure', 'figcaption', 'caption',
]);
const SPAN_ATTRS = new Set(['colspan', 'rowspan']);

/** Mammoth's HTML with only known tags, hrefs that are http(s) or mailto, images only as the
 * data: URIs mammoth inlines, and nothing else (no event handlers, no styles, no ids). The
 * document came from whoever uploaded it; it is shown, never trusted. */
export function sanitizeDocHtml(html: string, parser: DOMParser = new DOMParser()): string {
  const doc = parser.parseFromString(`<body>${html}</body>`, 'text/html');
  const out = doc.createElement('div');
  const walk = (from: Node, to: Element) => {
    for (const node of [...from.childNodes]) {
      if (node.nodeType === 3) {
        to.appendChild(doc.createTextNode(node.textContent ?? ''));
        continue;
      }
      if (node.nodeType !== 1) continue;
      const el = node as Element;
      const tag = el.tagName.toLowerCase();
      if (!ALLOWED_TAGS.has(tag)) {
        // Unknown wrapper: keep what it contains (a `<section>` or `<font>` is just a box).
        if (tag !== 'script' && tag !== 'style' && tag !== 'iframe' && tag !== 'object') walk(el, to);
        continue;
      }
      const clean = doc.createElement(tag);
      if (tag === 'a') {
        const href = el.getAttribute('href') ?? '';
        if (/^(https?:|mailto:)/i.test(href.trim())) {
          clean.setAttribute('href', href.trim());
          clean.setAttribute('target', '_blank');
          clean.setAttribute('rel', 'noopener noreferrer');
        }
      } else if (tag === 'img') {
        const src = el.getAttribute('src') ?? '';
        if (!/^data:image\//i.test(src)) continue;
        clean.setAttribute('src', src);
        clean.setAttribute('alt', el.getAttribute('alt') ?? '');
      } else if (tag === 'td' || tag === 'th') {
        for (const name of SPAN_ATTRS) {
          const v = el.getAttribute(name);
          if (v && /^\d{1,3}$/.test(v)) clean.setAttribute(name, v);
        }
      }
      walk(el, clean);
      to.appendChild(clean);
    }
  };
  walk(doc.body, out);
  return out.innerHTML;
}

// --- Excel ------------------------------------------------------------------------------------

/** Excel's column letters for a 1-based index: 1 -> A, 27 -> AA. */
export function columnLetter(n: number): string {
  let s = '';
  for (let x = n; x > 0; x = Math.floor((x - 1) / 26)) s = String.fromCharCode(65 + ((x - 1) % 26)) + s;
  return s;
}

// --- The worker ---------------------------------------------------------------------------------

/** How long a file may take to parse. The largest files the limits in officeparse.ts let through
 * finish in about a third of it on an ordinary computer. */
export const OFFICE_TIME_MS = 30_000;

export interface OfficeParts {
  docx: DocHtml;
  xlsx: Sheet[];
}

/** What the worker is asked, and what it answers. */
export interface OfficeRequest {
  kind: keyof OfficeParts;
  buf: ArrayBuffer;
}
export type OfficeReply = { parts: OfficeParts[keyof OfficeParts] } | { tooLarge: string } | { error: string };

async function parse<K extends keyof OfficeParts>(kind: K, blob: Blob, signal?: AbortSignal): Promise<OfficeParts[K]> {
  const buf = await blob.arrayBuffer();
  signal?.throwIfAborted();
  const worker = new Worker(new URL('./office.worker.ts', import.meta.url), { type: 'module' });
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    return await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new TooLargeToPreview('takes too long to parse')), OFFICE_TIME_MS);
      signal?.addEventListener('abort', () => reject(signal.reason));
      worker.onmessage = ({ data }: MessageEvent<OfficeReply>) => {
        if ('parts' in data) resolve(data.parts as OfficeParts[K]);
        else reject('tooLarge' in data ? new TooLargeToPreview(data.tooLarge) : new Error(data.error));
      };
      worker.onerror = (e) => reject(new Error(e.message || 'the preview worker failed'));
      worker.postMessage({ kind, buf } satisfies OfficeRequest, [buf]);
    });
  } finally {
    clearTimeout(timer);
    worker.terminate();
  }
}

/** The .docx as sanitized HTML, with mammoth's warnings (unsupported styles) for the console.
 * `signal` ends the parse, for a preview that was closed. */
export async function renderDocx(blob: Blob, signal?: AbortSignal): Promise<DocHtml> {
  const { html, warnings } = await parse('docx', blob, signal);
  return { html: sanitizeDocHtml(html), warnings };
}

/** The workbook's visible sheets as rows of formatted cells. */
export function readWorkbook(blob: Blob, signal?: AbortSignal): Promise<Sheet[]> {
  return parse('xlsx', blob, signal);
}
