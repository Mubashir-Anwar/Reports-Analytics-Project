// Admin → Flows: a trigger and a chain of steps (run a report, check a value, send an e-mail, call a webhook).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api.js';
import { Notice, formatWhen } from '../portal/Shell.jsx';

const ICON = {
  manual: 'M8 5v14l11-7z',
  schedule: 'M12 7v5l3 2M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18z',
  event: 'M13 3L4 14h7l-1 7 9-11h-7l1-7z',
  webhook: 'M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1',
  run_report: 'M7 3h7l5 5v13H7zM14 3v5h5M10 13h6M10 17h6',
  condition: 'M12 3l9 9-9 9-9-9z',
  email: 'M3 6h18v12H3zM3 6l9 7 9-7',
  hook: 'M4 12l16-8-6 16-3-7z',
};
const TRIGGERS = [
  ['manual', 'Run by hand', 'Only when someone presses Run now'],
  ['schedule', 'On a schedule', 'Every few minutes, day, week or month'],
  ['event', 'When something happens', 'A report ran or failed, was published, an alert…'],
  ['webhook', 'Called by another tool', 'n8n, Zapier or your own server, with an API key'],
];
const STEPS = [
  ['run_report', 'Run a report', 'Make the file; its row count can be checked later'],
  ['condition', 'Check a value', 'Go on only when it is true'],
  ['email', 'Send an e-mail', 'Optionally with a report file attached'],
  ['webhook', 'Call a webhook', 'A signed POST to another tool'],
];
const STEP_NAME = Object.fromEntries(STEPS.map(([k, t]) => [k, t]));
const NO_RIGHT = new Set(['is_empty', 'not_empty']);
const WEEKDAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

const blank = () => ({ name: '', enabled: true, trigger: { type: 'manual' }, steps: [] });
const newStep = (type, steps) => {
  let n = steps.length + 1;
  while (steps.some((s) => s.id === `s${n}`)) n += 1;
  const id = `s${n}`;
  if (type === 'run_report') return { id, type, reportId: '', folder: '', format: 'pdf', parameters: {} };
  if (type === 'condition') return { id, type, left: '', operator: 'greater', right: '0' };
  if (type === 'email') return { id, type, to: '', subject: '', text: '', attach: '' };
  return { id, type, url: 'https://', message: '' };
};
const icon = (type) => ICON[type === 'webhook' ? 'hook' : type] || ICON.manual;

function Glyph({ path }) {
  return <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path d={path} fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" /></svg>;
}

function triggerText(trigger) {
  if (trigger.type === 'schedule') {
    const r = trigger.recurrence || {};
    if (r.type === 'minutes') return `Every ${r.every} minutes`;
    if (r.type === 'daily') return `Every day at ${r.time}`;
    if (r.type === 'weekly') return `${(r.weekdays || []).map((d) => WEEKDAYS[d]).join(', ')} at ${r.time}`;
    if (r.type === 'monthly') return `Day ${r.day} of each month at ${r.time}`;
    if (r.type === 'once') return `Once, ${String(r.at || '').replace('T', ' ')}`;
    return 'On a schedule';
  }
  if (trigger.type === 'event') return (trigger.events || []).join(', ') || 'Choose an event';
  if (trigger.type === 'webhook') return `${(trigger.apiKeys || []).length} API key(s) may start it`;
  return 'Run now on this page';
}

function stepText(step) {
  if (step.type === 'run_report') return step.reportId ? `${step.folder ? `${step.folder}/` : ''}${step.reportId} as ${step.format.toUpperCase()}` : 'Choose a report';
  if (step.type === 'condition') return step.left ? `${step.left} ${step.operator.replace('_', ' ')} ${NO_RIGHT.has(step.operator) ? '' : step.right}` : 'Choose what to check';
  if (step.type === 'email') return step.to ? `To ${Array.isArray(step.to) ? step.to.join(', ') : step.to}${step.attach ? ' · with file' : ''}` : 'Choose who gets it';
  return step.url && step.url !== 'https://' ? step.url : 'Paste the webhook URL';
}

