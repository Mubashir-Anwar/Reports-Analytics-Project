// /admin → Monitoring: alerts, the system database check, memory, recent runs by channel and the alert rules
// (GET /api/admin/monitoring, refreshed every 10 s; backend/app/monitoring.py).
import { useCallback, useEffect, useState } from 'react';
import { request } from '../api.js';

const CHANNEL = { runner: 'Report URL', server: 'Report Server', 'designer-preview': 'Designer preview', 'designer-run': 'Designer run',
  schedule: 'Schedules', api: 'API', 'signed-link': 'Signed links', embed: 'Embedded', analytics: 'Dataset refresh' };
const PROBLEM = { schedule_email: 'Schedule e-mail not sent', schedule_delivery: 'Schedule delivery not sent' };
const mb = (bytes) => (bytes ? `${Math.round(bytes / 1048576).toLocaleString()} MB` : '—');
const secs = (value) => (value == null ? '—' : value < 1 ? `${Math.round(value * 1000)} ms` : `${value.toFixed(1)} s`);
const when = (iso) => String(iso || '').replace('T', ' ').replace('Z', '').slice(0, 19);
const uptime = (s) => (s >= 86400 ? `${Math.floor(s / 86400)} d ${Math.floor((s % 86400) / 3600)} h` : s >= 3600 ? `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min` : `${Math.floor(s / 60)} min`);

function Tile({ label, value, note, state }) {
  return (
    <div className={`mon-tile ${state || ''}`}>
      <span className="mon-label">{label}</span>
      <b className="mon-value">{value}</b>
      {note && <small className="muted">{note}</small>}
    </div>
  );
}

const QUEUE = { automations: 'Automations (signed webhooks)', flows: 'Flows', webhooks: 'API-key webhooks' };

