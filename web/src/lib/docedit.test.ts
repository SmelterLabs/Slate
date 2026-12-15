// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest';
import { renderDoc, type DocCtx } from './docmd';
import {
  applyLinkRange,
  deleteRange,
  EditHistory,
  exitChecklistItem,
  formatBlock,
  getSelectionOffsets,
  indentListItem,
  insertLineBreak,
  insertPageLinkRange,
  insertText,
  outdentListItem,
  restoreSelectionOffsets,
  setCaret,
  setRange,
  splitParagraph,
  toggleChecklist,
  toggleHeading,
  toggleInlineMark,
  toggleList,
  toggleQuote,
} from './docedit';
import { blocksMd, drawEditor, editorMarkdown } from './richdoc';

const ctx: DocCtx = {
  task: (id) => (id === 'AAAAAAAAAAAA' ? { title: 'Buy paint', done: false, color: 'red' } : null),
  doc: (id) => (id === 'BBBBBBBBBBBB' ? { title: 'Plan', icon: null } : null),
};

function mount(html: string): HTMLElement {
  const root = document.createElement('div');
  root.setAttribute('contenteditable', 'true');
  root.innerHTML = html;
  document.body.appendChild(root);
  return root;
}

function selectText(root: HTMLElement, node: Text, start = 0, end = node.length): Range {
  const r = document.createRange();
  r.setStart(node, start);
  r.setEnd(node, end);
  setRange(root, r);
  return r;
}

afterEach(() => {
  document.body.innerHTML = '';
  window.getSelection()?.removeAllRanges();
});

describe('toggleInlineMark', () => {
  it('toggles bold, italic, and strikeThrough on a single text node', () => {
    const root = mount('<p>Hello world</p>');
    const text = root.querySelector('p')!.firstChild as Text;
    selectText(root, text, 6, 11);

    toggleInlineMark(root, 'bold');
    expect(blocksMd(root)).toBe('Hello **world**');

    // Toggling again unwraps the mark.
    toggleInlineMark(root, 'bold');
    expect(blocksMd(root)).toBe('Hello world');

    toggleInlineMark(root, 'italic');
    expect(blocksMd(root)).toBe('Hello _world_');

    toggleInlineMark(root, 'strikeThrough');
    expect(blocksMd(root)).toBe('Hello _~~world~~_');
  });

  it('unwraps a partial selection inside an existing mark', () => {
    const root = mount('<p><strong>one two three</strong></p>');
    const text = root.querySelector('strong')!.firstChild as Text;
    selectText(root, text, 4, 7);

    toggleInlineMark(root, 'bold');
    expect(blocksMd(root)).toBe('**one** two **three**');
  });

  it('toggles marks across multi-node and cross-block selections', () => {
    const root = mount('<p>Alpha <em>beta</em></p><p>Gamma</p>');
    const startNode = root.querySelectorAll('p')[0].firstChild as Text;
    const endNode = root.querySelectorAll('p')[1].firstChild as Text;
    const r = document.createRange();
    r.setStart(startNode, 0);
    r.setEnd(endNode, 5);
    setRange(root, r);

    toggleInlineMark(root, 'bold');
    expect(blocksMd(root)).toBe('**Alpha** _**beta**_\n\n**Gamma**');
    // Never wraps block elements inside inline marks.
    expect(root.querySelector('strong p')).toBeNull();

    // Toggling again removes bold across both blocks.
    toggleInlineMark(root, 'bold');
    expect(blocksMd(root)).toBe('Alpha _beta_\n\nGamma');
  });

  it('handles collapsed caret for bold and inline code', () => {
    const root = mount('<p>Hello </p>');
    const text = root.querySelector('p')!.firstChild as Text;
    setCaret(text, text.length);

    toggleInlineMark(root, 'bold');
    expect(root.querySelector('strong')).not.toBeNull();
    // Exiting bold at collapsed caret places caret outside <strong>.
    toggleInlineMark(root, 'bold');
    const sel = window.getSelection()!;
    expect((sel.anchorNode as Node).parentElement?.tagName).toBe('P');

    // Inline code on collapsed caret inserts <code>code</code> and unwraps when toggled inside.
    const root2 = mount('<p>Run </p>');
    const t2 = root2.querySelector('p')!.firstChild as Text;
    setCaret(t2, t2.length);
    toggleInlineMark(root2, 'code');
    expect(blocksMd(root2)).toBe('Run `code`');

    const codeText = root2.querySelector('code')!.firstChild as Text;
    setCaret(codeText, 2);
    toggleInlineMark(root2, 'code');
    expect(root2.querySelector('code')).toBeNull();
    expect(blocksMd(root2)).toBe('Run code');
  });
});