/** The values a step may use: {{trigger.…}}, {{steps.<earlier>.…}}, {{now.date}}. */
function valuesFor(draft, index) {
  const list = [['now.date', 'today'], ['now.time', 'time now'], ['flow.name', 'flow name'], ['run.id', 'run id']];
  const t = draft.trigger.type;
  if (t === 'event') list.unshift(['trigger.event', 'event'], ['trigger.data.title', 'report title'], ['trigger.data.reportId', 'report id'], ['trigger.data.folder', 'folder'], ['trigger.data.error', 'error'], ['trigger.data.rowCount', 'rows']);
  if (t === 'webhook' || t === 'manual') list.unshift(['trigger.body.name', 'a body field (name)']);
  if (t === 'schedule') list.unshift(['trigger.scheduledFor', 'planned time']);
  draft.steps.slice(0, index).forEach((s) => {
    if (s.type === 'run_report') list.push([`steps.${s.id}.rowCount`, `${s.id} rows`], [`steps.${s.id}.title`, `${s.id} title`]);
    if (s.type === 'condition') list.push([`steps.${s.id}.passed`, `${s.id} passed`]);
    list.push([`steps.${s.id}.status`, `${s.id} status`]);
  });
  return list;
}

function Runs({ flow, notify, stamp }) {
  const [rows, setRows] = useState(null);
  const [open, setOpen] = useState('');
  useEffect(() => {
    let stop = false;
    let tries = 0;
    const read = () => api.flowRuns(flow.id).then((r) => {
      if (stop) return;
      setRows(r.runs);
      if (r.runs.some((run) => run.status === 'running') && tries++ < 40) setTimeout(read, 1500);
    }).catch((error) => { if (!stop) { setRows([]); notify(error.message, 'error'); } });
    read();
    return () => { stop = true; };
  }, [flow.id, stamp, notify]);
  if (rows === null) return <p className="muted">Loading…</p>;
  if (!rows.length) return <p className="muted">No runs yet. Press <b>Run now</b>.</p>;
  return (
    <ul className="fl-runs">
      {rows.slice(0, 20).map((run) => (
        <li key={run.runId} className={`fl-run ${run.status}`}>
          <button type="button" className="fl-run-head" aria-expanded={open === run.runId} onClick={() => setOpen(open === run.runId ? '' : run.runId)}>
            <span className={`fl-state ${run.status}`}>{run.status}</span>
            <span>{formatWhen(run.startedAt)}</span>
            <small className="muted">{run.triggerType}{run.triggerInfo ? ` · ${run.triggerInfo}` : ''}</small>
          </button>
          {open === run.runId && (
            <ol className="fl-run-steps">
              {run.steps.map((s) => (
                <li key={s.id} className={s.status}><b>{s.label || STEP_NAME[s.type]}</b> <code>{s.id}</code> <span>{s.result}</span> <small className="muted">{s.durationMs} ms</small></li>
              ))}
              {run.error && <li className="failed">{run.error}</li>}
            </ol>
          )}
        </li>
      ))}
    </ul>
  );
}

