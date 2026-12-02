// The Filters pane of a dashboard: any number of filters on any column of the datasets the dashboard shows, each in
// one of three ways — pick values from a list (with search), a range (numbers and dates), or text that contains /
// starts with / is. They filter every visual (a dataset that cannot reach the column ignores it, as with slicers).
// The pane belongs to the person looking: it is kept in this browser per dashboard, not saved with the dashboard.
import { useEffect, useMemo, useState } from 'react';
import { tileQuery } from './api.js';

const KEEP = (id) => `dash-pane-${id}`;
export const readPane = (id) => { try { const v = JSON.parse(localStorage.getItem(KEEP(id)) || '[]'); return Array.isArray(v) ? v : []; } catch { return []; } };
export const keepPane = (id, items) => { try { if (items.length) localStorage.setItem(KEEP(id), JSON.stringify(items)); else localStorage.removeItem(KEEP(id)); } catch { /* private mode */ } };
const label = (v) => (v == null ? '(blank)' : String(v));
const TEXT_OPS = [['contains', 'contains'], ['starts', 'starts with'], ['eq', 'is'], ['ne', 'is not']];

/** The filters these pane items make (what the dashboard sends with every visual). */
export function paneFilters(items) {
  const out = [];
  for (const f of items) {
    const base = { dataset: f.dataset, column: f.column };
    if (f.mode === 'list' && f.values?.length) out.push({ ...base, op: f.exclude ? 'not_in' : 'in', values: f.values });
    if (f.mode === 'range') {
      const cast = (v) => (f.kind === 'number' ? Number(v) : v);
      const lo = f.min !== '' && f.min != null, hi = f.max !== '' && f.max != null;
      if (lo && hi) out.push({ ...base, op: 'between', values: [cast(f.min), cast(f.max)] });
      else if (lo) out.push({ ...base, op: 'gte', values: [cast(f.min)] });
      else if (hi) out.push({ ...base, op: 'lte', values: [cast(f.max)] });
    }
    if (f.mode === 'text' && String(f.text || '').trim()) out.push({ ...base, op: f.op || 'contains', values: [String(f.text).trim()] });
  }
  return out;
}

export default function FilterPane({ items, onChange, datasets, usedDatasets, source, otherFilters, onClose }) {
  const [adding, setAdding] = useState(false);
  const columns = useMemo(() => datasets.filter((d) => usedDatasets.has(d.id))
    .flatMap((d) => (d.columns || []).map((c) => ({ dataset: d.id, datasetName: d.name, column: c.name, kind: c.kind || 'text' }))), [datasets, usedDatasets]);
  const update = (id, change) => onChange(items.map((f) => (f.id === id ? { ...f, ...change } : f)));
  const add = (choice) => {
    const [dataset, column] = JSON.parse(choice);
    const found = columns.find((c) => c.dataset === dataset && c.column === column);
    const mode = found.kind === 'number' || found.kind === 'date' ? 'range' : 'list';
    onChange([...items, { id: `f${Date.now().toString(36)}`, dataset, column, kind: found.kind, datasetName: found.datasetName,
      mode, values: [], min: '', max: '', op: 'contains', text: '', open: true }]);
    setAdding(false);
  };
  const active = paneFilters(items).length;
  return (
    <aside className="fp" aria-label="Filters">
      <header className="fp-head">
        <b>Filters</b>{active > 0 && <span className="fp-count">{active}</span>}
        <span className="grow" />
        {items.length > 0 && <button type="button" className="link-btn" onClick={() => onChange(items.map((f) => ({ ...f, values: [], min: '', max: '', text: '' })))}>Clear all</button>}
        <button type="button" className="fp-x" aria-label="Close the filters" onClick={onClose}>✕</button>
      </header>
      <p className="fp-note muted">On every visual of this page. Only you see them; they stay in this browser.</p>
      <div className="fp-list">
        {items.map((f) => (
          <FilterCard key={f.id} item={f} onChange={(change) => update(f.id, change)} onRemove={() => onChange(items.filter((x) => x.id !== f.id))}
            source={source} otherFilters={paneFilters(items.filter((x) => x.id !== f.id)).concat(otherFilters)} />
        ))}
        {items.length === 0 && <p className="muted fp-empty">No filters yet. Add one for any column, as many as you need.</p>}
      </div>
      {adding ? (
        <select className="fp-add-select" autoFocus defaultValue="" aria-label="Column to filter" onChange={(e) => e.target.value && add(e.target.value)} onBlur={() => setAdding(false)}>
          <option value="" disabled>Choose a column…</option>
          {[...new Set(columns.map((c) => c.datasetName))].map((name) => (
            <optgroup key={name} label={name}>
              {columns.filter((c) => c.datasetName === name).map((c) => <option key={c.column} value={JSON.stringify([c.dataset, c.column])}>{c.column}</option>)}
            </optgroup>
          ))}
        </select>
      ) : <button type="button" className="btn fp-add" onClick={() => setAdding(true)} disabled={!columns.length}>+ Add a filter</button>}
    </aside>
  );
}

