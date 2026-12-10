// Adding parameters the easy way: type in plain words what the user should enter ("Start date, Branch (KHI, LHR)"), look at
// what will be added, press Add. Or one tap: a name the query already uses, or a ready-made kind.
import { useState } from 'react';
import { parameterNamed, parametersFrom } from './parameterPrompt.js';

const KIND = { string: 'Text', date: 'Date', integer: 'Whole number', number: 'Number', boolean: 'Yes / No' };
const READY = [
  ['📅', 'Date range', 'Start date, End date'],
  ['Aa', 'Text', null],
  ['123', 'Number', 'Amount'],
  ['☰', 'List to pick from', 'Branch (KHI, LHR, ISB)'],
  ['✓✕', 'Yes / No', 'Active only (yes/no)'],
  ['🪪', 'CNIC', 'CNIC'],
];

export default function ParameterPrompt({ parameters, queryNames, onAdd, onBlank }) {
  const [text, setText] = useState('');
  const found = parametersFrom(text, parameters, queryNames);
  const have = new Set(parameters.map((p) => p.name));
  const missing = queryNames.filter((name) => !have.has(name));
  const add = () => { if (found.length) { onAdd(found); setText(''); } };
  return (
    <div className="pp">
      <label className="pp-ask">
        <b>What should the user enter?</b>
        <span className="pp-line">
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. Start date, End date, Branch (KHI, LHR), Amount optional"
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } }} />
          <button type="button" className="btn primary" disabled={!found.length} onClick={add}>＋ Add{found.length > 1 ? ` ${found.length}` : ''}</button>
        </span>
      </label>
      {text.trim() && (found.length ? (
        <ul className="pp-found" aria-label="Will be added">
          {found.map((p) => <li key={p.name}><b>{p.label}</b><span>{p.allowedValues ? p.allowedValues.join(' / ') : KIND[p.type]}{p.required ? '' : ' · optional'}{p.default !== undefined ? ` · ${String(p.default)}` : ''}</span></li>)}
        </ul>
      ) : <p className="muted pp-none">{parameters.length ? 'Already in the list. Type another one.' : 'Type a name, for example: Branch'}</p>)}
      {missing.length > 0 && (
        <div className="pp-row warn">
          <span>Your query uses</span>
          {missing.map((name) => <button key={name} type="button" className="pp-chip" onClick={() => onAdd([parameterNamed(name)])}>＋ {name}</button>)}
          {missing.length > 1 && <button type="button" className="pp-chip on" onClick={() => onAdd(missing.map(parameterNamed))}>Add all</button>}
        </div>
      )}
      <div className="pp-row">
        <span>One tap</span>
        {READY.map(([icon, name, words]) => (
          <button key={name} type="button" className="pp-chip" onClick={() => {
            if (!words) { onBlank(); return; }
            const list = parametersFrom(words, parameters, queryNames);
            if (list.length) onAdd(list); else onBlank();
          }}><i aria-hidden="true">{icon}</i>{name}</button>
        ))}
      </div>
    </div>
  );
}
