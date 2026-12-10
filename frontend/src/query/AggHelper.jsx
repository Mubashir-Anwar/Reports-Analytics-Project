// The aggregation helper beside a pipeline. With a stage open: what that stage does, and a small form that writes it.
// On the Pipeline tab: "What do you want to find out?", ready questions that add the stages they need.
import { useEffect, useMemo, useState } from 'react';
import { api } from '../api.js';
import { ABOUT, FORMULAS, RECIPES, SUMS, buildStage } from './aggBuild.js';
import { NO_VALUE, OPS, newFilter, onlyType } from './queryHelper.js';

let lists = 0;
/** A box to type or pick a field; the fields that suit `kind` come first. */
function Pick({ value, onChange, types, kind, placeholder = 'field', label }) {
  const [id] = useState(() => `agf${lists++}`);
  const names = Object.keys(types);
  const fits = (f) => !kind || kind === 'field' || (kind === 'date' ? types[f].date || (types[f].str && /date|time|created|updated|on$/i.test(f)) : types[f][kind]);
  const sorted = [...names.filter(fits), ...(kind && kind !== 'arr' ? names.filter((f) => !fits(f)) : [])];
  return (
    <>
      <input list={id} value={value || ''} placeholder={placeholder} aria-label={label || placeholder} spellCheck={false} onChange={(e) => onChange(e.target.value)} />
      <datalist id={id}>{sorted.map((f) => <option key={f} value={f}>{onlyType(types[f]) || ''}</option>)}</datalist>
    </>
  );
}

const Row = ({ label, children }) => <div className="ah-row"><span>{label}</span>{children}</div>;
const X = ({ onClick, label = 'Remove' }) => <button type="button" className="icon-btn" aria-label={label} title={label} onClick={onClick}>✕</button>;

