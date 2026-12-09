// API keys, one panel for two places: Admin → API keys (every key, any owner) and My account → API keys (the keys
// of the signed-in user). A key belongs to a user and can do no more than that user; its scopes say what it is for.
// The server checks everything again (backend/app/routers/api_keys.py); this page only asks and shows.
import { useCallback, useEffect, useMemo, useState } from 'react';
import './api-keys.css';

async function call(path, method = 'GET', body) {
  const send = body === undefined && method !== 'GET' ? {} : body;
  const response = await fetch(path, { method, credentials: 'same-origin', headers: send ? { 'Content-Type': 'application/json' } : {},
    body: send ? JSON.stringify(send) : undefined });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : data.detail?.message || `HTTP ${response.status}`);
  return data;
}

const DAY = 86_400_000;
const when = (iso) => (iso ? new Date(iso).toLocaleString() : 'never');
const splitList = (text) => String(text || '').split(/[,\n]/).map((item) => item.trim()).filter(Boolean);
const GRACE = [[0, 'Old key stops now'], [1, '1 hour'], [24, '24 hours'], [72, '3 days'], [168, '7 days']];

/** How a key is doing: disabled, owner gone, expired, never used, idle, or in use. */
export function keyState(key, now = Date.now()) {
  if (key.disabled) return { id: 'disabled', label: 'Disabled', tone: 'muted' };
  if (key.owner && key.ownerActive === false) return { id: 'owner', label: 'Owner disabled', tone: 'bad' };
  if (key.expiresAt && Date.parse(key.expiresAt) < now) return { id: 'expired', label: 'Expired', tone: 'bad' };
  if (!key.lastUsedAt) return { id: 'never', label: 'Never used', tone: 'warn' };
  const days = Math.floor((now - Date.parse(key.lastUsedAt)) / DAY);
  if (days >= 30) return { id: 'idle', label: `Not used for ${days} days`, tone: 'warn' };
  return { id: 'active', label: days === 0 ? 'Used today' : `Used ${days} day${days === 1 ? '' : 's'} ago`, tone: 'ok' };
}
const FILTERS = [['all', 'All'], ['unused', 'Not in use'], ['active', 'In use'], ['disabled', 'Disabled'], ['expired', 'Expired']];
const inFilter = (key, show) => {
  const state = keyState(key).id;
  return show === 'all' || (show === 'unused' ? ['never', 'idle'].includes(state) : show === 'disabled' ? ['disabled', 'owner'].includes(state) : state === show);
};
const expiresSoon = (key) => key.expiresAt && Date.parse(key.expiresAt) > Date.now() && Date.parse(key.expiresAt) - Date.now() < 7 * DAY;

