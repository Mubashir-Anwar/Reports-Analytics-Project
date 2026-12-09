// Admin → AI: the model server the organisation runs itself (Ask AI), the outside MCP servers the assistant may use
// (and which rights may use each), and this service as an MCP server for outside AI tools (with an API key).
// GET / PUT /api/admin/ai, POST /api/admin/ai/test, /api/admin/ai/mcp-servers…
import { useCallback, useEffect, useState } from 'react';
import { request } from '../api.js';

const RIGHTS = [['admin', 'Admin'], ['designer', 'Designer'], ['query', 'Query'], ['views', 'Create views'], ['edit', 'Edit data'], ['ai', 'Ask AI'],
  ['server', 'Report Server'], ['analytics', 'Analytics'], ['python', 'Python'], ['pipelines', 'Pipelines'], ['runner', 'Run reports']];
const RIGHT_NAME = Object.fromEntries(RIGHTS);
const STYLE_HELP = {
  ollama: 'Ollama: the address is like http://127.0.0.1:11434 (the server calls /api/chat).',
  openai: 'The OpenAI-style chat API of LM Studio, llama.cpp server, vLLM and most local model servers: the address is like http://127.0.0.1:1234 (the server calls /v1/chat/completions).',
};
const EMPTY_SERVER = { name: '', url: '', token: '', rights: ['admin'], enabled: true };

export default function AiTab({ notify }) {
  const [data, setData] = useState(null);
  const [draft, setDraft] = useState({});
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [test, setTest] = useState(null);

  const load = useCallback(() => request('/api/admin/ai').then((value) => { setData(value); setDraft({}); setError(''); })
    .catch((failure) => setError(failure.message)), []);
  useEffect(() => { load(); }, [load]);

  if (error) return <section className="card"><p className="muted">{error}</p></section>;
  if (!data) return <section className="card"><p className="muted">Loading…</p></section>;

  const value = (key) => (key in draft ? draft[key] : data[key]);
  const set = (key) => (e) => setDraft({ ...draft, [key]: e.target.type === 'checkbox' ? e.target.checked : e.target.value });
  const dirty = Object.keys(draft).length > 0;

  const save = async () => {
    setBusy(true);
    try {
      const body = { ...draft };
      ['maxSteps', 'timeoutSeconds', 'temperature'].forEach((k) => { if (k in body) body[k] = Number(body[k]); });
      const saved = await request('/api/admin/ai', { method: 'PUT', body });
      setData({ ...data, ...saved }); setDraft({});
      notify('AI settings saved.', 'ok');
    } catch (failure) { notify(failure.message, 'error'); } finally { setBusy(false); }
  };
  const runTest = async () => {
    setTest({ busy: true });
    try { setTest(await request('/api/admin/ai/test', { method: 'POST', body: {} })); } catch (failure) { setTest({ ok: false, error: failure.message }); }
  };

  return (
    <div className="ai-admin">
      <section className="card">
        <p className="eyebrow">Ask AI</p>
        <h2>Model server</h2>
        <p className="muted">
          The assistant runs on a model your organisation hosts (a local model server); questions and data do not leave your
          network unless the address points outside it. It answers only with what the person asking may see: their reports
          (folder permissions), the Query databases when they have the Query right, and nothing they have no right for.
          People need the <b>Ask AI</b> right (Users &amp; rights).
        </p>
        <label className="ai-switch"><input type="checkbox" checked={Boolean(value('enabled'))} onChange={set('enabled')} /> Ask AI is on</label>
        <div className="grid-2">
          <label className="field"><span>Server type</span>
            <select value={value('style')} onChange={set('style')}>
              <option value="ollama">Ollama</option>
              <option value="openai">OpenAI-style chat API</option>
            </select>
          </label>
          <label className="field"><span>Address</span><input value={value('url')} onChange={set('url')} placeholder="http://127.0.0.1:11434" /></label>
          <label className="field"><span>Model</span><input value={value('model')} onChange={set('model')} placeholder="llama3.1, qwen2.5:14b…" /></label>
          <label className="field"><span>Key (only if the server asks for one) {data.apiKeySet && <small className="muted">· set</small>}</span>
            <input type="password" autoComplete="new-password" value={draft.apiKey ?? ''} onChange={set('apiKey')} placeholder={data.apiKeySet ? 'Leave empty to keep it' : 'None'} />
          </label>
          <label className="field"><span>Steps per question (tool calls)</span><input type="number" min="1" max="12" value={value('maxSteps')} onChange={set('maxSteps')} /></label>
          <label className="field"><span>Time-out per model call (seconds)</span><input type="number" min="10" max="600" value={value('timeoutSeconds')} onChange={set('timeoutSeconds')} /></label>
        </div>
        <p className="muted small">{STYLE_HELP[value('style')]} Pick a model that supports tool calling (e.g. llama3.1, qwen2.5, mistral-nemo).</p>
        <div className="ai-actions">
          <button type="button" className="btn primary" disabled={!dirty || busy} onClick={save}>{busy ? 'Saving…' : 'Save'}</button>
          {data.apiKeySet && <button type="button" className="btn" disabled={busy} onClick={() => setDraft({ ...draft, apiKey: '' })} title="Saved with the next Save">Remove key</button>}
          <button type="button" className="btn" disabled={dirty || test?.busy} onClick={runTest} title={dirty ? 'Save first' : 'Ask the model one short question'}>Test the model</button>
          {test && !test.busy && (test.ok
            ? <span className="ai-ok">Answered: “{test.reply}”</span>
            : <span className="err" role="alert">{test.error}</span>)}
        </div>
      </section>

      <section className="card">
        <p className="eyebrow">Rights</p>
        <h2>What the assistant may look at</h2>
        <p className="muted">Each tool is offered only to people with one of its rights, and checks the right again when it runs. Every question is in the audit trail (“ai.ask”, with the tools used; not the question or the data).</p>
        <table className="ai-tools">
          <thead><tr><th>Tool</th><th>Who</th><th>What it does</th></tr></thead>
          <tbody>{data.tools.map((t) => (
            <tr key={t.name}><td><code>{t.name}</code></td><td>{t.rights.map((r) => RIGHT_NAME[r] || r).join(' or ')}{t.alsoNeeds?.length > 0 && ` + ${t.alsoNeeds.map((r) => RIGHT_NAME[r] || r).join(' + ')}`}{t.forKeys && <small className="muted"> · API keys (MCP)</small>}{t.proposes && <small className="muted"> · proposes a change: the person presses Yes</small>}</td><td>{t.description}</td></tr>
          ))}</tbody>
        </table>
      </section>

      <McpServers servers={data.mcpServers} notify={notify} reload={load} />
      <McpEndpoint on={Boolean(value('mcpServer'))} onToggle={set('mcpServer')} dirty={dirty} />
    </div>
  );
}

