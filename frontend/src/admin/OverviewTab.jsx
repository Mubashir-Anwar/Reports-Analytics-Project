// /admin → Overview: the repository, users and data sources at a glance, and a production checklist.
import { useEffect, useMemo, useState } from 'react';
import { api } from '../api.js';
import { AREAS, DbLogo, adapterTypeLabel } from '../shared/adapters.jsx';
import CapacityCard from './CapacityCard.jsx';
import { TabIcon } from './AdminApp.jsx';

export default function OverviewTab({ who, notify, onOpen }) {
  const [data, setData] = useState(null);
  const [status, setStatus] = useState(null);
  const [keys, setKeys] = useState(null);
  useEffect(() => { api.apiKeys().then((r) => setKeys((r.keys || r.apiKeys || []).length)).catch(() => setKeys(null)); }, []);
  useEffect(() => {
    Promise.all([api.reports(), api.folders(), api.users(), api.connections()])
      .then(([reports, folders, users, connections]) => setData({ reports, folders, users, connections }))
      .catch((error) => notify(error.message, 'error'));
    api.systemStatus().then(setStatus).catch(() => setStatus(null));
  }, [notify]);

  const people = data?.users.users || [];
  const connections = data?.connections.connections || [];
  const todo = status ? status.checks.filter((c) => !c.ok) : [];
  const unconnected = connections.filter((c) => !c.configured).length;
  const numbers = [
    { icon: 'users', word: 'people', n: data && (data.users.total ?? people.length), note: data ? `${people.filter((u) => u.superAdmin).length} super admin${people.filter((u) => u.superAdmin).length === 1 ? '' : 's'}` : '', go: () => onOpen('users') },
    { icon: 'logs', word: 'published reports', n: data && data.reports.reports.length, note: data ? `in ${data.folders.folders.length} folders` : '', go: () => window.location.assign('/server') },
    { icon: 'sources', word: 'data sources', n: data && connections.length, note: unconnected ? `${unconnected} without a connection` : 'all connected', bad: unconnected > 0, go: () => onOpen('sources') },
    { icon: 'keys', word: 'API keys', n: keys, note: 'for other apps', go: () => onOpen('keys') },
  ];

  return (
    <>
      <section className={`ov-now ${todo.length ? 'todo' : ''}`}>
        {status ? <Ring done={status.checks.length - todo.length} total={status.checks.length} /> : <span className="ov-ring-wait" />}
        <div>
          <h2>{!status ? 'Checking…' : todo.length ? `${todo.length} thing${todo.length > 1 ? 's' : ''} to fix before going live` : 'Everything is ready'}</h2>
          <p>{status ? `Version ${status.version}, its own data in ${status.storage}` : ''}</p>
        </div>
        {todo.length > 0 && <a className="btn" href="#ov-check" onClick={(e) => { e.preventDefault(); document.querySelector('.ov-list')?.scrollIntoView({ behavior: 'smooth', block: 'start' }); }}>Show me</a>}
      </section>

      <div className="ov-numbers">
        {numbers.map((item) => (
          <button key={item.word} type="button" onClick={item.go}>
            <span className="ov-num-ico"><TabIcon id={item.icon} /></span>
            <span><b>{item.n ?? '–'}</b> {item.word}<small className={item.bad ? 'bad' : ''}>{item.note}</small></span>
          </button>
        ))}
      </div>

      <CapacityCard />

      <div className="ov-grid">
        <ChecklistCard status={status} notify={notify} />
        <SourcesCard connections={data?.connections.connections} drivers={status?.drivers} onOpen={onOpen} notify={notify} />
      </div>
    </>
  );
}


/** A ring that fills with the share of checks that are ready. */
function Ring({ done, total }) {
  const r = 30, c = 2 * Math.PI * r, share = total ? done / total : 0;
  const tone = share === 1 ? 'ok' : share >= 0.5 ? 'mid' : 'low';
  return (
    <svg className={`ov-ring ${tone}`} viewBox="0 0 76 76" width="76" height="76" role="img" aria-label={`${done} of ${total} ready`}>
      <circle cx="38" cy="38" r={r} className="track" />
      <circle cx="38" cy="38" r={r} className="fill" strokeDasharray={`${c * share} ${c}`} transform="rotate(-90 38 38)" />
      <text x="38" y="36" textAnchor="middle" className="big">{Math.round(share * 100)}%</text>
      <text x="38" y="50" textAnchor="middle" className="small">{done}/{total}</text>
    </svg>
  );
}

