// Several data adapters in one dashboard: what a tile shows about its data (sources, the relationships it follows,
// filters that do not reach it and why), the path chooser when a dataset can be reached in more than one way,
// the model check, the relationship table (the keyboard / screen-reader / narrow-screen view of the model),
// the join preview and the sample dashboards. Plain HTML and CSS: nothing here animates beyond a fade.
import { useEffect, useState } from 'react';
import { bi } from './api.js';

const TYPE_LABEL = { sql: 'SQL', mongodb: 'MongoDB', postgresql: 'PostgreSQL', mysql: 'MySQL', mssql: 'SQL Server', oracle: 'Oracle',
  sqlite: 'SQLite', duckdb: 'DuckDB', files: 'Files', pipeline: 'Pipeline', python: 'Python' };
export const typeLabel = (type) => TYPE_LABEL[type] || (type ? type.toUpperCase() : '');
const CARD = { 'many-to-one': '*:1', 'one-to-one': '1:1', 'one-to-many': '1:*', 'many-to-many': '*:*' };
/** A sample dataset's source: its demo adapter, by database type. */
export const demoLabel = (d) => (d.connectionId === 'demo-mongodb' ? 'Demo MongoDB (synthetic)' : d.connectionId === 'demo-sql' ? 'Demo SQL database (synthetic)' : 'Demo data (synthetic)');
export const cardLabel = (c) => CARD[c] || CARD['many-to-one'];

function when(iso) {
  if (!iso) return 'never';
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : date.toLocaleString();
}

/** How long ago, in words: "just now", "5 min ago", "3 hours ago", "2 days ago". */
export function ago(iso, now = Date.now()) {
  const date = new Date(iso || '');
  if (!iso || Number.isNaN(date.getTime())) return 'never';
  const minutes = Math.max(0, (now - date.getTime()) / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 90) return `${Math.round(minutes)} min ago`;
  if (minutes < 48 * 60) return `${Math.round(minutes / 60)} hours ago`;
  return `${Math.round(minutes / 1440)} days ago`;
}

/** Every dataset the dashboard's visuals read, once each (from their answers). */
export function dashboardSources(results) {
  const seen = new Map();
  Object.values(results || {}).forEach((result) => (result?.sources || []).forEach((s) => { if (!seen.has(s.dataset)) seen.set(s.dataset, s); }));
  return [...seen.values()];
}

/** Under the dashboard's name: how old its data is (the oldest refresh of the datasets it reads), and a clear
 * warning when a dataset's data is out of date (its refresh failed, or it missed its schedule). */
export function DataAge({ results }) {
  const sources = dashboardSources(results).filter((s) => s.refreshedAt || s.stale);
  if (!sources.length) return null;
  const stale = sources.filter((s) => s.stale);
  const oldest = sources.filter((s) => s.refreshedAt).sort((a, b) => new Date(a.refreshedAt) - new Date(b.refreshedAt))[0];
  const list = sources.map((s) => `${s.name}: ${s.refreshedAt ? `refreshed ${when(s.refreshedAt)}` : 'never refreshed'}${s.stale ? ` (out of date: ${s.staleReason})` : ''}`).join('\n');
  return (
    <p className={`dash-age ${stale.length ? 'stale' : ''}`} role={stale.length ? 'status' : undefined} title={list}>
      {stale.length > 0
        ? <><b>⚠ Out-of-date data:</b> {stale.map((s) => `${s.name} (${s.staleReason})`).join('; ')}</>
        : <>Data as of {ago(oldest?.refreshedAt)}{sources.length > 1 ? ` · ${sources.length} datasets` : ''}</>}
    </p>
  );
}

/** The datasets a visual joins, as text: a chain "Orders → Customers → Regions", or each join
 * "Orders → Customers, Orders → Products" when the joins branch from one dataset. */
export function pathText(path) {
  if (!path?.length) return '';
  const chain = path.every((s, i) => i === 0 || s.fromDataset === path[i - 1].toDataset);
  if (chain) return [path[0].fromName, ...path.map((s) => s.toName)].join(' → ');
  return path.map((s) => `${s.fromName} → ${s.toName}`).join(', ');
}

