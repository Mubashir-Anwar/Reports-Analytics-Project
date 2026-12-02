// Sub-datasets (a classic report designer: Outline → Datasets → Create Dataset): a name, an own query, its fields and
// parameters. A Table or Crosstab can then read this dataset instead of the report's main query.
import { useEffect, useState } from 'react';
import { api } from './api.js';
import { inferColumns, joinedFields, mapElements, NAME_PATTERN, nextName } from './designModel.js';
import { AdapterOptions } from './panels.jsx';
import { cleanCollection } from './SetupForm.jsx';
import { ModelQueryHelp } from './shared/ModelJoin.jsx';
import { startValue } from './relativeDates.js';
import { reportPayload } from './store.js';

const PARAM_TYPES = ['string', 'integer', 'number', 'date', 'boolean'];

/** Fields a Table / Crosstab may use: its dataset's fields, else the report's fields and calculated fields. */
export function componentFields(element, report, design) {
  const dataset = element?.datasetName ? (design.datasets || []).find((d) => d.name === element.datasetName) : null;
  if (dataset) return dataset.fields;
  return [...report.columns, ...design.calculatedFields.map((c) => c.name)];
}

export function newDataset(design, report) {
  const name = nextName('Dataset', (design.datasets || []).map((d) => d.name));
  const sql = report.queryLanguage === 'sql';
  return { name, connectionId: '', queryLanguage: sql ? 'sql' : 'mongosh', collection: '', querySource: '', fields: [], parameters: [] };
}

const MAX_JOIN_KEYS = 3;
const MAX_JOIN_FIELDS = 50;
const cleanAlias = (text) => text.replace(/[^A-Za-z0-9_]/g, '').replace(/^[0-9]+/, '');

/** A first guess for a new join: the key is a field both have (same name, any case; else "id" ↔ a field ending in Id). */
export function guessJoin(dataset, mainFields, taken) {
  const lower = (s) => s.toLowerCase();
  let main = '';
  let theirs = dataset.fields.find((f) => mainFields.some((m) => lower(m) === lower(f))) || '';
  if (theirs) main = mainFields.find((m) => lower(m) === lower(theirs));
  else {
    theirs = dataset.fields.find((f) => /^_?id$/i.test(f)) || dataset.fields[0] || '';
    const base = lower(dataset.name).replace(/s$/, '');
    main = mainFields.find((m) => lower(m) === `${base}id` || lower(m) === `${base}_id`) || mainFields.find((m) => /id$/i.test(m)) || mainFields[0] || '';
  }
  const fields = dataset.fields.filter((f) => f !== theirs).slice(0, MAX_JOIN_FIELDS).map((f) => ({
    name: f, as: mainFields.includes(f) || taken.includes(f) ? cleanAlias(`${dataset.name}_${f}`) : cleanAlias(f) || `${dataset.name}_field`,
  }));
  return { kind: 'left', on: [{ main, dataset: theirs }], fields };
}

