// /admin → Traffic (GET /api/admin/traffic): calls per second of the last minute, who is calling, and blocked addresses.
import { useCallback, useEffect, useState } from 'react';
import { request } from '../api.js';

const KIND = { person: 'Signed-in person', key: 'API key', website: 'Website (embedded)', token: 'Server token', visitor: 'Not signed in' };
const TOOL = { browser: 'Browser', script: 'Program or API tool', bot: 'Says it is a bot', unknown: 'Unknown program' };
const VERDICT = { ok: 'Normal', bulk: 'Bulk', suspicious: 'Suspicious', blocked: 'Blocked' };
const FILTERS = [['', 'All'], ['person', 'People'], ['key', 'API keys'], ['website', 'Websites'], ['visitor', 'Not signed in'], ['watch', 'Needs a look']];
const n = (value) => Number(value || 0).toLocaleString();
const when = (seconds) => (seconds < 60 ? `${seconds} s ago` : `${Math.round(seconds / 60)} min ago`);

export default function TrafficTab({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [only, setOnly] = useState('');
  const [form, setForm] = useState({ address: '', minutes: '60', reason: '' });
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => request('/api/admin/traffic').then((value) => { setData(value); setError(''); }).catch((failure) => setError(failure.message)), []);
  useEffect(() => { load(); const timer = setInterval(() => { if (!document.hidden) load(); }, 3000); return () => clearInterval(timer); }, [load]);

  const send = async (method, body, done) => {
    setBusy(true);
    try { setData(await request('/api/admin/traffic/blocks', { method, body })); notify(done, 'ok'); return true; }
    catch (failure) { notify(failure.message, 'error'); return false; }
    finally { setBusy(false); }
  };
  const block = (address, minutes, reason) => send('POST', { address, minutes, reason }, `${address} is blocked. Every server uses this within a few seconds.`);
  const unblock = (address) => send('DELETE', { address }, `${address} is no longer blocked.`);

  if (!data) return <section className="card"><p className="muted">{error || 'Loading…'}</p></section>;
  const top = Math.max(10, ...data.chart.map((c) => c.admitted + c.refused));
  const now = data.chart.slice(-10).reduce((sum, c) => sum + c.admitted + c.refused, 0) / 10;
  const peak = Math.max(...data.chart.map((c) => c.admitted + c.refused));
  const refused = Object.values(data.refused).reduce((sum, v) => sum + v, 0);
  const rows = data.callers.filter((c) => !only || (only === 'watch' ? c.verdict !== 'ok' : c.kind === only));
  return (
    <div className="tr">
      {error && <section className="card dr-warn" role="status"><p>{error}</p></section>}
      {!data.on && <section className="card dr-warn" role="status"><h3>The guard is off</h3><p>REPORTING_TRAFFIC_GUARD=off: callers are listed, but nobody is refused.</p></section>}
      {data.webProcesses > 1 && (
        <section className="card dr-warn" role="status">
          <h3>You see 1 of {n(data.webProcesses)} web processes</h3>
          <p>The calls, refusals and automatic blocks on this page are those of one process ({data.instance}); the next reload may come from another.
            {data.limits.max > 0 && <> Each takes {n(data.limits.max)} calls a second, so all together up to {n(data.limits.max * data.webProcesses)}.</>} Addresses you block by hand are blocked on every process. For one limit for everything, set it in the load balancer.</p>
        </section>
      )}
      {data.unknownProxy && <section className="card dr-warn" role="status"><h3>Every caller seems to have one address</h3><p>Calls come through {data.unknownProxy}, a proxy this server does not know, so one address cannot be told from another. Set <code>REPORTING_TRUSTED_PROXIES={data.unknownProxy}</code> and restart.</p></section>}

      <section className="card">
        <div className="card-head"><div><p className="eyebrow">Last minute, this server process</p><h2>Calls per second</h2></div></div>
        <div className="cap-stats">
          <div className="cap-stat"><span>Now</span><b>{now.toFixed(1)}</b><small className="muted">a second, over 10 s</small></div>
          <div className="cap-stat"><span>Busiest second</span><b>{n(peak)}</b><small className="muted">{data.limits.max ? `steady limit of this process ${n(data.limits.max)}` : 'no limit set'}</small></div>
          <div className="cap-stat"><span>Refused since the start</span><b>{n(refused)}</b><small className="muted">{n(data.refused.busy)} busy · {n(data.refused.visitor)} too fast · {n(data.refused.wrongKeys)} wrong keys · {n(data.refused.blocked)} blocked</small></div>
        </div>
        <div className="tr-chart" role="img" aria-label={`Calls per second in the last minute: now ${now.toFixed(1)}, busiest ${peak}`}>
          {data.chart.map((c) => (
            <i key={c.ago} title={`${c.ago + 1} s ago: ${c.admitted} served, ${c.refused} refused`}>
              {c.refused > 0 && <b className="no" style={{ height: `${(c.refused / top) * 100}%` }} />}
              {c.admitted > 0 && <b style={{ height: `${(c.admitted / top) * 100}%` }} />}
            </i>
          ))}
        </div>
        <div className="tr-axis"><span>60 s ago</span><span>now</span></div>
        <p><span className="tr-key">Served</span><span className="tr-key no">Refused</span></p>
      </section>

      <section className="card">
        <div className="card-head"><div><p className="eyebrow">Last 15 minutes</p><h2>Who is calling</h2></div></div>
        <div className="tr-filter" role="group" aria-label="Show">
          {FILTERS.map(([id, label]) => <button key={id} type="button" className={only === id ? 'on' : ''} aria-pressed={only === id} onClick={() => setOnly(id)}>{label}</button>)}
        </div>
        <div className="table-wrap" style={{ marginTop: 12 }}>
          <table className="data">
            <thead><tr><th>Caller</th><th>From</th><th>Looks</th><th className="tr-num">Per second</th><th className="tr-num">Last minute</th><th className="tr-num">Refused</th><th>Last call</th><th /></tr></thead>
            <tbody>
              {rows.map((c) => (
                <tr key={`${c.address}|${c.name}`}>
                  <td className="tr-who"><b>{c.name || KIND.visitor}</b><small>{c.name ? `${KIND[c.kind]} · ` : ''}{TOOL[c.tool]}</small></td>
                  <td><code>{c.address}</code><br /><small title={c.agent}>{c.agent.slice(0, 40) || 'no program name'}</small></td>
                  <td><span className={`tr-tag ${c.verdict}`}>{VERDICT[c.verdict]}</span>{c.why && <><br /><small>{c.why}</small></>}</td>
                  <td className="tr-num">{c.perSecond}<br /><small>most {c.peak}</small></td>
                  <td className="tr-num">{n(c.minute)}</td>
                  <td className="tr-num">{n(c.refused)}</td>
                  <td>{when(c.lastSecondsAgo)}<br /><small>{c.lastPath.slice(0, 44)}</small></td>
                  <td>{c.kind === 'key' && <a className="btn sm" href="#keys">Open keys</a>} {c.verdict !== 'blocked' && c.kind !== 'person' && <button type="button" className="btn sm" disabled={busy} title="Blocks this address for an hour" onClick={() => block(c.address, 60, 'Blocked from the list')}>Block 1 hour</button>}</td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan="8" className="muted">Nobody here.</td></tr>}
            </tbody>
          </table>
        </div>
        {data.more > 0 && <p className="muted">and {n(data.more)} more</p>}
        <p className="muted">Trust the name of the person or key: the server checked it. The program name is only what the caller says about itself. To stop an API key, disable it in <a href="#keys">API keys</a>.</p>
      </section>

      <section className="card">
        <div className="card-head"><div><p className="eyebrow">Blocked</p><h2>Network addresses</h2></div></div>
        {data.blocks.length > 0 ? (
          <div className="table-wrap"><table className="data">
            <thead><tr><th>Address</th><th>Why</th><th>By</th><th>Until</th><th /></tr></thead>
            <tbody>{data.blocks.map((b) => (
              <tr key={`${b.address}|${b.automatic}`}><td><code>{b.address}</code></td><td>{b.reason || '—'}</td><td>{b.automatic ? 'The guard' : b.by}</td>
                <td>{b.until ? new Date(b.until * 1000).toLocaleString() : 'Until you remove it'}</td>
                <td><button type="button" className="btn sm" disabled={busy} onClick={() => unblock(b.address)}>Unblock</button></td></tr>))}</tbody>
          </table></div>
        ) : <p className="muted">Nothing is blocked.</p>}
        <form className="tr-form" onSubmit={async (e) => { e.preventDefault(); if (await block(form.address.trim(), Number(form.minutes), form.reason)) setForm({ ...form, address: '', reason: '' }); }}>
          <label>Address or network<input value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} placeholder="203.0.113.9" required /></label>
          <label>For<select value={form.minutes} onChange={(e) => setForm({ ...form, minutes: e.target.value })}><option value="60">1 hour</option><option value="1440">1 day</option><option value="10080">1 week</option><option value="0">Until I remove it</option></select></label>
          <label className="wide">Reason<input value={form.reason} maxLength={200} onChange={(e) => setForm({ ...form, reason: e.target.value })} placeholder="Optional" /></label>
          <button className="btn primary" disabled={busy || !form.address.trim()}>Block</button>
        </form>
        <p className="muted">A block you make here holds on every server process. A block by the guard holds only on the process that made it. The numbers of the guard are in <a href="#limits">Admin → Limits</a>, group “Traffic”.</p>
      </section>
    </div>
  );
}