describe('block conversion', () => {
  it('toggles headings h1/h2/h3 and preserves inline children and caret', () => {
    const root = mount('<p>Hello <strong>world</strong></p>');
    const text = root.querySelector('strong')!.firstChild as Text;
    setCaret(text, 3);

    toggleHeading(root, 'h2');
    expect(root.querySelector('h2 strong')?.textContent).toBe('world');
    expect(blocksMd(root)).toBe('## Hello **world**');

    // Toggling the same heading level returns to <p>.
    toggleHeading(root, 'h2');
    expect(root.querySelector('p strong')?.textContent).toBe('world');
    expect(blocksMd(root)).toBe('Hello **world**');

    // Switching directly between heading levels.
    toggleHeading(root, 'h1');
    expect(blocksMd(root)).toBe('# Hello **world**');
    toggleHeading(root, 'h3');
    expect(blocksMd(root)).toBe('### Hello **world**');
  });

  it('toggles blockquote and callout prefix', () => {
    const root = mount('<p>Note here</p>');
    const text = root.querySelector('p')!.firstChild as Text;
    setCaret(text, 0);

    toggleQuote(root, true);
    expect(blocksMd(root)).toBe('> 💡 Note here');

    // Toggling quote again unwraps the blockquote.
    toggleQuote(root);
    expect(root.querySelector('blockquote')).toBeNull();
    expect(blocksMd(root)).toBe('💡 Note here');
  });

  it('converts a list item to a heading cleanly by lifting it out of the list', () => {
    const root = mount('<ul><li>One</li><li>Two</li><li>Three</li></ul>');
    const two = root.querySelectorAll('li')[1].firstChild as Text;
    setCaret(two, 1);

    formatBlock(root, 'h2');
    expect(blocksMd(root)).toBe('- One\n\n## Two\n\n- Three');
  });
});

describe('lists, checklists, indent and outdent', () => {
  it('creates, switches, and toggles off bulleted and numbered lists', () => {
    const root = mount('<p>Item one</p>');
    const t = root.querySelector('p')!.firstChild as Text;
    setCaret(t, 4);

    toggleList(root, 'ul');
    expect(blocksMd(root)).toBe('- Item one');

    toggleList(root, 'ol');
    expect(blocksMd(root)).toBe('1. Item one');

    toggleList(root, 'ol');
    expect(blocksMd(root)).toBe('Item one');
    expect(root.querySelector('p')).not.toBeNull();
  });

  it('converts to checklist, converts checklist back to bullet list, and toggles off', () => {
    const root = mount('<p>Ship release</p>');
    const t = root.querySelector('p')!.firstChild as Text;
    setCaret(t, 0);

    toggleChecklist(root);
    expect(root.querySelector('ul.checks li.md-li-check input[type="checkbox"]')).not.toBeNull();
    expect(blocksMd(root)).toBe('- [ ] Ship release');

    toggleList(root, 'ul');
    expect(root.querySelector('input[type="checkbox"]')).toBeNull();
    expect(blocksMd(root)).toBe('- Ship release');

    toggleChecklist(root);
    expect(blocksMd(root)).toBe('- [ ] Ship release');

    toggleChecklist(root);
    expect(root.querySelector('ul')).toBeNull();
    expect(blocksMd(root)).toBe('Ship release');
  });

  it('keeps caret inside a new checklist created on an empty paragraph after a heading', () => {
    const root = mount('<h2><strong>Heading</strong></h2><p><br></p>');
    const p = root.querySelector('p')!;
    setCaret(p, 0);

    toggleChecklist(root);
    expect(root.querySelector('ul.checks li.md-li-check input[type="checkbox"]')).not.toBeNull();
    insertText(root, 'Call the venue');
    expect(blocksMd(root)).toBe('## **Heading**\n\n- [ ] Call the venue');
  });

  it('indents and outdents list items with Tab and Shift+Tab', () => {
    const root = mount('<ul><li>Parent</li><li>Child</li><li>Sibling</li></ul>');
    const childText = root.querySelectorAll('li')[1].firstChild as Text;
    setCaret(childText, 2);

    indentListItem(root);
    expect(blocksMd(root)).toBe('- Parent\n  - Child\n- Sibling');

    outdentListItem(root);
    expect(blocksMd(root)).toBe('- Parent\n- Child\n- Sibling');

    // Outdenting a top-level item converts it to a paragraph.
    outdentListItem(root);
    expect(blocksMd(root)).toBe('- Parent\n\nChild\n\n- Sibling');
  });

  it('exits a checklist item cleanly into a paragraph', () => {
    const root = mount('<ul class="checks"><li class="md-li-check"><input type="checkbox" class="md-task">First</li><li class="md-li-check"><input type="checkbox" class="md-task"><br></li></ul>');
    const secondLi = root.querySelectorAll('li')[1] as HTMLElement;
    setCaret(secondLi, 1);

    exitChecklistItem(root, secondLi);
    expect(root.querySelectorAll('li')).toHaveLength(1);
    expect(root.querySelector('p')).not.toBeNull();
    expect(blocksMd(root)).toBe('- [ ] First');
  });
});