/** How the report uses a data source: joined into its records on a key (the relation), or only by Tables, Crosstabs and Charts. */
function JoinEditor({ dataset, state, patch, users, adapters }) {
  const { report, design } = state;
  const allJoined = joinedFields(design);
  const join = dataset.join || null;
  const mine = (join?.fields || []).map((f) => f.as);
  const others = allJoined.filter((name) => !mine.includes(name));
  const mainFields = report.columns.filter((c) => !allJoined.includes(c));
  const [trial, setTrial] = useState(null);        // { busy } | { error } | { rows, columns, matched, total }
  useEffect(() => { setTrial(null); }, [JSON.stringify(join)]); // eslint-disable-line react-hooks/exhaustive-deps
  const setJoin = (values) => patch({ join: { ...join, ...values } });
  const setKey = (index, values) => setJoin({ on: join.on.map((k, i) => (i === index ? { ...k, ...values } : k)) });
  const picked = (name) => join.fields.find((f) => f.name === name);
  const toggleField = (name, on) => {
    if (on) {
      const as = cleanAlias(mainFields.includes(name) || others.includes(name) ? `${dataset.name}_${name}` : name) || `${dataset.name}_field`;
      setJoin({ fields: dataset.fields.map((f) => picked(f) || (f === name ? { name, as } : null)).filter(Boolean).slice(0, MAX_JOIN_FIELDS) });
    } else setJoin({ fields: join.fields.filter((f) => f.name !== name) });
  };
  const clash = (field) => !NAME_PATTERN.test(field.as) || mainFields.includes(field.as) || others.includes(field.as) || mine.filter((n) => n === field.as).length > 1;
  if (!dataset.fields.length) return <p className="hint sources-use">Read its fields first. Then choose how the report uses it.</p>;

  const adapterName = (id) => { const found = adapters.find((x) => x.id === id); return found ? found.name || found.id : id; };
  const mainAdapter = report.connectionId ? adapterName(report.connectionId) : 'Default data adapter';
  const theirAdapter = dataset.connectionId ? adapterName(dataset.connectionId) : `${mainAdapter} (same)`;
  const keysReady = join && join.on.every((k) => k.main && k.dataset);
  const keyText = keysReady ? join.on.map((k) => `${k.main} = ${k.dataset}`).join(' and ') : 'choose the matching fields';
  const added = (join?.fields || []).map((f) => f.as);

  /** Try the relation: the report's first records (up to 20) with the joined fields filled in. */
  const tryIt = async () => {
    setTrial({ busy: true });
    try {
      const values = Object.fromEntries((report.parameters || []).filter((p) => p.prompt !== false && p.name).map((p) => [p.name, startValue(p)]));
      const data = await api.draftPreview(reportPayload(state), values, report.connectionId);
      const matched = data.rows.filter((row) => added.some((name) => row[name] !== null && row[name] !== undefined && row[name] !== '')).length;
      setTrial({ rows: data.rows.slice(0, 5), columns: [...join.on.map((k) => k.main), ...added].filter((c, i, list) => list.indexOf(c) === i), matched, total: data.rows.length });
    } catch (error) { setTrial({ error: error.message }); }
  };

  return (
    <div className="sources-use" data-guide="sources-use">
      <div className="prop-section">How the report uses it</div>
      <div className="use-choice" role="radiogroup" aria-label="How the report uses this data source">
        <label className={join ? 'on' : ''}><input type="radio" name={`use-${dataset.name}`} checked={Boolean(join)}
          onChange={() => patch({ join: guessJoin(dataset, mainFields, others) })} />
          <span><b>Relate it to the report's records</b><small>A field of the report matches a field of {dataset.name} (e.g. OrderId = order_id): its fields are added to every record.</small></span></label>
        <label className={!join ? 'on' : ''}><input type="radio" name={`use-${dataset.name}`} checked={!join} onChange={() => patch({ join: null })} />
          <span><b>Only for a Table, Crosstab or Chart</b><small>{users ? `${users} component(s) read it now.` : 'No relation: choose it on the component (Dataset tab, or the Chart tab).'}</small></span></label>
      </div>
      {join && (
        <div className="relation" data-guide="relation">
          <div className="rel-flow" aria-label="The relation">
            <div className="rel-box">
              <small>1 · Main data</small>
              <b title={mainAdapter}>{mainAdapter}</b>
              <span>{report.collection || (report.queryLanguage === 'sql' ? 'SQL query' : 'query')} · {mainFields.length} field{mainFields.length === 1 ? '' : 's'}</span>
            </div>
            <div className={`rel-link${keysReady ? '' : ' open'}`}>
              <code>{keyText}</code>
              <span className="rel-arrow" aria-hidden="true" />
              <small>{join.kind === 'inner' ? 'only records with a match' : 'every report record'}</small>
            </div>
            <div className="rel-box">
              <small>2 · {dataset.name}</small>
              <b title={theirAdapter}>{theirAdapter}</b>
              <span>{dataset.collection || (dataset.queryLanguage === 'sql' ? 'SQL query' : 'query')} · adds {added.length} field{added.length === 1 ? '' : 's'}</span>
            </div>
          </div>

          <div className="join-keys">
            <span className="rel-label">Relation</span>
            {join.on.map((key, i) => (
              // eslint-disable-next-line react/no-array-index-key -- the position is the identity
              <span className="join-key" key={i}>
                <select aria-label="Report field" value={key.main} onChange={(e) => setKey(i, { main: e.target.value })}>
                  <option value="">Report field…</option>
                  {mainFields.map((f) => <option key={f}>{f}</option>)}
                </select>
                <b aria-hidden="true">=</b>
                <select aria-label={`${dataset.name} field`} value={key.dataset} onChange={(e) => setKey(i, { dataset: e.target.value })}>
                  <option value="">{dataset.name} field…</option>
                  {dataset.fields.map((f) => <option key={f}>{f}</option>)}
                </select>
                {join.on.length > 1 && <button type="button" className="icon" title="Remove this key" onClick={() => setJoin({ on: join.on.filter((_, j) => j !== i) })}>✕</button>}
              </span>
            ))}
            {join.on.length < MAX_JOIN_KEYS && <button type="button" className="btn sm" title="Match on one more field too (e.g. Branch and OrderId)" onClick={() => setJoin({ on: [...join.on, { main: '', dataset: '' }] })}>＋ Field</button>}
          </div>

          <div className="rel-kind" role="radiogroup" aria-label="Which report records">
            <label className={join.kind !== 'inner' ? 'on' : ''}><input type="radio" name={`kind-${dataset.name}`} checked={join.kind !== 'inner'} onChange={() => setJoin({ kind: 'left' })} />
              Keep every report record <small>(empty fields when nothing matches)</small></label>
            <label className={join.kind === 'inner' ? 'on' : ''}><input type="radio" name={`kind-${dataset.name}`} checked={join.kind === 'inner'} onChange={() => setJoin({ kind: 'inner' })} />
              Only records that have a match</label>
          </div>

          <table className="grid join-fields">
            <thead><tr><th /><th>{dataset.name} field</th><th>Name in the report</th></tr></thead>
            <tbody>
              {dataset.fields.map((f) => {
                const item = picked(f);
                return (
                  <tr key={f} className={item ? '' : 'off'}>
                    <td><input type="checkbox" checked={Boolean(item)} aria-label={`Add ${f}`} onChange={(e) => toggleField(f, e.target.checked)} /></td>
                    <td>{f}</td>
                    <td>{item && <input className={clash(item) ? 'bad' : ''} value={item.as} aria-label={`Report name of ${f}`}
                      onChange={(e) => setJoin({ fields: join.fields.map((x) => (x.name === f ? { ...x, as: cleanAlias(e.target.value) } : x)) })} />}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {join.fields.some(clash) && <p className="err">Each added field needs its own name (letters, digits, _), different from the report's fields.</p>}

          <details className="rel-how" open>
            <summary>How it runs</summary>
            <ol>
              <li>The report's own query runs on <b>{mainAdapter}</b> and gives the records.</li>
              <li>The query of <b>{dataset.name}</b> runs once on <b>{theirAdapter}</b> (up to 5,000 records). A parameter of {dataset.name} takes the report parameter of the same name, so it can read only what is needed.</li>
              <li>Each report record gets the fields of the first {dataset.name} record where <b>{keyText}</b>. 7 and "7" match, and an ObjectId matches its text.</li>
            </ol>
          </details>

          <div className="row rel-try">
            <button type="button" className="btn" disabled={!keysReady || !added.length || trial?.busy} onClick={tryIt}>{trial?.busy ? 'Reading…' : '▶ Try the relation'}</button>
            <span className="muted">{!keysReady ? 'Choose the matching fields first.' : !added.length ? 'Tick at least one field to add.' : 'Reads the first records of both, with the test values of the parameters.'}</span>
          </div>
          {trial?.error && <p className="err">{trial.error}</p>}
          {trial?.rows && (
            <div className="rel-result">
              <p className={trial.matched ? 'ok' : 'warn'}>
                {trial.total ? `${trial.matched} of the first ${trial.total} record${trial.total === 1 ? '' : 's'} found a match in ${dataset.name}.` : 'The report query gave no records for the test values.'}
                {trial.total > 0 && !trial.matched && ' Check that both fields hold the same values (e.g. the same ID, not a name).'}
              </p>
              {trial.rows.length > 0 && (
                <table className="grid">
                  <thead><tr>{trial.columns.map((c) => <th key={c} className={added.includes(c) ? 'rel-added' : ''}>{c}</th>)}</tr></thead>
                  <tbody>{trial.rows.map((row, i) => (
                    // eslint-disable-next-line react/no-array-index-key -- preview rows have no ID
                    <tr key={i}>{trial.columns.map((c) => <td key={c} className={added.includes(c) ? 'rel-added' : ''}>{row[c] === null || row[c] === undefined ? '—' : String(row[c])}</td>)}</tr>
                  ))}</tbody>
                </table>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function DatasetsEditor({ state, dispatch, notify, initialName, sources = false }) {
  const { design, report } = state;
  const datasets = design.datasets || [];
  const [current, setCurrent] = useState(initialName || datasets[0]?.name || '');
  const [adapters, setAdapters] = useState([]);
  const [busy, setBusy] = useState(false);
  const [nameDraft, setNameDraft] = useState('');
  useEffect(() => { api.connections('designer').then((r) => setAdapters(r.connections || [])).catch(() => setAdapters([])); }, []);
  const dataset = datasets.find((d) => d.name === current) || null;
  useEffect(() => { setNameDraft(dataset?.name || ''); }, [dataset?.name]);

  const save = (next, key) => dispatch({ type: 'DESIGN', key, update: (d) => ({ ...d, datasets: next(d.datasets || []) }) });
  const patch = (values) => save((list) => list.map((d) => (d.name === current ? { ...d, ...values } : d)), `ds-${current}-${Object.keys(values).join()}`);
  const users = (name) => {
    let count = 0;
    mapElements(design, (el) => { if (el.datasetName === name) count += 1; return el; });
    return count;
  };

  const add = () => {
    const created = newDataset(design, report);
    save((list) => [...list, created]);
    setCurrent(created.name);
  };
  const remove = () => {
    const used = users(current);
    if (dataset?.join && !window.confirm(`Remove ${current}? Its ${dataset.join.fields.length} joined field(s) stop being fields of the report.`)) return;
    if (!dataset?.join && !window.confirm(used ? `${used} component(s) use ${current}. They will read the report's main query again. Delete the dataset?` : `Delete the dataset ${current}?`)) return;
    dispatch({ type: 'DESIGN', update: (d) => mapElements({ ...d, datasets: (d.datasets || []).filter((x) => x.name !== current) },
      (el) => (el.datasetName === current ? { ...el, datasetName: '', datasetParameters: [] } : el)) });
    setCurrent(datasets.find((d) => d.name !== current)?.name || '');
  };
  const rename = () => {
    const to = nameDraft.trim();
    if (to === current) return;
    if (!NAME_PATTERN.test(to) || datasets.some((d) => d.name === to)) {
      notify('A dataset name needs letters, digits or _ (starting with a letter) and must be unique', 'error');
      setNameDraft(current);
      return;
    }
    dispatch({ type: 'DESIGN', update: (d) => mapElements({ ...d, datasets: (d.datasets || []).map((x) => (x.name === current ? { ...x, name: to } : x)) },
      (el) => (el.datasetName === current ? { ...el, datasetName: to } : el)) });
    setCurrent(to);
  };

  const adapterId = dataset?.connectionId || report.connectionId;
  const adapter = adapters.find((a) => a.id === adapterId);
  const isSql = dataset?.queryLanguage === 'sql';
  const chooseAdapter = (connectionId) => {
    const chosen = adapters.find((a) => a.id === (connectionId || report.connectionId));
    const sql = Boolean(chosen && chosen.type && chosen.type !== 'mongodb');
    patch({ connectionId, ...(sql && !isSql ? { queryLanguage: 'sql', collection: '' } : {}), ...(!sql && chosen && isSql ? { queryLanguage: 'mongosh' } : {}) });
  };
  const addParameters = (names) => {
    const known = new Set(dataset.parameters.map((p) => p.name));
    const added = names.filter((n) => !known.has(n));
    return { added, parameters: [...dataset.parameters, ...added.map((name) => ({ name, type: report.parameters.find((p) => p.name === name)?.type || 'string' }))] };
  };
  const readFields = async () => {
    setBusy(true);
    try {
      if (isSql) {
        const result = await api.queryFields(adapterId, dataset.querySource);
        const { added, parameters } = addParameters(result.parameterNames || []);
        patch({ fields: result.columns, parameters });
        notify(`${dataset.name}: ${result.columns.length} fields read${added.length ? ` · parameter(s) ${added.join(', ')} added` : ''}`, 'ok');
      } else {
        const result = await api.parseQuery(dataset.queryLanguage, dataset.querySource);
        const columns = inferColumns(result.pipeline);
        const { added, parameters } = addParameters(result.parameterNames || []);
        patch({ ...(columns.length ? { fields: columns } : {}), parameters, ...(!dataset.collection ? { collection: result.collection || (/getCollection\(|^db\./.test(dataset.querySource.trim()) ? cleanCollection(dataset.querySource) : '') } : {}) });
        notify(columns.length ? `${dataset.name}: ${columns.length} fields found${added.length ? ` · parameter(s) ${added.join(', ')} added` : ''}`
          : 'No fields found in the last $project/$group stage: type them below', columns.length ? 'ok' : 'error');
      }
    } catch (error) { notify(`The fields could not be read: ${error.message}`, 'error'); } finally { setBusy(false); }
  };
  const setParam = (index, values) => patch({ parameters: dataset.parameters.map((p, i) => (i === index ? { ...p, ...values } : p)) });

  return (
    <div className="datasets">
      <aside className="datasets-list">
        {datasets.map((d) => (
          <button key={d.name} className={`ds-item ${d.name === current ? 'on' : ''}`} onClick={() => setCurrent(d.name)}>
            <b>{d.name}</b><small>{d.fields.length} fields · {d.join ? `joined (${d.join.fields.length})` : `${users(d.name)} used`}{d.connectionId ? ` · ${d.connectionId}` : ''}</small>
          </button>
        ))}
        {!datasets.length && <p className="muted">{sources ? 'No data sources yet.' : 'No datasets yet.'}</p>}
        <button className="btn primary" onClick={add}>{sources ? '＋ Add data source' : '＋ New dataset'}</button>
      </aside>
      {dataset ? (
        <section className="datasets-form">
          <div className="form-grid">
            <label>Name<input value={nameDraft} onChange={(e) => setNameDraft(e.target.value)} onBlur={rename} onKeyDown={(e) => e.key === 'Enter' && rename()} /></label>
            <label>Data adapter
              <select value={dataset.connectionId} onChange={(e) => chooseAdapter(e.target.value)}>
                <option value="">Same as the report ({report.connectionId || 'none'})</option>
                <AdapterOptions adapters={adapters} describe={(a) => `${a.name}${a.database ? ` · ${a.database}` : ''}`} />
              </select>
            </label>
            <label>Query language
              <select value={dataset.queryLanguage} onChange={(e) => patch({ queryLanguage: e.target.value, ...(e.target.value === 'sql' ? { collection: '' } : {}) })}>
                <optgroup label="MongoDB">
                  <option value="mongosh">Mongo Shell</option><option value="aggregation-json">Aggregation JSON</option>
                  <option value="javascript">JavaScript pipeline</option><option value="python">Python pipeline</option>
                </optgroup>
                <optgroup label="SQL databases"><option value="sql">SQL — PostgreSQL, MySQL, SQL Server, Oracle</option></optgroup>
              </select>
              {adapter && ((adapter.type || 'mongodb') !== 'mongodb') !== isSql && <small className="err">{isSql ? 'Choose a SQL data adapter for a SQL query.' : 'This adapter is a SQL database: choose a MongoDB adapter or SQL.'}</small>}
            </label>
            {!isSql && <label>Collection<input value={dataset.collection} onChange={(e) => patch({ collection: e.target.value })} placeholder="Collection name" /></label>}
          </div>
          <label className="block">Query <small>{isSql ? '(one SELECT; $P{Name} are this dataset\'s parameters)' : '(aggregation; $P{Name} are this dataset\'s parameters)'}</small>
            <textarea className="code" rows={8} spellCheck={false} value={dataset.querySource} onChange={(e) => patch({ querySource: e.target.value })}
              placeholder={isSql ? 'SELECT item, qty, price\nFROM order_lines\nWHERE order_id = $P{OrderId}' : 'db.getCollection("OrderLines").aggregate([\n  {"$match": {"OrderId": $P{OrderId}}},\n  {"$project": {"Item": 1, "Qty": 1}}\n])'} />
          </label>
          {adapter?.builtIn && <ModelQueryHelp sql={dataset.querySource} onSql={(text) => patch({ querySource: text, queryLanguage: 'sql' })} />}
          <div className="row">
            <button className="btn primary" disabled={busy || !dataset.querySource.trim() || (isSql && !adapterId)} onClick={readFields}>Read fields</button>
            {adapter && <span className="muted">{adapter.name}</span>}
          </div>
          <label className="block">Fields <small>(comma separated)</small>
            <input value={dataset.fields.join(', ')} onChange={(e) => patch({ fields: e.target.value.split(',').map((s) => s.trim()).filter(Boolean) })} />
          </label>
          {sources && <JoinEditor dataset={dataset} state={state} patch={patch} users={users(dataset.name)} adapters={adapters} />}
          <div className="prop-section">Parameters <small>— {dataset.join ? 'each takes the report parameter of the same name' : 'the Table / Crosstab passes a value for each (Dataset tab of the component)'}</small></div>
          <table className="grid">
            <thead><tr><th>Name</th><th>Type</th><th /></tr></thead>
            <tbody>
              {dataset.parameters.map((p, i) => (
                // eslint-disable-next-line react/no-array-index-key -- the position is the identity
                <tr key={i}>
                  <td><input value={p.name} onChange={(e) => setParam(i, { name: e.target.value.replace(/[^A-Za-z0-9_]/g, '') })} /></td>
                  <td><select value={p.type} onChange={(e) => setParam(i, { type: e.target.value })}>{PARAM_TYPES.map((t) => <option key={t}>{t}</option>)}</select></td>
                  <td><button className="icon" title="Remove" onClick={() => patch({ parameters: dataset.parameters.filter((_, j) => j !== i) })}>✕</button></td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="row">
            <button className="btn sm" onClick={() => patch({ parameters: [...dataset.parameters, { name: nextName('Param', dataset.parameters.map((p) => p.name)), type: 'string' }] })}>＋ Parameter</button>
            <span className="grow" />
            <button className="btn sm danger-text" onClick={remove}>{sources ? 'Remove data source' : 'Delete dataset'}</button>
          </div>
          {!dataset.join && <p className="hint">A sub-dataset: the query runs once for each different set of parameter values (e.g. once per customer when the Table is in the Detail band). A parameter without a value from the component takes the report parameter of the same name.</p>}
        </section>
      ) : (
        <section className="datasets-form empty-state">
          <h4>{sources ? 'More data sources' : 'Datasets'}</h4>
          {sources && <p className="muted">Read from more databases in the same report: each data source has its own data adapter and query, and is read live when the report runs. Join it into the report's records on a key (customer names from the CRM next to orders from the shop database), or give it to a Table, Crosstab or Chart.</p>}
          <p className="muted" hidden={sources}>A dataset is a second query in the same report. Use it for a Table or Crosstab that shows other data than the main report, e.g. order lines next to the orders, or a summary from another collection or table.</p>
          <button className="btn primary" onClick={add}>{sources ? '＋ Add a data source' : '＋ Create the first dataset'}</button>
        </section>
      )}
    </div>
  );
}
