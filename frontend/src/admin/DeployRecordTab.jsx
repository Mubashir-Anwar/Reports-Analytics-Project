// /admin → Deployment record (super admins only; GET /api/admin/deploy-record, PUT …/notes, GET …/download?format=md|pdf).
// The service fills the record itself. Secrets are never shown: only "set" and a fingerprint to compare with the
// password manager's copy (python -m backend.app.deploy_record --fingerprint gives the fingerprint of a copy).
import { useCallback, useEffect, useState } from 'react';
import { request } from '../api.js';

const when = (value) => (value ? new Date(value).toLocaleString() : '—');
const day = (value) => (value ? new Date(value).toLocaleDateString() : '—');

function Table({ head, rows, empty }) {
  if (!rows.length) return <div className="empty">{empty}</div>;
  return (
    <div className="table-wrap">
      <table className="data">
        <thead><tr>{head.map((label) => <th key={label}>{label}</th>)}</tr></thead>
        <tbody>{rows.map((row, index) => <tr key={index}>{row.map((cell, column) => <td key={column}>{cell}</td>)}</tr>)}</tbody>
      </table>
    </div>
  );
}

function Section({ eyebrow, title, children, actions }) {
  return (
    <section className="card dr-section">
      <div className="card-head"><div><p className="eyebrow">{eyebrow}</p><h2>{title}</h2></div>{actions}</div>
      {children}
    </section>
  );
}

