// Native Selection and Range editing commands for DocBody (no document.execCommand).
// Pure DOM helpers so every command runs identically in browsers and under happy-dom.
import { normalizeChecklists } from './richdoc';

export type InlineMark = 'bold' | 'italic' | 'strikeThrough' | 'code';
export type BlockTag = 'h1' | 'h2' | 'h3' | 'p' | 'blockquote';

export interface SelectionOffsets {
  start: number;
  end: number;
  startPath?: number[];
  startNodeOffset?: number;
  endPath?: number[];
  endNodeOffset?: number;
}

export interface Snapshot {
  html: string;
  selection: SelectionOffsets | null;
}

const BLOCK_SELECTOR = 'p, h1, h2, h3, h4, h5, h6, li, pre, blockquote, td, th, div:not(.md-block):not(.md-table-wrap)';
const ZWS = '\u200B';

const MARK_SPEC: Record<InlineMark, { tag: string; selector: string }> = {
  bold: { tag: 'strong', selector: 'strong, b' },
  italic: { tag: 'em', selector: 'em, i' },
  strikeThrough: { tag: 's', selector: 's, del, strike' },
  code: { tag: 'code', selector: 'code' },
};

// --- Selection & DOM helpers ------------------------------------------------------------

function getSel(root: HTMLElement): Selection | null {
  return root.ownerDocument.defaultView?.getSelection() ?? null;
}

export function getEditorRange(root: HTMLElement): Range | null {
  const sel = getSel(root);
  if (!sel?.rangeCount) return null;
  const r = sel.getRangeAt(0);
  return root.contains(r.commonAncestorContainer) ? r : null;
}

export function setRange(root: HTMLElement, range: Range): void {
  const sel = getSel(root);
  if (!sel) return;
  sel.removeAllRanges();
  sel.addRange(range);
}

export function setCaret(node: Node, offset: number): void {
  const doc = node.ownerDocument;
  const sel = doc?.defaultView?.getSelection();
  if (!doc || !sel) return;
  const r = doc.createRange();
  r.setStart(node, offset);
  r.collapse(true);
  sel.removeAllRanges();
  sel.addRange(r);
}

export function closestIn<T extends Element = HTMLElement>(root: HTMLElement, node: Node | null, selector: string): T | null {
  if (!node || !root.contains(node)) return null;
  const start = node.nodeType === 1 ? (node as Element) : node.parentElement;
  const el = start?.closest(selector) ?? null;
  return el && root.contains(el) && el !== root ? (el as unknown as T) : null;
}

export function findBlock(root: HTMLElement, node: Node | null): HTMLElement | null {
  return closestIn<HTMLElement>(root, node, BLOCK_SELECTOR);
}

function isInsideAtom(root: HTMLElement, node: Node): boolean {
  const el = node.nodeType === 1 ? (node as Element) : node.parentElement;
  const atom = el?.closest('[contenteditable="false"]') ?? null;
  return !!atom && root.contains(atom) && atom !== root;
}

function textOffsetOf(root: HTMLElement, container: Node, offset: number): number {
  const pre = root.ownerDocument.createRange();
  pre.selectNodeContents(root);
  pre.setEnd(container, offset);
  return pre.toString().length;
}

function pathOfNode(root: HTMLElement, node: Node): number[] | undefined {
  const path: number[] = [];
  let cur: Node | null = node;
  while (cur && cur !== root) {
    const parent: ParentNode | null = cur.parentNode;
    if (!parent) return undefined;
    const idx = Array.from(parent.childNodes).indexOf(cur as ChildNode);
    if (idx < 0) return undefined;
    path.push(idx);
    cur = parent;
  }
  return cur === root ? path.reverse() : undefined;
}

function nodeAtPath(root: HTMLElement, path: number[]): Node | null {
  let cur: Node = root;
  for (const idx of path) {
    if (idx < 0 || idx >= cur.childNodes.length) return null;
    cur = cur.childNodes[idx];
  }
  return cur;
}

export function getSelectionOffsets(root: HTMLElement): SelectionOffsets | null {
  const r = getEditorRange(root);
  if (!r) return null;
  return {
    start: textOffsetOf(root, r.startContainer, r.startOffset),
    end: textOffsetOf(root, r.endContainer, r.endOffset),
    startPath: pathOfNode(root, r.startContainer),
    startNodeOffset: r.startOffset,
    endPath: pathOfNode(root, r.endContainer),
    endNodeOffset: r.endOffset,
  };
}

function resolveTextPoint(root: HTMLElement, offset: number): { node: Node; offset: number } | null {
  const doc = root.ownerDocument;
  const walk = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let left = Math.max(0, offset);
  let node: Node | null;
  let lastText: Text | null = null;
  while ((node = walk.nextNode())) {
    const t = node as Text;
    const atom = t.parentElement?.closest('[contenteditable="false"]');
    if (left <= t.length) {
      if (!atom || !root.contains(atom)) return { node: t, offset: left };
      const parent = atom.parentNode;
      if (parent) {
        const idx = Array.from(parent.childNodes).indexOf(atom as ChildNode) + 1;
        return { node: parent, offset: idx };
      }
      return null;
    }
    if (!atom || !root.contains(atom)) lastText = t;
    left -= t.length;
  }
  if (lastText) return { node: lastText, offset: lastText.length };
  const firstBlock = root.querySelector<HTMLElement>('p, h1, h2, h3, h4, h5, h6, li, blockquote, pre');
  if (firstBlock) {
    const startOffset = firstBlock.classList.contains('md-li-check') && firstBlock.firstChild?.nodeName === 'INPUT' ? 1 : 0;
    return { node: firstBlock, offset: startOffset };
  }
  return { node: root, offset: 0 };
}