/** The small line under a tile, and its details: where the data comes from, how it is joined, what did not apply. */
export function TileInfo({ result }) {
  if (!result || result.error) return null;
  const sources = result.sources || [];
  const ignored = result.ignoredFilters || [];
  const warnings = result.warnings || [];
  if (!sources.length && !ignored.length && !warnings.length) return null;
  const adapters = [...new Set(sources.map((s) => s.adapter))];
  const stale = sources.filter((s) => s.stale);
  const flag = stale.length ? 'stale' : ignored.length ? 'skips' : warnings.length ? 'warn' : '';
  return (
    <details className={`tile-info ${flag}`}>
      <summary title="Data source, relationships and filters of this visual">
        <span className="tile-info-src">{adapters.length > 1 ? `${adapters.length} data sources` : adapters[0] || 'Data'}</span>
        {result.path?.length > 0 && <span className="tile-info-chip" aria-label="joined">⇄ {result.path.length}</span>}
        {stale.length > 0 && <span className="tile-info-chip stale" title={stale.map((s) => `${s.name}: ${s.staleReason}`).join('\n')}>⚠ out of date</span>}
        {ignored.length > 0 && <span className="tile-info-chip skips">{ignored.length} filter{ignored.length > 1 ? 's' : ''} not applied</span>}
        {warnings.length > 0 && <span className="tile-info-chip warn">⚠</span>}
      </summary>
      <div className="tile-info-body">
        <ul className="tile-info-list">
          {sources.map((s) => (
            <li key={s.dataset}><b>{s.name}</b> <span className="muted">· {s.adapter}{s.type ? ` (${typeLabel(s.type)})` : ''}</span>
              <br /><small className="muted">Last refresh: {when(s.refreshedAt)} ({ago(s.refreshedAt)}){s.status !== 'ready' ? ` · ${s.status}` : ''}</small>
              {s.stale && <><br /><small className="tile-info-err">Out of date: {s.staleReason}</small></>}
              {s.lastError && <><br /><small className="tile-info-err">{s.lastError}</small></>}
            </li>
          ))}
        </ul>
        {result.path?.length > 0 && <p className="small"><span className="muted">Joined:</span> {pathText(result.path)}</p>}
        {warnings.map((w) => <p key={w} className="small tile-info-warn">⚠ {w}</p>)}
        {ignored.map((f, i) => (
          <p key={`${f.dataset}-${f.column}-${i}`} className="small tile-info-ignored">
            Filter <b>{f.column}</b> does not apply here: {f.reason || 'its dataset is not related to this visual'}.
          </p>
        ))}
      </div>
    </details>
  );
}

/** When a dataset can be reached in more than one way: the user chooses (never picked silently). */
export function PathChooser({ ambiguous, onChoose }) {
  if (!ambiguous?.options?.length) return null;
  return (
    <fieldset className="path-choose" aria-live="polite">
      <legend>Choose how to join</legend>
      <p className="small muted">The model has more than one way to reach this data. Each gives different numbers; choose the one you mean.</p>
      {ambiguous.options.map((option) => (
        <button key={option.map((s) => s.relationship).join('-')} type="button" className="btn small path-option"
          onClick={() => onChoose(ambiguous.dataset, option.map((s) => s.relationship))}>
          {pathText(option)}
          <small className="muted">{option.map((s) => `${s.fromColumn} = ${s.toColumn} (${cardLabel(s.cardinality)})`).join(' · ')}</small>
        </button>
      ))}
    </fieldset>
  );
}

