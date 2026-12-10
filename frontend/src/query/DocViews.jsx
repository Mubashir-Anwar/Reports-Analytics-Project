// The result as a tree (open what you need) or as JSON (Mongo Shell look). Text can be selected and copied as anywhere;
// right-click copies a value, a field or the whole document, and Ctrl+C copies the line that is picked in the tree.
// A field is dragged onto the query helper by its name (or its ⋮⋮): its path, data type and value go along.
import { useRef, useState } from 'react';
import CopyMenu from './CopyMenu.jsx';
import { cellText, copy, copyText, shellJson } from './Grid.jsx';
import { asField, startDrag, valueType } from './queryHelper.js';

const BADGE = { str: 'Text', num: 'Number', bool: 'T / F', date: 'Date', oid: 'ObjectId', arr: 'List', obj: 'Object', null: 'Empty' };
const join = (path, key) => (path ? `${path}.${key}` : key);
const inside = (value) => (valueType(value) === 'obj' ? Object.entries(value) : valueType(value) === 'arr' ? value.map((item, i) => [String(i), item]) : null);
const selectedText = () => window.getSelection()?.toString() || '';

/** The right-click menu both views share. */
function useCopyMenu(documents, onFilter, notify) {
  const [menu, setMenu] = useState(null);
  const open = (e, what) => {
    e.preventDefault();
    e.stopPropagation();
    setMenu({ x: e.clientX, y: e.clientY, text: selectedText(), ...what });
  };
  const m = menu;
  const doc = m ? documents[m.index] : null;
  const items = m && [
    m.text && ['Copy selected text', '', () => copy(m.text, notify, 'the selected text')],
    m.path && ['Copy value', 'Ctrl+C', () => copy(copyText(m.value), notify, m.name || m.path)],
    m.path && ['Copy field name', '', () => copy(m.path, notify, m.path)],
    m.path && ['Copy field and value', '', () => copy(`${JSON.stringify(m.path)}: ${shellJson(m.value ?? null)}`, notify, m.path)],
    !m.path && doc?._id !== undefined && ['Copy _id', '', () => copy(copyText(doc._id), notify, '_id')],
    ['Copy document as JSON', 'Ctrl+Shift+C', () => copy(shellJson(doc), notify, `document ${m.index + 1}`)],
    ['Copy all documents shown', '', () => copy(`[\n${documents.map((d) => shellJson(d)).join(',\n')}\n]`, notify, `${documents.length} documents`)],
    m.path && onFilter && ['Filter by this value', '', () => onFilter(asField(m.path, m.value))],
  ];
  return [open, m ? <CopyMenu at={m} items={items} onClose={() => setMenu(null)} /> : null];
}

function FilterButton({ what, onFilter }) {
  if (!onFilter) return null;
  return <button type="button" className="qt-filter" title={`Filter by ${what.field}`} aria-label={`Filter by ${what.field}`} onClick={(e) => { e.stopPropagation(); onFilter(what); }}>⚲</button>;
}

function Node({ name, path, value, depth, index, spot, ctx }) {
  const [open, setOpen] = useState(false);
  const kind = valueType(value);
  const kids = inside(value);
  const what = asField(path, value);
  const target = { index, path, value, name, spot };
  return (
    <li role="treeitem" aria-expanded={kids ? open : undefined}>
      <div className={`qt-row ${kids ? 'has' : ''} ${ctx.picked?.spot === spot ? 'picked' : ''}`} style={{ '--d': depth }} onClick={() => ctx.pick(target)} onContextMenu={(e) => { ctx.pick(target); ctx.menu(e, target); }}>
        <button type="button" className="qt-caret" aria-label={open ? 'Close' : 'Open'} tabIndex={kids ? 0 : -1} disabled={!kids} onClick={() => setOpen(!open)}>{kids ? (open ? '▾' : '▸') : ''}</button>
        <span className="qt-key" draggable onDragStart={(e) => startDrag(e, what)} title="Drag onto the query helper" onClick={() => kids && setOpen(!open)}><i className="qt-grip" aria-hidden="true">⋮⋮</i>{name}</span>
        <span className={`qt-value k-${kind}`} title={kids ? undefined : cellText(value)}>{kids ? (kind === 'arr' ? `${kids.length} item${kids.length === 1 ? '' : 's'}` : `${kids.length} field${kids.length === 1 ? '' : 's'}`) : kind === 'null' ? 'null' : kind === 'str' ? `"${value}"` : cellText(value)}</span>
        <button type="button" className="qt-filter qt-copy" title={`Copy ${name}`} aria-label={`Copy ${name}`} onClick={(e) => { e.stopPropagation(); copy(copyText(value), ctx.notify, name); }}>⧉</button>
        <FilterButton what={what} onFilter={ctx.onFilter} />
        <span className={`qt-type t-${kind}`}>{BADGE[kind]}</span>
      </div>
      {open && kids && <ul role="group">{kids.map(([key, inner]) => <Node key={key} name={key} path={kind === 'arr' ? path : join(path, key)} value={inner} depth={depth + 1} index={index} spot={`${spot}/${key}`} ctx={ctx} />)}</ul>}
    </li>
  );
}