export function restoreSelectionOffsets(root: HTMLElement, offsets: SelectionOffsets): void {
  if (offsets.startPath && offsets.endPath && offsets.startNodeOffset !== undefined && offsets.endNodeOffset !== undefined) {
    const sNode = nodeAtPath(root, offsets.startPath);
    const eNode = nodeAtPath(root, offsets.endPath);
    if (sNode && eNode) {
      const sMax = sNode.nodeType === 3 ? (sNode as Text).length : sNode.childNodes.length;
      const eMax = eNode.nodeType === 3 ? (eNode as Text).length : eNode.childNodes.length;
      const r = root.ownerDocument.createRange();
      r.setStart(sNode, Math.min(offsets.startNodeOffset, sMax));
      r.setEnd(eNode, Math.min(offsets.endNodeOffset, eMax));
      setRange(root, r);
      return;
    }
  }
  const start = resolveTextPoint(root, offsets.start);
  if (!start) return;
  const end = offsets.end === offsets.start ? start : (resolveTextPoint(root, offsets.end) ?? start);
  const r = root.ownerDocument.createRange();
  r.setStart(start.node, start.offset);
  r.setEnd(end.node, end.offset);
  setRange(root, r);
}

/** Keep caret after checkbox in a checklist item when positioned at offset 0. */
export function caretPastCheckbox(root: HTMLElement): void {
  const r = getEditorRange(root);
  if (!r || !r.collapsed) return;
  const li = r.startContainer as HTMLElement;
  if (li.nodeType === 1 && li.classList?.contains('md-li-check') && r.startOffset === 0) {
    const box = li.firstElementChild;
    if (box?.tagName === 'INPUT') setCaret(li, 1);
  }
}

function isEmptyContainer(el: Element): boolean {
  if (el.querySelector('img, hr, table, .embed-row, .task-chip, .doc-link')) return false;
  const text = (el.textContent ?? '').replace(/\u200B/g, '');
  return !text;
}

function ensureEditableEmpty(el: HTMLElement): void {
  const doc = el.ownerDocument;
  // Remove empty inline shells (like <strong></strong>) and leave a single <br>.
  if (el.classList.contains('md-li-check')) {
    const box = Array.from(el.children).find((c) => c.tagName === 'INPUT');
    if (isEmptyContainer(el)) {
      el.textContent = '';
      if (box) el.appendChild(box);
      el.appendChild(doc.createElement('br'));
    }
    return;
  }
  if (isEmptyContainer(el) && !el.querySelector('br')) {
    el.textContent = '';
    el.appendChild(doc.createElement('br'));
  }
}

function placeCaretAtStart(el: HTMLElement): void {
  if (el.classList.contains('md-li-check') && el.firstChild?.nodeName === 'INPUT') {
    const next = el.childNodes[1];
    if (next?.nodeType === 3) setCaret(next, 0);
    else setCaret(el, 1);
    return;
  }
  const walk = el.ownerDocument.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const firstText = walk.nextNode();
  if (firstText) setCaret(firstText, 0);
  else setCaret(el, 0);
}

/** Check whether `node` intersects `range` (compatible with both browsers and happy-dom). */
function nodeIntersectsRange(range: Range, node: Node): boolean {
  const doc = node.ownerDocument;
  if (!doc) return false;
  const nr = doc.createRange();
  nr.selectNode(node);
  return (
    range.compareBoundaryPoints(Range.START_TO_END, nr) > 0 &&
    range.compareBoundaryPoints(Range.END_TO_START, nr) < 0
  );
}

function collectSelectedTextNodes(root: HTMLElement, range: Range, skipPre = false): Text[] {
  const out: Text[] = [];
  const walk = root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  let node: Node | null;
  while ((node = walk.nextNode())) {
    const t = node as Text;
    if (!t.length) continue;
    if (isInsideAtom(root, t)) continue;
    if (skipPre && closestIn(root, t, 'pre')) continue;
    if (nodeIntersectsRange(range, t)) out.push(t);
  }
  return out;
}

/** Split boundary text nodes of `range` so selected text nodes align with range boundaries. */
function splitRangeTextBoundaries(range: Range): void {
  if (range.startContainer === range.endContainer && range.startContainer.nodeType === 3) {
    const text = range.startContainer as Text;
    const startOffset = range.startOffset;
    const endOffset = range.endOffset;
    if (endOffset < text.length) text.splitText(endOffset);
    const selected = startOffset > 0 ? text.splitText(startOffset) : text;
    range.setStart(selected, 0);
    range.setEnd(selected, selected.length);
    return;
  }
  if (range.endContainer.nodeType === 3) {
    const endText = range.endContainer as Text;
    if (range.endOffset > 0 && range.endOffset < endText.length) {
      endText.splitText(range.endOffset);
    }
  }
  if (range.startContainer.nodeType === 3) {
    const startText = range.startContainer as Text;
    if (range.startOffset > 0 && range.startOffset < startText.length) {
      const right = startText.splitText(range.startOffset);
      range.setStart(right, 0);
    }
  }
}