/** "Check the model": every problem, grouped by level. */
export function ModelCheck({ onSelect }) {
  const [report, setReport] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async (data) => {
    setBusy(true); setError('');
    try { setReport(await bi.validateModel(data)); } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <section className="card model-check" aria-live="polite">
      <p className="eyebrow">Check the model</p>
      <div className="row">
        <button type="button" className="btn small" onClick={() => run(false)} disabled={busy}>{busy ? 'Checking…' : 'Check'}</button>
        <button type="button" className="btn small" onClick={() => run(true)} disabled={busy} title="Also compare the keys on the imported data (slower)">Check with data</button>
      </div>
      {error && <p className="notice error">{error}</p>}
      {report && (report.problems.length === 0
        ? <p className="small ok-text">✓ No problems: {report.active} active relationship{report.active === 1 ? '' : 's'}.</p>
        : (
          <ul className="model-problems">
            {report.problems.map((p, i) => (
              <li key={`${p.code}-${i}`} className={p.level}>
                <span className="lvl">{p.level === 'error' ? 'Error' : 'Warning'}</span> {p.message}
                {p.relationships[0] && onSelect && <button type="button" className="link-btn" onClick={() => onSelect(p.relationships[0])}>Show</button>}
              </li>
            ))}
          </ul>
        ))}
      {report && (
        <details className="small"><summary>What each cardinality supports</summary>
          <dl className="support-list">{Object.entries(report.support).map(([k, v]) => <div key={k}><dt>{cardLabel(k)} {k.replace(/-/g, ' ')}</dt><dd>{v}</dd></div>)}</dl>
        </details>
      )}
    </section>
  );
}