const GROUP_NAMES = { security: 'Security', operations: 'Operations' };

function ChecklistCard({ status, notify }) {
  const [onlyTodo, setOnlyTodo] = useState(false);
  const [open, setOpen] = useState('');
  const checks = status?.checks || [];
  const ok = checks.filter((c) => c.ok).length;
  const todo = checks.filter((c) => !c.ok);
  const envLines = todo.map((c) => c.fix).filter(Boolean).join('\n');
  const copy = (text, what) => { navigator.clipboard?.writeText(text); notify(`Copied ${what}`, 'ok'); };
  return (
    <section className="card ov-card ov-list">
      <div className="card-head">
        <div><h2>Production checklist</h2><p className="muted">{status ? `${ok} of ${checks.length} done` : 'Checking…'}</p></div>
      </div>
      {status && (
        <div className="ov-tools">
          <div className="ov-seg" role="radiogroup" aria-label="Show">
            <button type="button" role="radio" aria-checked={!onlyTodo} className={!onlyTodo ? 'on' : ''} onClick={() => setOnlyTodo(false)}>All {checks.length}</button>
            <button type="button" role="radio" aria-checked={onlyTodo} className={onlyTodo ? 'on' : ''} onClick={() => setOnlyTodo(true)}>To do {todo.length}</button>
          </div>
          {envLines && <button type="button" className="btn sm" onClick={() => copy(envLines, 'the .env lines')} title={envLines}>Copy .env lines for the to-dos</button>}
        </div>
      )}
      {Object.entries(GROUP_NAMES).map(([group, name]) => {
        const items = checks.filter((c) => (c.group || 'operations') === group && (!onlyTodo || !c.ok));
        if (!items.length) return null;
        const done = checks.filter((c) => (c.group || 'operations') === group && c.ok).length;
        const all = checks.filter((c) => (c.group || 'operations') === group).length;
        return (
          <div key={group} className="ov-group">
            <h3>{name}<small>{done}/{all}</small><span className="ov-bar"><i style={{ width: `${(done / all) * 100}%` }} /></span></h3>
            <ul className="ov-checks">
              {items.map((c) => (
                <li key={c.id} className={c.ok ? 'ok' : 'todo'}>
                  <button type="button" className="ov-check" aria-expanded={open === c.id} disabled={c.ok} onClick={() => setOpen(open === c.id ? '' : c.id)}>
                    <span className="check-icon" aria-hidden="true">{c.ok ? '✓' : '!'}</span>
                    <span className="ov-check-text"><b>{c.label}</b><small>{c.value}</small></span>
                    {!c.ok && <span className="ov-fix-tag">How to fix {open === c.id ? '▴' : '▾'}</span>}
                  </button>
                  {open === c.id && !c.ok && (
                    <div className="ov-fix">
                      <p>{c.hint}</p>
                      {c.fix && <div className="ov-env"><pre>{c.fix}</pre><button type="button" className="btn sm" onClick={() => copy(c.fix, `${c.label} setting`)}>Copy</button></div>}
                      <small className="muted">Put it in .env (or the server environment), then restart. Details: DEPLOYMENT.md → “Keeping the data safe”.</small>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      {onlyTodo && !todo.length && status && <p className="ov-empty">Nothing left to do</p>}
    </section>
  );
}

function SourcesCard({ connections, drivers, onOpen, notify }) {
  const [health, setHealth] = useState({}); // id → { state: busy|ok|err, text }
  const [testing, setTesting] = useState(false);
  const [showDrivers, setShowDrivers] = useState(false);
  const list = connections || [];
  const byType = useMemo(() => {
    const map = {};
    list.forEach((c) => { const t = c.type || 'mongodb'; map[t] = (map[t] || 0) + 1; });
    return Object.entries(map).sort((a, b) => b[1] - a[1]);
  }, [list]);
  const byArea = useMemo(() => {
    const map = { designer: 0, server: 0, analytics: 0, query: 0, '': 0 };
    list.forEach((c) => { map[c.area || ''] = (map[c.area || ''] || 0) + 1; });
    return map;
  }, [list]);
  const missing = list.filter((c) => !c.configured);
  const unused = list.filter((c) => !c.usedBy?.length && !Object.values(c.uses || {}).some((u) => u?.length));
  const failed = Object.values(health).filter((h) => h.state === 'err').length;
  const passed = Object.values(health).filter((h) => h.state === 'ok').length;
  const testAll = async () => {
    setTesting(true);
    const targets = list.filter((c) => c.configured);
    setHealth(Object.fromEntries(targets.map((c) => [c.id, { state: 'busy' }])));
    for (let i = 0; i < targets.length; i += 4) {        // four at a time
      await Promise.all(targets.slice(i, i + 4).map(async (c) => {
        try { const r = await api.testConnection(c.id); setHealth((h) => ({ ...h, [c.id]: { state: 'ok', text: r.message || 'Connected' } })); }
        catch (e) { setHealth((h) => ({ ...h, [c.id]: { state: 'err', text: e.message } })); }
      }));
    }
    setTesting(false);
    notify('Every data source was tested', 'ok');
  };
  const max = Math.max(1, ...byType.map(([, n]) => n));
  return (
    <section className="card ov-card">
      <div className="card-head">
        <div><h2>Data sources</h2><p className="muted">{connections ? `${list.length} in all` : 'Loading…'}</p></div>
        <div className="ov-actions">
          <button type="button" className="btn sm" disabled={testing || !list.length} onClick={testAll}>{testing ? 'Testing…' : 'Test all'}</button>
          <button type="button" className="btn sm" onClick={() => onOpen('sources')}>Open</button>
        </div>
      </div>
      {(passed + failed > 0) && <p className={`ov-health ${failed ? 'bad' : 'good'}`}>{failed ? `✕ ${failed} cannot connect` : '✓ All reachable'}{passed ? ` · ${passed} ok` : ''}</p>}
      <div className="ov-areas">
        {Object.entries(AREAS).map(([key, a]) => <div key={key}><b>{byArea[key] || 0}</b><small>{a.name}</small></div>)}
        {byArea[''] > 0 && <div title="Older data sources every part may use"><b>{byArea['']}</b><small>Shared</small></div>}
      </div>
      <ul className="ov-types">
        {byType.map(([type, n]) => (
          <li key={type}><DbLogo type={type} size={18} /><span>{adapterTypeLabel(type)}</span><span className="ov-bar"><i style={{ width: `${(n / max) * 100}%` }} /></span><b>{n}</b></li>
        ))}
      </ul>
      <ul className="ov-checks ov-src">
        <li className={missing.length ? 'todo' : 'ok'}><div className="ov-check static"><span className="check-icon">{missing.length ? '!' : '✓'}</span>
          <span className="ov-check-text"><b>{missing.length ? `${missing.length} without a saved connection` : 'Every data source has a connection'}</b>{missing.length > 0 && <small>{missing.map((c) => c.name).join(', ')}</small>}</span></div></li>
        <li className={unused.length ? 'info' : 'ok'}><div className="ov-check static"><span className="check-icon">{unused.length ? 'i' : '✓'}</span>
          <span className="ov-check-text"><b>{unused.length ? `${unused.length} not used anywhere` : 'Every data source is in use'}</b>{unused.length > 0 && <small>{unused.slice(0, 6).map((c) => c.name).join(', ')}{unused.length > 6 ? ' …' : ''} — they can be deleted when nobody needs them</small>}</span></div></li>
      </ul>
      {Object.keys(health).length > 0 && (
        <ul className="ov-live">
          {list.filter((c) => health[c.id]).map((c) => (
            <li key={c.id} className={health[c.id].state} title={health[c.id].text}><DbLogo type={c.type || 'mongodb'} size={14} /><span>{c.name}</span><em>{health[c.id].state === 'busy' ? '…' : health[c.id].state === 'ok' ? '●' : '✕'}</em></li>
          ))}
        </ul>
      )}
      {drivers && (
        <details className="ov-drivers" open={showDrivers} onToggle={(e) => setShowDrivers(e.target.open)}>
          <summary>Database drivers · {drivers.filter((d) => d.installed).length}/{drivers.length} installed</summary>
          <ul>{drivers.map((d) => <li key={d.type} className={d.installed ? 'ok' : 'todo'}><DbLogo type={d.type} size={14} /><span>{d.label}</span><code>{d.installed ? d.version : `pip install ${d.package}`}</code></li>)}</ul>
        </details>
      )}
    </section>
  );
}