function FilterCard({ item: f, onChange, onRemove, source, otherFilters }) {
  const summary = paneFilters([f])[0];
  const said = !summary ? 'All' : summary.op === 'in' || summary.op === 'not_in'
    ? `${summary.op === 'not_in' ? 'not ' : ''}${summary.values.slice(0, 2).map(label).join(', ')}${summary.values.length > 2 ? ` +${summary.values.length - 2}` : ''}`
    : `${{ between: 'between', gte: '≥', lte: '≤', contains: 'contains', starts: 'starts with', eq: 'is', ne: 'is not' }[summary.op]} ${summary.values.join(' – ')}`;
  return (
    <section className={`fp-card ${summary ? 'on' : ''}`}>
      <header className="fp-card-head">
        <button type="button" className="fp-card-toggle" aria-expanded={f.open} onClick={() => onChange({ open: !f.open })}>
          <span className="fp-caret" aria-hidden="true">{f.open ? '▾' : '▸'}</span>
          <span className="fp-card-name"><b>{f.column}</b><small className="muted">{f.datasetName}</small></span>
        </button>
        <span className={`fp-said ${summary ? 'on' : ''}`} title={said}>{said}</span>
        <button type="button" className="fp-x" aria-label={`Remove the filter on ${f.column}`} onClick={onRemove}>✕</button>
      </header>
      {f.open && (
        <div className="fp-card-body">
          <div className="fp-modes" role="tablist" aria-label="How to filter">
            {[['list', 'List'], ...(f.kind === 'number' || f.kind === 'date' ? [['range', 'Range']] : []), ['text', 'Text']].map(([id, name]) => (
              <button key={id} type="button" role="tab" aria-selected={f.mode === id} className={f.mode === id ? 'on' : ''} onClick={() => onChange({ mode: id })}>{name}</button>
            ))}
          </div>
          {f.mode === 'list' && <ValueList item={f} onChange={onChange} source={source} otherFilters={otherFilters} />}
          {f.mode === 'range' && (
            <div className="fp-range">
              <label>From<input type={f.kind === 'date' ? 'date' : 'number'} step="any" value={f.min ?? ''} onChange={(e) => onChange({ min: e.target.value })} /></label>
              <label>To<input type={f.kind === 'date' ? 'date' : 'number'} step="any" value={f.max ?? ''} onChange={(e) => onChange({ max: e.target.value })} /></label>
            </div>
          )}
          {f.mode === 'text' && (
            <div className="fp-text">
              <select value={f.op || 'contains'} aria-label="Match" onChange={(e) => onChange({ op: e.target.value })}>{TEXT_OPS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
              <input value={f.text || ''} placeholder="Text…" aria-label="Text" onChange={(e) => onChange({ text: e.target.value })} />
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function ValueList({ item: f, onChange, source, otherFilters }) {
  const [rows, setRows] = useState(null);
  const [search, setSearch] = useState('');
  const others = JSON.stringify(otherFilters);
  useEffect(() => {
    let live = true;
    const query = tileQuery({ id: 'fp-values', type: 'slicer', dataset: f.dataset, groupBy: [{ dataset: f.dataset, column: f.column }], filters: [] });
    source.queryBatch([query], JSON.parse(others))
      .then(({ results }) => { if (live) setRows(results[0]?.error ? { error: results[0].error } : results[0].rows); })
      .catch((e) => { if (live) setRows({ error: e.message }); });
    return () => { live = false; };
  }, [f.dataset, f.column, source, others]);
  if (!rows) return <p className="muted fp-loading">Loading values…</p>;
  if (rows.error) return <p className="err">{rows.error}</p>;
  const chosen = new Set(f.values || []);
  const shown = rows.filter((r) => label(r[0]).toLowerCase().includes(search.toLowerCase()));
  const toggle = (v) => { const next = new Set(chosen); if (next.has(v)) next.delete(v); else next.add(v); onChange({ values: [...next] }); };
  const allShown = shown.length > 0 && shown.every((r) => chosen.has(r[0]));
  return (
    <div className="fp-values">
      <input type="search" placeholder={`Search ${rows.length.toLocaleString()} value${rows.length === 1 ? '' : 's'}…`} value={search} onChange={(e) => setSearch(e.target.value)} aria-label={`Search values of ${f.column}`} />
      <div className="fp-values-tools">
        <label className="check"><input type="checkbox" checked={allShown} onChange={() => onChange({ values: allShown ? [...chosen].filter((v) => !shown.some((r) => r[0] === v)) : [...new Set([...chosen, ...shown.map((r) => r[0])])] })} /> Select all{search ? ' shown' : ''}</label>
        <label className="check" title="Show everything except the values ticked"><input type="checkbox" checked={Boolean(f.exclude)} onChange={(e) => onChange({ exclude: e.target.checked })} /> Not these</label>
      </div>
      <div className="fp-values-list">
        {shown.slice(0, 300).map((r) => (
          <label key={label(r[0])} className="check"><input type="checkbox" checked={chosen.has(r[0])} onChange={() => toggle(r[0])} /> <span>{label(r[0])}</span>
            <small className="muted">{Number(r[1]).toLocaleString()}</small></label>
        ))}
        {shown.length > 300 && <small className="muted">{(shown.length - 300).toLocaleString()} more: search to narrow</small>}
        {shown.length === 0 && <small className="muted">Nothing matches</small>}
      </div>
    </div>
  );
}