/** The model as a table: the same relationships as the diagram, usable with a keyboard and a screen reader. */
export function RelationshipTable({ datasets, relationships, adapters, mayModel, onSelect, onToggle, onDelete }) {
  const byId = Object.fromEntries(datasets.map((d) => [d.id, d]));
  const adapterOf = (d) => {
    if (!d) return '';
    if (d.sourceKind === 'pipeline') return 'Pipeline';
    if (d.sourceKind === 'python') return 'Python';
    const found = adapters.find((a) => a.id === d.connectionId);
    return found ? `${found.name} (${typeLabel(found.type)})` : d.sample ? demoLabel(d) : d.connectionId || '';
  };
  if (!relationships.length) return <p className="muted">No relationships yet. Use “Suggestions”, or relate two columns in the diagram.</p>;
  return (
    <div className="rel-table-wrap" role="region" aria-label="Relationships" tabIndex={0}>
      <table className="rel-table">
        <caption className="sr-only">Relationships between datasets</caption>
        <thead><tr><th scope="col">From</th><th scope="col">To</th><th scope="col">Type</th><th scope="col">Active</th>{mayModel && <th scope="col"><span className="sr-only">Actions</span></th>}</tr></thead>
        <tbody>
          {relationships.map((r) => {
            const a = byId[r.fromDataset]; const b = byId[r.toDataset];
            return (
              <tr key={r.id} className={r.active === false ? 'off' : ''}>
                <td><b>{a?.name || '(deleted)'}</b>.{r.fromColumn}<br /><small className="muted">{adapterOf(a)}</small></td>
                <td><b>{b?.name || '(deleted)'}</b>.{r.toColumn}<br /><small className="muted">{adapterOf(b)}</small></td>
                <td><span className={`card-badge ${r.cardinality === 'many-to-many' ? 'warn' : ''}`} title={(r.cardinality || 'many-to-one').replace(/-/g, ' ')}>{cardLabel(r.cardinality)}</span></td>
                <td>{mayModel
                  ? <input type="checkbox" checked={r.active !== false} aria-label={`Active: ${a?.name} to ${b?.name}`} onChange={(e) => onToggle(r, e.target.checked)} />
                  : (r.active === false ? 'No' : 'Yes')}</td>
                {mayModel && <td className="rel-actions">
                  <button type="button" className="btn small" onClick={() => onSelect(r)}>Edit</button>
                  <button type="button" className="btn small danger" onClick={() => onDelete(r)} aria-label={`Delete ${a?.name} to ${b?.name}`}>Delete</button>
                </td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/** The join a visual would make, before it is used: source rows, the relationships, the joined rows and warnings. */
export function JoinPreview({ visual, onClose }) {
  const [state, setState] = useState({ loading: true });
  useEffect(() => {
    let live = true;
    bi.previewJoin(visual).then((r) => live && setState({ result: r })).catch((e) => live && setState({ error: e.message, ambiguous: e.body?.ambiguous }));
    return () => { live = false; };
  }, [visual]);
  const { result } = state;
  return (
    <section className="card join-preview" aria-live="polite" aria-busy={state.loading ? 'true' : 'false'}>
      <div className="row between"><p className="eyebrow">Join preview</p>{onClose && <button type="button" className="btn small" onClick={onClose}>Close</button>}</div>
      {state.loading && <p className="muted">Joining the first rows…</p>}
      {state.error && <p className="notice error">{state.error}</p>}
      {result && (
        <>
          <p className="small"><b>{result.rowCount.toLocaleString()}</b> joined row{result.rowCount === 1 ? '' : 's'}{result.path.length ? <> · {pathText(result.path)}</> : ' · one dataset, no join'}</p>
          {result.warnings.map((w) => <p key={w} className="small tile-info-warn">⚠ {w}</p>)}
          <details><summary className="small">Source rows ({result.sourceRows.length} dataset{result.sourceRows.length === 1 ? '' : 's'})</summary>
            {result.sourceRows.map((s) => (
              <div key={s.dataset} className="preview-source">
                <p className="small"><b>{s.name}</b> <span className="muted">· {(result.sources.find((x) => x.dataset === s.dataset) || {}).adapter} · {s.totalRows.toLocaleString()} rows</span></p>
                <PreviewTable columns={s.columns} rows={s.rows} />
              </div>
            ))}
          </details>
          <p className="small"><b>Joined result</b>{result.truncated ? ' (first rows)' : ''}</p>
          <PreviewTable columns={result.columns.map((c) => c.label)} rows={result.rows} />
        </>
      )}
    </section>
  );
}

function PreviewTable({ columns, rows }) {
  if (!rows.length) return <p className="muted small">No rows.</p>;
  return (
    <div className="preview-table" role="region" aria-label="Rows" tabIndex={0}>
      <table><thead><tr>{columns.map((c) => <th key={c} scope="col">{c}</th>)}</tr></thead>
        <tbody>{rows.slice(0, 20).map((row, i) => <tr key={i}>{row.map((v, j) => <td key={j}>{v == null ? <span className="muted">(blank)</span> : typeof v === 'object' ? JSON.stringify(v) : String(v)}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

/** Sample dashboards with synthetic data: what each shows, install one or all. */
export function SamplesPanel({ mayModel, notify, onInstalled }) {
  const [list, setList] = useState(null);
  const [busy, setBusy] = useState('');
  const load = () => bi.samples().then((r) => setList(r.samples)).catch(() => setList([]));
  useEffect(() => { load(); }, []);
  const install = async (keys) => {
    setBusy(keys ? keys[0] : 'all');
    try {
      const r = await bi.installSamples(keys ? { keys } : {});
      const made = r.dashboards.filter((d) => d.created).length;
      notify(made ? `${made} sample dashboard${made === 1 ? '' : 's'} added to /${r.folder}.` : 'The samples are already here.', 'ok');
      await load();
      onInstalled?.(r.dashboards);
    } catch (e) { notify(e.message, 'error'); } finally { setBusy(''); }
  };
  if (!list) return null;
  return (
    <section className="bi-samples" aria-labelledby="samples-title">
      <div className="row between"><h2 id="samples-title">Sample dashboards <small className="muted">· demo data (synthetic)</small></h2>
        {mayModel && list.some((s) => !s.installed) && <button type="button" className="btn small" onClick={() => install(null)} disabled={Boolean(busy)}>{busy === 'all' ? 'Adding…' : 'Add all'}</button>}
      </div>
      <p className="muted small">Made-up records, so they open on a new server without any database. Each shows a way to use Analytics; open one, then change it or copy its ideas.</p>
      <div className="bi-sample-grid">
        {list.map((s) => (
          <article key={s.key} className="bi-sample fx-tilt fx-rise" data-tilt="6">
            <b>{s.name}</b>
            <p className="small">{s.description.replace(/ Demo data \(synthetic\).*$/, '')}</p>
            <p className="small muted">Datasets: {s.datasets.join(', ')}<br />Sources: {s.adapters.join(' + ')}</p>
            {s.installed ? <a className="btn small" href={`#dash/${s.installed}`}>Open</a>
              : mayModel ? <button type="button" className="btn small primary" onClick={() => install([s.key])} disabled={Boolean(busy)}>{busy === s.key ? 'Adding…' : 'Add'}</button>
                : <small className="muted">Ask someone with the Designer right to add it.</small>}
          </article>
        ))}
      </div>
    </section>
  );
}
