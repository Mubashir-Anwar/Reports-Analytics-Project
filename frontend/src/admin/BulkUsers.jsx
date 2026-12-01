// /admin → Users → Add many: a table of new accounts, each row with its own rights. Rows come from typing, from cells
// pasted out of a spreadsheet, or from a CSV file. "Check" asks the server about every row without creating anything;
// "Create" makes the good rows and reports the others. Generated passwords are shown once, to copy or save as a CSV.
import { useMemo, useRef, useState } from 'react';
import { api } from '../api.js';
import { readTable, rowsFromTable, saveText, toCsv } from './bulkUsers.js';

const SHORT = { admin: 'Admin', designer: 'Designer', query: 'Query', server: 'Server', analytics: 'Analytics', python: 'Python', pipelines: 'Pipelines', runner: 'URL runs' };
const LIMIT = 200;
let seq = 0;
const blank = (rights) => ({ key: `r${seq++}`, username: '', fullName: '', email: '', phone: '', password: '', rights: [...rights], superAdmin: false, note: '' });
const filled = (row) => ['username', 'fullName', 'email', 'phone', 'password'].some((k) => String(row[k] || '').trim());

function RightChips({ rights, superAdmin, allRights, canGrantAdmin, onChange, label }) {
  return (
    <div className="bu-rights" role="group" aria-label={label}>
      {allRights.map((right) => {
        const on = superAdmin || rights.includes(right.id);
        const locked = superAdmin || (right.id === 'admin' && !canGrantAdmin);
        return (
          <button key={right.id} type="button" className={`bu-right ${on ? 'on' : ''}`} aria-pressed={on} disabled={locked} title={right.label}
            onClick={() => onChange(on ? rights.filter((r) => r !== right.id) : [...rights, right.id])}>{SHORT[right.id] || right.label}</button>
        );
      })}
    </div>
  );
}

