// The result grid of the Query workspace: rows with numbers, a sticky header, typed cells, a JSON view for documents,
// and Export (CSV / JSON) of what is shown. Column headers can be dragged: onto another header to rearrange the
// columns, or onto the query helper to filter / show / sort by them. "Columns" hides columns or resets the order.
import { useEffect, useMemo, useRef, useState } from 'react';
import { downloadText } from '../mrd.js';
import { asField, fieldTypes, onlyType, startDrag, valueType } from './queryHelper.js';
import { JsonView, TreeView } from './DocViews.jsx';
import CopyMenu from './CopyMenu.jsx';

/** One Extended JSON value as short text: {"$oid": …} → ObjectId("…"), {"$date": …} → the date. */
export function cellText(value) {
  if (value === null || value === undefined) return '';
  if (typeof value !== 'object') return String(value);
  if (Array.isArray(value)) return `[${value.length}] ${JSON.stringify(value).slice(0, 80)}`;
  if ('$oid' in value) return `ObjectId("${value.$oid}")`;
  if ('$date' in value) return typeof value.$date === 'string' ? value.$date.replace('T', ' ').replace(/\.000Z$|Z$/, '') : JSON.stringify(value.$date);
  if ('$numberDecimal' in value) return value.$numberDecimal;
  if ('$numberLong' in value) return value.$numberLong;
  return JSON.stringify(value).slice(0, 120);
}

const VIEWS = [['tree', 'Tree', '🌳'], ['table', 'Columns', '▦'], ['json', 'JSON', '{ }']];
const VIEW_KEY = 'q-result-view';
const readView = () => { try { const v = localStorage.getItem(VIEW_KEY); return VIEWS.some(([key]) => key === v) ? v : 'table'; } catch { return 'table'; } };

/** Mongo shell look for a document (ObjectId("…"), ISODate("…")), pretty-printed. */
export function shellJson(value) {
  return JSON.stringify(value, null, 2)
    .replace(/\{\s*"\$oid":\s*"([0-9a-f]{24})"\s*\}/g, 'ObjectId("$1")')
    .replace(/\{\s*"\$date":\s*"([^"]+)"\s*\}/g, 'ISODate("$1")');
}

const csvCell = (value) => {
  const text = value !== null && typeof value === 'object' ? cellText(value) : value ?? '';
  const s = String(text);
  return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

function ColumnsMenu({ columns, hidden, onToggle, onShowAll, onReset }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (!box.current?.contains(e.target)) setOpen(false); };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);
  return (
    <div className="qg-cols" ref={box}>
      <button type="button" className={`btn sm ${hidden.size ? 'has' : ''}`} aria-expanded={open} onClick={() => setOpen(!open)}>▥ Show / hide{hidden.size ? ` · ${hidden.size} hidden` : ''}</button>
      {open && (
        <div className="qg-cols-menu" role="menu">
          <div className="qg-cols-actions">
            <button type="button" className="linkish" onClick={onShowAll}>Show all</button>
            <button type="button" className="linkish" onClick={onReset}>Original order</button>
          </div>
          {columns.map((c) => (
            <label key={c}><input type="checkbox" checked={!hidden.has(c)} onChange={() => onToggle(c)} /> {c}</label>
          ))}
        </div>
      )}
    </div>
  );
}

/** The whole value as text for the clipboard: text as it is, anything else as the Mongo shell writes it. */
export function copyText(value) {
  if (value === null || value === undefined) return value === null ? 'null' : '';
  if (typeof value === 'string') return value;
  if (typeof value !== 'object') return String(value);
  if ('$oid' in value) return value.$oid;
  if ('$date' in value && typeof value.$date === 'string') return value.$date;
  if ('$numberDecimal' in value) return value.$numberDecimal;
  if ('$numberLong' in value) return value.$numberLong;
  return shellJson(value);
}