describe('range insertions, deletions, and paragraph splitting', () => {
  it('applies, updates, and removes links for collapsed and non-collapsed selections', () => {
    const root = mount('<p>Visit docs here</p>');
    const text = root.querySelector('p')!.firstChild as Text;
    selectText(root, text, 6, 10);

    applyLinkRange(root, 'https://example.com');
    expect(blocksMd(root)).toBe('Visit [docs](https://example.com) here');

    // Update existing link href.
    const aText = root.querySelector('a')!.firstChild as Text;
    setCaret(aText, 2);
    applyLinkRange(root, 'https://slate.example.com');
    expect(blocksMd(root)).toBe('Visit [docs](https://slate.example.com) here');

    // Remove link when URL is empty.
    applyLinkRange(root, '');
    expect(root.querySelector('a')).toBeNull();
    expect(blocksMd(root)).toBe('Visit docs here');

    // Collapsed caret inserts a new link with label.
    const pText = root.querySelector('p')!.firstChild as Text;
    setCaret(pText, 0);
    applyLinkRange(root, 'https://example.com', 'example.com');
    expect(blocksMd(root)).toContain('[example.com](https://example.com)');
  });

  it('inserts page link atoms and dates', () => {
    const root = mount('<p>See </p>');
    const text = root.querySelector('p')!.firstChild as Text;
    setCaret(text, text.length);

    insertPageLinkRange(root, 'BBBBBBBBBBBB', 'Plan');
    const link = root.querySelector('a.doc-link') as HTMLElement;
    expect(link?.getAttribute('contenteditable')).toBe('false');
    expect(link?.dataset.doc).toBe('BBBBBBBBBBBB');
    expect(blocksMd(root)).toBe('See [[doc:BBBBBBBBBBBB]]');

    insertText(root, 'on Dec 14, 2026');
    expect(blocksMd(root)).toBe('See [[doc:BBBBBBBBBBBB]] on Dec 14, 2026');
  });

  it('handles multi-line plain-text paste and <pre> line breaks', () => {
    const root = mount('<p>Start </p>');
    const text = root.querySelector('p')!.firstChild as Text;
    setCaret(text, text.length);

    insertText(root, 'line one\nline two\n\nsecond para');
    expect(blocksMd(root)).toBe('Start line one\nline two\n\nsecond para');

    const preRoot = mount('<pre><code>const x = 1;</code></pre>');
    const codeText = preRoot.querySelector('code')!.firstChild as Text;
    setCaret(codeText, codeText.length);
    insertLineBreak(preRoot);
    insertText(preRoot, 'const y = 2;');
    expect(blocksMd(preRoot)).toBe('```\nconst x = 1;\nconst y = 2;\n```');
  });

  it('deletes a prefix range (clearTyped)', () => {
    const root = mount('<p>/check</p>');
    const p = root.querySelector('p')!;
    const r = document.createRange();
    r.selectNodeContents(p);
    deleteRange(root, r);
    expect(p.textContent).toBe('');
    expect(p.querySelector('br')).not.toBeNull();
  });

  it('splits paragraphs, headings, and checklists while preserving untouched .md-block sources', () => {
    const src = '## Heading\n\n| A | B |\n|:--|--:|\n| 1 | 2 |\n\nFirst para';
    const root = document.createElement('div');
    root.setAttribute('contenteditable', 'true');
    document.body.appendChild(root);
    const drawn = drawEditor(root, renderDoc(src, ctx, { split: true }));

    // Press Enter at end of "First para": new <p> should be added outside the .md-block wrapper.
    const p = root.querySelector('[data-b="2"] p')!;
    const t = p.firstChild as Text;
    setCaret(t, t.length);
    splitParagraph(root);
    insertText(root, 'Second para');

    const md = editorMarkdown(root, drawn, src);
    expect(md).toContain('|:--|--:|');
    expect(md).toContain('First para\n\nSecond para');

    // Press Enter inside a checklist item creates another checklist item; Enter on empty exits.
    const checkRoot = mount('<ul class="checks"><li class="md-li-check"><input type="checkbox" class="md-task">Task one</li></ul>');
    const liText = checkRoot.querySelector('li')!.childNodes[1] as Text;
    setCaret(liText, liText.length);
    splitParagraph(checkRoot);
    expect(checkRoot.querySelectorAll('li.md-li-check')).toHaveLength(2);
    // Second Enter on the now-empty second item exits the checklist into a <p>.
    splitParagraph(checkRoot);
    expect(checkRoot.querySelectorAll('li.md-li-check')).toHaveLength(1);
    expect(checkRoot.querySelector('p')).not.toBeNull();
  });
});