function matchingMarkAncestor(root: HTMLElement, node: Node, mark: InlineMark): HTMLElement | null {
  const el = closestIn<HTMLElement>(root, node, MARK_SPEC[mark].selector);
  if (!el) return null;
  if (mark === 'code' && closestIn(root, el, 'pre')) return null;
  return el;
}

function unwrapElement(el: HTMLElement): Node[] {
  const children = Array.from(el.childNodes);
  el.replaceWith(...children);
  return children;
}

/** Unwrap a single text node from its matching mark ancestor, splitting the ancestor if needed. */
function unwrapTextFromMark(root: HTMLElement, text: Text, mark: InlineMark): void {
  const ancestor = matchingMarkAncestor(root, text, mark);
  if (!ancestor || !ancestor.parentNode) return;
  const doc = root.ownerDocument;

  const afterRange = doc.createRange();
  afterRange.setStartAfter(text);
  afterRange.setEnd(ancestor, ancestor.childNodes.length);
  const afterFrag = afterRange.extractContents();

  const beforeRange = doc.createRange();
  beforeRange.setStart(ancestor, 0);
  beforeRange.setEndBefore(text);
  const beforeFrag = beforeRange.extractContents();

  // `text` may still be wrapped in inner marks inside `ancestor` (e.g. <strong><em>text</em></strong>).
  const midRange = doc.createRange();
  midRange.selectNodeContents(ancestor);
  const midFrag = midRange.extractContents();

  const parent = ancestor.parentNode;
  if (beforeFrag.textContent || beforeFrag.querySelector?.('img, br')) {
    const beforeEl = ancestor.cloneNode(false) as HTMLElement;
    beforeEl.appendChild(beforeFrag);
    parent.insertBefore(beforeEl, ancestor);
  }
  parent.insertBefore(midFrag, ancestor);
  if (afterFrag.textContent || afterFrag.querySelector?.('img, br')) {
    const afterEl = ancestor.cloneNode(false) as HTMLElement;
    afterEl.appendChild(afterFrag);
    parent.insertBefore(afterEl, ancestor);
  }
  ancestor.remove();
}

function mergeAdjacentMarks(parent: Node | null, tagName: string): void {
  if (!parent) return;
  const upper = tagName.toUpperCase();
  let cur = parent.firstChild;
  while (cur) {
    const next = cur.nextSibling;
    if (cur.nodeType === 1 && next?.nodeType === 1 && (cur as Element).tagName === upper && (next as Element).tagName === upper) {
      while (next.firstChild) cur.appendChild(next.firstChild);
      next.remove();
      continue;
    }
    cur = next;
  }
}

// --- Inline mark toggling ---------------------------------------------------------------

export function toggleInlineMark(root: HTMLElement, mark: InlineMark): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;
  const { tag } = MARK_SPEC[mark];

  if (r.collapsed) {
    const existing = matchingMarkAncestor(root, r.startContainer, mark);
    if (mark === 'code') {
      if (existing) {
        const offsets = getSelectionOffsets(root);
        unwrapElement(existing);
        if (offsets) restoreSelectionOffsets(root, offsets);
        return;
      }
      const code = doc.createElement('code');
      const txt = doc.createTextNode('code');
      code.appendChild(txt);
      r.insertNode(code);
      const nextRange = doc.createRange();
      nextRange.selectNodeContents(txt);
      setRange(root, nextRange);
      return;
    }

    if (existing) {
      // Exit the mark at the caret position.
      const before = doc.createRange();
      before.setStart(existing, 0);
      before.setEnd(r.startContainer, r.startOffset);
      const after = doc.createRange();
      after.setStart(r.startContainer, r.startOffset);
      after.setEnd(existing, existing.childNodes.length);

      const zws = doc.createTextNode(ZWS);
      if (!before.toString()) {
        existing.parentNode?.insertBefore(zws, existing);
      } else if (!after.toString()) {
        existing.parentNode?.insertBefore(zws, existing.nextSibling);
      } else {
        const tailFrag = after.extractContents();
        const tailEl = existing.cloneNode(false) as HTMLElement;
        tailEl.appendChild(tailFrag);
        existing.parentNode?.insertBefore(zws, existing.nextSibling);
        existing.parentNode?.insertBefore(tailEl, zws.nextSibling);
      }
      setCaret(zws, 1);
      return;
    }

    // Enter a new mark at collapsed caret.
    const el = doc.createElement(tag);
    const zws = doc.createTextNode(ZWS);
    el.appendChild(zws);
    r.insertNode(el);
    setCaret(zws, 1);
    return;
  }

  // Non-collapsed selection: align text node boundaries first.
  splitRangeTextBoundaries(r);
  const nodes = collectSelectedTextNodes(root, r, mark === 'code');
  if (!nodes.length) return;

  const nonEmpty = nodes.filter((t) => t.textContent?.replace(/\u200B/g, '').length);
  const allMarked = nonEmpty.length > 0 && nonEmpty.every((t) => !!matchingMarkAncestor(root, t, mark));

  if (allMarked) {
    for (const t of nodes) {
      while (matchingMarkAncestor(root, t, mark)) {
        unwrapTextFromMark(root, t, mark);
      }
    }
  } else {
    const parents = new Set<Node>();
    for (const t of nodes) {
      if (matchingMarkAncestor(root, t, mark)) continue;
      const wrapper = doc.createElement(tag);
      t.parentNode?.insertBefore(wrapper, t);
      wrapper.appendChild(t);
      if (wrapper.parentNode) parents.add(wrapper.parentNode);
    }
    for (const p of parents) mergeAdjacentMarks(p, tag);
  }

  const first = nodes[0];
  const last = nodes[nodes.length - 1];
  if (root.contains(first) && root.contains(last)) {
    const nextRange = doc.createRange();
    nextRange.setStart(first, 0);
    nextRange.setEnd(last, last.length);
    setRange(root, nextRange);
  }
}

