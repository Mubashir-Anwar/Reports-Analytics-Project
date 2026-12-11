// Admin → Automations: signed webhooks to n8n, Zapier, Make or an own server, and how those tools run a report here.
import { useCallback, useEffect, useState } from 'react';
import { api } from '../api.js';
import { Notice, formatWhen } from '../portal/Shell.jsx';

const splitList = (text) => text.split(/[,\n]/).map((item) => item.trim()).filter(Boolean);
const EMPTY = { name: '', url: 'https://', events: ['report.run.failed'], folders: '', enabled: true };

/** The signature check a receiver runs (Node, for an n8n Code node or an own server). */
const CHECK = `const crypto = require('crypto');
// headers: X-Reporting-Timestamp, X-Reporting-Signature; rawBody: the body exactly as received
const expected = 'sha256=' + crypto.createHmac('sha256', SECRET)
  .update(timestamp + '.' + rawBody).digest('hex');
const ok = crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(signature))
  && Math.abs(Date.now() / 1000 - Number(timestamp)) < 300;   // and recent`;

function Deliveries({ automation, notify }) {
  const [rows, setRows] = useState(null);
  useEffect(() => {
    api.automationDeliveries(automation.id).then((r) => setRows(r.deliveries)).catch((error) => { setRows([]); notify(error.message, 'error'); });
  }, [automation.id, automation.lastSentAt, notify]);
  if (rows === null) return <p className="muted">Loading…</p>;
  if (!rows.length) return <p className="muted">Nothing sent yet. Press <b>Send a test</b>.</p>;
  return (
    <table className="au-log">
      <thead><tr><th>When</th><th>Event</th><th>Result</th><th>Tries</th><th>Time</th></tr></thead>
      <tbody>
        {rows.slice(0, 20).map((row) => (
          <tr key={row.deliveryId} className={row.status}>
            <td>{formatWhen(row.sentAt)}</td><td><code>{row.eventName}</code></td>
            <td><span className={`au-dot ${row.status}`} aria-hidden="true" />{row.result}</td><td>{row.attempts}</td><td>{row.durationMs} ms</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function AutomationsTab({ notify }) {
  const [items, setItems] = useState([]);
  const [events, setEvents] = useState([]);
  const [form, setForm] = useState(EMPTY);
  const [editing, setEditing] = useState(null);      // id of the automation in the form, or null for a new one
  const [secret, setSecret] = useState(null);        // { name, secret } shown once
  const [open, setOpen] = useState('');              // automation whose log is open
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api.automations().then((data) => { setItems(data.automations); setEvents(data.events); })
    .catch((error) => notify(error.message, 'error')), [notify]);
  useEffect(() => { load(); }, [load]);

  const toggleEvent = (name) => setForm((f) => ({ ...f, events: f.events.includes(name) ? f.events.filter((e) => e !== name) : [...f.events, name] }));
  const startEdit = (item) => {
    setEditing(item.id);
    setForm({ name: item.name, url: item.url, events: item.events, folders: (item.folders || []).join(', '), enabled: item.enabled });
    setMessage(null);
  };
  const reset = () => { setEditing(null); setForm(EMPTY); setMessage(null); };
  const submit = async (event) => {
    event.preventDefault();
    setBusy(true);
    const body = { name: form.name.trim(), url: form.url.trim(), events: form.events, folders: splitList(form.folders), enabled: form.enabled };
    try {
      if (editing) {
        await api.updateAutomation(editing, body);
        notify(`${body.name} saved.`);
      } else {
        const result = await api.createAutomation(body);
        setSecret({ name: result.automation.name, secret: result.secret });
        notify(`${body.name} added. Copy its signing secret.`);
      }
      reset();
      await load();
    } catch (error) { setMessage({ text: error.message, kind: 'error' }); } finally { setBusy(false); }
  };
  const test = async (item) => {
    try {
      const result = await api.testAutomation(item.id);
      notify(result.ok ? `Test sent to ${item.name}: ${result.result}` : `${item.name} did not take the test: ${result.result}`, result.ok ? 'ok' : 'error');
      await load();
      setOpen(item.id);
    } catch (error) { notify(error.message, 'error'); }
  };
  const newSecret = async (item) => {
    if (!window.confirm(`Make a new signing secret for "${item.name}"? The old one stops working at once.`)) return;
    try { const result = await api.newAutomationSecret(item.id); setSecret({ name: item.name, secret: result.secret }); } catch (error) { notify(error.message, 'error'); }
  };
  const toggle = async (item) => {
    try { await api.updateAutomation(item.id, { enabled: !item.enabled }); await load(); notify(`${item.name} ${item.enabled ? 'paused' : 'switched on'}.`); } catch (error) { notify(error.message, 'error'); }
  };
  const remove = async (item) => {
    if (!window.confirm(`Delete the automation "${item.name}"? Its tool gets no more events.`)) return;
    try { await api.deleteAutomation(item.id); if (editing === item.id) reset(); await load(); notify(`${item.name} deleted.`); } catch (error) { notify(error.message, 'error'); }
  };
  const copy = (text) => navigator.clipboard?.writeText(text).then(() => notify('Copied.'), () => notify('Copy it by hand.', 'warn'));
  const origin = window.location.origin;
  const eventText = Object.fromEntries(events.map((e) => [e.name, e.text]));

  return (
    <div className="grid-2 au">
      <section className="card">
        <div className="card-head">
          <div><p className="eyebrow">n8n · Zapier · Make · your own server</p><h2>Automations</h2>
            <p className="muted">Tell another tool when something happens here: a report ran or failed, a report was published, a schedule could not send its file, an Analytics refresh failed, an alert started. Each call is signed with the automation's own secret.</p></div>
          <button type="button" className="btn" onClick={load}>Refresh</button>
        </div>
        {secret && (
          <div className="notice warn key-once" role="status">
            <b>Signing secret of {secret.name}: copy it now, it is shown only once.</b>
            <code className="key-value">{secret.secret}</code>
            <div className="row"><button type="button" className="btn sm" onClick={() => copy(secret.secret)}>Copy secret</button><button type="button" className="btn sm quiet" onClick={() => setSecret(null)}>I saved it</button></div>
          </div>
        )}
        <div className="stack">
          {!items.length && <div className="empty">No automations yet. Add one on the right: paste the webhook URL your tool gives you.</div>}
          {items.map((item) => (
            <div key={item.id} className={`item au-item ${item.enabled ? '' : 'off'}`}>
              <div>
                <strong>{item.name}
                  <span className={`ak-state ${!item.enabled ? 'muted' : item.lastStatus === 'failed' ? 'bad' : item.lastStatus === 'sent' ? 'ok' : 'warn'}`}>
                    {!item.enabled ? 'Paused' : item.lastStatus === 'failed' ? 'Last call failed' : item.lastStatus === 'sent' ? 'Working' : 'Nothing sent yet'}</span></strong>
                <small><code>{item.url}</code></small>
                <small className="au-events">{item.events.map((e) => <code key={e} title={eventText[e]}>{e}</code>)}</small>
                <small>Folders: {item.folders.length ? item.folders.join(', ') : 'every folder'} · last call: {item.lastSentAt ? `${formatWhen(item.lastSentAt)} (${item.lastResult})` : 'never'}</small>
              </div>
              <div className="row">
                <button type="button" className="btn sm" onClick={() => test(item)}>Send a test</button>
                <button type="button" className="btn sm quiet" aria-expanded={open === item.id} onClick={() => setOpen(open === item.id ? '' : item.id)}>Log</button>
                <button type="button" className="btn sm quiet" onClick={() => startEdit(item)}>Edit</button>
                <button type="button" className="btn sm quiet" onClick={() => newSecret(item)}>New secret</button>
                <button type="button" className="btn sm" onClick={() => toggle(item)}>{item.enabled ? 'Pause' : 'Switch on'}</button>
                <button type="button" className="btn sm danger" onClick={() => remove(item)}>Delete</button>
              </div>
              {open === item.id && <div className="au-log-wrap"><Deliveries automation={item} notify={notify} /></div>}
            </div>
          ))}
        </div>
        <details className="howto">
          <summary>Check the signature (the receiving side)</summary>
          <p className="muted">Every call has <code>X-Reporting-Event</code>, <code>X-Reporting-Delivery</code> (the same on a retry), <code>X-Reporting-Timestamp</code> and <code>X-Reporting-Signature</code>. The body is <code>{'{"event", "id", "at", "data": {…}}'}</code>; values of report parameters are never sent.</p>
          <pre>{CHECK}</pre>
        </details>
        <details className="howto">
          <summary>Run a report from n8n or Zapier</summary>
          <p className="muted">Make an <b>API key</b> (API keys tab) for the tool. In n8n use an <b>HTTP Request</b> node, in Zapier <b>Webhooks by Zapier → POST</b>:</p>
          <pre>{`POST ${origin}/api/v1/reports/<REPORT_ID>/jobs
X-API-Key: mrk_…
Content-Type: application/json

{"format": "xlsx", "parameters": {"StartDate": "2026-12-01"}}
→ 202 {"job": {"id": "…", "status": "queued"}}`}</pre>
          <p className="muted">Then wait for the key's webhook (Webhook on the API keys tab) or poll <code>GET {origin}/api/v1/jobs/&lt;id&gt;</code>, and download <code>/api/v1/jobs/&lt;id&gt;/file</code> with the same key. Small reports: <code>POST /api/v1/reports/&lt;ID&gt;/run</code> answers with the file at once.</p>
        </details>
      </section>
      <form className="card stack" onSubmit={submit}>
        <div><p className="eyebrow">{editing ? 'Change' : 'Add'}</p><h2>{editing ? 'Edit automation' : 'New automation'}</h2></div>
        <label className="field"><span>Name</span><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} maxLength={64} placeholder="e.g. n8n failed reports" required /></label>
        <label className="field"><span>Webhook URL (from n8n, Zapier, Make…)</span><input value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} maxLength={500} placeholder="https://n8n.example.com/webhook/…" required />{editing && form.url.includes('/…') && <small className="muted">The rest is kept secret. Leave it to keep this address, or paste a new one.</small>}</label>
        <fieldset className="au-pick">
          <legend>Events</legend>
          {events.map((e) => (
            <label key={e.name} className={form.events.includes(e.name) ? 'on' : ''}>
              <input type="checkbox" checked={form.events.includes(e.name)} onChange={() => toggleEvent(e.name)} />
              <span><code>{e.name}</code><small>{e.text}</small></span>
            </label>
          ))}
        </fieldset>
        <label className="field"><span>Only reports in these server folders (empty = every folder)</span><input value={form.folders} onChange={(e) => setForm({ ...form, folders: e.target.value })} placeholder="e.g. Finance, Sales/Daily" /></label>
        <label className="au-switch"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> Switched on</label>
        <div className="row">
          <button className="btn primary" type="submit" disabled={busy || !form.events.length}>{busy ? 'Saving…' : editing ? 'Save' : 'Add automation'}</button>
          {editing && <button type="button" className="btn quiet" onClick={reset}>Cancel</button>}
        </div>
        <Notice message={message} />
        <p className="muted small">The URL must be reachable from this server and not an internal address (unless REPORTING_WEBHOOK_ALLOW_PRIVATE=true). Calls time out after 5 seconds and are tried once more after 10 seconds.</p>
      </form>
    </div>
  );
}
