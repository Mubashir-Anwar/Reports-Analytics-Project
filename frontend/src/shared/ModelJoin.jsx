// The Analytics model as a data source (Query workspace and Designer): pick datasets — each imported from its own
// data adapter — and the SQL that joins them along the model's relationships is written for you. When two paths are
// equally short the dialog asks which one to follow; it never guesses. Also the "where does this data come from" line.
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api } from '../api.js';
import './folders.css';
import './model-source.css';

export const MODEL_ID = 'analytics-model';
export const isModel = (id) => id === MODEL_ID;

const when = (iso) => {
  if (!iso) return 'not refreshed yet';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
};

/** "Data from: Orders (Shop SQL · postgresql, refreshed …) · Customers (CRM · mongodb, …)": never an address. */
export function ModelSources({ sources }) {
  if (!sources?.length) return null;
  const adapters = [...new Set(sources.map((s) => s.adapter))];
  return (
    <details className="ms-sources">
      <summary>
        Data from {sources.length} dataset{sources.length === 1 ? '' : 's'} · {adapters.length} data adapter{adapters.length === 1 ? '' : 's'}
        <span className="muted"> · as of the last refresh</span>
      </summary>
      <ul>
        {sources.map((s) => (
          <li key={s.datasetId}>
            <b>{s.dataset}</b> <span className="ms-chip">{s.adapter}{s.adapterType ? ` · ${s.adapterType}` : ''}</span>
            <span className="muted"> refreshed {when(s.lastRefresh)}{s.status && s.status !== 'ready' ? ` · ${s.status}` : ''}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}

const route = (option) => option.map((step, i) => `${i === 0 ? step.fromName : ''} → ${step.toName} (${step.fromColumn} = ${step.toColumn})`).join(' ');

/**
 * Pick datasets and get the SQL that joins them. onDone(sql) gets the SQL; onClose() closes.
 * The first dataset ticked is where the rows come from; the others are joined to it (LEFT JOIN).
 */
export function ModelJoinDialog({ onDone, onClose }) {
  const [tables, setTables] = useState(null);
  const [links, setLinks] = useState([]);
  const [picked, setPicked] = useState([]);
  const [paths, setPaths] = useState({});
  const [ambiguous, setAmbiguous] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const first = useRef(null);

  useEffect(() => {
    api.modelDatasets().then((schema) => {
      setTables(schema.schemas?.[0]?.tables || []);
      setLinks(schema.foreignKeys || []);
    }, (e) => { setTables([]); setError(e.message); });
  }, []);
  useEffect(() => { first.current?.focus(); }, [tables]);
  useEffect(() => {
    const key = (event) => { if (event.key === 'Escape') onClose(); };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [onClose]);

  const toggle = (id) => {
    setAmbiguous(null); setError('');
    setPicked((now) => (now.includes(id) ? now.filter((x) => x !== id) : [...now, id]));
  };
  const write = async (chosen = paths) => {
    setBusy(true); setError('');
    try {
      const answer = await api.modelJoin(picked, chosen);
      if (answer.ambiguous) { setAmbiguous(answer.ambiguous); return; }
      onDone(answer.sql, answer);
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  const choose = (option) => {
    const next = { ...paths, [ambiguous.dataset]: option.map((step) => step.relationship) };
    setPaths(next); setAmbiguous(null);
    write(next);
  };
  const name = (id) => tables?.find((t) => t.id === id)?.name || id;
  const related = (t) => links.filter((l) => l.table === t.name || l.refTable === t.name).length;

  return createPortal(
    <div className="fd-modal-back" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <div className="fd-modal ms-join" role="dialog" aria-modal="true" aria-labelledby="ms-join-title">
        <div className="fd-modal-head"><span className="ms-mark" aria-hidden="true">⋈</span><h2 id="ms-join-title">Join datasets from the model</h2>
          <button type="button" className="fd-x" aria-label="Close" onClick={onClose}>✕</button></div>
        <ol className="ms-steps" aria-label="Steps">
          <li className={picked.length ? 'done' : 'now'}>Tick the dataset the rows come from</li>
          <li className={picked.length > 1 ? 'done' : picked.length ? 'now' : ''}>Tick the datasets to add to it</li>
          <li className={picked.length > 1 ? 'now' : ''}>Write the SQL, then change it as you like</li>
        </ol>
        {tables === null && <p className="muted" role="status">Loading the datasets…</p>}
        {tables?.length === 0 && !error && (
          <p className="ms-empty">No datasets you may see yet. Make them in <a href="/analytics#data">Analytics → Data</a> (one per data adapter),
            then relate them in <a href="/analytics#model">Analytics → Model</a>.</p>
        )}
        {tables?.length > 0 && (
          <ul className="ms-pick" aria-label="Datasets">
            {tables.map((t, i) => {
              const at = picked.indexOf(t.id);
              return (
                <li key={t.id}>
                  <label className={at >= 0 ? 'on' : ''}>
                    <input ref={i === 0 ? first : undefined} type="checkbox" checked={at >= 0} onChange={() => toggle(t.id)} />
                    <span className="ms-order" aria-hidden="true">{at === 0 ? 'rows' : at > 0 ? `+${at}` : ''}</span>
                    <b>{t.name}</b>
                    <span className="ms-chip">{t.source?.adapter || 'dataset'}{t.source?.adapterType ? ` · ${t.source.adapterType}` : ''}</span>
                    <span className="muted ms-small">{t.columns.length} columns · {related(t) ? `${related(t)} relationship${related(t) === 1 ? '' : 's'}` : 'not related'}</span>
                  </label>
                </li>
              );
            })}
          </ul>
        )}
        {ambiguous && (
          <fieldset className="ms-paths">
            <legend>{name(ambiguous.dataset)} can be reached in {ambiguous.options.length} ways. Which one?</legend>
            {ambiguous.options.map((option, i) => (
              <button key={i} type="button" className="btn" onClick={() => choose(option)}>{route(option)}</button>
            ))}
          </fieldset>
        )}
        {error && <p className="fd-error" role="alert">{error}</p>}
        <p className="muted ms-small">Rows of the first dataset are kept even without a match (LEFT JOIN). The data is as of each dataset's last refresh.</p>
        <div className="fd-modal-actions">
          <button type="button" className="btn" onClick={onClose}>Cancel</button>
          <button type="button" className="btn primary" disabled={busy || !picked.length} onClick={() => write()}>{busy ? 'Writing…' : 'Write the SQL'}</button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/**
 * Under a SQL editor whose data adapter is the Analytics model: the join helper and where the data comes from.
 * onSql(text) replaces the query (after asking when there is one already).
 */
export function ModelQueryHelp({ sql, onSql }) {
  const [open, setOpen] = useState(false);
  const [sources, setSources] = useState([]);
  useEffect(() => {
    if (!String(sql || '').trim()) { setSources([]); return undefined; }
    const timer = setTimeout(() => { api.modelSources(sql).then((r) => setSources(r.sources || []), () => setSources([])); }, 500);
    return () => clearTimeout(timer);
  }, [sql]);
  const done = (text) => {
    setOpen(false);
    if (String(sql || '').trim() && !window.confirm('Replace the query with the joined datasets?')) return;
    onSql(text);
  };
  return (
    <div className="ms-help">
      <p className="ms-help-text">
        <b>Analytics model:</b> every Analytics dataset is a table here, each imported from its own data adapter, so one
        query can join them. The data is as of each dataset's last refresh.
      </p>
      <div className="ms-help-row">
        <button type="button" className="btn sm" onClick={() => setOpen(true)}>⋈ Join datasets…</button>
        <ModelSources sources={sources} />
      </div>
      {open && <ModelJoinDialog onClose={() => setOpen(false)} onDone={done} />}
    </div>
  );
}