// --- List helpers (shared by block conversion & list commands) --------------------------

/** Split `list` around `li` and replace `li` with `replacement` in `list`'s parent. */
function liftListItem(list: HTMLElement, li: HTMLElement, replacement: HTMLElement): void {
  const doc = list.ownerDocument;
  const parent = list.parentNode;
  if (!parent) return;

  const items = Array.from(list.children);
  const idx = items.indexOf(li);
  if (idx < 0) return;

  const before = items.slice(0, idx);
  const after = items.slice(idx + 1);

  if (before.length && after.length) {
    const afterList = list.cloneNode(false) as HTMLElement;
    for (const item of after) afterList.appendChild(item);
    li.remove();
    parent.insertBefore(replacement, list.nextSibling);
    parent.insertBefore(afterList, replacement.nextSibling);
  } else if (before.length) {
    li.remove();
    parent.insertBefore(replacement, list.nextSibling);
  } else if (after.length) {
    li.remove();
    parent.insertBefore(replacement, list);
  } else {
    list.replaceWith(replacement);
  }
  void doc;
}

function stripChecklistFromLi(li: HTMLElement): void {
  for (const box of Array.from(li.children).filter((c) => c.tagName === 'INPUT')) box.remove();
  li.classList.remove('md-li-check', 'ticked');
}

function liToParagraph(li: HTMLElement): HTMLElement {
  const doc = li.ownerDocument;
  stripChecklistFromLi(li);
  const p = doc.createElement('p');
  // Keep nested lists out of the paragraph by leaving only inline content in `p` if needed.
  for (const child of Array.from(li.childNodes)) {
    if (child.nodeType === 1 && ((child as Element).tagName === 'UL' || (child as Element).tagName === 'OL')) continue;
    p.appendChild(child);
  }
  ensureEditableEmpty(p);
  return p;
}

// --- Block conversion -------------------------------------------------------------------

interface SavedRange {
  startContainer: Node;
  startOffset: number;
  endContainer: Node;
  endOffset: number;
}

function saveDomRange(root: HTMLElement): SavedRange | null {
  const r = getEditorRange(root);
  if (!r) return null;
  return {
    startContainer: r.startContainer,
    startOffset: r.startOffset,
    endContainer: r.endContainer,
    endOffset: r.endOffset,
  };
}

function restoreDomRange(root: HTMLElement, saved: SavedRange | null, remap?: Map<Node, Node>, fallback?: HTMLElement): void {
  if (saved) {
    const sNode = remap?.get(saved.startContainer) ?? saved.startContainer;
    const eNode = remap?.get(saved.endContainer) ?? saved.endContainer;
    if (root.contains(sNode) && root.contains(eNode)) {
      const sMax = sNode.nodeType === 3 ? (sNode as Text).length : sNode.childNodes.length;
      const eMax = eNode.nodeType === 3 ? (eNode as Text).length : eNode.childNodes.length;
      const nr = root.ownerDocument.createRange();
      nr.setStart(sNode, Math.min(saved.startOffset, sMax));
      nr.setEnd(eNode, Math.min(saved.endOffset, eMax));
      setRange(root, nr);
      return;
    }
  }
  if (fallback && root.contains(fallback)) placeCaretAtStart(fallback);
}

function replaceBlockTag(root: HTMLElement, el: HTMLElement, tag: 'h1' | 'h2' | 'h3' | 'p'): HTMLElement {
  const doc = root.ownerDocument;
  const saved = saveDomRange(root);

  const next = doc.createElement(tag);
  while (el.firstChild) next.appendChild(el.firstChild);
  ensureEditableEmpty(next);
  el.replaceWith(next);

  restoreDomRange(root, saved, new Map([[el, next]]), next);
  return next;
}