describe('EditHistory undo and redo', () => {
  it('records snapshots, restores selection offsets, and supports undo/redo', () => {
    const root = mount('<p>Hello world</p>');
    const history = new EditHistory();

    const text = root.querySelector('p')!.firstChild as Text;
    selectText(root, text, 6, 11);
    history.reset({ html: root.innerHTML, selection: getSelectionOffsets(root) });

    toggleInlineMark(root, 'bold');
    history.record({ html: root.innerHTML, selection: getSelectionOffsets(root) });
    expect(blocksMd(root)).toBe('Hello **world**');
    expect(history.canUndo).toBe(true);
    expect(history.canRedo).toBe(false);

    const prev = history.undo()!;
    root.innerHTML = prev.html;
    if (prev.selection) restoreSelectionOffsets(root, prev.selection);
    expect(blocksMd(root)).toBe('Hello world');
    expect(window.getSelection()?.toString()).toBe('world');
    expect(history.canRedo).toBe(true);

    const next = history.redo()!;
    root.innerHTML = next.html;
    if (next.selection) restoreSelectionOffsets(root, next.selection);
    expect(blocksMd(root)).toBe('Hello **world**');
    expect(window.getSelection()?.toString()).toBe('world');
  });

  it('coalesces rapid typing snapshots and clears redo on new edits', () => {
    const history = new EditHistory();
    history.reset({ html: '<p></p>', selection: { start: 0, end: 0 } });

    history.record({ html: '<p>a</p>', selection: { start: 1, end: 1 } }, { coalesce: true, now: 1000 });
    history.record({ html: '<p>ab</p>', selection: { start: 2, end: 2 } }, { coalesce: true, now: 1100 });
    history.record({ html: '<p>abc</p>', selection: { start: 3, end: 3 } }, { coalesce: true, now: 1200 });

    // One undo reverts the whole rapid typing burst.
    expect(history.undo()?.html).toBe('<p></p>');
    expect(history.redo()?.html).toBe('<p>abc</p>');

    // A new edit after undo clears the redo stack.
    history.undo();
    history.record({ html: '<p>xyz</p>', selection: { start: 3, end: 3 } });
    expect(history.canRedo).toBe(false);
  });
});