export default function MonitoringTab({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');

  const load = useCallback(() => request('/api/admin/monitoring').then((value) => { setData(value); setError(''); }).catch((failure) => setError(failure.message)), []);
  useEffect(() => {
    load();
    const timer = setInterval(load, 10000);
    return () => clearInterval(timer);
  }, [load]);

  const checkNow = async () => {
    setBusy('check');
    try { setData(await request('/api/admin/monitoring/check', { method: 'POST' })); } catch (failure) { notify(failure.message, 'error'); }
    setBusy('');
  };
  const sendTest = async () => {
    setBusy('test');
    try {
      const answer = await request('/api/admin/monitoring/test', { method: 'POST' });
      const failed = answer.sent.some((line) => line.includes('not sent'));
      notify(`Test alert: ${answer.sent.join(', ')}`, failed ? 'error' : 'ok');
    } catch (failure) { notify(failure.message, 'error'); }
    setBusy('');
  };

  if (error && !data) return <section className="card"><p className="muted">{error}</p></section>;
  if (!data) return <section className="card"><p className="muted">Loading…</p></section>;
  const { systemDb: db, memory, places, alerts, notifications } = data;
  const memoryShare = memory.used && memory.limit ? Math.round((memory.used * 1000) / memory.limit) / 10 : null;
  const memoryRule = data.rules.find((rule) => rule.id === 'memory_high')?.value || 0;
  const waitedRuns = data.recent.filter((c) => !['schedule', 'analytics'].includes(c.channel));
  const runs = data.recent.reduce((sum, c) => sum + c.runs, 0);
  const failed = data.recent.reduce((sum, c) => sum + c.failed, 0);

  return (
    <div className="mon">
      <section className="card mon-alerts">
        <div className="card-head">
          <div>
            <p className="eyebrow">Alerts · {data.instance} · up {uptime(data.uptimeSeconds)}</p>
            <h2>{alerts.length ? `${alerts.length} alert${alerts.length > 1 ? 's' : ''} firing` : 'All clear'}</h2>
          </div>
          <div className="mon-actions">
            <button className="btn ghost" onClick={checkNow} disabled={!!busy}>{busy === 'check' ? 'Checking…' : 'Check now'}</button>
            <button className="btn ghost" onClick={sendTest} disabled={!!busy || (!notifications.email.length && !notifications.webhook)}
              title={notifications.email.length || notifications.webhook ? 'Send a test alert to the e-mail and webhook below' : 'Set REPORTING_ALERT_EMAIL or REPORTING_ALERT_WEBHOOK_URL first'}>
              {busy === 'test' ? 'Sending…' : 'Send test alert'}
            </button>
          </div>
        </div>
        {!data.enabled && <p className="notice error">Alerts are off on this instance (REPORTING_ALERTS=off). Metrics are still collected.</p>}
        {alerts.length ? (
          <ul className="mon-list">
            {alerts.map((alert) => (
              <li key={alert.id} className={`mon-alert ${alert.severity}`}>
                <span className="mon-sev">{alert.severity}</span>
                <div><b>{alert.summary}</b>{alert.detail?.length > 0 && <ul className="mon-detail">{alert.detail.map((line, i) => <li key={i}>{line}</li>)}</ul>}
                  <small className="muted">since {when(alert.since)} UTC · {alert.id}</small></div>
              </li>
            ))}
          </ul>
        ) : <p className="muted">No rule is true for the last {data.windowMinutes} minutes. Checked every {data.checkSeconds} s.</p>}
        <p className="mon-where muted">
          Alerts go to: {notifications.email.length ? notifications.email.join(', ') : 'no e-mail (REPORTING_ALERT_EMAIL)'} ·{' '}
          {notifications.webhook ? 'a webhook' : 'no webhook (REPORTING_ALERT_WEBHOOK_URL)'} · the service log and the audit trail.
          {' '}<code>/metrics</code> {notifications.metricsToken ? 'is open to REPORTING_METRICS_TOKEN.' : 'needs REPORTING_METRICS_TOKEN for a metrics collector.'}
        </p>
      </section>

      <div className="mon-tiles">
        <Tile label="System database" value={db.up == null ? 'not checked yet' : db.up ? 'answering' : 'NOT answering'}
          state={db.up === false ? 'bad' : db.up ? 'good' : ''} note={db.up == null ? '' : `${secs(db.seconds)} · checked ${when(db.checkedAt)} · ${db.failures} failed of ${db.checks}`} />
        <Tile label="Memory" value={memoryShare == null ? mb(memory.used) : `${memoryShare}%`}
          state={memoryShare != null && memoryRule && memoryShare >= memoryRule ? 'bad' : ''} note={`${mb(memory.used)} of ${mb(memory.limit)} (${memory.limitFrom})`} />
        <Tile label={`Reports, last ${data.windowMinutes} min`} value={runs.toLocaleString()} state={failed ? 'warn' : ''}
          note={`${failed} failed · ${waitedRuns.reduce((s, c) => s + c.runs, 0)} waited for`} />
        <Tile label="Report places" value={`${places.running ?? 0} of ${places.limit ?? '—'}`} state={places.waiting ? 'warn' : ''}
          note={`${places.waiting ?? 0} waiting · ${places.rejectedBusy ?? 0} turned away since start`} />
      </div>

      {data.background && (
        <section className="card">
          <p className="eyebrow">Background work (this instance)</p>
          <div className="table-wrap">
            <table className="data mon-queues">
              <thead><tr><th>Queue</th><th>Workers</th><th>Running</th><th>Waiting</th><th>Done</th><th>Failed</th><th>Turned away</th></tr></thead>
              <tbody>
                {Object.entries(data.background).map(([name, q]) => (
                  <tr key={name} className={q.failed || q.dropped ? 'failed' : ''}>
                    <td>{QUEUE[name] || name}</td><td>{q.workers}</td><td>{q.running}</td><td>{q.waiting} of {q.maxWaiting}</td>
                    <td>{q.done}</td><td>{q.failed}</td><td>{q.dropped}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="card">
        <p className="eyebrow">Report runs in the last {data.windowMinutes} minutes (this instance)</p>
        {data.recent.length ? (
          <div className="table-wrap">
            <table className="data">
              <thead><tr><th>From</th><th>Runs</th><th>Failed</th><th>Median</th><th>95%</th><th>Slowest</th></tr></thead>
              <tbody>
                {data.recent.map((c) => (
                  <tr key={c.channel} className={c.failed ? 'failed' : ''}>
                    <td>{CHANNEL[c.channel] || c.channel}</td><td>{c.runs}</td><td>{c.failed}</td>
                    <td>{secs(c.p50)}</td><td>{secs(c.p95)}</td><td>{secs(c.slowest)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : <p className="muted">No report ran in this time.</p>}
        {data.recentProblems.length > 0 && (
          <ul className="mon-problems">
            {data.recentProblems.map((p, i) => <li key={i}><small className="muted">{when(p.at)}</small> {PROBLEM[p.kind] || p.kind}: {p.detail}</li>)}
          </ul>
        )}
      </section>

      <div className="mon-two">
        <section className="card">
          <p className="eyebrow">Rules (set in .env; 0 switches one off)</p>
          <table className="data mon-rules">
            <tbody>
              {data.rules.map((rule) => (
                <tr key={rule.id} className={alerts.some((a) => a.id === rule.id) ? 'failed' : ''}>
                  <td>{rule.label}</td><td className="mono">{rule.value || 'off'}</td><td className="mono muted">{rule.setting}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
        <section className="card">
          <p className="eyebrow">Alert history (since start)</p>
          {data.history.length ? (
            <ul className="mon-list">
              {data.history.map((item, i) => (
                <li key={i} className={`mon-hist ${item.state}`}>
                  <small className="muted">{when(item.at)}</small> <b>{item.state}</b> {item.summary}
                  {item.sent.length > 0 && <small className="muted"> · {item.sent.join(', ')}</small>}
                </li>
              ))}
            </ul>
          ) : <p className="muted">No alert yet.</p>}
        </section>
      </div>
    </div>
  );
}