export function formatBlock(root: HTMLElement, tag: BlockTag): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;

  if (tag === 'blockquote') {
    const q = closestIn<HTMLElement>(root, r.startContainer, 'blockquote');
    if (q) {
      const hasBlocks = Array.from(q.children).some((c) => /^(P|DIV|H\d|UL|OL)$/.test(c.tagName));
      if (hasBlocks) {
        const saved = saveDomRange(root);
        const firstChild = q.firstElementChild as HTMLElement | null;
        q.replaceWith(...Array.from(q.childNodes));
        restoreDomRange(root, saved, undefined, firstChild ?? undefined);
      } else {
        const saved = saveDomRange(root);
        const p = doc.createElement('p');
        p.append(...Array.from(q.childNodes));
        ensureEditableEmpty(p);
        q.replaceWith(p);
        restoreDomRange(root, saved, new Map([[q, p]]), p);
      }
      return;
    }

    const b = findBlock(root, r.startContainer);
    const saved = saveDomRange(root);
    if (b && b.tagName === 'LI' && b.parentElement && /^(UL|OL)$/.test(b.parentElement.tagName)) {
      const bq = doc.createElement('blockquote');
      const p = liToParagraph(b);
      bq.appendChild(p);
      liftListItem(b.parentElement, b, bq);
      restoreDomRange(root, saved, new Map([[b, p]]), p);
      return;
    }
    if (b && !/^(TD|TH|PRE)$/.test(b.tagName)) {
      const bq = doc.createElement('blockquote');
      const p = doc.createElement('p');
      while (b.firstChild) p.appendChild(b.firstChild);
      ensureEditableEmpty(p);
      bq.appendChild(p);
      b.replaceWith(bq);
      restoreDomRange(root, saved, new Map([[b, p]]), p);
      return;
    }
    const bq = doc.createElement('blockquote');
    const p = doc.createElement('p');
    p.appendChild(doc.createElement('br'));
    bq.appendChild(p);
    r.insertNode(bq);
    setCaret(p, 0);
    return;
  }

  const b = findBlock(root, r.startContainer);
  if (!b) {
    const el = doc.createElement(tag);
    el.appendChild(doc.createElement('br'));
    r.insertNode(el);
    setCaret(el, 0);
    return;
  }
  if (/^(TD|TH|PRE)$/.test(b.tagName)) return;

  if (b.tagName === 'LI' && b.parentElement && /^(UL|OL)$/.test(b.parentElement.tagName)) {
    const saved = saveDomRange(root);
    const replacement = doc.createElement(tag);
    stripChecklistFromLi(b);
    for (const child of Array.from(b.childNodes)) {
      if (child.nodeType === 1 && ((child as Element).tagName === 'UL' || (child as Element).tagName === 'OL')) continue;
      replacement.appendChild(child);
    }
    ensureEditableEmpty(replacement);
    liftListItem(b.parentElement, b, replacement);
    restoreDomRange(root, saved, new Map([[b, replacement]]), replacement);
    return;
  }

  if (b.tagName === 'BLOCKQUOTE') {
    const saved = saveDomRange(root);
    const replacement = doc.createElement(tag);
    while (b.firstChild) replacement.appendChild(b.firstChild);
    ensureEditableEmpty(replacement);
    b.replaceWith(replacement);
    restoreDomRange(root, saved, new Map([[b, replacement]]), replacement);
    return;
  }

  replaceBlockTag(root, b, tag);
}

export function toggleHeading(root: HTMLElement, tag: 'h1' | 'h2' | 'h3'): void {
  const r = getEditorRange(root);
  if (!r) return;
  const b = findBlock(root, r.startContainer);
  formatBlock(root, b?.tagName.toLowerCase() === tag ? 'p' : tag);
}

export function toggleQuote(root: HTMLElement, callout = false): void {
  const r = getEditorRange(root);
  if (!r) return;
  const wasQuote = !!closestIn(root, r.startContainer, 'blockquote');
  formatBlock(root, 'blockquote');
  if (!wasQuote && callout) insertText(root, '💡 ');
}

// --- List & checklist commands ----------------------------------------------------------

function selectedBlocksInRange(root: HTMLElement, range: Range): HTMLElement[] {
  const startBlock = findBlock(root, range.startContainer);
  if (range.collapsed || !startBlock) return startBlock ? [startBlock] : [];
  const endBlock = findBlock(root, range.endContainer);
  if (!endBlock || startBlock === endBlock) return [startBlock];
  const all = Array.from(root.querySelectorAll<HTMLElement>(BLOCK_SELECTOR)).filter(
    (el) => !el.querySelector(BLOCK_SELECTOR) && nodeIntersectsRange(range, el),
  );
  return all.length ? all : [startBlock];
}

export function toggleList(root: HTMLElement, kind: 'ul' | 'ol'): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;
  const saved = saveDomRange(root);

  const li = closestIn<HTMLElement>(root, r.startContainer, 'li');
  const list = li?.parentElement && /^(UL|OL)$/.test(li.parentElement.tagName) ? li.parentElement : closestIn<HTMLElement>(root, r.startContainer, 'ul, ol');

  if (list?.classList.contains('checks') && kind === 'ul') {
    list.classList.remove('checks');
    for (const box of Array.from(list.querySelectorAll('input'))) box.remove();
    for (const item of Array.from(list.querySelectorAll('li.md-li-check'))) item.classList.remove('md-li-check', 'ticked');
    restoreDomRange(root, saved, undefined, li ?? undefined);
    return;
  }

  if (list && li) {
    const targetTag = kind.toUpperCase();
    if (list.tagName === targetTag) {
      // Toggle off: lift current li out into <p>.
      const nested = Array.from(li.children).filter((c) => c.tagName === 'UL' || c.tagName === 'OL');
      const p = liToParagraph(li);
      liftListItem(list, li, p);
      for (const sub of nested.reverse()) p.after(sub);
      restoreDomRange(root, saved, new Map([[li, p]]), p);
      return;
    }
    // Switch list kind (UL <-> OL).
    const replacement = doc.createElement(kind);
    if (list.classList.contains('checks')) {
      for (const box of Array.from(list.querySelectorAll(':scope > li > input'))) box.remove();
      for (const item of Array.from(list.querySelectorAll(':scope > li.md-li-check'))) item.classList.remove('md-li-check', 'ticked');
    }
    while (list.firstChild) replacement.appendChild(list.firstChild);
    list.replaceWith(replacement);
    restoreDomRange(root, saved, new Map([[list, replacement]]), li);
    return;
  }

  // Wrap current block(s) into a new <ul> or <ol>.
  const blocks = selectedBlocksInRange(root, r).filter((b) => !/^(TD|TH|PRE|LI)$/.test(b.tagName));
  if (!blocks.length) {
    const newList = doc.createElement(kind);
    const newLi = doc.createElement('li');
    newLi.appendChild(doc.createElement('br'));
    newList.appendChild(newLi);
    r.insertNode(newList);
    setCaret(newLi, 0);
    return;
  }

  const newList = doc.createElement(kind);
  const remap = new Map<Node, Node>();
  const first = blocks[0];
  first.parentNode?.insertBefore(newList, first);
  for (const b of blocks) {
    const newLi = doc.createElement('li');
    while (b.firstChild) newLi.appendChild(b.firstChild);
    ensureEditableEmpty(newLi);
    newList.appendChild(newLi);
    remap.set(b, newLi);
    b.remove();
  }

  restoreDomRange(root, saved, remap, newList.firstElementChild as HTMLElement);
}