export default function BulkUsers({ allRights, isSuper, notify, onCreated }) {
  const [defaults, setDefaults] = useState(['runner', 'server']);
  const [rows, setRows] = useState(() => [blank(['runner', 'server']), blank(['runner', 'server']), blank(['runner', 'server'])]);
  const [results, setResults] = useState({});         // row key → { status, field, message, password }
  const [checked, setChecked] = useState(false);      // the server has seen these rows as they are
  const [busy, setBusy] = useState('');
  const [requireEmail, setRequireEmail] = useState(true);
  const [done, setDone] = useState(null);             // the rows created (with generated passwords)
  const file = useRef(null);

  const used = rows.filter(filled);
  const set = (key, patch) => { setRows((list) => list.map((r) => (r.key === key ? { ...r, ...patch } : r))); setChecked(false); setResults((res) => { const next = { ...res }; delete next[key]; return next; }); };
  const addRows = (more) => {
    setRows((list) => {
      const kept = list.filter(filled);
      const next = [...kept, ...more.map((r) => ({ ...blank(defaults), ...r, key: `r${seq++}` }))].slice(0, LIMIT);
      return next.length ? [...next, ...(next.length < LIMIT ? [blank(defaults)] : [])] : [blank(defaults)];
    });
    setChecked(false); setResults({});
  };
  const fromText = (text) => {
    const parsed = rowsFromTable(readTable(text), { allRights, defaultRights: defaults });
    if (!parsed.length) { notify('Nothing to read there: one account per line, e.g. username, full name, e-mail.', 'error'); return; }
    addRows(parsed);
    notify(`${parsed.length} row${parsed.length === 1 ? '' : 's'} read${parsed.length > LIMIT ? ` (only the first ${LIMIT} kept)` : ''}. Check them, then create.`);
  };
  // cells pasted from a spreadsheet into a username box: one row per line
  const pasted = (event) => {
    const text = event.clipboardData?.getData('text/plain') || '';
    if (!/[\t\n]/.test(text.trim())) return;
    event.preventDefault();
    fromText(text);
  };
  const problems = useMemo(() => rows.filter((r) => filled(r) && (r.note || (!r.superAdmin && !r.rights.length))), [rows]);

  const payload = (list) => ({
    requireEmail,
    users: list.map((r) => ({ username: r.username.trim(), fullName: r.fullName.trim(), email: r.email.trim(), phone: r.phone.trim(),
      password: r.password, rights: r.superAdmin ? allRights.map((x) => x.id) : r.rights, superAdmin: Boolean(r.superAdmin) })),
  });
  const send = async (dryRun) => {
    if (!used.length) { notify('Add at least one account first.', 'error'); return; }
    setBusy(dryRun ? 'check' : 'create');
    try {
      const answer = await api.createUsers({ ...payload(used), dryRun });
      const byKey = Object.fromEntries(answer.results.map((res, i) => [used[i].key, res]));
      setResults(byKey);
      if (dryRun) {
        setChecked(true);
        notify(answer.failed ? `${answer.failed} of ${used.length} rows need a change (in red).` : `All ${used.length} rows are ready to create.`, answer.failed ? 'error' : 'ok');
      } else {
        const made = used.filter((r) => byKey[r.key]?.status === 'created').map((r) => ({ ...r, password: byKey[r.key].password || '', generated: Boolean(byKey[r.key].password) }));
        if (made.length) {
          setDone(made);
          setRows((list) => { const left = list.filter((r) => filled(r) && byKey[r.key]?.status !== 'created'); return left.length ? [...left, blank(defaults)] : [blank(defaults)]; });
          onCreated?.();
        }
        setChecked(false);
        notify(`${answer.created} account${answer.created === 1 ? '' : 's'} created${answer.failed ? `; ${answer.failed} not (still in the table, in red)` : ''}.`, answer.failed ? 'error' : 'ok');
      }
    } catch (error) { notify(error.message, 'error'); } finally { setBusy(''); }
  };

  const template = () => saveText('new-users.csv', toCsv(['username', 'full name', 'email', 'phone', 'rights', 'password'], [
    ['ali.khan', 'Ali Khan', 'ali.khan@company.com', '+92 300 1234567', 'designer; query; server', ''],
    ['sara.ahmed', 'Sara Ahmed', 'sara.ahmed@company.com', '', 'server; runner', ''],
  ]));
  const saveDone = () => saveText('new-accounts.csv', toCsv(['username', 'full name', 'email', 'rights', 'first password'],
    done.map((r) => [r.username, r.fullName, r.email, r.superAdmin ? 'super admin' : r.rights.join('; '), r.generated ? r.password : '(the one you typed)'])));
  const copyDone = () => {
    navigator.clipboard?.writeText(done.map((r) => `${r.username}\t${r.generated ? r.password : '(the one you typed)'}`).join('\n'));
    notify('Copied: username and first password, one per line.');
  };

  const status = (row) => {
    const res = results[row.key];
    if (!filled(row)) return null;
    if (row.note) return <span className="bu-bad" title={row.note}>✕ {row.note}</span>;
    if (!row.superAdmin && !row.rights.length) return <span className="bu-bad">✕ no right ticked</span>;
    if (!res) return <span className="bu-wait">{checked ? '' : 'not checked'}</span>;
    if (res.status === 'error') return <span className="bu-bad" title={res.message}>✕ {res.message}</span>;
    return <span className="bu-ok">✓ ready</span>;
  };
  const badField = (row, name) => results[row.key]?.status === 'error' && results[row.key]?.field === name;

  return (
    <section className="card bu" aria-label="Add many users">
      <div className="card-head">
        <div><p className="eyebrow">Accounts</p><h2>Add many users</h2>
          <p className="muted">One row per account, each with its own rights. Type them, paste cells from a spreadsheet into a username box, or read a CSV file. Leave the password empty and a strong one is made; everyone chooses their own at the first sign-in.</p></div>
        <div className="row">
          <button type="button" className="btn" onClick={template} title="A CSV with the columns this page reads">⤓ CSV template</button>
          <button type="button" className="btn" onClick={() => file.current?.click()}>⇪ Read a CSV…</button>
          <input ref={file} type="file" accept=".csv,.tsv,.txt,text/csv,text/plain" hidden
            onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = ''; if (!f) return; if (f.size > 2_000_000) { notify('That file is over 2 MB.', 'error'); return; } fromText(await f.text()); }} />
        </div>
      </div>

      {done && (
        <div className="bu-done" role="status">
          <b>✓ {done.length} account{done.length === 1 ? '' : 's'} created.</b>
          <span>{done.some((r) => r.generated) ? 'The generated passwords are shown only now: save or copy them and give each person theirs.' : 'They sign in with the password you typed and choose their own.'}</span>
          <div className="bu-done-list">
            {done.map((r) => <span key={r.key}><b>{r.username}</b>{r.generated && <code>{r.password}</code>}</span>)}
          </div>
          <div className="row">
            <button type="button" className="btn primary" onClick={saveDone}>⤓ Save as CSV</button>
            <button type="button" className="btn" onClick={copyDone}>⎘ Copy</button>
            <button type="button" className="btn quiet" onClick={() => setDone(null)}>Done</button>
          </div>
        </div>
      )}

      <div className="bu-defaults">
        <span>Rights for new rows</span>
        <RightChips rights={defaults} superAdmin={false} allRights={allRights} canGrantAdmin={isSuper} onChange={setDefaults} label="Rights for new rows" />
        <button type="button" className="btn sm" disabled={!used.length} onClick={() => { setRows((list) => list.map((r) => (r.superAdmin ? r : { ...r, rights: [...defaults], note: '' }))); setChecked(false); setResults({}); }}
          title="Give every row these rights">Use for every row</button>
        <label className="bu-email"><input type="checkbox" checked={requireEmail} onChange={(e) => { setRequireEmail(e.target.checked); setChecked(false); }} /> E-mail needed</label>
      </div>

      <div className="bu-wrap">
        <table className="bu-table">
          <thead>
            <tr><th>#</th><th>Username</th><th>Full name</th><th>E-mail</th><th>Phone</th><th>First password</th><th>Rights</th>{isSuper && <th title="Every right, manages administrators">Super</th>}<th>Check</th><th aria-label="Remove" /></tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={row.key} className={results[row.key]?.status === 'error' || row.note ? 'bad' : results[row.key]?.status === 'ok' ? 'ok' : ''}>
                <td className="bu-n">{index + 1}</td>
                <td><input value={row.username} onChange={(e) => set(row.key, { username: e.target.value })} onPaste={pasted} placeholder={index === 0 ? 'ali.khan' : ''} maxLength={64}
                  aria-label={`Row ${index + 1} username`} aria-invalid={badField(row, 'username') || undefined} autoComplete="off" /></td>
                <td><input value={row.fullName} onChange={(e) => set(row.key, { fullName: e.target.value })} maxLength={120} aria-label={`Row ${index + 1} full name`} autoComplete="off" /></td>
                <td><input type="email" value={row.email} onChange={(e) => set(row.key, { email: e.target.value })} aria-label={`Row ${index + 1} e-mail`}
                  aria-invalid={badField(row, 'email') || undefined} autoComplete="off" /></td>
                <td><input value={row.phone} onChange={(e) => set(row.key, { phone: e.target.value })} aria-label={`Row ${index + 1} phone`} aria-invalid={badField(row, 'phone') || undefined} autoComplete="off" /></td>
                <td><input type="password" value={row.password} onChange={(e) => set(row.key, { password: e.target.value })} placeholder="made for you" aria-label={`Row ${index + 1} first password`} autoComplete="new-password" /></td>
                <td><RightChips rights={row.rights} superAdmin={row.superAdmin} allRights={allRights} canGrantAdmin={isSuper} onChange={(rights) => set(row.key, { rights, note: '' })} label={`Row ${index + 1} rights`} /></td>
                {isSuper && <td className="bu-c"><input type="checkbox" checked={row.superAdmin} onChange={(e) => set(row.key, { superAdmin: e.target.checked })} aria-label={`Row ${index + 1} super admin`} /></td>}
                <td className="bu-status">{status(row)}</td>
                <td><button type="button" className="bu-x" aria-label={`Remove row ${index + 1}`} onClick={() => { setRows((list) => (list.length > 1 ? list.filter((r) => r.key !== row.key) : [blank(defaults)])); setChecked(false); }}>×</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="bu-foot">
        <button type="button" className="btn" disabled={rows.length >= LIMIT} onClick={() => setRows((list) => [...list, blank(defaults)])}>＋ Row</button>
        <button type="button" className="btn quiet" disabled={!used.length} onClick={() => { setRows([blank(defaults)]); setResults({}); setChecked(false); }}>Clear</button>
        <span className="grow" />
        <span className="muted small">{used.length} account{used.length === 1 ? '' : 's'}{problems.length ? ` · ${problems.length} to fix` : ''} · at most {LIMIT}</span>
        <button type="button" className="btn" disabled={!used.length || Boolean(busy)} onClick={() => send(true)}>{busy === 'check' ? 'Checking…' : '✓ Check'}</button>
        <button type="button" className="btn primary" disabled={!used.length || Boolean(busy) || problems.length > 0} onClick={() => send(false)}
          title={checked ? 'Create the rows marked ready' : 'Creates the good rows; the others stay here with the reason'}>{busy === 'create' ? 'Creating…' : `Create ${used.length || ''} user${used.length === 1 ? '' : 's'}`}</button>
      </div>
    </section>
  );
}