function Doc({ doc, index, first, ctx }) {
  const [open, setOpen] = useState(first);
  const keys = Object.keys(doc || {});
  const id = keys.length ? cellText(doc._id ?? doc[keys[0]]) : '';
  const target = { index, spot: `${index}` };
  // the _id is text one may select: only a plain click (nothing selected) opens or closes the document
  const toggle = () => { ctx.pick(target); if (!selectedText()) setOpen(!open); };
  return (
    <li role="treeitem" aria-expanded={open}>
      <div className={`qt-doc ${open ? 'on' : ''} ${ctx.picked?.spot === target.spot ? 'picked' : ''}`} onClick={toggle} onContextMenu={(e) => { ctx.pick(target); ctx.menu(e, target); }}>
        <button type="button" className="qt-caret" aria-label={open ? 'Close the document' : 'Open the document'} aria-expanded={open} onClick={(e) => { e.stopPropagation(); setOpen(!open); }}>{open ? '▾' : '▸'}</button>
        <b>{index + 1}</b><span className="qt-id">{id}</span>
        <button type="button" className="qt-filter qt-copy" title="Copy this document" aria-label={`Copy document ${index + 1}`} onClick={(e) => { e.stopPropagation(); copy(shellJson(doc), ctx.notify, `document ${index + 1}`); }}>⧉</button>
        <small>{keys.length} fields</small>
      </div>
      {open && <ul role="group">{Object.entries(doc || {}).map(([key, value]) => <Node key={key} name={key} path={key} value={value} depth={1} index={index} spot={`${index}/${key}`} ctx={ctx} />)}</ul>}
    </li>
  );
}

export function TreeView({ documents, onFilter, notify }) {
  const [picked, pick] = useState(null);
  const [menu, menuBox] = useCopyMenu(documents, onFilter, notify);
  const onKey = (e) => {
    if (!picked || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 'c' || selectedText()) return;
    e.preventDefault();
    const doc = documents[picked.index];
    if (e.shiftKey || !picked.path) copy(shellJson(doc), notify, `document ${picked.index + 1}`);
    else copy(copyText(picked.value), notify, picked.name);
  };
  const ctx = { picked, pick, menu, onFilter, notify };
  return <ul className="qt" role="tree" tabIndex={0} onKeyDown={onKey} aria-label="Documents: right-click to copy">{documents.map((doc, i) => <Doc key={i} doc={doc} index={i} first={i === 0} ctx={ctx} />)}{menuBox}</ul>;
}

const shell = (value) => {
  const kind = valueType(value);
  if (kind === 'oid') return `ObjectId("${value.$oid}")`;
  if (kind === 'date') return `ISODate("${typeof value.$date === 'string' ? value.$date : cellText(value)}")`;
  if (kind === 'num' && typeof value === 'object') return Object.values(value)[0];
  return JSON.stringify(value) ?? 'null';
};

function Lines({ value, path, depth, name, comma, index, menu, onFilter }) {
  const kind = valueType(value);
  const kids = inside(value);
  const pad = '  '.repeat(depth);
  const what = path ? asField(path, value) : null;
  const right = path ? (e) => menu(e, { index, path, value, name }) : undefined;
  const key = name === undefined ? null : what
    ? <span className="qj-key" draggable onDragStart={(e) => startDrag(e, what)} onContextMenu={right} onDoubleClick={onFilter ? () => onFilter(what) : undefined} title="Drag onto the query helper, or double-click">{JSON.stringify(name)}</span>
    : JSON.stringify(name);
  const head = <>{pad}{key}{key && ': '}</>;
  if (!kids) return <>{head}<span className={`k-${kind}`} onContextMenu={right}>{shell(value)}</span>{comma}{'\n'}</>;
  const [a, b] = kind === 'arr' ? ['[', ']'] : ['{', '}'];
  if (!kids.length) return <>{head}{a}{b}{comma}{'\n'}</>;
  return (
    <>{head}{a}{'\n'}{kids.map(([k, inner], i) => (
      <Lines key={k} value={inner} path={kind === 'arr' ? path : join(path, k)} name={kind === 'arr' ? undefined : k} depth={depth + 1} comma={i < kids.length - 1 ? ',' : ''} index={index} menu={menu} onFilter={onFilter} />
    ))}{pad}{b}{comma}{'\n'}</>
  );
}

export function JsonView({ documents, onFilter, notify }) {
  const box = useRef(null);
  const [menu, menuBox] = useCopyMenu(documents, onFilter, notify);
  return (
    <div className="qg-json" ref={box}>
      {documents.map((doc, i) => (
        <pre key={i} onContextMenu={(e) => menu(e, { index: i })}>
          <span className="qg-n">{i + 1}</span>
          <button type="button" className="qj-copy" title="Copy this document" aria-label={`Copy document ${i + 1}`} onClick={() => copy(shellJson(doc), notify, `document ${i + 1}`)}>⧉</button>
          <Lines value={doc} path="" depth={0} comma="" index={i} menu={menu} onFilter={onFilter} />
        </pre>
      ))}
      {menuBox}
    </div>
  );
}