export function toggleChecklist(root: HTMLElement): void {
  const r = getEditorRange(root);
  if (!r) return;
  const ul = closestIn<HTMLElement>(root, r.startContainer, 'ul, ol');
  if (ul?.classList.contains('checks')) {
    const li = closestIn<HTMLElement>(root, r.startContainer, 'li');
    if (li && li.parentElement === ul) {
      exitChecklistItem(root, li);
      return;
    }
    for (const box of Array.from(ul.querySelectorAll(':scope > li > input'))) box.remove();
    ul.classList.remove('checks');
    toggleList(root, 'ul');
    return;
  }
  if (!ul || ul.tagName !== 'UL') toggleList(root, 'ul');
  const currentUl = closestIn<HTMLElement>(root, getEditorRange(root)?.startContainer ?? null, 'ul');
  if (currentUl) {
    currentUl.classList.add('checks');
    normalizeChecklists(root);
    caretPastCheckbox(root);
  }
}

export function exitChecklistItem(root: HTMLElement, li: HTMLElement): void {
  const list = li.parentElement;
  if (!list || !/^(UL|OL)$/.test(list.tagName)) {
    stripChecklistFromLi(li);
    return;
  }
  const nested = Array.from(li.children).filter((c) => c.tagName === 'UL' || c.tagName === 'OL');
  const p = liToParagraph(li);
  liftListItem(list, li, p);
  for (const sub of nested.reverse()) p.after(sub);
  placeCaretAtStart(p);
}

export function indentListItem(root: HTMLElement): void {
  const r = getEditorRange(root);
  if (!r) return;
  const li = closestIn<HTMLElement>(root, r.startContainer, 'li');
  if (!li || !li.parentElement || !/^(UL|OL)$/.test(li.parentElement.tagName)) return;
  const prev = li.previousElementSibling as HTMLElement | null;
  if (!prev || prev.tagName !== 'LI') return;

  const saved = saveDomRange(root);
  const parentList = li.parentElement;
  let sub = Array.from(prev.children).find((c) => c.tagName === 'UL' || c.tagName === 'OL') as HTMLElement | undefined;
  if (!sub) {
    sub = root.ownerDocument.createElement(parentList.tagName.toLowerCase());
    if (parentList.classList.contains('checks')) sub.classList.add('checks');
    prev.appendChild(sub);
  }
  sub.appendChild(li);
  if (parentList.classList.contains('checks')) normalizeChecklists(root);
  restoreDomRange(root, saved, undefined, li);
}

export function outdentListItem(root: HTMLElement): void {
  const r = getEditorRange(root);
  if (!r) return;
  const li = closestIn<HTMLElement>(root, r.startContainer, 'li');
  const list = li?.parentElement;
  if (!li || !list || !/^(UL|OL)$/.test(list.tagName)) return;

  const saved = saveDomRange(root);
  const outerLi = list.parentElement;
  if (outerLi && outerLi.tagName === 'LI' && outerLi.parentElement && root.contains(outerLi)) {
    // Move following siblings of `li` into a nested list inside `li`.
    const following: Element[] = [];
    let sib = li.nextElementSibling;
    while (sib) {
      following.push(sib);
      sib = sib.nextElementSibling;
    }
    if (following.length) {
      let sub = Array.from(li.children).find((c) => c.tagName === 'UL' || c.tagName === 'OL') as HTMLElement | undefined;
      if (!sub) {
        sub = root.ownerDocument.createElement(list.tagName.toLowerCase());
        if (list.classList.contains('checks')) sub.classList.add('checks');
        li.appendChild(sub);
      }
      for (const f of following) sub.appendChild(f);
    }
    outerLi.parentElement.insertBefore(li, outerLi.nextSibling);
    if (!list.children.length) list.remove();
    restoreDomRange(root, saved, undefined, li);
    return;
  }

  // Top-level list item: convert to paragraph.
  const nested = Array.from(li.children).filter((c) => c.tagName === 'UL' || c.tagName === 'OL');
  const p = liToParagraph(li);
  liftListItem(list, li, p);
  for (const sub of nested.reverse()) p.after(sub);
  restoreDomRange(root, saved, new Map([[li, p]]), p);
}

// --- Range-based insertions, deletions & paragraph splitting ----------------------------