/** The older way to copy, for a page the browser does not give the clipboard API (a frame, plain http). */
function copyByHand(text) {
  const back = document.activeElement;
  const box = document.createElement('textarea');
  box.value = text;
  box.setAttribute('readonly', '');
  box.style.cssText = 'position:fixed;top:0;left:0;width:1px;height:1px;opacity:0';
  document.body.appendChild(box);
  box.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  box.remove();
  back?.focus?.();
  return ok;
}

export const copy = (text, notify, what) => {
  const done = () => notify?.(`Copied ${what}`);
  const byHand = () => (copyByHand(text) ? done() : notify?.('The browser did not allow copying'));
  if (navigator.clipboard?.writeText) navigator.clipboard.writeText(text).then(done, byHand);
  else byHand();
};

/** The text box of a cell being changed: Enter saves, Esc cancels. Text, or a value typed as in the Mongo shell. */
function CellEditor({ value, missing, onSave, onCancel }) {
  const startsAsText = missing || typeof value === 'string';
  const [kind, setKind] = useState(startsAsText ? 'string' : 'json');
  const [text, setText] = useState(missing ? '' : typeof value === 'string' ? value : value === null ? 'null' : typeof value === 'object' ? shellJson(value) : String(value));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setBusy(true); setError('');
    try { await onSave(text, kind); } catch (e) { setError(e.message); setBusy(false); }
  };
  return (
    <div className="qg-edit" onClick={(e) => e.stopPropagation()}>
      <input className="mono" autoFocus value={text} disabled={busy} spellCheck={false} aria-label="New value"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { e.stopPropagation(); if (e.key === 'Enter') { e.preventDefault(); save(); } if (e.key === 'Escape') { e.preventDefault(); onCancel(); } }} />
      <select value={kind} disabled={busy} onChange={(e) => setKind(e.target.value)} aria-label="Save as" title="Text, or a value: 12, true, null, ISODate(&quot;2026-01-31&quot;)">
        <option value="string">Text</option><option value="json">Value</option>
      </select>
      <button type="button" className="btn sm primary" disabled={busy} onClick={save}>{busy ? '…' : 'Save'}</button>
      <button type="button" className="btn sm" disabled={busy} onClick={onCancel}>Cancel</button>
      {error && <span className="qg-edit-error" role="alert">{error}</span>}
    </div>
  );
}

const bytes = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);

/** The line under a result: the total, what is shown, columns, size, time, the picked cell, and the page buttons. */
function Foot({ foot, count, columns, size, picked }) {
  const { total: known, skip = 0, ms, word = 'rows', more, page, pages, onFirst, onPrev, onNext, busy } = foot || {};
  const total = known === undefined && more === false ? skip + count : known;   // all of it is here: that is the total
  const items = [
    total !== undefined && ['Total', total === null ? 'too many to count' : `${total.toLocaleString()} ${word}`],
    ['Showing', count ? `${(skip + 1).toLocaleString()}–${(skip + count).toLocaleString()}${more ? '+' : ''}${total === undefined ? ` ${word}` : ''}` : `0 ${word}`],
    page && ['Page', pages ? `${page} of ${pages}` : page],
    columns > 0 && ['Fields', columns],
    count > 0 && ['Size', bytes(size)],
    ms !== undefined && ['Time', `${ms.toLocaleString()} ms`],
  ].filter(Boolean);
  return (
    <footer className="qg-foot" aria-label="Details of this result">
      <dl>{items.map(([name, value]) => <div key={name} className={name === 'Total' ? 'main' : ''}><dt>{name}</dt><dd>{value}</dd></div>)}</dl>
      {picked && <span className="qg-foot-pick" title={picked}>{picked}</span>}
      <span className="grow" />
      {onNext !== undefined && (
        <span className="qg-foot-pages">
          <button type="button" className="icon-btn" title="First page" disabled={busy || !onFirst} onClick={onFirst || undefined}>«</button>
          <button type="button" className="icon-btn" title="Previous page" disabled={busy || !onPrev} onClick={onPrev || undefined}>‹</button>
          <button type="button" className="icon-btn" title="Next page" disabled={busy || !onNext} onClick={onNext || undefined}>›</button>
        </span>
      )}
    </footer>
  );
}