function McpServers({ servers, notify, reload }) {
  const [form, setForm] = useState(null);          // null | {id?, ...fields}
  const [busy, setBusy] = useState(false);
  const [tested, setTested] = useState({});

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    try {
      const { id, tokenSet: _t, createdBy: _c, ...body } = form;
      if (id && !body.token) delete body.token;
      await request(id ? `/api/admin/ai/mcp-servers/${id}` : '/api/admin/ai/mcp-servers', { method: id ? 'PUT' : 'POST', body });
      notify(id ? 'MCP server saved.' : 'MCP server added.', 'ok');
      setForm(null); reload();
    } catch (failure) { notify(failure.message, 'error'); } finally { setBusy(false); }
  };
  const remove = async (server) => {
    if (!window.confirm(`Remove the MCP server “${server.name}”? The assistant stops using its tools.`)) return;
    try { await request(`/api/admin/ai/mcp-servers/${server.id}`, { method: 'DELETE' }); notify('MCP server removed.', 'ok'); reload(); }
    catch (failure) { notify(failure.message, 'error'); }
  };
  const check = async (server) => {
    setTested({ ...tested, [server.id]: { busy: true } });
    try { setTested((now) => ({ ...now, [server.id]: {} })); const result = await request(`/api/admin/ai/mcp-servers/${server.id}/test`, { method: 'POST', body: {} }); setTested((now) => ({ ...now, [server.id]: result })); }
    catch (failure) { setTested((now) => ({ ...now, [server.id]: { ok: false, error: failure.message } })); }
  };
  const toggleRight = (right) => setForm({ ...form, rights: form.rights.includes(right) ? form.rights.filter((r) => r !== right) : [...form.rights, right] });

  return (
    <section className="card">
      <p className="eyebrow">MCP</p>
      <h2>Outside MCP servers the assistant may use</h2>
      <p className="muted">An MCP server offers tools (a ticket system, a file store, a weather service…). Add its address; its tools are offered to people with one of the rights you choose. Only the Streamable HTTP transport is supported.</p>
      {servers.length === 0 && !form && <p className="muted">None yet.</p>}
      {servers.length > 0 && (
        <ul className="ai-servers">
          {servers.map((s) => {
            const t = tested[s.id];
            return (
              <li key={s.id}>
                <div className="ai-server-head">
                  <b>{s.name}</b>{!s.enabled && <span className="muted"> · off</span>}
                  <code>{s.url}</code>
                  <span className="muted small">For: {s.rights.map((r) => RIGHT_NAME[r] || r).join(', ')}{s.tokenSet ? ' · token set' : ''}</span>
                </div>
                <div className="ai-actions">
                  <button type="button" className="btn sm" onClick={() => check(s)} disabled={t?.busy}>Test</button>
                  <button type="button" className="btn sm" onClick={() => setForm({ ...s, token: '' })}>Edit</button>
                  <button type="button" className="btn sm" onClick={() => remove(s)}>Remove</button>
                </div>
                {t && t.ok && <p className="ai-ok small">{t.tools.length} tool{t.tools.length === 1 ? '' : 's'}: {t.tools.map((x) => x.name).join(', ') || 'none'}</p>}
                {t && t.ok === false && <p className="err small" role="alert">{t.error}</p>}
              </li>
            );
          })}
        </ul>
      )}
      {form ? (
        <form className="ai-server-form" onSubmit={submit}>
          <div className="grid-2">
            <label className="field"><span>Name</span><input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} maxLength={64} required placeholder="e.g. Tickets" /></label>
            <label className="field"><span>Address</span><input value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} required placeholder="http://10.0.0.5:8080/mcp" /></label>
            <label className="field"><span>Token (sent as Authorization: Bearer) {form.tokenSet && <small className="muted">· set</small>}</span>
              <input type="password" autoComplete="new-password" value={form.token} onChange={(e) => setForm({ ...form, token: e.target.value })} placeholder={form.tokenSet ? 'Leave empty to keep it' : 'None'} />
            </label>
            <label className="ai-switch"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> On</label>
          </div>
          <fieldset className="ai-rights"><legend>Who may use its tools</legend>
            {RIGHTS.map(([id, label]) => (
              <label key={id}><input type="checkbox" checked={form.rights.includes(id)} onChange={() => toggleRight(id)} /> {label}</label>
            ))}
          </fieldset>
          <div className="ai-actions">
            <button type="submit" className="btn primary" disabled={busy || form.rights.length === 0}>{form.id ? 'Save' : 'Add'}</button>
            <button type="button" className="btn" onClick={() => setForm(null)}>Cancel</button>
          </div>
        </form>
      ) : (
        <button type="button" className="btn" onClick={() => setForm({ ...EMPTY_SERVER })}>+ Add an MCP server</button>
      )}
    </section>
  );
}

function McpEndpoint({ on, onToggle, dirty }) {
  const url = `${window.location.origin}/mcp`;
  const config = JSON.stringify({ mcpServers: { reports: { type: 'http', url, headers: { Authorization: 'Bearer <API key from Admin → API keys>' } } } }, null, 2);
  const copy = () => navigator.clipboard?.writeText(config);
  return (
    <section className="card">
      <p className="eyebrow">MCP</p>
      <h2>This service as an MCP server</h2>
      <p className="muted">
        Outside AI tools that speak MCP can list and run reports here at <code>{url}</code> with an API key
        (Admin → API keys). They get the report tools only, within the key's folders, rate limit and allowed addresses;
        each call is in the run log and audit trail.
      </p>
      <label className="ai-switch"><input type="checkbox" checked={on} onChange={onToggle} /> The MCP server is on {dirty && <small className="muted">(Save above)</small>}</label>
      <div className="ai-config">
        <pre>{config}</pre>
        <button type="button" className="btn sm" onClick={copy}>Copy</button>
      </div>
    </section>
  );
}
