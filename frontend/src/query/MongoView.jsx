// A MongoDB collection in the Query workspace: Documents (find with filter / projection / sort, page by page),
// Aggregate (a pipeline built stage by stage: a tab per stage, with what goes into it and what comes out of it when
// Run is pressed) and Fields (what a sample of documents contains). Keys: Ctrl+Enter runs (Find, a stage's output,
// the whole pipeline), Ctrl+Shift+Enter a stage's input, Ctrl+Alt+Enter the whole pipeline from any stage.
// Read-only, except one cell of a document changed in the grid by someone with the Edit data right (asks the server,
// which changes it only if nobody changed it since it was read).
import { useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api.js';
import Grid, { copy, shellJson } from './Grid.jsx';
import UseQuery from './UseQuery.jsx';
import { CreateViewButton } from './CreateView.jsx';
import { SaveQueryButton } from '../shared/SavedQueries.jsx';
import { useMe } from '../shared/session.js';
import QueryHelper from './QueryHelper.jsx';
import AggHelper from './AggHelper.jsx';
import CodeArea from '../CodeArea.jsx';
import { readPipeline } from './pipelineText.js';
import { FIELD_MIME, addToText, buildMongo, emptyHelper, fieldTypes, newFilter, readDrag } from './queryHelper.js';

export const STAGES = {
  $match: '{\n  Field: "value"\n}',
  $project: '{\n  _id: 0,\n  Field: 1\n}',
  $group: '{\n  _id: "$Field",\n  count: { $sum: 1 }\n}',
  $sort: '{\n  Field: -1\n}',
  $limit: '10',
  $skip: '0',
  $unwind: '"$ArrayField"',
  $lookup: '{\n  from: "otherCollection",\n  localField: "Field",\n  foreignField: "_id",\n  as: "joined"\n}',
  $addFields: '{\n  newField: { $concat: ["$A", " ", "$B"] }\n}',
  $set: '{\n  Field: "value"\n}',
  $unset: '"Field"',
  $count: '"total"',
  $sortByCount: '"$Field"',
  $replaceRoot: '{\n  newRoot: "$Field"\n}',
  $bucket: '{\n  groupBy: "$Amount",\n  boundaries: [0, 100, 1000],\n  default: "other"\n}',
  $facet: '{\n  byBranch: [{ $sortByCount: "$Branch" }]\n}',
  $sample: '{ size: 20 }',
};
/** The type names of the Fields sample → the types of the query helper. */
const FIELD_TYPE = { array: 'arr', object: 'obj', string: 'str', str: 'str', int: 'num', long: 'num', double: 'num', decimal: 'num', number: 'num', bool: 'bool', boolean: 'bool', date: 'date', objectId: 'oid', ObjectId: 'oid' };
let nextId = 1;
export const newStage = (op = '$match', body) => ({ id: `s${Date.now().toString(36)}${nextId++}`, op, body: body ?? STAGES[op] ?? '{}', on: true });
/** The operators to choose from, with the stage's own one when it was typed in the Code tab. */
const opsWith = (op) => (op in STAGES ? Object.keys(STAGES) : [op, ...Object.keys(STAGES)]);
const stageText = (s) => `{ ${s.op}: ${s.body.trim() || '{}'} }`;

/** Props for a text box that takes a dragged field or value. */
function useDrop(onDropField) {
  const [over, setOver] = useState(false);
  return [over, {
    onDragOver: (e) => { if (e.dataTransfer.types.includes(FIELD_MIME)) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; setOver(true); } },
    onDragLeave: () => setOver(false),
    onDrop: (e) => { const what = readDrag(e); setOver(false); if (what) { e.preventDefault(); onDropField(what); } },
  }];
}