/** columns + rows (SQL) or documents (Mongo: the top-level fields become columns). A cell is picked with a click:
 * Ctrl+C copies it, the arrows move, right-click shows more. With onEdit (MongoDB documents, the Edit data right)
 * F2 or "Change value" changes it in the database. */
export default function Grid({ columns, rows, documents, name = 'result', busy, empty = 'No rows', extra, onFilter, onEdit, notify, foot }) {
  const [view, setView] = useState(readView);
  const choose = (next) => { setView(next); try { localStorage.setItem(VIEW_KEY, next); } catch { /* private mode */ } };
  const [order, setOrder] = useState([]);           // the user's column order (names)
  const [hidden, setHidden] = useState(() => new Set());
  const [dropAt, setDropAt] = useState(null);       // header the dragged column will land before
  const dragging = useRef(null);

  const table = useMemo(() => {
    if (!documents) return { columns: columns || [], rows: rows || [] };
    const keys = [];
    documents.forEach((doc) => Object.keys(doc || {}).forEach((key) => { if (!keys.includes(key)) keys.push(key); }));
    return { columns: keys, rows: documents.map((doc) => keys.map((key) => doc?.[key])) };
  }, [columns, rows, documents]);

  // shown columns: the user's order first (those still in the result), then the new ones; hidden ones left out
  const arranged = useMemo(() => {
    const index = table.columns.map((c, i) => [c, i]);
    const known = order.filter((c) => table.columns.includes(c));
    const rest = table.columns.filter((c) => !known.includes(c));
    const byName = new Map(index);
    return [...known, ...rest].filter((c) => !hidden.has(c)).map((c) => ({ name: c, at: byName.get(c) }));
  }, [table.columns, order, hidden]);

  const move = (from, before) => {
    if (from === before) return;
    const all = [...order.filter((c) => table.columns.includes(c)), ...table.columns.filter((c) => !order.includes(c))].filter((c) => c !== from);
    const at = before ? all.indexOf(before) : all.length;
    all.splice(at < 0 ? all.length : at, 0, from);
    setOrder(all);
  };
  const toggle = (c) => setHidden((h) => { const n = new Set(h); if (n.has(c)) n.delete(c); else n.add(c); return n; });

  const types = useMemo(() => fieldTypes(documents || table.rows.map((row) => Object.fromEntries(table.columns.map((c, i) => [c, row[i]])))), [documents, table]);
  const docs = documents || table.rows.map((row) => Object.fromEntries(table.columns.map((c, i) => [c, row[i]])));
  const shownRows = table.rows.map((row) => arranged.map((c) => row[c.at]));
  const exportCsv = () => downloadText([arranged.map((c) => csvCell(c.name)).join(','), ...shownRows.map((row) => row.map(csvCell).join(','))].join('\r\n'), `${name}.csv`, 'text/csv');
  const exportJson = () => downloadText(JSON.stringify(shownRows.map((row) => Object.fromEntries(arranged.map((c, i) => [c.name, row[i]]))), null, 2), `${name}.json`, 'application/json');
  const count = table.rows.length;

  const [sel, setSel] = useState(null);             // the picked cell: { r, c } (row and shown column)
  const [editing, setEditing] = useState(null);     // the cell being changed
  const [menu, setMenu] = useState(null);           // the right-click menu: { x, y, r, c }
  const scroller = useRef(null);
  const size = useMemo(() => { try { return new Blob([JSON.stringify(documents || rows || [])]).size; } catch { return 0; } }, [documents, rows]);
  useEffect(() => { setSel(null); setEditing(null); }, [documents, rows]);
  const cellOf = (r, c) => ({ value: shownRows[r]?.[c], field: arranged[c]?.name, doc: documents?.[r] });
  const editable = (r, c) => Boolean(onEdit && documents && arranged[c] && arranged[c].name !== '_id' && documents[r]?._id !== undefined);
  const copyCell = (r, c) => copy(copyText(cellOf(r, c).value), notify, `${arranged[c].name}`);
  const copyRow = (r) => copy(shellJson(docs[r]), notify, `row ${r + 1}`);
  const copyColumn = (c) => copy(shownRows.map((row) => copyText(row[c])).join('\n'), notify, `the ${arranged[c].name} column (${shownRows.length} values)`);
  const save = async (r, c, text, kind) => {
    const { value, field, doc } = cellOf(r, c);
    await onEdit({ index: r, doc, field, old: value, hadField: Object.prototype.hasOwnProperty.call(doc, field), text, kind });
    setEditing(null);
    scroller.current?.focus();
  };
  const onKey = (e) => {
    if (!sel || editing) return;
    const mod = e.ctrlKey || e.metaKey;
    if (mod && (e.key === 'c' || e.key === 'C')) {
      if (window.getSelection()?.toString()) return;    // text the user selected in a cell wins
      e.preventDefault();
      if (e.shiftKey) copyRow(sel.r); else copyCell(sel.r, sel.c);
      return;
    }
    const moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (moves[e.key]) {
      e.preventDefault();
      const r = Math.max(0, Math.min(shownRows.length - 1, sel.r + moves[e.key][0]));
      const c = Math.max(0, Math.min(arranged.length - 1, sel.c + moves[e.key][1]));
      setSel({ r, c });
      scroller.current?.querySelector(`[data-cell="${r}:${c}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    } else if ((e.key === 'F2' || e.key === 'Enter') && editable(sel.r, sel.c)) {
      e.preventDefault(); setEditing(sel);
    } else if (e.key === 'Escape') setSel(null);
  };
  const copyAll = () => copy(`[\n${docs.map((doc) => shellJson(doc)).join(',\n')}\n]`, notify, `${count} ${count === 1 ? 'row' : 'rows'}`);
  const menuItems = menu && [
    menu.text && ['Copy selected text', '', () => copy(menu.text, notify, 'the selected text')],
    ['Copy value', 'Ctrl+C', () => copyCell(menu.r, menu.c)],
    ['Copy row as JSON', 'Ctrl+Shift+C', () => copyRow(menu.r)],
    ['Copy column values', '', () => copyColumn(menu.c)],
    ['Copy column name', '', () => copy(arranged[menu.c].name, notify, arranged[menu.c].name)],
    ['Copy everything shown', '', copyAll],
    onFilter && ['Filter by this value', 'Double-click', () => onFilter(asField(arranged[menu.c].name, shownRows[menu.r][menu.c]))],
    editable(menu.r, menu.c) && ['Change value', 'F2', () => setEditing({ r: menu.r, c: menu.c })],
  ];

  return (
    <div className={`qg ${busy ? 'busy' : ''}`}>
      <div className="qg-bar">
        <span className="qg-count">{count} {count === 1 ? 'row' : 'rows'}</span>
        <div className="seg-toggle qg-views" role="group" aria-label="View">
          {VIEWS.map(([key, label, icon]) => <button key={key} type="button" aria-pressed={view === key} className={view === key ? 'on' : ''} onClick={() => choose(key)}><i aria-hidden="true">{icon}</i> {label}</button>)}
        </div>
        <span className="grow" />
        {view === 'table' && table.columns.length > 0 && <ColumnsMenu columns={table.columns} hidden={hidden} onToggle={toggle} onShowAll={() => setHidden(new Set())} onReset={() => setOrder([])} />}
        {extra}
        <button type="button" className="btn sm" disabled={!count} onClick={copyAll} title="Copy every document shown">⧉ Copy</button>
        <button type="button" className="btn sm" disabled={!count} onClick={exportCsv}>⬇ CSV</button>
        <button type="button" className="btn sm" disabled={!count} onClick={exportJson}>⬇ JSON</button>
      </div>
      {!count ? <div className="qg-empty">{busy ? 'Running…' : empty}</div>
        : view === 'tree' ? <TreeView documents={docs} onFilter={onFilter} notify={notify} />
        : view === 'json' ? <JsonView documents={docs} onFilter={onFilter} notify={notify} />
        : (
          <div className="qg-scroll" ref={scroller} tabIndex={0} onKeyDown={onKey} aria-label="Result: click a cell, Ctrl+C copies it">
            {menu && <CopyMenu at={menu} items={menuItems} onClose={() => setMenu(null)} />}
            <table>
              <thead>
                <tr>
                  <th className="qg-n">#</th>
                  {arranged.map((c) => (
                    <th key={c.name} draggable title="Drag: onto another column to move it, or onto the query helper"
                      className={`${dropAt === c.name ? 'drop-before' : ''} ${dragging.current === c.name ? 'dragging' : ''}`}
                      onDragStart={(e) => { dragging.current = c.name; startDrag(e, { field: c.name, type: onlyType(types[c.name]) }); }}
                      onDragEnd={() => { dragging.current = null; setDropAt(null); }}
                      onDragOver={(e) => { if (dragging.current && dragging.current !== c.name) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; setDropAt(c.name); } }}
                      onDragLeave={() => setDropAt((d) => (d === c.name ? null : d))}
                      onDrop={(e) => { e.preventDefault(); if (dragging.current) move(dragging.current, c.name); dragging.current = null; setDropAt(null); }}>
                      <span className="qg-grip" aria-hidden="true">⋮⋮</span>{c.name}
                      <button type="button" className="qg-hide" aria-label={`Hide ${c.name}`} title="Hide this column" onClick={() => toggle(c.name)}>✕</button>
                    </th>
                  ))}
                  <th className="qg-end" onDragOver={(e) => { if (dragging.current) { e.preventDefault(); setDropAt('__end'); } }}
                    onDrop={(e) => { e.preventDefault(); if (dragging.current) move(dragging.current, null); dragging.current = null; setDropAt(null); }} />
                </tr>
              </thead>
              <tbody>
                {shownRows.map((row, r) => (
                  <tr key={r}>
                    <td className="qg-n">{r + 1}</td>
                    {row.map((value, i) => {
                      const kind = valueType(value);
                      const what = asField(arranged[i].name, value);
                      const picked = sel && sel.r === r && sel.c === i;
                      if (editing && editing.r === r && editing.c === i) {
                        return <td key={arranged[i].name} className="qg-editing"><CellEditor value={value} missing={!Object.prototype.hasOwnProperty.call(documents[r], arranged[i].name)}
                          onSave={(text, k) => save(r, i, text, k)} onCancel={() => { setEditing(null); scroller.current?.focus(); }} /></td>;
                      }
                      return <td key={arranged[i].name} data-cell={`${r}:${i}`} className={`k-${kind} ${picked ? 'picked' : ''}`} draggable={!picked} onDragStart={(e) => startDrag(e, what)}
                        onClick={() => setSel({ r, c: i })}
                        onContextMenu={(e) => { e.preventDefault(); const text = window.getSelection()?.toString() || ''; setSel({ r, c: i }); setMenu({ x: e.clientX, y: e.clientY, r, c: i, text }); }}
                        onDoubleClick={onFilter ? () => onFilter(what) : undefined}
                        title={kind === 'obj' || kind === 'arr' ? JSON.stringify(value, null, 2).slice(0, 2000) : `Click, then Ctrl+C copies · right-click for more${onFilter ? ' · double-click filters by it' : ''}${editable(r, i) ? ' · F2 changes it' : ''}`}>{kind === 'null' ? 'null' : cellText(value)}</td>;
                    })}
                    <td className="qg-end" />
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      {(count > 0 || foot) && <Foot foot={foot} count={count} columns={table.columns.length} size={size} picked={view === 'table' && sel && arranged[sel.c] ? `${arranged[sel.c].name}: ${cellText(shownRows[sel.r]?.[sel.c])}` : ''} />}
    </div>
  );
}