export function insertText(root: HTMLElement, text: string): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;
  if (!r.collapsed) r.deleteContents();

  const normalized = text.replace(/\r\n?/g, '\n');
  const inPre = !!closestIn(root, r.startContainer, 'pre');

  if (inPre || !normalized.includes('\n')) {
    const node = doc.createTextNode(normalized);
    r.insertNode(node);
    setCaret(node, node.length);
    return;
  }

  // Multi-line plain text outside <pre>: blank lines split paragraphs, single newlines insert <br>.
  const paragraphs = normalized.split(/\n{2,}/);
  paragraphs.forEach((para, pIdx) => {
    if (pIdx > 0) splitParagraph(root);
    const lines = para.split('\n');
    lines.forEach((line, lIdx) => {
      if (lIdx > 0) {
        const cur = getEditorRange(root);
        if (cur) {
          const br = doc.createElement('br');
          cur.insertNode(br);
          const afterBr = doc.createRange();
          afterBr.setStartAfter(br);
          afterBr.collapse(true);
          setRange(root, afterBr);
        }
      }
      if (line) {
        const cur = getEditorRange(root);
        if (cur) {
          const tn = doc.createTextNode(line);
          cur.insertNode(tn);
          setCaret(tn, tn.length);
        }
      }
    });
  });
}

export function insertLineBreak(root: HTMLElement): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;
  if (!r.collapsed) r.deleteContents();

  const br = doc.createElement('br');
  r.insertNode(br);

  // If the <br> is at the very end of a <pre>/<code> or block, add a trailing <br> if none follows
  // so the cursor visibly moves onto the new blank line.
  const next = doc.createRange();
  next.setStartAfter(br);
  next.collapse(true);
  setRange(root, next);
}

export function applyLinkRange(root: HTMLElement, url: string, label?: string): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;
  const existing = closestIn<HTMLAnchorElement>(root, r.startContainer, 'a[href]');

  if (!url) {
    if (existing) {
      const offsets = getSelectionOffsets(root);
      unwrapElement(existing);
      if (offsets) restoreSelectionOffsets(root, offsets);
    }
    return;
  }

  if (existing) {
    existing.setAttribute('href', url);
    return;
  }

  if (r.collapsed) {
    const a = doc.createElement('a');
    a.setAttribute('href', url);
    a.textContent = label || url;
    r.insertNode(a);
    const after = doc.createRange();
    after.setStartAfter(a);
    after.collapse(true);
    setRange(root, after);
    return;
  }

  const startBlock = findBlock(root, r.startContainer);
  const endBlock = findBlock(root, r.endContainer);
  if (startBlock && startBlock === endBlock) {
    const frag = r.extractContents();
    const a = doc.createElement('a');
    a.setAttribute('href', url);
    a.appendChild(frag);
    r.insertNode(a);
    const next = doc.createRange();
    next.selectNodeContents(a);
    setRange(root, next);
    return;
  }

  // Cross-block selection: wrap text nodes in each block with <a>.
  splitRangeTextBoundaries(r);
  const nodes = collectSelectedTextNodes(root, r);
  if (!nodes.length) return;
  for (const t of nodes) {
    const a = doc.createElement('a');
    a.setAttribute('href', url);
    t.parentNode?.insertBefore(a, t);
    a.appendChild(t);
  }
  const next = doc.createRange();
  next.setStart(nodes[0], 0);
  next.setEnd(nodes[nodes.length - 1], nodes[nodes.length - 1].length);
  setRange(root, next);
}

export function insertPageLinkRange(root: HTMLElement, id: string, title: string): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;
  if (!r.collapsed) r.deleteContents();

  const a = doc.createElement('a');
  a.className = 'doc-link';
  a.setAttribute('href', `#/docs/${id}`);
  a.dataset.doc = id;
  a.setAttribute('contenteditable', 'false');
  a.textContent = title;

  const space = doc.createTextNode('\u00A0');
  const frag = doc.createDocumentFragment();
  frag.appendChild(a);
  frag.appendChild(space);
  r.insertNode(frag);
  setCaret(space, 1);
}

export function deleteRange(root: HTMLElement, range: Range): void {
  if (!root.contains(range.commonAncestorContainer)) return;
  const b = findBlock(root, range.startContainer);
  range.deleteContents();
  range.collapse(true);
  if (b && root.contains(b) && isEmptyContainer(b)) {
    ensureEditableEmpty(b);
    placeCaretAtStart(b);
    return;
  }
  setRange(root, range);
}

/** Insert `newBlock` after `block`, stepping outside a `.md-block` wrapper when `block` is its last child
 * and `stepOut` is true (so untouched source wrappers keep their original `data-b` mapping). */
function insertBlockAfter(root: HTMLElement, block: HTMLElement, newBlock: HTMLElement, stepOut: boolean): void {
  const parent = block.parentElement;
  if (stepOut && parent && parent !== root && parent.classList.contains('md-block') && parent.lastElementChild === block) {
    parent.after(newBlock);
  } else {
    block.after(newBlock);
  }
}