export default function DeployRecordTab({ notify }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [draft, setDraft] = useState({});
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => request('/api/admin/deploy-record').then((value) => { setData(value); setDraft({}); setError(''); })
    .catch((failure) => setError(failure.message)), []);
  useEffect(() => { load(); }, [load]);

  if (error) return <section className="card"><p className="muted">{error}</p></section>;
  if (!data) return <section className="card"><p className="muted">Loading…</p></section>;

  const s = data.service;
  const dirty = Object.keys(draft).length > 0;
  const saveNotes = async () => {
    setBusy(true);
    try {
      const notes = await request('/api/admin/deploy-record/notes', { method: 'PUT', body: { values: draft } });
      setData({ ...data, notes }); setDraft({});
      notify('Notes saved with the record.', 'ok');
    } catch (failure) { notify(failure.message, 'error'); } finally { setBusy(false); }
  };

  return (
    <div className="dr">
      <section className="card dr-intro">
        <div>
          <p className="eyebrow">Keep it safe</p>
          <h2>What you need to run, restore or move this service</h2>
          <p className="muted">Filled by the service itself. Secrets are never shown: compare each <b>fingerprint</b> with the copy in your password manager
            (<code>python -m backend.app.deploy_record --fingerprint</code> prints the fingerprint of a copy). Keep the download in the password manager or a restricted wiki — never in Git, e-mail or chat.</p>
        </div>
        <div className="dr-downloads">
          <a className="btn" href="/api/admin/deploy-record/download?format=md" download>⬇ Markdown</a>
          <a className="btn primary" href="/api/admin/deploy-record/download?format=pdf" download>⬇ PDF</a>
          <button type="button" className="btn sm" onClick={load}>↻ Refresh</button>
        </div>
      </section>

      {data.warnings.length > 0 && (
        <section className="card dr-warn" role="status">
          <h3>Needs attention</h3>
          <ul>{data.warnings.map((item) => <li key={item}>{item}</li>)}</ul>
        </section>
      )}

      <Section eyebrow="Service" title={`${s.server} · version ${s.version}`}>
        <dl className="dr-facts">
          {[['Build (commit)', s.commit ? <code>{s.commit.slice(0, 12)}</code> : 'unknown'], ['System database', s.storage], ['Platform', s.platform],
            ['Python', s.python], ['This server started', when(s.startedAt)], ['Record made', when(data.generatedAt)]]
            .map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
        </dl>
      </Section>

      <Section eyebrow="Secrets" title="Settings to keep in the password manager">
        <Table head={['Setting', 'State', 'Fingerprint', 'Why', 'If lost']} empty="None"
          rows={data.secrets.map((item) => [<code key="n">{item.name}</code>,
            <span key="s" className={`status-chip ${item.set ? 'ok' : ''}`}>{item.set ? 'Set' : 'Not set'}</span>,
            item.set ? <code key="f" className="dr-print">{item.fingerprint}</code> : '—',
            <span key="w">{item.why}{item.shown && <><br /><small className="muted">{item.shown}</small></>}</span>, item.ifLost])} />
      </Section>

      <Section eyebrow="Data" title="Data sources">
        <Table head={['Name', 'Type', 'Where', 'Database', 'Password kept in', 'Parts']} empty="No data sources yet."
          rows={data.dataSources.map((item) => [<b key="n">{item.name}</b>, item.type, <code key="w">{item.where}</code>, item.database || '—', item.kept, item.area])} />
      </Section>

      <Section eyebrow="Other systems" title="API keys">
        <Table head={['Name', 'Owner', 'Scopes', 'Folders', 'Addresses', 'Created', 'Expires', 'Last used']} empty="No API keys."
          rows={data.apiKeys.map((item) => [<b key="n">{item.name}{item.disabled && <small className="muted"> (disabled)</small>}</b>, item.owner, item.scopes,
            item.folders, item.addresses, day(item.createdAt), item.expiresAt ? day(item.expiresAt) : 'never', item.lastUsedAt ? day(item.lastUsedAt) : 'never'])} />
        <p className="muted dr-note">The keys themselves are only on the systems that use them.</p>
      </Section>

      <div className="dr-two">
        <Section eyebrow="People" title="Super admins">
          <Table head={['User', 'Recovery codes left', 'State']} empty="No super admin."
            rows={data.superAdmins.map((item) => [<b key="u">{item.username}</b>, item.codesLeft, item.disabled ? 'Disabled' : 'Active'])} />
        </Section>
        <Section eyebrow="Backups" title="Latest backups">
          <Table head={['Made', 'Size', 'Why']} empty="No backup yet."
            rows={data.backups.latest.map((item) => [when(item.createdAt), `${(item.bytes / 1048576).toFixed(1)} MB`, item.reason])} />
          {data.backups.folder && <p className="muted dr-note">Folder: <code>{data.backups.folder}</code></p>}
        </Section>
      </div>

      <Section eyebrow="Capacity" title="Limits chosen (the rest use their defaults)">
        <Table head={['Limit', 'Value', 'From']} empty="Every limit uses its default."
          rows={data.limits.map((item) => [item.label, `${typeof item.value === 'number' ? item.value.toLocaleString() : item.value} ${item.unit || ''}`, item.source])} />
      </Section>

      <Section eyebrow="Your notes" title="What the service cannot know"
        actions={<button type="button" className="btn primary" disabled={!dirty || busy} onClick={saveNotes}>{busy ? 'Saving…' : 'Save notes'}</button>}>
        {data.notes.updatedAt && <p className="muted dr-note">Last saved {when(data.notes.updatedAt)} by {data.notes.updatedBy}</p>}
        <div className="dr-notes">
          {data.notes.fields.map((field) => (
            <label key={field.key} className="field">
              <span>{field.label}</span>
              <textarea rows={2} maxLength={1000} placeholder={field.help} value={draft[field.key] ?? field.value}
                onChange={(event) => setDraft({ ...draft, [field.key]: event.target.value })} />
            </label>
          ))}
        </div>
        <p className="muted dr-note">No passwords here: the notes say <i>where</i> things are kept, not what they are.</p>
      </Section>

      <Section eyebrow="History" title="Every start of the service">
        <Table head={['Started', 'Server', 'Version', 'What changed since its last start']} empty="No start recorded yet."
          rows={data.history.map((item) => [when(item.startedAt), item.server, item.version,
            item.changes?.length ? (
              <ul key="c" className="dr-changes">{item.changes.map((change) => (
                <li key={change.name} className={change.secret ? 'is-secret' : ''}>
                  <code>{change.name}</code>: {change.before} → <b>{change.after}</b>{change.secret && <span className="status-chip warn">secret</span>}
                </li>))}
              </ul>) : <span className="muted">{item === data.history[data.history.length - 1] ? 'First start recorded' : 'Nothing'}</span>])} />
      </Section>
    </div>
  );
}