/** Calls per day as thin bars, with a tooltip per day and the same numbers as a table. */
function UsageChart({ usage }) {
  const [hover, setHover] = useState(null);
  const [table, setTable] = useState(false);
  const days = usage.days;
  const top = Math.max(1, ...days.map((day) => day.calls));
  const errors = days.reduce((sum, day) => sum + day.errors, 0);
  const limited = days.reduce((sum, day) => sum + day.limited, 0);
  const shown = hover === null ? null : days[hover];
  return (
    <div className="akp-usage">
      <div className="akp-tiles">
        <div><b>{usage.total.toLocaleString()}</b><span>calls in {days.length} days</span></div>
        <div className={errors ? 'warn' : ''}><b>{errors.toLocaleString()}</b><span>errors (refused or failed)</span></div>
        <div className={limited ? 'warn' : ''}><b>{limited.toLocaleString()}</b><span>over a limit (429)</span></div>
        {usage.today?.quota && <div><b>{(usage.today.used ?? 0).toLocaleString()} / {usage.today.quota.toLocaleString()}</b><span>today's quota (UTC)</span></div>}
      </div>
      <div className="akp-chart-head">
        <span>Calls per day</span>
        <button type="button" className="akp-link" onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show as table'}</button>
      </div>
      {table ? (
        <table className="akp-table">
          <thead><tr><th>Day</th><th>Calls</th><th>Errors</th><th>429</th></tr></thead>
          <tbody>{[...days].reverse().map((day) => <tr key={day.day}><td>{day.day}</td><td>{day.calls}</td><td>{day.errors}</td><td>{day.limited}</td></tr>)}</tbody>
        </table>
      ) : !usage.total ? (
        <p className="akp-empty">No calls in the last {days.length} days.</p>
      ) : (
        <div className="akp-chart" onMouseLeave={() => setHover(null)}>
          <div className="akp-bars" role="img" aria-label={`Calls per day for the last ${days.length} days, highest ${top}`}>
            {days.map((day, index) => (
              <button type="button" key={day.day} className={`akp-bar ${hover === index ? 'on' : ''}`} onMouseEnter={() => setHover(index)} onFocus={() => setHover(index)}
                aria-label={`${day.day}: ${day.calls} calls, ${day.errors} errors, ${day.limited} over a limit`}>
                <i style={{ height: `${day.calls ? Math.max(3, (day.calls / top) * 100) : 0}%` }} />
              </button>
            ))}
          </div>
          <div className="akp-axis"><span>{days[0]?.day}</span><span>{top.toLocaleString()} max</span><span>{days[days.length - 1]?.day}</span></div>
          {shown && (
            <div className="akp-tip" style={{ left: `${((hover + 0.5) / days.length) * 100}%` }}>
              <b>{shown.day}</b><span>{shown.calls} calls</span><span>{shown.errors} errors · {shown.limited} × 429</span>
            </div>
          )}
        </div>
      )}
      {(usage.addresses.length > 0 || usage.endpoints.length > 0) && (
        <div className="akp-top">
          <div><h4>Busiest addresses</h4>{usage.addresses.map((row) => <p key={row.value}><code>{row.value}</code><span>{row.calls}</span></p>)}</div>
          <div><h4>Busiest endpoints</h4>{usage.endpoints.map((row) => <p key={row.value}><code>{row.value}</code><span>{row.calls}</span></p>)}</div>
        </div>
      )}
      {usage.truncated && <p className="akp-muted">Only the newest 50,000 calls are counted.</p>}
    </div>
  );
}

/** The fields of a key: used to make one and to change one. */
function KeyForm({ admin, scopes, users, initial, onSubmit, submitLabel, busy, onCancel }) {
  const [form, setForm] = useState(initial);
  const set = (change) => setForm({ ...form, ...change });
  const toggle = (scope) => set({ scopes: form.scopes.includes(scope) ? form.scopes.filter((item) => item !== scope) : [...form.scopes, scope] });
  const ownerRights = admin && form.owner ? users.find((user) => user.username === form.owner)?.rights : null;
  const allowed = (scope) => (admin ? !ownerRights || ownerRights.includes(scope.right) : scope.allowed);
  return (
    <form className="akp-form" onSubmit={(event) => { event.preventDefault(); onSubmit(form); }}>
      {'name' in form && <label><span>Name (who uses it)</span><input value={form.name} onChange={(e) => set({ name: e.target.value })} maxLength={64} placeholder="e.g. Customer portal" required /></label>}
      {admin && (
        <label><span>Owner (the key can do no more than this user)</span>
          <select value={form.owner} onChange={(e) => set({ owner: e.target.value })} required={'name' in form}>
            {!('name' in form) && !initial.owner && <option value="">— no owner (older key) —</option>}
            {form.owner && !users.some((user) => user.username === form.owner) && <option value={form.owner}>{form.owner}</option>}
            {users.map((user) => <option key={user.username} value={user.username}>{user.username}{user.fullName ? ` (${user.fullName})` : ''}</option>)}
          </select>
        </label>
      )}
      <fieldset className="akp-scopes"><legend>What the key may do</legend>
        {scopes.map((scope) => (
          <label key={scope.id} className={allowed(scope) ? '' : 'off'} title={allowed(scope) ? '' : `Needs the ${scope.right} right`}>
            <input type="checkbox" checked={form.scopes.includes(scope.id)} disabled={!allowed(scope) && !form.scopes.includes(scope.id)} onChange={() => toggle(scope.id)} />
            <span>{scope.title}{!allowed(scope) && <em> · needs the {scope.right} right</em>}</span>
          </label>
        ))}
      </fieldset>
      <label><span>Folders (empty = every folder {admin ? 'the owner may run' : 'you may run'})</span><input value={form.folders} onChange={(e) => set({ folders: e.target.value })} placeholder="e.g. cascade/CAR/Letters, Finance" /></label>
      <label><span>Allowed addresses (empty = any)</span><input value={form.allowedIps} onChange={(e) => set({ allowedIps: e.target.value })} placeholder="e.g. 203.0.113.10, 10.0.0.0/8" /></label>
      <label><span>Expires after days {('name' in form) ? '(empty = never; a year is a good start)' : '(from today; empty = never)'}</span><input type="number" min="1" max="3650" value={form.expiresInDays} onChange={(e) => set({ expiresInDays: e.target.value })} placeholder="e.g. 365" /></label>
      {admin && (
        <div className="akp-two">
          <label><span>Requests per minute (empty = default)</span><input type="number" min="1" max="100000" value={form.ratePerMinute} onChange={(e) => set({ ratePerMinute: e.target.value })} /></label>
          <label><span>Calls per day (empty = no quota)</span><input type="number" min="1" max="100000000" value={form.quotaPerDay} onChange={(e) => set({ quotaPerDay: e.target.value })} /></label>
        </div>
      )}
      <div className="akp-row">
        <button className="akp-btn primary" type="submit" disabled={busy || !form.scopes.length}>{busy ? 'Saving…' : submitLabel}</button>
        {onCancel && <button className="akp-btn" type="button" onClick={onCancel}>Cancel</button>}
      </div>
    </form>
  );
}

const blank = (admin, me) => ({ name: '', owner: admin ? me || '' : undefined, scopes: [], folders: '', allowedIps: '', expiresInDays: '365', ratePerMinute: '', quotaPerDay: '' });
const numberOrNull = (value) => (String(value ?? '').trim() ? Number(value) : null);

export default function ApiKeysPanel({ mine = false, me = '', notify = () => {} }) {
  const base = mine ? '/api/account/api-keys' : '/api/admin/api-keys';
  const admin = !mine;
  const [data, setData] = useState({ keys: [], scopes: [] });
  const [users, setUsers] = useState([]);
  const [show, setShow] = useState('all');
  const [find, setFind] = useState('');
  const [secret, setSecret] = useState(null);           // { title, value, note } shown once
  const [open, setOpen] = useState(null);               // { id, what: 'usage' | 'edit' | 'rotate' }
  const [usage, setUsage] = useState(null);
  const [message, setMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);

  const load = useCallback(() => call(base).then(setData).catch((error) => setMessage({ kind: 'error', text: error.message })), [base]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!admin) return;
    call('/api/admin/users').then((answer) => setUsers((answer.users || []).filter((user) => !user.disabled)
      .map((user) => ({ username: user.username, fullName: user.fullName, rights: user.superAdmin ? ['admin', 'designer', 'query', 'views', 'edit', 'ai', 'server', 'analytics', 'python', 'pipelines', 'runner'] : user.rights || [] }))
      .sort((a, b) => a.username.localeCompare(b.username)))).catch(() => setUsers([]));
  }, [admin]);
  const say = (text, kind = 'ok') => { setMessage({ kind, text }); notify(text, kind === 'error' ? 'error' : undefined); };

  const payloadOf = (form, creating) => ({
    ...(creating ? { name: form.name.trim() } : {}),
    ...(admin && form.owner ? { owner: form.owner } : {}),
    scopes: form.scopes, folders: splitList(form.folders), allowedIps: splitList(form.allowedIps),
    expiresInDays: numberOrNull(form.expiresInDays),
    ...(admin ? { ratePerMinute: numberOrNull(form.ratePerMinute), quotaPerDay: numberOrNull(form.quotaPerDay) } : {}),
  });
  const create = async (form) => {
    setBusy(true);
    try {
      const result = await call(base, 'POST', payloadOf(form, true));
      setSecret({ title: `Key for ${result.key.name}`, value: result.secret, note: result.note });
      setAdding(false);
      setMessage(null);
      await load();
    } catch (error) { say(error.message, 'error'); } finally { setBusy(false); }
  };
  const change = async (key, body, text) => {
    try { await call(`${base}/${encodeURIComponent(key.id)}`, 'PUT', body); await load(); say(text); setOpen(null); return true; }
    catch (error) { say(error.message, 'error'); return false; }
  };
  const rotate = async (key, hours) => {
    try {
      const result = await call(`${base}/${encodeURIComponent(key.id)}/rotate`, 'POST', { graceHours: hours });
      setSecret({ title: `New key for ${key.name}`, value: result.secret, note: result.note });
      setOpen(null);
      await load();
    } catch (error) { say(error.message, 'error'); }
  };
  const showUsage = async (key) => {
    if (open?.id === key.id && open.what === 'usage') { setOpen(null); return; }
    setOpen({ id: key.id, what: 'usage' });
    setUsage(null);
    try { setUsage(await call(`${base}/${encodeURIComponent(key.id)}/usage?days=30`)); } catch (error) { say(error.message, 'error'); }
  };
  const setWebhook = async (key) => {
    const url = window.prompt(`Webhook URL for "${key.name}" (called when its background reports finish; empty = none):`, key.webhookUrl || 'https://');
    if (url === null) return;
    try {
      const result = await call(`${base}/${encodeURIComponent(key.id)}`, 'PUT', { webhookUrl: url.trim() === 'https://' ? '' : url.trim() });
      if (result.webhookSecret) setSecret({ title: `Webhook secret of ${key.name}`, value: result.webhookSecret, note: result.note });
      await load();
    } catch (error) { say(error.message, 'error'); }
  };
  const setEmbedding = (key) => {
    const value = window.prompt(`Websites that may show embedded reports for "${key.name}" (e.g. https://portal.example.com), separated by commas. Empty = no embedding:`, (key.embedOrigins || []).join(', '));
    if (value !== null) change(key, { embedOrigins: splitList(value) }, splitList(value).length ? `Embedding allowed for ${splitList(value).join(', ')}.` : `Embedding switched off for ${key.name}.`);
  };
  const remove = async (key) => {
    if (!window.confirm(`Delete the key "${key.name}"? The website using it stops working, and its links stop opening.`)) return;
    try { await call(`${base}/${encodeURIComponent(key.id)}`, 'DELETE'); await load(); say(`Key ${key.name} deleted.`); } catch (error) { say(error.message, 'error'); }
  };
  const copy = (text) => navigator.clipboard?.writeText(text).then(() => say('Copied.'), () => say('Copy it by hand.', 'error'));

  const keys = data.keys || [];
  const listed = useMemo(() => keys.filter((key) => inFilter(key, show))
    .filter((key) => !find.trim() || `${key.name} ${key.prefix} ${key.owner || ''}`.toLowerCase().includes(find.trim().toLowerCase()))
    .sort((a, b) => String(b.lastUsedAt || '').localeCompare(String(a.lastUsedAt || ''))), [keys, show, find]);
  const scopeTitle = (id) => (data.scopes || []).find((scope) => scope.id === id)?.title || id;
  const canMake = admin || (data.scopes || []).some((scope) => scope.allowed);

  return (
    <div className="akp">
      <div className="akp-head">
        <div>
          {mine && <><p className="akp-eyebrow">My account</p><h2>My API keys</h2></>}
          <p className="akp-muted">{mine
            ? 'Keys for a website or system that works for you. A key can do no more than your account, and stops when your account does.'
            : 'Each key belongs to a user and can do no more than that user. Its scopes say what it is for; its server sends it, a browser never sees it.'}</p>
        </div>
        <div className="akp-row">
          <button type="button" className="akp-btn" onClick={load}>Refresh</button>
          {canMake && <button type="button" className="akp-btn primary" onClick={() => setAdding(!adding)} aria-expanded={adding}>{adding ? 'Close' : 'New key'}</button>}
        </div>
      </div>
      {!canMake && <p className="akp-note">Your account has none of the rights a key needs (Run reports, Analytics, Flows or AI).</p>}
      {message && <p className={`akp-note ${message.kind}`} role="status">{message.text}</p>}
      {secret && (
        <div className="akp-secret" role="status">
          <b>{secret.title}: copy it now, it is shown only once.</b>
          <code>{secret.value}</code>
          {secret.note && <small>{secret.note}</small>}
          <div className="akp-row"><button type="button" className="akp-btn" onClick={() => copy(secret.value)}>Copy</button><button type="button" className="akp-btn" onClick={() => setSecret(null)}>I saved it</button></div>
        </div>
      )}
      {adding && (
        <div className="akp-card">
          <h3>New API key</h3>
          <KeyForm admin={admin} scopes={data.scopes || []} users={users} busy={busy} submitLabel="Create key" onCancel={() => setAdding(false)}
            initial={{ ...blank(admin, me), scopes: (data.scopes || []).filter((scope) => scope.allowed && scope.id !== 'flows' && scope.id !== 'mcp').map((scope) => scope.id) }}
            onSubmit={create} />
        </div>
      )}
      {keys.length > 0 && (
        <div className="akp-tools">
          <div className="akp-filters" role="group" aria-label="Show">
            {FILTERS.map(([id, label]) => (
              <button key={id} type="button" className={show === id ? 'on' : ''} aria-pressed={show === id} onClick={() => setShow(id)}>{label}<em>{keys.filter((key) => inFilter(key, id)).length}</em></button>
            ))}
          </div>
          {keys.length > 5 && <input type="search" value={find} onChange={(e) => setFind(e.target.value)} placeholder={admin ? 'Find a key by name, prefix or owner…' : 'Find a key…'} aria-label="Find a key" />}
        </div>
      )}
      <div className="akp-list">
        {!keys.length && <div className="akp-empty">{mine ? 'You have no API keys yet.' : 'No API keys yet.'}</div>}
        {keys.length > 0 && !listed.length && <div className="akp-empty">No key here.</div>}
        {listed.map((key) => {
          const state = keyState(key);
          const isOpen = (what) => open?.id === key.id && open.what === what;
          return (
            <div key={key.id} className={`akp-item akp-${state.id}`}>
              <div className="akp-item-top">
                <div className="akp-item-main">
                  <strong>{key.name}<span className={`akp-state ${state.tone}`}>{state.label}</span>
                    {typeof key.calls30 === 'number' && <span className="akp-pill" title="API calls of this key in the last 30 days">{key.calls30 >= 10000 ? '10,000+' : key.calls30.toLocaleString()} calls / 30 days</span>}
                    {!key.expiresAt && <span className="akp-pill warn" title="A key that never expires keeps working after nobody needs it">no expiry</span>}
                    {expiresSoon(key) && <span className="akp-pill warn">expires {new Date(key.expiresAt).toLocaleDateString()}</span>}</strong>
                  <small><code>{key.prefix}</code>{admin && <> · owner: {key.owner ? <b>{key.owner}</b> : <em className="akp-warn-text">none (older key: give it an owner)</em>}</>}</small>
                  <div className="akp-chips">{key.allScopes ? <span className="warn" title="A key from before scopes may do everything; choose its scopes">every scope (older key)</span> : key.scopes.map((scope) => <span key={scope} title={scopeTitle(scope)}>{scope}</span>)}</div>
                  <small>Folders: {key.folders?.length ? key.folders.join(', ') : 'all'} · addresses: {key.allowedIps?.length ? key.allowedIps.join(', ') : 'any'}</small>
                  <small>Expires: {key.expiresAt ? when(key.expiresAt) : 'never'} · last used: {when(key.lastUsedAt)}{key.lastIp ? ` from ${key.lastIp}` : ''}</small>
                  <small>{key.rateLimit ? `${key.rateLimit} requests/minute` : 'no rate limit'} · {key.quotaPerDay ? `${key.quotaPerDay.toLocaleString()} calls/day` : 'no daily quota'} · webhook: {key.webhookUrl || 'none'} · embedding: {key.embedOrigins?.length ? key.embedOrigins.join(', ') : 'none'}</small>
                  {key.previousUntil && <small className="akp-warn-text">The old secret still works until {when(key.previousUntil)}.</small>}
                </div>
                <div className="akp-row akp-actions">
                  <button type="button" className={`akp-btn sm ${isOpen('usage') ? 'on' : ''}`} onClick={() => showUsage(key)} aria-expanded={isOpen('usage')}>Usage</button>
                  <button type="button" className={`akp-btn sm ${isOpen('edit') ? 'on' : ''}`} onClick={() => setOpen(isOpen('edit') ? null : { id: key.id, what: 'edit' })} aria-expanded={isOpen('edit')}>Edit</button>
                  <button type="button" className={`akp-btn sm ${isOpen('rotate') ? 'on' : ''}`} onClick={() => setOpen(isOpen('rotate') ? null : { id: key.id, what: 'rotate' })} aria-expanded={isOpen('rotate')}>Rotate</button>
                  <button type="button" className="akp-btn sm" onClick={() => setEmbedding(key)}>Embedding</button>
                  <button type="button" className="akp-btn sm" onClick={() => setWebhook(key)}>Webhook</button>
                  <button type="button" className="akp-btn sm" onClick={() => change(key, { disabled: !key.disabled }, `${key.name} ${key.disabled ? 'enabled' : 'disabled'}.`)}>{key.disabled ? 'Enable' : 'Disable'}</button>
                  <button type="button" className="akp-btn sm danger" onClick={() => remove(key)}>Delete</button>
                </div>
              </div>
              {isOpen('usage') && (usage && usage.key.id === key.id ? <UsageChart usage={usage} /> : <p className="akp-muted">Loading usage…</p>)}
              {isOpen('rotate') && (
                <div className="akp-rotate">
                  <p>A new secret replaces this key's. Keep the old one working while the website switches:</p>
                  <div className="akp-row">{GRACE.map(([hours, label]) => <button key={hours} type="button" className={`akp-btn sm ${hours === 24 ? 'primary' : ''}`} onClick={() => rotate(key, hours)}>{label}</button>)}</div>
                </div>
              )}
              {isOpen('edit') && (
                <KeyForm admin={admin} scopes={data.scopes || []} users={users} submitLabel="Save" onCancel={() => setOpen(null)}
                  initial={{ owner: key.owner || '', scopes: key.scopes, folders: (key.folders || []).join(', '), allowedIps: (key.allowedIps || []).join(', '),
                    expiresInDays: key.expiresAt ? String(Math.max(1, Math.ceil((Date.parse(key.expiresAt) - Date.now()) / DAY))) : '',
                    ratePerMinute: key.ratePerMinute || '', quotaPerDay: key.quotaPerDay || '' }}
                  onSubmit={(form) => change(key, payloadOf(form, false), `${key.name} saved.`)} />
              )}
            </div>
          );
        })}
      </div>
      <details className="akp-howto">
        <summary>How a website uses a key</summary>
        <p>1. From the website's <b>server</b> (the key stays there), scope <code>reports</code>:</p>
        <pre>{`curl -H "X-API-Key: mrk_…" "${window.location.origin}/generate/KFS_FAL.pdf?Identifier=123" -o letter.pdf`}</pre>
        <p>2. For a link or button in a browser, scope <code>links</code>: the server asks for a signed link (valid a few minutes):</p>
        <pre>{`POST ${window.location.origin}/api/v1/links
X-API-Key: mrk_…
{"report": "KFS_FAL", "format": "pdf", "parameters": {"Identifier": "123"}, "expiresInSeconds": 300}`}</pre>
        <p>3. The public API v1: <code>GET /api/v1/reports</code>, <code>POST /api/v1/reports/&lt;ID&gt;/run</code>, or <code>/jobs</code> for big reports (webhook when done). Description: <a href="/api/v1/openapi.json" target="_blank" rel="noreferrer">/api/v1/openapi.json</a>.</p>
        <p>4. Changing a key: <b>Rotate</b> gives a new secret and keeps the old one working for the time you choose, so the website can switch without a gap. Over its limit, a call gets 429 with <code>Retry-After</code>.</p>
      </details>
    </div>
  );
}