export function splitParagraph(root: HTMLElement): void {
  const r = getEditorRange(root);
  if (!r) return;
  const doc = root.ownerDocument;

  if (!r.collapsed) r.deleteContents();

  if (closestIn(root, r.startContainer, 'pre')) {
    insertLineBreak(root);
    return;
  }
  if (closestIn(root, r.startContainer, 'td, th')) {
    insertLineBreak(root);
    return;
  }

  // List item split / exit.
  const li = closestIn<HTMLElement>(root, r.startContainer, 'li');
  if (li) {
    const empty = isEmptyContainer(li);
    if (li.classList.contains('md-li-check') && empty) {
      exitChecklistItem(root, li);
      return;
    }
    if (empty) {
      outdentListItem(root);
      return;
    }
    // Extract everything in `li` after the caret (excluding nested lists, which stay or move with the new item).
    const tailRange = doc.createRange();
    tailRange.setStart(r.startContainer, r.startOffset);
    const firstNested = Array.from(li.children).find((c) => c.tagName === 'UL' || c.tagName === 'OL');
    if (firstNested) tailRange.setEndBefore(firstNested);
    else tailRange.setEnd(li, li.childNodes.length);

    const tail = tailRange.extractContents();
    const newLi = doc.createElement('li');
    newLi.appendChild(tail);
    ensureEditableEmpty(li);
    ensureEditableEmpty(newLi);
    li.after(newLi);

    if (li.parentElement?.classList.contains('checks')) {
      normalizeChecklists(root);
    }
    placeCaretAtStart(newLi);
    return;
  }

  const b = findBlock(root, r.startContainer);
  if (!b) {
    const p = doc.createElement('p');
    p.appendChild(doc.createElement('br'));
    r.insertNode(p);
    setCaret(p, 0);
    return;
  }

  // Empty line inside a blockquote exits the blockquote.
  const bq = closestIn<HTMLElement>(root, r.startContainer, 'blockquote');
  if (bq && isEmptyContainer(b)) {
    const p = doc.createElement('p');
    p.appendChild(doc.createElement('br'));
    if (b === bq) {
      bq.replaceWith(p);
    } else {
      b.remove();
      insertBlockAfter(root, bq, p, true);
      if (!bq.children.length && !bq.textContent?.trim()) bq.remove();
    }
    setCaret(p, 0);
    return;
  }

  // Split headings, paragraphs, divs, or direct blockquote text into a new <p>.
  const tailRange = doc.createRange();
  tailRange.setStart(r.startContainer, r.startOffset);
  tailRange.setEnd(b, b.childNodes.length);
  const tail = tailRange.extractContents();

  const nextP = doc.createElement('p');
  nextP.appendChild(tail);
  const tailEmpty = isEmptyContainer(nextP);
  if (tailEmpty) {
    nextP.textContent = '';
    nextP.appendChild(doc.createElement('br'));
  }

  ensureEditableEmpty(b);

  if (b === bq) {
    // Direct inline text inside <blockquote>: wrap original in <p> and put nextP inside bq.
    const firstP = doc.createElement('p');
    while (bq.firstChild) firstP.appendChild(bq.firstChild);
    ensureEditableEmpty(firstP);
    bq.appendChild(firstP);
    bq.appendChild(nextP);
  } else {
    insertBlockAfter(root, b, nextP, tailEmpty);
  }

  placeCaretAtStart(nextP);
}

// --- Undo / Redo history ----------------------------------------------------------------

const MAX_HISTORY = 100;
const COALESCE_MS = 500;

export class EditHistory {
  private undoStack: Snapshot[] = [];
  private redoStack: Snapshot[] = [];
  private current: Snapshot | null = null;
  private lastCoalesceAt = 0;
  private lastWasCoalesced = false;

  get canUndo(): boolean {
    return this.undoStack.length > 0;
  }

  get canRedo(): boolean {
    return this.redoStack.length > 0;
  }

  reset(snap: Snapshot): void {
    this.undoStack = [];
    this.redoStack = [];
    this.current = { html: snap.html, selection: snap.selection ? { ...snap.selection } : null };
    this.lastCoalesceAt = 0;
    this.lastWasCoalesced = false;
  }

  /** Seal any uncommitted state (e.g. before a programmatic command) so undo returns cleanly to it. */
  seal(snap: Snapshot): void {
    if (!this.current) {
      this.reset(snap);
      return;
    }
    if (this.current.html !== snap.html) {
      this.pushUndo(this.current);
      this.current = { html: snap.html, selection: snap.selection ? { ...snap.selection } : null };
      this.redoStack = [];
    } else {
      this.current.selection = snap.selection ? { ...snap.selection } : null;
    }
    this.lastWasCoalesced = false;
  }

  record(snap: Snapshot, opts?: { coalesce?: boolean; now?: number }): void {
    const next: Snapshot = { html: snap.html, selection: snap.selection ? { ...snap.selection } : null };
    if (!this.current) {
      this.current = next;
      return;
    }
    if (this.current.html === next.html) {
      this.current.selection = next.selection;
      return;
    }
    const now = opts?.now ?? Date.now();
    if (opts?.coalesce && this.lastWasCoalesced && now - this.lastCoalesceAt <= COALESCE_MS) {
      this.current = next;
      this.lastCoalesceAt = now;
      this.redoStack = [];
      return;
    }
    this.pushUndo(this.current);
    this.current = next;
    this.redoStack = [];
    this.lastWasCoalesced = !!opts?.coalesce;
    this.lastCoalesceAt = now;
  }

  undo(): Snapshot | null {
    if (!this.undoStack.length || !this.current) return null;
    this.redoStack.push(this.current);
    this.current = this.undoStack.pop()!;
    this.lastWasCoalesced = false;
    return this.current;
  }

  redo(): Snapshot | null {
    if (!this.redoStack.length || !this.current) return null;
    this.undoStack.push(this.current);
    this.current = this.redoStack.pop()!;
    this.lastWasCoalesced = false;
    return this.current;
  }

  private pushUndo(snap: Snapshot): void {
    this.undoStack.push(snap);
    if (this.undoStack.length > MAX_HISTORY) this.undoStack.shift();
  }
}
