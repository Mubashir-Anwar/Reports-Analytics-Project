// /admin → Capacity (GET /api/admin/cluster?people=n): every instance of the service from its heartbeat, what it is
// doing, whether the instances share the export folder, and how many instances a number of people needs.
import { useCallback, useEffect, useState } from 'react';
import { request } from '../api.js';

const ROLE_LABEL = { all: 'web + worker', web: 'web', worker: 'worker' };
const ago = (seconds) => (seconds < 60 ? `${seconds} s ago` : seconds < 3600 ? `${Math.round(seconds / 60)} min ago` : `${Math.round(seconds / 3600)} h ago`);

function Meter({ used, total, label }) {
  const share = total ? Math.min(1, used / total) : 0;
  return (
    <div className="cap-meter" role="img" aria-label={`${label}: ${used} of ${total}`}>
      <div className="cap-meter-bar"><span style={{ width: `${share * 100}%` }} className={share > 0.85 ? 'hot' : ''} /></div>
      <small>{used} / {total}</small>
    </div>
  );
}

function Stat({ label, value, hint }) {
  return <div className="cap-stat"><span>{label}</span><b>{value}</b>{hint && <small className="muted">{hint}</small>}</div>;
}

export default function CapacityTab({ notify }) {
  const [data, setData] = useState(null);
  const [people, setPeople] = useState(1000);
  const [asked, setAsked] = useState(1000);

  const load = useCallback(() => request(`/api/admin/cluster?people=${asked}`).then(setData).catch((failure) => notify(failure.message, 'error')), [asked, notify]);
  useEffect(() => { load(); const timer = setInterval(load, 10000); return () => clearInterval(timer); }, [load]);

  if (!data) return <section className="card"><p className="muted">Loading…</p></section>;
  const t = data.totals;
  const p = data.plan;
  return (
    <div className="cap">
      <section className="card">
        <div className="card-head">
          <div><p className="eyebrow">Now</p><h2>{t.instances} instance{t.instances === 1 ? '' : 's'} running</h2></div>
          <button type="button" className="btn sm" onClick={load}>↻ Refresh</button>
        </div>
        <div className="cap-stats">
          <Stat label="Reports running" value={<Meter used={t.reportsRunning} total={t.reportPlaces} label="Report places" />} hint={`${t.reportsWaiting} waiting for a place`} />
          <Stat label="Background runs" value={<Meter used={t.jobsBusy} total={t.jobWorkers} label="Background workers" />} hint={`${t.queued} in the queue`} />
          <Stat label="Downloads being made" value={t.downloadsMaking} hint="“deliver later” files" />
          <Stat label="Scheduler" value={data.scheduler || '—'} hint="one instance at a time" />
        </div>
      </section>

      {data.warnings.length > 0 && (
        <section className="card dr-warn" role="status">
          <h3>Needs attention</h3>
          <ul>{data.warnings.map((item) => <li key={item}>{item}</li>)}</ul>
        </section>
      )}

      <section className="card">
        <div className="card-head"><div><p className="eyebrow">Instances</p><h2>From their heartbeats</h2></div></div>
        <div className="table-wrap">
          <table className="data">
            <thead><tr><th>Instance</th><th>Role</th><th>Last seen</th><th>Reports</th><th>Background</th><th>Downloads</th><th>Memory</th><th>Turned away (busy)</th><th>Export folder</th><th>Version</th></tr></thead>
            <tbody>
              {data.instances.map((item) => (
                <tr key={item.instanceId} className={item.alive ? '' : 'cap-gone'}>
                  <td><b>{item.name}</b>{item.self && <span className="status-chip ok cap-here">this one</span>}<br /><small className="muted">{item.host}</small></td>
                  <td>{ROLE_LABEL[item.role] || item.role}</td>
                  <td>{item.alive ? ago(item.seenSecondsAgo) : <span className="status-chip warn">stopped · {ago(item.seenSecondsAgo)}</span>}</td>
                  <td>{item.role === 'worker' ? '—' : `${item.reports.running} / ${item.reports.limit}`}{item.reports.waiting > 0 && <small className="muted"> · {item.reports.waiting} waiting</small>}</td>
                  <td>{item.role === 'web' ? '—' : `${item.jobs.busy} / ${item.jobs.workers}`}</td>
                  <td>{item.downloads.making}</td>
                  <td>
                    {item.memoryMb ? `${item.memoryMb} MB` : '—'}
                    {item.load?.percent != null && item.load.limitMb > 0 && (
                      <><br /><small className="muted">{item.load.percent}% of {item.load.limitMb.toLocaleString()} MB</small>
                        <Meter used={Math.round(item.load.percent)} total={100} label={`Memory % of ${item.load.limitMb} MB`} /></>
                    )}
                  </td>
                  <td title="New heavy requests answered 503 busy since this instance started (memory or too many at once)">
                    {item.load ? item.load.busy : '—'}{item.load?.heavy > 0 && <small className="muted"> · {item.load.heavy} heavy now</small>}
                  </td>
                  <td>{item.sharesExportFolder === null ? '—' : item.sharesExportFolder ? <span className="status-chip ok">shared</span> : <span className="status-chip warn">not shared</span>}</td>
                  <td>{item.version}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="muted dr-note">An instance writes its heartbeat every {data.this.heartbeatSeconds} s. One not seen for three heartbeats is taken as stopped: what it was making is marked failed.</p>
      </section>

      <section className="card">
        <div className="card-head"><div><p className="eyebrow">Plan</p><h2>How many instances for how many people</h2></div></div>
        <form className="row cap-plan-form" onSubmit={(event) => { event.preventDefault(); setAsked(Math.max(1, Number(people) || 1)); }}>
          <label className="field"><span>People active at the same time</span>
            <input type="number" min={1} max={100000} value={people} onChange={(event) => setPeople(event.target.value)} />
          </label>
          <button type="submit" className="btn primary">Plan</button>
        </form>
        <div className="cap-plan">
          {p.all ? <Stat label="Instances" value="1" hint="web + worker" /> : (
            <>
              <Stat label="Web instances" value={p.web} hint="behind the load balancer" />
              <Stat label="Worker instances" value={p.workers} hint="background and scheduled reports" />
              <Stat label="Total" value={p.total} hint={`about ${data.peoplePerWeb} people per web instance`} />
            </>
          )}
        </div>
        <ul className="cap-advice">{p.advice.map((line) => <li key={line}>{line}</li>)}</ul>
        <p className="muted dr-note">Measured with <code>tools/sanity_test.py load</code>: one instance answers about ten report-sized requests a second. Check your own numbers with <code>tools/load_test.py</code> against a test server.</p>
      </section>
    </div>
  );
}