/** The form of one operator, or null when it has none. v = what is filled in, set(patch) changes it. */
function stageForm({ op, v, set, types, collections }) {
  const rows = (name, first) => {
    const all = v[name]?.length ? v[name] : [first()];
    return {
      all, add: () => set({ [name]: [...all, first()] }), drop: (i) => set({ [name]: all.filter((_, n) => n !== i) }),
      edit: (i, patch) => set({ [name]: all.map((r, n) => (n === i ? { ...r, ...patch } : r)) }),
    };
  };
  if (op === '$match') {
    const { all, edit, add, drop } = rows('filters', () => newFilter(''));
    return (
      <>
        {all.map((f, i) => (
          // eslint-disable-next-line react/no-array-index-key -- the first row has no stored id yet
          <div key={i} className="ah-cond">
            <Pick value={f.field} types={types} onChange={(field) => edit(i, { field })} />
            <select value={f.op} aria-label="Condition" onChange={(e) => edit(i, { op: e.target.value })}>{OPS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
            {!NO_VALUE.has(f.op) && <input value={f.value} placeholder={f.op === 'in' ? 'A, B, C' : 'value'} aria-label="Value" onChange={(e) => edit(i, { value: e.target.value })} />}
            {all.length > 1 && <X onClick={() => drop(i)} label="Remove this condition" />}
          </div>
        ))}
        <div className="ah-more"><button type="button" className="btn sm" onClick={add}>＋ Condition</button>
          {all.length > 1 && <select value={v.match || 'and'} aria-label="Match" onChange={(e) => set({ match: e.target.value })}><option value="and">all of them</option><option value="or">any of them</option></select>}</div>
      </>
    );
  }
  if (op === '$group') {
    const by = rows('by', () => ({ field: '', part: '' }));
    const m = rows('measures', () => ({ fn: 'count', field: '', name: '' }));
    /* eslint-disable react/no-array-index-key */
    return (
      <>
        {by.all.map((g, i) => (
          <Row key={i} label={i ? 'and' : 'For each'}>
            <Pick value={g.field} types={types} onChange={(field) => by.edit(i, { field })} placeholder="field" />
            <select value={g.part} aria-label="Part of a date" title="For a date: by day, month or year" onChange={(e) => by.edit(i, { part: e.target.value })}><option value="">as it is</option><option value="day">by day</option><option value="month">by month</option><option value="year">by year</option></select>
            {by.all.length > 1 && <X onClick={() => by.drop(i)} />}
          </Row>
        ))}
        {m.all.map((x, i) => (
          <Row key={i} label={i ? 'and' : 'Show'}>
            <select value={x.fn} aria-label="What to work out" onChange={(e) => m.edit(i, { fn: e.target.value })}>{SUMS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>
            {x.fn !== 'count' && <Pick value={x.field} types={types} kind={['sum', 'avg'].includes(x.fn) ? 'num' : ''} onChange={(field) => m.edit(i, { field })} />}
            {m.all.length > 1 && <X onClick={() => m.drop(i)} />}
          </Row>
        ))}
        <div className="ah-more"><button type="button" className="btn sm" onClick={by.add}>＋ Group by</button><button type="button" className="btn sm" onClick={m.add}>＋ Number to show</button></div>
      </>
    );
  }
  if (op === '$project' || op === '$unset') {
    const on = v.fields || [];
    const flip = (f) => set({ fields: on.includes(f) ? on.filter((x) => x !== f) : [...on, f] });
    const find = (v.find || '').toLowerCase();
    const names = Object.keys(types).filter((f) => f !== '_id' && f.toLowerCase().includes(find));
    return (
      <>
        {Object.keys(types).length > 8 && <input type="search" value={v.find || ''} placeholder="Find a field" aria-label="Find a field" onChange={(e) => set({ find: e.target.value })} />}
        <div className="ah-fields">{names.slice(0, 120).map((f) => <button key={f} type="button" aria-pressed={on.includes(f)} className={on.includes(f) ? 'on' : ''} onClick={() => flip(f)}>{on.includes(f) ? '✓ ' : ''}{f}</button>)}{!names.length && <small className="muted">No fields</small>}</div>
        {op === '$project' && <label className="ah-check"><input type="checkbox" checked={Boolean(v.id)} onChange={(e) => set({ id: e.target.checked })} /> Show _id too</label>}
      </>
    );
  }
  if (op === '$sort') {
    const { all, edit, add, drop } = rows('sort', () => ({ field: '', dir: 'asc' }));
    return (
      <>
        {all.map((s, i) => (
          <Row key={i} label={i ? 'then' : 'By'}>
            <Pick value={s.field} types={types} onChange={(field) => edit(i, { field })} />
            <select value={s.dir} aria-label="Order" onChange={(e) => edit(i, { dir: e.target.value })}><option value="asc">small to large</option><option value="desc">large to small</option></select>
            {all.length > 1 && <X onClick={() => drop(i)} />}
          </Row>
        ))}
        <div className="ah-more"><button type="button" className="btn sm" onClick={add}>＋ Field</button></div>
      </>
    );
  }
  if (['$limit', '$skip', '$sample'].includes(op)) {
    return <Row label="How many"><input type="number" min="1" value={v.n ?? ''} placeholder="10" aria-label="How many" onChange={(e) => set({ n: e.target.value })} />{[10, 50, 100].map((n) => <button key={n} type="button" className="btn sm" onClick={() => set({ n })}>{n}</button>)}</Row>;
  }
  if (op === '$unwind') {
    return (
      <>
        <Row label="List"><Pick value={v.field} types={types} kind="arr" onChange={(field) => set({ field })} placeholder="a field that holds a list" /></Row>
        <label className="ah-check"><input type="checkbox" checked={Boolean(v.keep)} onChange={(e) => set({ keep: e.target.checked })} /> Keep documents with an empty list</label>
      </>
    );
  }
  if (op === '$lookup') {
    return (
      <>
        <Row label="From"><input list="ah-collections" value={v.from || ''} placeholder="other collection" aria-label="Other collection" onChange={(e) => set({ from: e.target.value })} /></Row>
        <Row label="Where its"><input value={v.foreign || ''} placeholder="field there, e.g. Code" aria-label="Field in the other collection" onChange={(e) => set({ foreign: e.target.value })} /></Row>
        <Row label="equals"><Pick value={v.local} types={types} onChange={(local) => set({ local })} placeholder="field here" /></Row>
        <Row label="Call it"><input value={v.as || ''} placeholder="name of the new list" aria-label="Name of the new list" onChange={(e) => set({ as: e.target.value })} /></Row>
        <datalist id="ah-collections">{collections.map((c) => <option key={c} value={c} />)}</datalist>
      </>
    );
  }
  if (op === '$count') return <Row label="Call it"><input value={v.name || ''} placeholder="total" aria-label="Name" onChange={(e) => set({ name: e.target.value })} /></Row>;
  if (op === '$sortByCount' || op === '$replaceRoot') return <Row label="Field"><Pick value={v.field} types={types} kind={op === '$replaceRoot' ? 'obj' : ''} onChange={(field) => set({ field })} /></Row>;
  if (op === '$addFields' || op === '$set') {
    const f = v.formula || 'multiply';
    return (
      <>
        <Row label="New field"><input value={v.name || ''} placeholder="name, e.g. total" aria-label="New field" onChange={(e) => set({ name: e.target.value })} /></Row>
        <Row label="is"><select value={f} aria-label="Formula" onChange={(e) => set({ formula: e.target.value })}>{FORMULAS.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select></Row>
        {f !== 'value' && <Row label="A"><Pick value={v.a} types={types} onChange={(a) => set({ a })} /></Row>}
        {['multiply', 'add', 'subtract', 'divide', 'concat'].includes(f) && <Row label="B"><Pick value={v.b} types={types} onChange={(b) => set({ b })} placeholder="field or number" /></Row>}
        {f === 'value' && <Row label="Value"><input value={v.b || ''} aria-label="Value" onChange={(e) => set({ b: e.target.value })} /></Row>}
      </>
    );
  }
  return null;
}

function Recipes({ types, collections, onAdd }) {
  const [id, setId] = useState('');
  const [v, setV] = useState({});
  const recipe = RECIPES.find((r) => r.id === id);
  const ok = recipe?.need.every(([key]) => String(v[key] || '').trim());
  return (
    <>
      <p className="ah-what"><b>What do you want to find out?</b> Choose one, then the field. The stages are written for you.</p>
      <div className="ah-recipes">
        {RECIPES.map((r) => <button key={r.id} type="button" aria-pressed={id === r.id} className={id === r.id ? 'on' : ''} title={r.text} onClick={() => { setId(id === r.id ? '' : r.id); setV({}); }}><i aria-hidden="true">{r.icon}</i><b>{r.name}</b></button>)}
      </div>
      {recipe && (
        <div className="ah-form">
          <p className="muted">{recipe.text}</p>
          {recipe.need.map(([key, label, kind]) => (
            <Row key={`${recipe.id}-${key}`} label={label}>
              {['collection', 'text', 'value'].includes(kind)
                ? <input list={kind === 'collection' ? 'ah-all' : undefined} value={v[key] || ''} aria-label={label} placeholder={label.toLowerCase()} onChange={(e) => setV({ ...v, [key]: e.target.value })} />
                : <Pick value={v[key]} types={types} kind={kind} label={label} onChange={(x) => setV({ ...v, [key]: x })} />}
            </Row>
          ))}
          <datalist id="ah-all">{collections.map((c) => <option key={c} value={c} />)}</datalist>
          <div className="ah-go"><button type="button" className="btn primary" disabled={!ok} onClick={() => { onAdd(recipe.stages(v, types).map(([op, body]) => ({ op, body }))); setId(''); setV({}); }}>Add and run ▶</button></div>
        </div>
      )}
    </>
  );
}

/** stage: the open stage ({ id, op, body }) or null on the Pipeline tab. types: the fields that enter it. */
export default function AggHelper({ stage, types, loading, connectionId, onBody, onAdd, onClose, onReadInput }) {
  const [forms, setForms] = useState({});
  const [collections, setCollections] = useState([]);
  useEffect(() => { api.mongoCollections(connectionId, { limit: 500 }).then((r) => setCollections(r.collections.map((c) => c.name)), () => setCollections([])); }, [connectionId]);
  const formKey = stage ? `${stage.id}:${stage.op}` : '';
  const v = forms[formKey] || {};
  const op = stage?.op;
  const text = useMemo(() => (op ? buildStage(op, v, types) : ''), [op, v, types]);
  const about = ABOUT[op];
  const form = stage ? stageForm({ op, v, set: (patch) => setForms((all) => ({ ...all, [formKey]: { ...all[formKey], ...patch } })), types, collections }) : null;
  return (
    <aside className="ah" aria-label="Aggregation helper">
      <header><b>🧩 {stage ? <>Help with <code>{op}</code></> : 'Aggregation helper'}</b><span className="grow" /><button type="button" className="icon-btn" title="Hide the helper" aria-label="Hide the helper" onClick={onClose}>✕</button></header>
      {loading && <p className="muted ah-load"><span className="q-spin" /> Reading the fields…</p>}
      {!stage ? <Recipes types={types} collections={collections} onAdd={onAdd} /> : (
        <>
          {about ? <p className="ah-what"><b>{about.what}</b> {about.tip}</p> : <p className="ah-what">Write this stage by hand.</p>}
          {form && (
            <div className="ah-form">
              {form}
              {text && <pre className="ah-text">{text}</pre>}
              <div className="ah-go"><button type="button" className="btn primary" disabled={!text} onClick={() => onBody(text)}>{text ? 'Put it in the stage' : 'Fill in the form'}</button></div>
            </div>
          )}
          {about && <details className="ah-like"><summary>Example</summary><pre>{about.like}</pre><button type="button" className="btn sm" onClick={() => onBody(about.like)}>Use the example</button></details>}
          {onReadInput && <button type="button" className="linkish ah-read" onClick={onReadInput}>↻ Read the fields that reach this stage</button>}
          <details className="ah-ask"><summary>Ready questions: let the helper write the stages</summary><Recipes types={types} collections={collections} onAdd={onAdd} /></details>
        </>
      )}
    </aside>
  );
}