function Field({ label, value, onChange, placeholder, onEnter, kind }) {
  const [over, drop] = useDrop((what) => onChange(addToText(value, what, kind)));
  return (
    <label className={`qm-field ${over ? 'over' : ''}`} {...drop}>
      <span>{label}</span>
      <input className="mono" value={value} placeholder={placeholder} spellCheck={false}
        onChange={(e) => onChange(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') onEnter(); }} />
    </label>
  );
}

/** A find (filter, projection, sort, limit) as pipeline stages, so it saves and opens like any other MongoDB query. */
export function findAsStages(q) {
  const stages = [];
  if (q.filter?.trim()) stages.push({ op: '$match', body: q.filter.trim(), on: true });
  if (q.sort?.trim()) stages.push({ op: '$sort', body: q.sort.trim(), on: true });
  if (q.projection?.trim()) stages.push({ op: '$project', body: q.projection.trim(), on: true });
  if (q.limit) stages.push({ op: '$limit', body: String(q.limit), on: true });
  return stages.length ? stages : [{ op: '$match', body: '{}', on: true }];
}

function Documents({ tab, onChange, notify }) {
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const q = tab.find || { filter: '', projection: '', sort: '', limit: 50 };
  const set = (patch) => onChange({ find: { ...q, ...patch } });
  const run = async (skip = 0, query = q) => {
    setBusy(true); setError('');
    try {
      setResult(await api.mongoFind({ connectionId: tab.connectionId, collection: tab.collection, ...query, skip }));
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  useEffect(() => { run(0); }, [tab.connectionId, tab.collection]); // eslint-disable-line react-hooks/exhaustive-deps
  useRunKeys((e) => { e.preventDefault(); run(0); });
  const me = useMe();
  const mayEdit = Boolean(me && (me.superAdmin || (me.rights || []).some((r) => r === 'edit' || r === 'admin')));
  const edit = async ({ index, doc, field, old, hadField, text, kind }) => {
    const done = await api.mongoSet({ connectionId: tab.connectionId, collection: tab.collection, id: doc._id, field, old: hadField ? old : null, hadField, value: text, kind });
    setResult((r) => ({ ...r, documents: r.documents.map((d, i) => (i === index ? { ...d, [field]: done.value } : d)) }));
    notify(done.changed ? `Changed ${field}` : `${field} already had that value`);
  };
  const skip = result?.skip || 0;
  const shown = result?.documents?.length || 0;
  const helper = tab.helper || emptyHelper();
  const helperOpen = tab.helperOpen ?? true;
  // the types seen so far: a filter that finds nothing must not forget them
  const [types, setTypes] = useState({});
  useEffect(() => { if (result?.documents?.length) setTypes((old) => ({ ...old, ...fieldTypes(result.documents) })); }, [result]);
  useEffect(() => { setTypes({}); }, [tab.connectionId, tab.collection]);
  const built = buildMongo(helper, types);
  const columns = Object.keys(types);
  const addFilter = (what) => onChange({ helperOpen: true, helper: { ...helper, filters: [...helper.filters, newFilter(what)] } });
  const apply = () => { const next = { ...q, ...built }; onChange({ find: next }); run(0, next); };
  const grid = <Grid documents={result?.documents || []} busy={busy} name={tab.collection} empty="No documents match" onFilter={addFilter} notify={notify} onEdit={mayEdit ? edit : undefined}
    foot={result ? {
      total: result.total ?? null, skip, ms: result.ms, word: 'documents', busy,
      page: Math.floor(skip / result.limit) + 1, pages: result.total != null ? Math.max(1, Math.ceil(result.total / result.limit)) : 0,
      onFirst: skip > 0 ? () => run(0) : null, onPrev: skip > 0 ? () => run(Math.max(0, skip - result.limit)) : null,
      onNext: shown >= result.limit && (result.total == null || skip + shown < result.total) ? () => run(skip + result.limit) : null,
    } : undefined}
    extra={!helperOpen && <HelperButton onOpen={() => onChange({ helperOpen: true })} onDropField={addFilter} />} />;
  return (
    <div className="qm-docs">
      <div className="qm-find">
        <Field kind="filter" label="Filter" value={q.filter} onChange={(v) => set({ filter: v })} placeholder='{ Branch: "KHI", Amount: { $gt: 100 } }' onEnter={() => run(0)} />
        <Field kind="projection" label="Projection" value={q.projection} onChange={(v) => set({ projection: v })} placeholder="{ Name: 1, Amount: 1 }" onEnter={() => run(0)} />
        <Field kind="sort" label="Sort" value={q.sort} onChange={(v) => set({ sort: v })} placeholder="{ Amount: -1 }" onEnter={() => run(0)} />
        <label className="qm-field small"><span>Limit</span>
          <select value={q.limit} onChange={(e) => set({ limit: Number(e.target.value) })}>{[20, 50, 100, 500].map((n) => <option key={n}>{n}</option>)}</select>
        </label>
        <button type="button" className="btn primary qm-go" disabled={busy} onClick={() => run(0)} title="Find (Ctrl+Enter)">{busy ? 'Finding…' : '▶ Find'}</button>
        <span className="qm-save">
          <SaveQueryButton saved={tab.saved} notify={notify} onSaved={(item) => onChange({ saved: item, title: item.name })}
            query={() => {
              const stages = findAsStages(q);
              const text = `db.getCollection("${tab.collection}").aggregate([\n${stages.map((s) => `  { ${s.op}: ${s.body} }`).join(',\n')}\n])`;
              return { kind: 'mongo', connectionId: tab.connectionId, collection: tab.collection, text, stages };
            }} />
        </span>
      </div>
      {error && <div className="q-error" role="alert">{error}</div>}
      {result?.cut && <div className="qm-pager"><span className="qa-stale" title={result.cut}>size limit: {result.cut}</span></div>}
      <div className={`q-work ${helperOpen ? 'with-helper' : ''}`}>
        {grid}
        {helperOpen && (
          <QueryHelper kind="mongo" helper={helper} columns={columns} types={types} onChange={(h) => onChange({ helper: h })}
            preview={[built.filter && `filter: ${built.filter}`, built.projection && `projection: ${built.projection}`, built.sort && `sort: ${built.sort}`].filter(Boolean).join('\n')}
            onApply={apply} onClear={() => { onChange({ helper: emptyHelper() }); }} onClose={() => onChange({ helperOpen: false })} />
        )}
      </div>
    </div>
  );
}

/** When the helper is closed: a button that opens it, and takes a dropped column straight into the filter. */
export function HelperButton({ onOpen, onDropField }) {
  const [over, setOver] = useState(false);
  return (
    <button type="button" className={`btn sm qh-open ${over ? 'over' : ''}`} onClick={onOpen} title="Open the query helper (or drop a column here)"
      onDragOver={(e) => { if (e.dataTransfer.types.includes(FIELD_MIME)) { e.preventDefault(); setOver(true); } }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const what = readDrag(e); if (what) onDropField(what); }}>🧩 Helper</button>
  );
}

/** A dropped field in a stage: a condition, a projection or a sort; in any other stage its "$name" at the cursor. */
function StageText({ stage, onChange, onFocus, big }) {
  const [over, drop] = useDrop((what) => {
    if (stage.op === '$match') onChange(addToText(stage.body, what, 'filter'));
    else if (['$project', '$sort'].includes(stage.op)) onChange(addToText(stage.body, what, 'sort'));
    else onChange(`${stage.body.trim()}${stage.body.trim() ? ' ' : ''}"$${what.field}"`);
  });
  return (
    <textarea className={`mono ${over ? 'over' : ''}`} spellCheck={false} rows={big ? Math.min(20, Math.max(5, stage.body.split('\n').length + 2)) : Math.min(10, Math.max(2, stage.body.split('\n').length))} value={stage.body}
      onFocus={onFocus} onChange={(e) => onChange(e.target.value)} {...drop} />
  );
}

/** Keys that work anywhere on the page while this view is open (the newest handlers, read through a ref). */
function useRunKeys(handler) {
  const latest = useRef(handler);
  latest.current = handler;
  useEffect(() => {
    const key = (e) => {
      if (e.key !== 'Enter' || !(e.ctrlKey || e.metaKey) || e.defaultPrevented) return;
      if (document.querySelector('[role="dialog"]')) return;     // a dialog on top has its own keys
      latest.current(e);
    };
    document.addEventListener('keydown', key);
    return () => document.removeEventListener('keydown', key);
  }, []);
}

/** One side of "Stage data": what goes into the stage, or what comes out of it. Filled only when Run is pressed. */
function StagePane({ side, title, keys, state, stale, onRun, folded, onFold, name, notify }) {
  return (
    <section className={`qa-pane ${side} ${folded ? 'folded' : ''}`} aria-label={title}>
      <header>
        {side === 'out' && <button type="button" className="icon-btn" title={folded ? 'Show Stage output' : 'Make Stage input wider'} onClick={onFold}>{folded ? '‹' : '›'}</button>}
        <b>{title}</b>
        {!folded && (
          <>
            <button type="button" className="btn sm primary qa-run" disabled={state?.busy} onClick={onRun} title={`Run (${keys})`}>▶ Run</button>
            <kbd className="qa-keys">{keys}</kbd>
            {state?.data && <span className="muted small">{state.data.documents.length}{state.data.more ? '+' : ''} documents · {state.data.ms} ms</span>}
            {state?.data?.cut && <span className="qa-stale" title={state.data.cut}>size limit</span>}
            {stale && <span className="qa-stale" title="The pipeline was changed after this ran">changed · run again</span>}
          </>
        )}
        <span className="grow" />
        {side === 'in' && <button type="button" className="icon-btn" title={folded ? 'Show Stage input' : 'Make Stage output wider'} onClick={onFold}>{folded ? '›' : '‹'}</button>}
      </header>
      {!folded && (
        state?.error ? <div className="q-error" role="alert">{state.error}</div>
          : state?.data || state?.busy ? <Grid documents={state?.data?.documents || []} busy={state?.busy} name={name} notify={notify} foot={state?.data ? { word: 'documents', ms: state.data.ms, more: state.data.more } : undefined}
            empty={side === 'in' ? 'Nothing goes into this stage' : 'Nothing comes out of this stage'} />
            : <div className="qa-hint"><i aria-hidden="true">i</i><p>To see the {side === 'in' ? 'input of' : 'output of'} this stage, press <b>▶ Run</b> above (<kbd>{keys}</kbd>).</p></div>
      )}
    </section>
  );
}

/** The Code tab: the pipeline as Mongo Shell text. It is typed or pasted here, and the stages follow as soon as it reads well. */
function PipelineCode({ code, collection, stages, notify, busy, onStages, onRun }) {
  const [text, setText] = useState(code);
  const [problem, setProblem] = useState('');
  const line = Number(/^Line (\d+):/.exec(problem)?.[1]) || undefined;
  const on = stages.filter((s) => s.on);
  const off = stages.length - on.length;
  const type = (next) => {
    setText(next);
    try {
      const read = readPipeline(next);
      // a stage that kept its place and operator stays the same stage; those switched off are not in the text, and stay
      const all = read.stages.map((s, i) => (on[i]?.op === s.op ? { ...on[i], body: s.body } : newStage(s.op, s.body)));
      stages.forEach((s, i) => { if (!s.on) all.splice(Math.min(i, all.length), 0, s); });
      onStages(all.length ? all : [newStage('$match', '{}')]);
      setProblem(read.collection && read.collection !== collection ? `The text names the collection “${read.collection}”, but this tab reads “${collection}”: it runs on ${collection}.` : '');
    } catch (error) { setProblem(error.message); }
  };
  const paste = async () => {
    try { type(await navigator.clipboard.readText()); } catch { notify('The browser did not allow reading the clipboard: click in the box and press Ctrl+V'); }
  };
  return (
    <div className="qm-code qa-code">
      <CodeArea language="mongo" rows={14} value={text} onChange={(e) => type(e.target.value)} markLine={line} placeholder={'[\n  { $match: { } }\n]'} />
      <div className="qm-code-actions">
        <span className={`qa-code-state ${problem ? 'bad' : ''}`} role="status">{problem || `✓ ${on.length} stage${on.length === 1 ? '' : 's'}${off ? ` · ${off} switched off, not shown here` : ''}`}</span>
        <span className="grow" />
        <button type="button" className="btn sm" onClick={paste} title="Replace the text with what you copied">Paste</button>
        <button type="button" className="btn sm" disabled={line !== undefined} onClick={() => setText(code)} title="Write the stages again, neatly">Tidy up</button>
        <button type="button" className="btn sm" onClick={() => copy(text, notify, 'the code')}>⧉ Copy</button>
        <button type="button" className="btn sm primary" disabled={busy || line !== undefined} onClick={onRun} title="Run the whole pipeline (Ctrl+Enter)">▶ Run</button>
      </div>
    </div>
  );
}

function Aggregate({ tab, onChange, notify }) {
  const [first] = useState(() => [newStage('$match', '{}')]);   // the same empty stage until something is typed
  const stages = tab.stages?.length ? tab.stages : first;
  const view = tab.aggView === 'code' || tab.aggView === 'pipeline' ? tab.aggView : Math.min(Number(tab.aggView ?? 0) || 0, stages.length - 1);
  const show = (next) => onChange({ aggView: next });
  const [runs, setRuns] = useState({});                      // "<stage id>:in" / "<stage id>:out" / "all" → { busy, data, error, sig }
  const [fold, setFold] = useState(null);                    // 'in' or 'out': that side folded, the other one wide
  const limit = tab.aggLimit || 50;
  const setStages = (next) => onChange({ stages: next });
  const update = (id, patch) => setStages(stages.map((s) => (s.id === id ? { ...s, ...patch } : s)));
  const enabled = (n, from = stages) => from.slice(0, n + 1).filter((s) => s.on).map(stageText);   // n = -1: the collection as it is
  const sigOf = (n, from) => JSON.stringify([enabled(n, from), limit, tab.collection]);

  const run = async (key, n, from) => {
    const sig = sigOf(n, from);
    setRuns((all) => ({ ...all, [key]: { ...all[key], busy: true, error: '' } }));
    try {
      const data = await api.mongoAggregate({ connectionId: tab.connectionId, collection: tab.collection, stages: enabled(n, from), limit });
      setRuns((all) => ({ ...all, [key]: { busy: false, data, sig } }));
    } catch (e) { setRuns((all) => ({ ...all, [key]: { busy: false, error: e.message, sig } })); }
  };
  const runStage = (i, side) => run(`${stages[i].id}:${side}`, side === 'in' ? i - 1 : i);
  const runAll = () => run('all', stages.length - 1);

  useRunKeys((e) => {
    e.preventDefault();
    if (e.altKey || view === 'pipeline' || view === 'code') { if (view !== 'pipeline') show('pipeline'); runAll(); return; }
    if (e.shiftKey) { setFold(null); runStage(view, 'in'); } else { if (fold === 'out') setFold(null); runStage(view, 'out'); }
  });

  const add = (after) => {
    const next = [...stages.slice(0, after + 1), newStage('$match', '{}'), ...stages.slice(after + 1)];
    onChange({ stages: next, aggView: after + 1 });
  };
  const remove = (index) => {
    const next = stages.filter((_, i) => i !== index);
    onChange({ stages: next.length ? next : [newStage()], aggView: next.length ? Math.max(0, index - 1) : 0 });
  };
  const move = (index, by) => {
    const to = index + by;
    if (to < 0 || to >= stages.length) return;
    const next = [...stages]; [next[index], next[to]] = [next[to], next[index]];
    onChange({ stages: next, aggView: typeof view === 'number' ? to : view });
  };
  const code = `db.getCollection("${tab.collection}").aggregate([\n${stages.filter((s) => s.on).map((s) => `  ${stageText(s).replace(/\n/g, '\n  ')}`).join(',\n')}\n])`;
  const stage = typeof view === 'number' ? stages[view] : null;
  const all = runs.all;

  // ---- the helper: the fields of the collection (from a sample), or exactly those that reach a stage once they were read
  const helperOpen = tab.aggHelper ?? true;
  const [sample, setSample] = useState(null);                 // { path: { type: count } }, null while it is read
  useEffect(() => {
    if (!helperOpen) return undefined;
    let stop = false;
    setSample(null);
    api.mongoFields(tab.connectionId, tab.collection).then(
      (r) => { if (!stop) setSample(Object.fromEntries(r.fields.map((f) => [f.path, Object.fromEntries(Object.entries(f.types).map(([t, n]) => [FIELD_TYPE[t] || t, n]))]))); },
      () => { if (!stop) setSample({}); });
    return () => { stop = true; };
  }, [helperOpen, tab.connectionId, tab.collection]);
  const reach = stage && view > 0 ? (runs[`${stage.id}:in`]?.data || runs[`${stages[view - 1].id}:out`]?.data)?.documents : null;
  const helperTypes = useMemo(() => (reach?.length ? fieldTypes(reach) : sample || {}), [reach, sample]);
  const addStages = (list) => {
    const fresh = list.map(({ op, body }) => newStage(op, body));
    const empty = stages.length === 1 && stages[0].op === '$match' && /^\{\s*\}$/.test(stages[0].body.trim());
    const next = empty ? fresh : [...stages, ...fresh];
    onChange({ stages: next, aggView: 'pipeline' });
    run('all', next.length - 1, next);
  };
  const helper = helperOpen && view !== 'code' ? (
    <AggHelper stage={stage} types={helperTypes} loading={sample === null} connectionId={tab.connectionId} onBody={(body) => { update(stage.id, { body }); notify(`${stage.op} is written`); }}
      onAdd={addStages} onClose={() => onChange({ aggHelper: false })} onReadInput={stage && view > 0 ? () => runStage(view, 'in') : undefined} />
  ) : null;

  return (
    <div className="qa">
      <div className="qa-bar">
        <div className="qa-tabs" role="tablist" aria-label="Pipeline and its stages">
          <button type="button" role="tab" aria-selected={view === 'pipeline'} className={view === 'pipeline' ? 'on' : ''} onClick={() => show('pipeline')}>⇶ Pipeline</button>
          {stages.map((s, i) => (
            <button key={s.id} type="button" role="tab" aria-selected={view === i} className={`${view === i ? 'on' : ''} ${s.on ? '' : 'off'}`} onClick={() => show(i)}
              title={s.on ? `Stage ${i + 1}` : `Stage ${i + 1} (left out of the pipeline)`}><span className="qa-n">{i + 1}</span>{s.op}</button>
          ))}
          <button type="button" className="qa-plus" title="Add a stage at the end" onClick={() => add(stages.length - 1)}>＋</button>
          <button type="button" role="tab" aria-selected={view === 'code'} className={view === 'code' ? 'on' : ''} onClick={() => show('code')}>{'</>'} Code</button>
        </div>
        <span className="grow" />
        <div className="qm-stages-actions">
          {view !== 'code' && <button type="button" className={`btn sm ${helperOpen ? 'on' : ''}`} aria-pressed={helperOpen} onClick={() => onChange({ aggHelper: !helperOpen })}>🧩 Helper</button>}
          <SaveQueryButton saved={tab.saved} notify={notify} onSaved={(item) => onChange({ saved: item, title: item.name })}
            query={() => ({ kind: 'mongo', connectionId: tab.connectionId, collection: tab.collection, text: code, stages: stages.map(({ op, body, on }) => ({ op, body, on })) })} />
          <CreateViewButton kind="mongo" connectionId={tab.connectionId} collection={tab.collection} notify={notify}
            stages={stages.filter((s) => s.on).map((s) => stageText(s))} disabled={!stages.some((s) => s.on)} />
          <UseQuery query={() => ({ connectionId: tab.connectionId, collection: tab.collection, queryLanguage: 'mongosh', querySource: code })} />
        </div>
      </div>

      {view === 'code' && (
        <PipelineCode code={code} collection={tab.collection} stages={stages} notify={notify} busy={all?.busy}
          onStages={setStages} onRun={() => { show('pipeline'); runAll(); }} />
      )}

      {view === 'pipeline' && (
        <div className={`qm-agg ${helper ? 'with-helper' : ''}`}>
          {helper}
          <div className="qm-stages">
            <div className="qm-stages-head">
              <b>Pipeline</b>
              <span className="qm-count">{stages.filter((s) => s.on).length} of {stages.length} on</span>
            </div>
            <ol className="qm-stage-list">
              {stages.map((s, i) => (
                <li key={s.id} className={`qm-stage ${s.on ? '' : 'off'}`} style={{ '--i': i }}>
                  <div className="qm-stage-head">
                    <span className="qm-stage-n">{i + 1}</span>
                    <select value={s.op} onChange={(e) => update(s.id, { op: e.target.value, body: STAGES[e.target.value] ?? s.body })}>
                      {opsWith(s.op).map((op) => <option key={op}>{op}</option>)}
                    </select>
                    <span className="grow" />
                    <label className="qm-switch" title="Use this stage"><input type="checkbox" checked={s.on} onChange={(e) => update(s.id, { on: e.target.checked })} /><i /></label>
                    <button type="button" className="icon-btn" title="Open this stage: its input and its output" onClick={() => show(i)}>⤢</button>
                  </div>
                  <StageText stage={s} onChange={(body) => update(s.id, { body })} />
                  <button type="button" className="qm-add" title="Add a stage after this one" onClick={() => add(i)}>＋ stage</button>
                </li>
              ))}
            </ol>
          </div>
          <div className="qm-out">
            <div className="qm-out-head">
              <div>
                <b>Output of the pipeline</b>
                <span className="muted"> {all?.data ? `${all.data.documents.length}${all.data.more ? '+' : ''} documents · ${all.data.ms} ms` : ''}</span>
                {all?.data && all.sig !== sigOf(stages.length - 1) && <span className="qa-stale">changed · run again</span>}
              </div>
              <span className="grow" />
              <select value={limit} onChange={(e) => onChange({ aggLimit: Number(e.target.value) })} aria-label="How many documents">
                {[20, 50, 100, 500].map((n) => <option key={n} value={n}>{n} docs</option>)}
              </select>
              <button type="button" className="btn primary" disabled={all?.busy} onClick={runAll} title="Run the whole pipeline (Ctrl+Enter)">▶ Run all</button>
            </div>
            {all?.error && <div className="q-error" role="alert">{all.error}</div>}
            {all?.data || all?.busy ? <Grid documents={all?.data?.documents || []} busy={all?.busy} name={`${tab.collection}-aggregate`} notify={notify} foot={all?.data ? { word: 'documents', ms: all.data.ms, more: all.data.more } : undefined} empty="Nothing comes out of the pipeline" />
              : <div className="qa-hint"><i aria-hidden="true">i</i><p>Press <b>▶ Run all</b> (<kbd>Ctrl+Enter</kbd>) to see what the pipeline gives. Open a stage (⤢) to see what goes into it and what comes out.</p></div>}
          </div>
        </div>
      )}

      {stage && (
        <div className="qa-stage">
          <div className="qa-stage-head">
            <b>Stage {view + 1}</b>
            <label className="qa-op">Operator
              <select value={stage.op} onChange={(e) => update(stage.id, { op: e.target.value, body: STAGES[e.target.value] ?? stage.body })}>
                {opsWith(stage.op).map((op) => <option key={op}>{op}</option>)}
              </select>
            </label>
            <span className="grow" />
            <label className="qa-include"><input type="checkbox" checked={stage.on} onChange={(e) => update(stage.id, { on: e.target.checked })} /> Include in the pipeline</label>
            <button type="button" className="icon-btn" title="Move this stage earlier" disabled={view === 0} onClick={() => move(view, -1)}>↑</button>
            <button type="button" className="icon-btn" title="Move this stage later" disabled={view === stages.length - 1} onClick={() => move(view, 1)}>↓</button>
            <button type="button" className="btn sm" title="Add a stage after this one" onClick={() => add(view)}>＋ Stage after</button>
            <button type="button" className="icon-btn danger" title="Remove this stage" onClick={() => remove(view)}>✕</button>
          </div>
          <div className={`qa-editor ${helper ? 'with-helper' : ''}`}><StageText stage={stage} big onChange={(body) => update(stage.id, { body })} />{helper}</div>
          <div className="qa-data-head">
            <b>Stage data</b>
            <span className="muted small">Input: what the stages before this one give{view === 0 ? ' (here: the collection itself)' : ''}. Output: after this stage.</span>
            <span className="grow" />
            <select value={limit} onChange={(e) => onChange({ aggLimit: Number(e.target.value) })} aria-label="How many documents">
              {[20, 50, 100, 500].map((n) => <option key={n} value={n}>{n} docs</option>)}
            </select>
          </div>
          <div className={`qa-data ${fold ? `fold-${fold}` : ''}`}>
            {['in', 'out'].map((side) => {
              const key = `${stage.id}:${side}`;
              const state = runs[key];
              return (
                <StagePane key={side} side={side} title={side === 'in' ? 'Stage input' : 'Stage output'} keys={side === 'in' ? 'Ctrl+Shift+Enter' : 'Ctrl+Enter'}
                  state={state} stale={Boolean(state?.data && state.sig !== sigOf(side === 'in' ? view - 1 : view))}
                  folded={fold === side} onFold={() => setFold(fold === side ? null : side)}
                  onRun={() => runStage(view, side)} name={`${tab.collection}-stage${view + 1}-${side === 'in' ? 'input' : 'output'}`} notify={notify} />
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}

function Fields({ tab, onUse }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    setData(null); setError('');
    api.mongoFields(tab.connectionId, tab.collection).then(setData, (e) => setError(e.message));
  }, [tab.connectionId, tab.collection]);
  if (error) return <div className="q-error">{error}</div>;
  if (!data) return <div className="q-loading"><span className="q-spin" /> Reading a sample…</div>;
  return (
    <div className="qm-fields">
      <p className="muted">From a random sample of {data.sampled} documents. Click a field to filter by it.</p>
      <table>
        <thead><tr><th>Field</th><th>Types</th><th>In</th><th>Example</th></tr></thead>
        <tbody>
          {data.fields.map((f) => (
            <tr key={f.path} onClick={() => onUse(f)}>
              <td className="mono" style={{ paddingLeft: 10 + f.path.split('.').length * 10 - 10 }}>{f.path.split('.').pop()}<small>{f.path.includes('.') ? ` ${f.path}` : ''}</small></td>
              <td>{Object.entries(f.types).map(([t, n]) => <span key={t} className={`q-type t-${t}`}>{t}{Object.keys(f.types).length > 1 ? ` ${Math.round((n / f.count) * 100)}%` : ''}</span>)}</td>
              <td><span className="q-share"><i style={{ width: `${Math.round(f.share * 100)}%` }} /></span>{Math.round(f.share * 100)}%</td>
              <td className="mono muted">{f.example === null || f.example === undefined ? '' : shellJson(f.example).slice(0, 60)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function MongoView({ tab, onChange, notify }) {
  const mode = tab.mode || 'docs';
  const modes = [['docs', 'Documents', '▤'], ['aggregate', 'Aggregate', '⇶'], ['fields', 'Fields', '⌗']];
  return (
    <div className="qm">
      <div className="q-modes" role="tablist">
        {modes.map(([key, label, icon]) => (
          <button key={key} type="button" role="tab" aria-selected={mode === key} className={mode === key ? 'on' : ''} onClick={() => onChange({ mode: key })}><span aria-hidden="true">{icon}</span>{label}</button>
        ))}
      </div>
      <div className="q-mode-body" key={mode}>
        {mode === 'docs' && <Documents tab={tab} onChange={onChange} notify={notify} />}
        {mode === 'aggregate' && <Aggregate tab={tab} onChange={onChange} notify={notify} />}
        {mode === 'fields' && <Fields tab={tab} onUse={(f) => { const helper = tab.helper || emptyHelper(); onChange({ mode: 'docs', helperOpen: true, helper: { ...helper, filters: [...helper.filters, newFilter({ field: f.path, type: FIELD_TYPE[Object.keys(f.types)[0]] && Object.keys(f.types).length === 1 ? FIELD_TYPE[Object.keys(f.types)[0]] : '' })] } }); }} />}
      </div>
    </div>
  );
}