export default function FlowsTab({ notify }) {
  const [items, setItems] = useState([]);
  const [meta, setMeta] = useState({ events: [], operators: [], apiKeys: [], maxSteps: 20 });
  const [reports, setReports] = useState([]);
  const [draft, setDraft] = useState(null);        // the flow on the canvas (null = list only)
  const [picked, setPicked] = useState('trigger'); // 'trigger' or a step index
  const [adding, setAdding] = useState(-1);        // where the step menu is open (insert position)
  const [secret, setSecret] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [runStamp, setRunStamp] = useState(0);
  const lastField = useRef(null);                  // [stepIndex, field] that last had the focus

  const load = useCallback(() => api.flows().then((data) => {
    setItems(data.flows);
    setMeta({ events: data.events, operators: data.operators, apiKeys: data.apiKeys, maxSteps: data.maxSteps });
  }).catch((error) => notify(error.message, 'error')), [notify]);
  useEffect(() => { load(); api.reports().then((r) => setReports(r.reports || [])).catch(() => setReports([])); }, [load]);

  const saved = draft?.id ? items.find((f) => f.id === draft.id) : null;
  const open = (flow) => {
    setDraft(flow ? JSON.parse(JSON.stringify({ ...flow, steps: flow.steps.map((s) => (s.type === 'email' ? { ...s, to: s.to.join(', ') } : s)) })) : blank());
    setPicked('trigger'); setAdding(-1); setMessage(null);
  };
  const setTrigger = (patch) => setDraft((d) => ({ ...d, trigger: { ...d.trigger, ...patch } }));
  const setStep = (index, patch) => setDraft((d) => ({ ...d, steps: d.steps.map((s, i) => (i === index ? { ...s, ...patch } : s)) }));
  const insert = (type, at) => {
    setDraft((d) => {
      const steps = [...d.steps];
      steps.splice(at, 0, newStep(type, d.steps));
      return { ...d, steps };
    });
    setPicked(at); setAdding(-1);
  };
  const move = (index, by) => setDraft((d) => {
    const steps = [...d.steps];
    const [one] = steps.splice(index, 1);
    steps.splice(index + by, 0, one);
    setPicked(index + by);
    return { ...d, steps };
  });
  const removeStep = (index) => { setDraft((d) => ({ ...d, steps: d.steps.filter((_, i) => i !== index) })); setPicked('trigger'); };
  const putValue = (token) => {
    const [index, field] = lastField.current || [];
    if (index === undefined || typeof picked !== 'number' || index !== picked) { notify('Click into a box of this step first.', 'warn'); return; }
    const step = draft.steps[index];
    if (field.startsWith('param:')) {
      const name = field.slice(6);
      setStep(index, { parameters: { ...step.parameters, [name]: `${step.parameters[name] || ''}{{${token}}}` } });
    } else setStep(index, { [field]: `${step[field] || ''}{{${token}}}` });
  };
  const focus = (index, field) => () => { lastField.current = [index, field]; };

  const save = async () => {
    setBusy(true); setMessage(null);
    const body = { name: draft.name.trim(), enabled: draft.enabled, trigger: draft.trigger, steps: draft.steps };
    try {
      if (draft.id) {
        const result = await api.updateFlow(draft.id, body);
        notify(`${body.name} saved.`);
        open(result.flow);
      } else {
        const result = await api.createFlow(body);
        setSecret({ name: result.flow.name, secret: result.secret });
        notify(`${body.name} added.`);
        open(result.flow);
      }
      await load();
    } catch (error) { setMessage({ text: error.message, kind: 'error' }); } finally { setBusy(false); }
  };
  const runNow = async (flow) => {
    try { await api.runFlow(flow.id); notify(`${flow.name} started.`); setRunStamp(Date.now()); setTimeout(load, 1500); } catch (error) { notify(error.message, 'error'); }
  };
  const toggle = async (flow) => {
    try { await api.updateFlow(flow.id, { enabled: !flow.enabled }); await load(); notify(`${flow.name} ${flow.enabled ? 'paused' : 'switched on'}.`); } catch (error) { notify(error.message, 'error'); }
  };
  const remove = async (flow) => {
    if (!window.confirm(`Delete the flow "${flow.name}" and its run history?`)) return;
    try { await api.deleteFlow(flow.id); if (draft?.id === flow.id) setDraft(null); await load(); notify(`${flow.name} deleted.`); } catch (error) { notify(error.message, 'error'); }
  };
  const newSecret = async (flow) => {
    if (!window.confirm(`Make a new signing secret for "${flow.name}"? Its webhook steps sign with the new one at once.`)) return;
    try { const result = await api.newFlowSecret(flow.id); setSecret({ name: flow.name, secret: result.secret }); } catch (error) { notify(error.message, 'error'); }
  };
  const copy = (text) => navigator.clipboard?.writeText(text).then(() => notify('Copied.'), () => notify('Copy it by hand.', 'warn'));

  const values = useMemo(() => (draft && typeof picked === 'number' ? valuesFor(draft, picked) : []), [draft, picked]);
  const step = draft && typeof picked === 'number' ? draft.steps[picked] : null;
  const report = step?.type === 'run_report' ? reports.find((r) => r.id === step.reportId && (r.folder || '') === (step.folder || '')) : null;

  const Plus = ({ at }) => (
    <div className="fl-link">
      <button type="button" className="fl-plus" aria-label="Add a step here" aria-expanded={adding === at} disabled={draft.steps.length >= meta.maxSteps}
        onClick={() => setAdding(adding === at ? -1 : at)}>+</button>
      {adding === at && (
        <div className="fl-menu" role="menu">
          {STEPS.map(([type, title, text]) => (
            <button key={type} type="button" role="menuitem" onClick={() => insert(type, at)}>
              <span className={`fl-ico t-${type}`}><Glyph path={icon(type)} /></span><span><b>{title}</b><small>{text}</small></span>
            </button>
          ))}
        </div>
      )}
    </div>
  );

  return (
    <div className="fl">
      {secret && (
        <div className="notice warn key-once" role="status">
          <b>Signing secret of {secret.name} (for its webhook steps): copy it now, it is shown only once.</b>
          <code className="key-value">{secret.secret}</code>
          <div className="row"><button type="button" className="btn sm" onClick={() => copy(secret.secret)}>Copy secret</button><button type="button" className="btn sm quiet" onClick={() => setSecret(null)}>I saved it</button></div>
        </div>
      )}
      <section className="card">
        <div className="card-head">
          <div><p className="eyebrow">Trigger → steps</p><h2>Flows</h2>
            <p className="muted">Chain work without code: when something happens (or on a schedule, or when another tool calls), run a report, check its result, e-mail the file, tell another tool.</p></div>
          <div className="row"><button type="button" className="btn" onClick={load}>Refresh</button><button type="button" className="btn primary" onClick={() => open(null)}>New flow</button></div>
        </div>
        <div className="fl-list">
          {!items.length && <div className="empty">No flows yet. Press <b>New flow</b>.</div>}
          {items.map((flow) => (
            <div key={flow.id} className={`item fl-item ${flow.enabled ? '' : 'off'} ${draft?.id === flow.id ? 'on' : ''}`}>
              <div>
                <strong>{flow.name} <span className={`fl-state ${flow.enabled ? flow.lastStatus || 'new' : 'paused'}`}>{flow.enabled ? flow.lastStatus || 'not run yet' : 'paused'}</span></strong>
                <small className="fl-chain">
                  <span className="fl-chip"><Glyph path={ICON[flow.trigger.type]} /> {triggerText(flow.trigger)}</span>
                  {flow.steps.map((s) => <span key={s.id} className="fl-chip">→ {STEP_NAME[s.type]}</span>)}
                </small>
                <small>Runs as {flow.createdBy || '—'} · last run {flow.lastRunAt ? formatWhen(flow.lastRunAt) : 'never'}{flow.nextRunAt ? ` · next ${formatWhen(flow.nextRunAt)}` : ''}</small>
              </div>
              <div className="row">
                <button type="button" className="btn sm" onClick={() => runNow(flow)}>Run now</button>
                <button type="button" className="btn sm quiet" onClick={() => open(flow)}>Open</button>
                <button type="button" className="btn sm" onClick={() => toggle(flow)}>{flow.enabled ? 'Pause' : 'Switch on'}</button>
                <button type="button" className="btn sm danger" onClick={() => remove(flow)}>Delete</button>
              </div>
            </div>
          ))}
        </div>
      </section>

      {draft && (
        <section className="card fl-designer">
          <div className="card-head">
            <div><p className="eyebrow">{draft.id ? 'Change' : 'New'}</p>
              <label className="field fl-name"><span>Flow name</span><input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} maxLength={64} placeholder="e.g. Daily sales mail" /></label></div>
            <div className="row">
              <label className="au-switch"><input type="checkbox" checked={draft.enabled} onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })} /> Switched on</label>
              <button type="button" className="btn primary" disabled={busy || !draft.steps.length || !draft.name.trim()} onClick={save}>{busy ? 'Saving…' : draft.id ? 'Save flow' : 'Add flow'}</button>
              <button type="button" className="btn quiet" onClick={() => setDraft(null)}>Close</button>
            </div>
          </div>
          <Notice message={message} />
          <div className="fl-board">
            <ol className="fl-canvas" aria-label="The flow">
              <li>
                <button type="button" className={`fl-node trig ${picked === 'trigger' ? 'on' : ''}`} onClick={() => setPicked('trigger')}>
                  <span className={`fl-ico t-${draft.trigger.type}`}><Glyph path={ICON[draft.trigger.type]} /></span>
                  <span><small>When</small><b>{TRIGGERS.find(([k]) => k === draft.trigger.type)?.[1]}</b><small className="muted">{triggerText(draft.trigger)}</small></span>
                </button>
              </li>
              {draft.steps.map((s, index) => (
                <li key={s.id}>
                  <Plus at={index} />
                  <button type="button" className={`fl-node ${picked === index ? 'on' : ''}`} onClick={() => setPicked(index)}>
                    <span className={`fl-ico t-${s.type}`}><Glyph path={icon(s.type)} /></span>
                    <span><small>{index + 1} · <code>{s.id}</code></small><b>{s.label || STEP_NAME[s.type]}</b><small className="muted">{stepText(s)}</small></span>
                  </button>
                </li>
              ))}
              <li><Plus at={draft.steps.length} />{!draft.steps.length && <p className="muted fl-hint">Press + to add the first step.</p>}</li>
            </ol>

            <aside className="fl-panel">
              {picked === 'trigger' ? (
                <div className="stack">
                  <h3>When does it start?</h3>
                  <div className="fl-pick">
                    {TRIGGERS.map(([type, title, text]) => (
                      <label key={type} className={draft.trigger.type === type ? 'on' : ''}>
                        <input type="radio" name="fl-trigger" checked={draft.trigger.type === type}
                          onChange={() => setDraft({ ...draft, trigger: type === 'schedule' ? { type, recurrence: { type: 'daily', time: '08:00' }, timezone: '' } : type === 'event' ? { type, events: ['report.run.failed'], folders: [] } : type === 'webhook' ? { type, apiKeys: [] } : { type } })} />
                        <span className={`fl-ico t-${type}`}><Glyph path={ICON[type]} /></span><span><b>{title}</b><small>{text}</small></span>
                      </label>
                    ))}
                  </div>
                  {draft.trigger.type === 'schedule' && (() => {
                    const r = draft.trigger.recurrence || {};
                    const setR = (patch) => setTrigger({ recurrence: { ...r, ...patch } });
                    return (
                      <div className="stack">
                        <label className="field"><span>Repeat</span>
                          <select value={r.type} onChange={(e) => setR({ type: e.target.value, ...(e.target.value === 'minutes' ? { every: 60 } : e.target.value === 'weekly' ? { weekdays: [0] } : e.target.value === 'monthly' ? { day: 1 } : e.target.value === 'once' ? { at: '' } : {}), time: r.time || '08:00' })}>
                            <option value="minutes">Every few minutes</option><option value="daily">Every day</option><option value="weekly">Some days of the week</option><option value="monthly">Once a month</option><option value="once">Only once</option>
                          </select></label>
                        {r.type === 'minutes' && <label className="field"><span>Every (minutes)</span><input type="number" min="5" max="1440" value={r.every || ''} onChange={(e) => setR({ every: Number(e.target.value) })} /></label>}
                        {['daily', 'weekly', 'monthly'].includes(r.type) && <label className="field"><span>At</span><input type="time" value={r.time || ''} onChange={(e) => setR({ time: e.target.value })} /></label>}
                        {r.type === 'weekly' && <div className="fl-days">{WEEKDAYS.map((d, i) => (
                          <label key={d} className={(r.weekdays || []).includes(i) ? 'on' : ''}><input type="checkbox" checked={(r.weekdays || []).includes(i)} onChange={() => setR({ weekdays: (r.weekdays || []).includes(i) ? r.weekdays.filter((x) => x !== i) : [...(r.weekdays || []), i] })} />{d}</label>))}</div>}
                        {r.type === 'monthly' && <label className="field"><span>Day of the month (1-31 or last)</span><input value={r.day ?? ''} onChange={(e) => setR({ day: e.target.value === 'last' ? 'last' : Number(e.target.value) || e.target.value })} /></label>}
                        {r.type === 'once' && <label className="field"><span>Date and time</span><input type="datetime-local" value={r.at || ''} onChange={(e) => setR({ at: e.target.value })} /></label>}
                        <label className="field"><span>Time zone (empty = the server's)</span><input value={draft.trigger.timezone || ''} onChange={(e) => setTrigger({ timezone: e.target.value })} placeholder="e.g. Asia/Karachi" /></label>
                      </div>
                    );
                  })()}
                  {draft.trigger.type === 'event' && (
                    <div className="stack">
                      <fieldset className="au-pick"><legend>Events</legend>
                        {meta.events.map((e) => (
                          <label key={e.name} className={draft.trigger.events.includes(e.name) ? 'on' : ''}>
                            <input type="checkbox" checked={draft.trigger.events.includes(e.name)} onChange={() => setTrigger({ events: draft.trigger.events.includes(e.name) ? draft.trigger.events.filter((x) => x !== e.name) : [...draft.trigger.events, e.name] })} />
                            <span><code>{e.name}</code><small>{e.text}</small></span>
                          </label>
                        ))}
                      </fieldset>
                      <label className="field"><span>Only reports in these server folders (empty = every folder)</span>
                        <input value={(draft.trigger.folders || []).join(', ')} onChange={(e) => setTrigger({ folders: e.target.value.split(',').map((x) => x.trim()).filter(Boolean) })} placeholder="e.g. Finance, Sales/Daily" /></label>
                      <p className="muted small">Reports run by a flow do not start event flows again, so a flow cannot call itself in a loop.</p>
                    </div>
                  )}
                  {draft.trigger.type === 'webhook' && (
                    <div className="stack">
                      <fieldset className="au-pick"><legend>API keys that may start it</legend>
                        {!meta.apiKeys.length && <p className="muted">Make an API key first (API keys tab).</p>}
                        {meta.apiKeys.map((k) => (
                          <label key={k.id} className={draft.trigger.apiKeys.includes(k.id) ? 'on' : ''}>
                            <input type="checkbox" checked={draft.trigger.apiKeys.includes(k.id)} onChange={() => setTrigger({ apiKeys: draft.trigger.apiKeys.includes(k.id) ? draft.trigger.apiKeys.filter((x) => x !== k.id) : [...draft.trigger.apiKeys, k.id] })} />
                            <span><b>{k.name}</b></span>
                          </label>
                        ))}
                      </fieldset>
                      <pre className="fl-pre">{`POST ${window.location.origin}/api/v1/flows/${draft.id || '<saved flow id>'}/trigger
X-API-Key: mrk_…
Content-Type: application/json

{"name": "Ali", "branch": "LHR"}     → {{trigger.body.branch}}`}</pre>
                    </div>
                  )}
                  {draft.trigger.type === 'manual' && <p className="muted">Press <b>Run now</b> in the list. Good for trying a flow out before it gets another trigger.</p>}
                </div>
              ) : step && (
                <div className="stack">
                  <div className="row fl-panel-head">
                    <h3>{STEP_NAME[step.type]} <code>{step.id}</code></h3>
                    <div className="row">
                      <button type="button" className="btn sm quiet" disabled={picked === 0} onClick={() => move(picked, -1)} aria-label="Move up">↑</button>
                      <button type="button" className="btn sm quiet" disabled={picked === draft.steps.length - 1} onClick={() => move(picked, 1)} aria-label="Move down">↓</button>
                      <button type="button" className="btn sm danger" onClick={() => removeStep(picked)}>Remove</button>
                    </div>
                  </div>
                  <label className="field"><span>Label (optional)</span><input value={step.label || ''} maxLength={80} onChange={(e) => setStep(picked, { label: e.target.value })} /></label>
                  {step.type === 'run_report' && (
                    <>
                      <label className="field"><span>Report</span>
                        <select value={step.reportId ? `${step.folder || ''}::${step.reportId}` : ''} onChange={(e) => { const [folder, id] = e.target.value.split('::'); setStep(picked, { folder, reportId: id, parameters: {} }); }}>
                          <option value="">Choose a report…</option>
                          {reports.map((r) => <option key={`${r.folder}::${r.id}`} value={`${r.folder || ''}::${r.id}`}>{r.folder ? `${r.folder} / ` : ''}{r.title || r.id} ({r.id})</option>)}
                        </select></label>
                      <label className="field"><span>File type</span>
                        <select value={step.format} onChange={(e) => setStep(picked, { format: e.target.value })}><option value="pdf">PDF</option><option value="xlsx">Excel</option><option value="csv">CSV</option></select></label>
                      {(report?.parameters || []).filter((p) => p.prompt !== false).map((p) => (
                        <label key={p.name} className="field"><span>{p.label || p.name}{p.required ? ' *' : ''}</span>
                          <input value={step.parameters[p.name] || ''} onFocus={focus(picked, `param:${p.name}`)} placeholder={p.type === 'date' ? '{today-1}, {monthStart} or a date' : ''}
                            onChange={(e) => setStep(picked, { parameters: { ...step.parameters, [p.name]: e.target.value } })} /></label>
                      ))}
                      <p className="muted small">The report runs as the administrator who saves this flow.</p>
                    </>
                  )}
                  {step.type === 'condition' && (
                    <>
                      <label className="field"><span>Value</span><input value={step.left} onFocus={focus(picked, 'left')} onChange={(e) => setStep(picked, { left: e.target.value })} placeholder="{{steps.s1.rowCount}}" /></label>
                      <label className="field"><span>Is</span>
                        <select value={step.operator} onChange={(e) => setStep(picked, { operator: e.target.value })}>{meta.operators.map((o) => <option key={o.name} value={o.name}>{o.text}</option>)}</select></label>
                      {!NO_RIGHT.has(step.operator) && <label className="field"><span>Compare with</span><input value={step.right} onFocus={focus(picked, 'right')} onChange={(e) => setStep(picked, { right: e.target.value })} /></label>}
                      <p className="muted small">When it is not true, the flow stops here (shown as <b>stopped</b>, not as an error).</p>
                    </>
                  )}
                  {step.type === 'email' && (
                    <>
                      <label className="field"><span>To (commas between addresses)</span><input value={step.to} onFocus={focus(picked, 'to')} onChange={(e) => setStep(picked, { to: e.target.value })} placeholder="team@example.com" /></label>
                      <label className="field"><span>Subject</span><input value={step.subject} maxLength={200} onFocus={focus(picked, 'subject')} onChange={(e) => setStep(picked, { subject: e.target.value })} /></label>
                      <label className="field"><span>Message</span><textarea rows={4} value={step.text} onFocus={focus(picked, 'text')} onChange={(e) => setStep(picked, { text: e.target.value })} /></label>
                      <label className="field"><span>Attach the file of</span>
                        <select value={step.attach} onChange={(e) => setStep(picked, { attach: e.target.value })}>
                          <option value="">No file</option>
                          {draft.steps.slice(0, picked).filter((s) => s.type === 'run_report').map((s) => <option key={s.id} value={s.id}>{s.id}: {s.reportId || 'report'}</option>)}
                        </select></label>
                    </>
                  )}
                  {step.type === 'webhook' && (
                    <>
                      <label className="field"><span>Webhook URL</span><input value={step.url} maxLength={500} onChange={(e) => setStep(picked, { url: e.target.value })} placeholder="https://n8n.example.com/webhook/…" />{step.url.includes('/…') && <small className="muted">The rest is kept secret. Leave it to keep this address, or paste a new one.</small>}</label>
                      <label className="field"><span>Message</span><textarea rows={3} value={step.message} onFocus={focus(picked, 'message')} onChange={(e) => setStep(picked, { message: e.target.value })} /></label>
                      <p className="muted small">Sent as event <code>flow.step</code>, signed with this flow's secret like an automation call.{saved && <> <button type="button" className="linkish" onClick={() => newSecret(saved)}>New secret</button></>}</p>
                    </>
                  )}
                  {step.type !== 'run_report' || report?.parameters?.length ? (
                    <div className="fl-values">
                      <small className="muted">Put a value into the box you clicked last:</small>
                      <div>{values.map(([token, text]) => <button key={token} type="button" className="fl-token" title={`{{${token}}}`} onClick={() => putValue(token)}>{text}</button>)}</div>
                    </div>
                  ) : null}
                </div>
              )}
            </aside>
          </div>
          {saved && (
            <div className="fl-history">
              <div className="row fl-panel-head"><h3>Runs</h3><button type="button" className="btn sm" onClick={() => runNow(saved)}>Run now</button></div>
              <Runs flow={saved} notify={notify} stamp={`${runStamp}-${saved.lastRunAt}`} />
            </div>
          )}
        </section>
      )}
    </div>
  );
}
