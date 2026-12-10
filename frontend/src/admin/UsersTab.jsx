import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api.js';
import { Notice, formatWhen } from '../portal/Shell.jsx';
import PasswordInput from '../shared/PasswordInput.jsx';
import BulkUsers from './BulkUsers.jsx';

const RIGHT_HELP = {
  admin: 'Users, API keys, data sources, logs',
  designer: 'Build, preview and publish reports',
  query: 'Query workspace: browse data sources and try MongoDB / SQL queries (read-only)',
  views: 'Create views: Query may add a view (a saved query) to a database. Needs Query too',
  edit: 'Edit data: Query may change a field of a MongoDB document from the result grid (recorded in the audit trail). Needs Query too',
  ai: 'Ask AI: the assistant answers with what this person may see (their reports, data sources and rights)',
  server: 'Report Server: folders, run, schedules (folder permissions apply)',
  analytics: 'Dashboards and models',
  pipelines: 'Pipelines (ETL / ELT) in Analytics: steps that clean, join and group datasets into a new one (needs Analytics too; Python steps need Python)',
  python: 'Python scripts in Analytics: clean and model data with pandas, scikit-learn, scipy (needs Analytics too)',
  runner: 'Running reports by URL (/generate, /reports, collections)',
};
const DEFAULT_RIGHTS = [{ id: 'admin', label: 'Admin' }, { id: 'designer', label: 'Designer' }, { id: 'query', label: 'Query' }, { id: 'views', label: 'Create views' }, { id: 'edit', label: 'Edit data' }, { id: 'ai', label: 'Ask AI' }, { id: 'server', label: 'Report Server' },
  { id: 'analytics', label: 'Analytics' }, { id: 'python', label: 'Python scripts' }, { id: 'pipelines', label: 'Pipelines (ETL)' }, { id: 'runner', label: 'Run reports by URL' }];
const LEVEL_LABEL = { none: 'None', run: 'Run', manage: 'Manage' };
const EMPTY_FORM = { username: '', fullName: '', email: '', phone: '', password: '', rights: ['runner'], superAdmin: false };

/** Ticks for the rights; a super admin has all of them, so the ticks are shown on and locked. */
function RightsPicker({ rights, superAdmin, allRights, canGrantAdmin, onChange, compact }) {
  return (
    <div className={`rights ${compact ? 'compact' : ''}`} role="group" aria-label="Rights">
      {allRights.map((right) => {
        const locked = superAdmin || (right.id === 'admin' && !canGrantAdmin);
        return (
          <label key={right.id} className={`right-chip ${superAdmin || rights.includes(right.id) ? 'on' : ''}`} title={RIGHT_HELP[right.id]}>
            <input type="checkbox" checked={superAdmin || rights.includes(right.id)} disabled={locked}
              onChange={(e) => onChange(e.target.checked ? [...rights, right.id] : rights.filter((item) => item !== right.id))} />
            {right.label}
          </label>
        );
      })}
    </div>
  );
}

/** Asks the server, a moment after typing stops, whether a username / e-mail / phone is already used. */
function useTakenCheck(values, exceptUser = '') {
  const [answer, setAnswer] = useState({});
  const timer = useRef(null);
  const key = JSON.stringify([values, exceptUser]);
  useEffect(() => {
    clearTimeout(timer.current);
    const asked = Object.fromEntries(Object.entries(values).filter(([, value]) => String(value || '').trim()));
    if (!Object.keys(asked).length) { setAnswer({}); return undefined; }
    timer.current = setTimeout(() => {
      api.usersAvailable({ ...asked, exceptUser }).then(setAnswer).catch(() => setAnswer({}));
    }, 350);
    return () => clearTimeout(timer.current);
  }, [key]); // eslint-disable-line react-hooks/exhaustive-deps
  return answer;
}

function FieldNote({ check, takenText }) {
  if (!check) return null;
  if (check.taken) return <small className="field-bad" role="alert">✕ {takenText}</small>;
  if (check.problem) return <small className="field-bad">✕ {check.problem}</small>;
  return <small className="field-ok">✓ free</small>;
}

/** Name, e-mail and phone of an existing user (opened from the list). */
function ContactEditor({ user, onSave, onClose }) {
  const [form, setForm] = useState({ fullName: user.fullName || '', email: user.email || '', phone: user.phone || '' });
  const check = useTakenCheck({ email: form.email === user.email ? '' : form.email, phone: form.phone === user.phone ? '' : form.phone }, user.username);
  const blocked = check.email?.taken || check.phone?.taken || check.email?.problem;
  return (
    <form className="contact-edit" onSubmit={(e) => { e.preventDefault(); if (!blocked) onSave(form); }}>
      <label className="field"><span>Full name</span><input value={form.fullName} onChange={(e) => setForm({ ...form, fullName: e.target.value })} maxLength={120} /></label>
      <label className="field"><span>E-mail</span><input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
        <FieldNote check={check.email} takenText="another account uses this e-mail" /></label>
      <label className="field"><span>Phone</span><input value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} placeholder="+92 300 1234567" />
        <FieldNote check={check.phone} takenText="another account uses this phone" /></label>
      <div className="row"><button className="btn sm primary" type="submit" disabled={blocked}>Save</button><button className="btn sm quiet" type="button" onClick={onClose}>Cancel</button></div>
    </form>
  );
}

/** Teams (user groups): folder permissions can be given to a whole team. */
function TeamsCard({ notify }) {
  const [groups, setGroups] = useState([]);
  const [users, setUsers] = useState([]);
  const [find, setFind] = useState('');
  useEffect(() => { api.users().then((data) => setUsers(data.users)).catch(() => setUsers([])); }, []);
  const [editing, setEditing] = useState(null);     // { groupId?, name, description, members }
  const load = useCallback(() => api.userGroups().then((data) => setGroups(data.groups)).catch((error) => notify(error.message, 'error')), [notify]);
  useEffect(() => { load(); }, [load]);
  const save = async (event) => {
    event.preventDefault();
    try {
      await (editing.groupId ? api.updateUserGroup(editing.groupId, editing) : api.createUserGroup(editing));
      notify(`Team ${editing.name} saved.`);
      setEditing(null);
      await load();
    } catch (error) { notify(error.message, 'error'); }
  };
  const remove = async (group) => {
    if (!window.confirm(`Delete the team ${group.name}? Its folder rules go too; the users stay.`)) return;
    try { await api.deleteUserGroup(group.groupId); notify(`Team ${group.name} deleted.`); await load(); }
    catch (error) { notify(error.message, 'error'); }
  };
  const toggle = (username) => setEditing({ ...editing, members: editing.members.includes(username) ? editing.members.filter((u) => u !== username) : [...editing.members, username] });
  return (
    <section className="card">
      <div className="card-head">
        <div><p className="eyebrow">Teams</p><h2>User groups</h2>
          <p className="muted">Put people in a team (Finance, Branch Karachi …) and give the team access to folders in Report Server → Permissions.</p></div>
        <button className="btn" onClick={() => setEditing({ name: '', description: '', members: [] })}>＋ New team</button>
      </div>
      {editing && (
        <form className="stack team-edit" onSubmit={save}>
          <div className="form-grid-2">
            <label className="field"><span>Name</span><input value={editing.name} onChange={(e) => setEditing({ ...editing, name: e.target.value })} maxLength={64} required autoFocus /></label>
            <label className="field"><span>Description</span><input value={editing.description || ''} onChange={(e) => setEditing({ ...editing, description: e.target.value })} maxLength={300} /></label>
          </div>
          <div className="field"><span>Members</span>
            <input type="search" className="team-find" value={find} onChange={(e) => setFind(e.target.value)} placeholder={`Find among ${users.length} users…`} aria-label="Find a user" />
            <div className="rights team-members">{users
              .filter((user) => editing.members.includes(user.username) || !find.trim() || `${user.username} ${user.fullName || ''} ${user.email || ''}`.toLowerCase().includes(find.trim().toLowerCase()))
              .sort((a, b) => Number(editing.members.includes(b.username)) - Number(editing.members.includes(a.username)))
              .slice(0, 120).map((user) => (
              <label key={user.username} className={`right-chip ${editing.members.includes(user.username) ? 'on' : ''}`}>
                <input type="checkbox" checked={editing.members.includes(user.username)} onChange={() => toggle(user.username)} />{user.fullName || user.username}
              </label>
            ))}</div>
          </div>
          <div className="row"><button className="btn primary" type="submit">Save team</button><button className="btn quiet" type="button" onClick={() => setEditing(null)}>Cancel</button></div>
        </form>
      )}
      <div className="stack">
        {!groups.length && !editing && <div className="empty">No teams yet.</div>}
        {groups.map((group) => (
          <div key={group.groupId} className="item">
            <div><strong>{group.name}</strong><small>{group.description || ''}{group.description ? ' · ' : ''}{group.members.length ? group.members.join(', ') : 'no members'}</small></div>
            <div className="row">
              <button className="btn sm" onClick={() => setEditing({ ...group })}>Edit</button>
              <button className="btn sm danger" onClick={() => remove(group)}>Delete</button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

/** Forgot-password requests that wait for an administrator, and the last ones. */
function ResetRequestsCard({ notify }) {
  const [data, setData] = useState({ requests: [], waiting: 0 });
  const [link, setLink] = useState(null);
  const load = useCallback(() => api.passwordResets().then(setData).catch((error) => notify(error.message, 'error')), [notify]);
  useEffect(() => { load(); }, [load]);
  const decide = async (item, decision) => {
    try {
      const result = await api.decidePasswordReset(item.resetId, decision);
      if (result.link) setLink(result);
      notify(decision === 'approve' ? `Approved: give ${item.username} the link.` : `Request of ${item.username} rejected.`);
      await load();
    } catch (error) { notify(error.message, 'error'); }
  };
  const recent = data.requests.slice(0, 8);
  return (
    <section className="card">
      <div className="card-head">
        <div><p className="eyebrow">Forgot password</p><h2>Reset requests {data.waiting > 0 && <span className="chip accent">{data.waiting} waiting</span>}</h2>
          <p className="muted">A user who forgot the password can ask on the sign-in page. Approve to get a one-time link (24 hours) to pass on; it never goes by e-mail from here.</p></div>
        <button className="btn" onClick={load}>Refresh</button>
      </div>
      {link && (
        <div className="notice ok">Link for <b>{link.username}</b> (works once, {link.hours} hours):
          <code className="block selectable">{link.link}</code>
          <div className="row"><button className="btn sm" onClick={() => navigator.clipboard?.writeText(link.link).then(() => notify('Link copied.'))}>Copy</button>
            <button className="btn sm quiet" onClick={() => setLink(null)}>Done</button></div>
        </div>
      )}
      <div className="stack">
        {!recent.length && <div className="empty">No requests.</div>}
        {recent.map((item) => (
          <div key={item.resetId} className="item">
            <div><strong>{item.fullName || item.username}</strong>
              <small>{{ email_code: 'e-mailed code', email_link: 'e-mailed link' }[item.method] || 'asks an administrator'} · {formatWhen(item.requestedAt)} · {item.status}{item.decidedBy ? ` by ${item.decidedBy}` : ''}{item.clientIp ? ` · from ${item.clientIp}` : ''}</small></div>
            {item.status === 'waiting' && item.method === 'admin_approval' && (
              <div className="row"><button className="btn sm primary" onClick={() => decide(item, 'approve')}>Approve</button>
                <button className="btn sm danger" onClick={() => decide(item, 'reject')}>Reject</button></div>
            )}
          </div>
        ))}
      </div>
    </section>
  );
}

/** "Request an account" from the sign-in page: approve (with the parts asked for, or changed) or reject. */
function AccountRequestsCard({ notify, onApproved }) {
  const [data, setData] = useState({ requests: [], waiting: 0, rights: [] });
  const [rights, setRights] = useState({});            // requestId -> the rights the admin will give
  const load = useCallback(() => api.accountRequests().then(setData).catch((error) => notify(error.message, 'error')), [notify]);
  useEffect(() => { load(); }, [load]);
  const pick = (item) => rights[item.requestId] || item.rights || [];
  const toggle = (item, id) => {
    const now = pick(item);
    setRights({ ...rights, [item.requestId]: now.includes(id) ? now.filter((r) => r !== id) : [...now, id] });
  };
  const decide = async (item, decision) => {
    try {
      if (decision === 'reject') {
        const reason = window.prompt(`Reject the request of ${item.username}? A short reason for the audit log (optional):`, '');
        if (reason === null) return;
        await api.decideAccountRequest(item.requestId, 'reject', { reason });
        notify(`Request of ${item.username} rejected.`);
      } else {
        await api.decideAccountRequest(item.requestId, 'approve', { rights: pick(item) });
        notify(`${item.username} can sign in now with the password they chose.`);
        onApproved?.();
      }
      await load();
    } catch (error) { notify(error.message, 'error'); }
  };
  const waiting = data.requests.filter((item) => item.status === 'waiting');
  const done = data.requests.filter((item) => item.status !== 'waiting').slice(0, 8);
  return (
    <section className="card">
      <div className="card-head">
        <div><p className="eyebrow">First time here</p><h2>Account requests {data.waiting > 0 && <span className="chip accent">{data.waiting} waiting</span>}</h2>
          <p className="muted">People without an account ask on the sign-in page, with the parts they need and their own password. Approve (you may change the parts) or reject. Admin rights are never asked for here.</p></div>
        <button className="btn" onClick={load}>Refresh</button>
      </div>
      <div className="stack">
        {!waiting.length && <div className="empty">No requests waiting.</div>}
        {waiting.map((item) => (
          <div key={item.requestId} className="item request-item">
            <div>
              <strong>{item.fullName} <span className="muted">· {item.username}</span></strong>
              <small>{item.email}{item.phone ? ` · ${item.phone}` : ''} · {formatWhen(item.requestedAt)}{item.clientIp ? ` · from ${item.clientIp}` : ''}</small>
              {item.note && <p className="request-note">“{item.note}”</p>}
              {item.taken && <p className="notice error">The username {item.username} is taken now: reject it and ask them to choose another.</p>}
              <div className="rights-grid" role="group" aria-label={`Parts for ${item.username}`}>
                {data.rights.map((right) => (
                  <label key={right.id} className={`right-chip${pick(item).includes(right.id) ? ' on' : ''}`}>
                    <input type="checkbox" checked={pick(item).includes(right.id)} onChange={() => toggle(item, right.id)} /> {right.label}
                  </label>
                ))}
              </div>
            </div>
            <div className="row"><button className="btn sm primary" disabled={item.taken || !pick(item).length} onClick={() => decide(item, 'approve')}>Approve</button>
              <button className="btn sm danger" onClick={() => decide(item, 'reject')}>Reject</button></div>
          </div>
        ))}
        {done.length > 0 && <p className="eyebrow">Decided</p>}
        {done.map((item) => (
          <div key={item.requestId} className="item">
            <div><strong>{item.fullName || item.username}</strong>
              <small>{item.username} · {item.status}{item.decidedBy ? ` by ${item.decidedBy}` : ''} · {formatWhen(item.decidedAt || item.requestedAt)}{item.reason ? ` · ${item.reason}` : ''}</small></div>
          </div>
        ))}
      </div>
    </section>
  );
}

/** Who can see what: every user on every server folder, and the rule that decides it. */
function AccessReportCard({ notify }) {
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState('');
  const load = () => api.accessReport().then(setData).catch((error) => notify(error.message, 'error'));
  const rows = useMemo(() => {
    const text = filter.trim().toLowerCase();
    return (data?.rows || []).filter((row) => !text || `${row.username} ${row.fullName} /${row.folder}`.toLowerCase().includes(text));
  }, [data, filter]);
  return (
    <section className="card wide-card">
      <div className="card-head">
        <div><p className="eyebrow">Access</p><h2>Who can see what</h2><p className="muted">Every active user on every Report Server folder: None (hidden), Run or Manage, and the rule that decides it.</p></div>
        <button className="btn" onClick={load}>{data ? 'Refresh' : 'Show'}</button>
      </div>
      {data && (
        <>
          <input className="search" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter by user or folder…" aria-label="Filter" />
          <div className="table-wrap" style={{ maxHeight: 420 }}>
            <table className="grid-table">
              <thead><tr><th>User</th><th>Folder</th><th>Access</th><th>Because of</th></tr></thead>
              <tbody>
                {rows.slice(0, 1000).map((row) => (
                  <tr key={`${row.username}|${row.folder}`}><td>{row.fullName ? `${row.fullName} (${row.username})` : row.username}</td><td>/{row.folder}</td>
                    <td><span className={`level-chip ${row.level}`}>{LEVEL_LABEL[row.level]}</span></td><td className="muted">{row.why}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
          {rows.length > 1000 && <small className="muted">The first 1000 of {rows.length}: filter to see the rest.</small>}
        </>
      )}
    </section>
  );
}

const PAGE = 20;
const SECTIONS = [['accounts', 'Accounts'], ['bulk', 'Add many'], ['teams', 'Teams'], ['requests', 'Requests'], ['access', 'Who can open what']];

export default function UsersTab({ notify }) {
  const [section, setSection] = useState(() => { try { return localStorage.getItem('admin-users-section') || 'accounts'; } catch { return 'accounts'; } });
  useEffect(() => { try { localStorage.setItem('admin-users-section', section); } catch { /* private mode */ } }, [section]);
  const [query, setQuery] = useState({ search: '', right: '', status: '', offset: 0 });
  const [typed, setTyped] = useState('');
  useEffect(() => { const timer = setTimeout(() => setQuery((q) => (q.search === typed.trim() ? q : { ...q, search: typed.trim(), offset: 0 })), 250); return () => clearTimeout(timer); }, [typed]);
  const [loading, setLoading] = useState(true);
  const [showForm, setShowForm] = useState(false);
  const [data, setData] = useState({ users: [], total: 0, rights: DEFAULT_RIGHTS, youAreSuperAdmin: false });
  const [wantsAdmin] = useState(() => new URLSearchParams(window.location.search).get('new') === 'admin');   // Create new admin (setup admin banner)
  const [form, setForm] = useState(() => (wantsAdmin ? { ...EMPTY_FORM, superAdmin: true } : EMPTY_FORM));
  const newUser = useRef(null);
  useEffect(() => { if (wantsAdmin) { setSection('accounts'); setShowForm(true); } }, [wantsAdmin]);
  useEffect(() => { if (wantsAdmin && showForm) { newUser.current?.scrollIntoView({ block: 'start' }); newUser.current?.querySelector('input')?.focus(); } }, [wantsAdmin, showForm]);
  const [formMessage, setFormMessage] = useState(null);
  const [busy, setBusy] = useState(false);
  const [managed, setManaged] = useState('');      // username whose rights and account are open
  const [contact, setContact] = useState('');      // username whose name / e-mail / phone is being edited

  const load = useCallback(() => {
    setLoading(true);
    return api.users({ ...query, limit: PAGE }).then(setData).catch((error) => notify(error.message, 'error')).finally(() => setLoading(false));
  }, [notify, query]);
  useEffect(() => { load(); }, [load]);
  const pages = Math.max(1, Math.ceil((data.total || 0) / PAGE));
  const page = Math.floor((data.offset || 0) / PAGE) + 1;
  const filtered = Boolean(query.search || query.right || query.status);
  const allRights = data.rights?.length ? data.rights : DEFAULT_RIGHTS;
  const isSuper = data.youAreSuperAdmin;
  // Only a super admin may change administrators (Admin right or super admin).
  const canEdit = (user) => isSuper || !(user.superAdmin || user.rights.includes('admin'));
  const check = useTakenCheck({ username: form.username, email: form.email, phone: form.phone });
  const blocked = ['username', 'email', 'phone'].some((field) => check[field]?.taken || check[field]?.problem);

  const update = async (user, change, text) => {
    try { await api.updateUser(user.username, change); await load(); notify(text); return true; }
    catch (error) { notify(error.message, 'error'); await load(); return false; }
  };
  const remove = async (user) => {
    if (!window.confirm(`Delete the user ${user.username}? They can no longer sign in.`)) return;
    try { await api.deleteUser(user.username); await load(); notify(`User ${user.username} deleted.`); }
    catch (error) { notify(error.message, 'error'); }
  };
  const resetPassword = (user) => {
    const password = window.prompt(`New password for ${user.username} (at least 8 characters). They choose their own at the next sign-in:`);
    if (password) update(user, { password }, `Password of ${user.username} changed; they are signed out everywhere.`);
  };
  const create = async (event) => {
    event.preventDefault();
    if (blocked) return;
    setBusy(true);
    try {
      const made = await api.createUser({ ...form, username: form.username.trim(), email: form.email.trim(), phone: form.phone.trim() });
      if (made.removedSetupAdmins?.length) {
        const here = await api.whoami().then(() => true, () => false);
        if (!here) {           // this was the setup admin: it is gone now
          window.alert(`Admin “${made.user.username}” is ready and the setup account has been removed. Sign in with the new account now.`);
          window.location.assign('/login');
          return;
        }
      }
      setFormMessage({ text: `User ${form.username.trim()} can now sign in at /login (and chooses a new password then).`, kind: 'ok' });
      setForm({ ...EMPTY_FORM, rights: form.rights });
      await load();
    } catch (error) { setFormMessage({ text: error.message, kind: 'error' }); }
    finally { setBusy(false); }
  };

  return (
    <div className="ut">
      <div className="ut-tabs" role="tablist" aria-label="Users and rights">
        {SECTIONS.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={section === id} className={section === id ? 'on' : ''} onClick={() => setSection(id)}>
            {label}{id === 'accounts' && <em>{data.total ?? data.users.length}</em>}
          </button>
        ))}
      </div>
      {section === 'bulk' && <BulkUsers allRights={allRights} isSuper={isSuper} notify={notify} onCreated={load} />}
      {section === 'teams' && <TeamsCard notify={notify} />}
      {section === 'requests' && <div className="stack"><AccountRequestsCard notify={notify} onApproved={load} /><ResetRequestsCard notify={notify} /></div>}
      {section === 'access' && <AccessReportCard notify={notify} />}
      {section === 'accounts' && (
    <div className={showForm ? 'grid-2' : 'ut-one'}>
      <section className="card">
        <div className="card-head">
          <div><h2>Accounts</h2>
            <p className="muted">A person sees only the parts they have a right for. Changing rights signs them out.</p></div>
          <div className="row">
            <button className="btn" onClick={load}>Refresh</button>
            <button className="btn" onClick={() => setSection('bulk')} title="A table or a CSV: many accounts, each with its own rights">⇪ Add many</button>
            {!showForm && <button className="btn primary" onClick={() => setShowForm(true)}>＋ New user</button>}
          </div>
        </div>
        <div className="ut-find">
          <input type="search" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Find a user: name, username, e-mail or phone…" aria-label="Find a user" />
          <select value={query.right} onChange={(e) => setQuery({ ...query, right: e.target.value, offset: 0 })} aria-label="With the right">
            <option value="">Any right</option>
            {allRights.map((right) => <option key={right.id} value={right.id}>{right.label}</option>)}
          </select>
          <select value={query.status} onChange={(e) => setQuery({ ...query, status: e.target.value, offset: 0 })} aria-label="Status">
            <option value="">Everyone</option><option value="active">Active</option><option value="disabled">Disabled</option>
            <option value="never">Never signed in</option><option value="super">Super admins</option>
          </select>
        </div>
        <p className="ut-count">{loading ? 'Loading…' : `${data.total || 0} ${filtered ? 'found' : 'accounts'}${pages > 1 ? ` · page ${page} of ${pages}` : ''}`}
          {filtered && <button type="button" className="btn sm quiet" onClick={() => { setTyped(''); setQuery({ search: '', right: '', status: '', offset: 0 }); }}>Clear</button>}</p>
        <div className="stack">
          {!loading && !data.users.length && <div className="empty">{filtered ? 'Nobody matches. Try another name or filter.' : 'No users yet. Create the first one with ＋ New user.'}</div>}
          {data.users.map((user) => (
            <div key={user.username} className={`item user-item ${managed === user.username ? 'open' : ''} ${user.disabled ? 'off' : ''}`}>
              <span className="ut-face" aria-hidden="true">{(user.fullName || user.username).split(/[\s._-]+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase()}</span>
              <div className="ut-who">
                <strong>{user.fullName || user.username}{user.fullName && <span className="ut-login">{user.username}</span>}{user.superAdmin ? <span className="chip accent"> super admin</span> : null}{user.disabled ? ' (disabled)' : ''}{user.temporary ? <span className="chip warn"> setup admin · {user.expired ? 'time is over' : `ends ${formatWhen(user.expiresAt)}`}</span> : null}</strong>
                <small>{user.email || <span className="field-bad">no e-mail</span>}{user.phone ? ` · ${user.phone}` : ''} · {user.lastLoginAt ? `last sign-in ${formatWhen(user.lastLoginAt)}` : 'never signed in'}{user.mustChangePassword ? ' · must choose a new password' : ''}</small>
              </div>
              <span className="ut-rights" title={allRights.filter((r) => user.superAdmin || user.rights.includes(r.id)).map((r) => r.label).join(', ')}>
                {user.superAdmin ? 'May do everything' : user.rights.length ? <>{allRights.filter((r) => user.rights.includes(r.id)).slice(0, 2).map((r) => r.label).join(', ')}{user.rights.length > 2 && ` +${user.rights.length - 2}`}</> : 'No rights yet'}
              </span>
              <button type="button" className="btn sm ut-manage" aria-expanded={managed === user.username} onClick={() => { setManaged(managed === user.username ? '' : user.username); setContact(''); }}>{managed === user.username ? 'Close' : 'Manage'}</button>
              {managed === user.username && <div className="ut-open">
              {contact === user.username && (
                <ContactEditor user={user} onClose={() => setContact('')}
                  onSave={async (change) => { if (await update(user, change, `Details of ${user.username} saved.`)) setContact(''); }} />
              )}
              <RightsPicker compact rights={user.rights} superAdmin={user.superAdmin || user.temporary} allRights={allRights} canGrantAdmin={isSuper}
                onChange={(rights) => (canEdit(user) ? update(user, { rights }, `Rights of ${user.username} saved.`) : notify('Only a super admin may change an administrator.', 'error'))} />
              <div className="row">
                {isSuper && !user.temporary && (
                  <label className="right-chip" title="Every right, and may manage administrators">
                    <input type="checkbox" checked={user.superAdmin} onChange={(e) => update(user, { superAdmin: e.target.checked, rights: user.rights }, `${user.username} is ${e.target.checked ? 'now' : 'no longer'} a super admin.`)} />
                    Super admin
                  </label>
                )}
                {canEdit(user) && <button className="btn sm quiet" onClick={() => setContact(contact === user.username ? '' : user.username)}>Name, e-mail, phone</button>}
                {canEdit(user) && <button className="btn sm quiet" onClick={() => resetPassword(user)}>Set password</button>}
                {canEdit(user) && <button className="btn sm" onClick={() => update(user, { disabled: !user.disabled }, `${user.username} ${user.disabled ? 'enabled' : 'disabled'}.`)}>{user.disabled ? 'Enable' : 'Disable'}</button>}
                {canEdit(user) && <button className="btn sm danger" onClick={() => remove(user)}>Delete</button>}
                <small className="muted">Created {formatWhen(user.createdAt)}</small>
              </div>
              </div>}
            </div>
          ))}
        </div>
        {pages > 1 && (
          <div className="ut-pager">
            <button type="button" className="btn sm" disabled={page <= 1} onClick={() => setQuery({ ...query, offset: (page - 2) * PAGE })}>‹ Previous</button>
            <span>{(data.offset || 0) + 1}–{(data.offset || 0) + data.users.length} of {data.total}</span>
            <button type="button" className="btn sm" disabled={page >= pages} onClick={() => setQuery({ ...query, offset: page * PAGE })}>Next ›</button>
          </div>
        )}
      </section>
      {showForm && (
      <form className={`card stack ${wantsAdmin ? 'new-admin' : ''}`} onSubmit={create} ref={newUser}>
        <div className="card-head"><div><p className="eyebrow">Add</p><h2>{wantsAdmin && form.superAdmin ? 'New admin' : 'New user'}</h2>{wantsAdmin && form.superAdmin && <p className="muted">Your own super admin. Sign in with it afterwards; the setup account then ends by itself.</p>}</div>
          <button type="button" className="fd-x" aria-label="Close the form" onClick={() => setShowForm(false)}>✕</button></div>
        <label className="field"><span>Username (to sign in)</span><input value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} maxLength={64} autoComplete="off" placeholder="e.g. ali.khan" required />
          <FieldNote check={check.username} takenText="this username is already taken" /></label>
        <label className="field"><span>Full name</span><input value={form.fullName} onChange={(e) => setForm({ ...form, fullName: e.target.value })} maxLength={120} autoComplete="off" placeholder="e.g. Ali Khan" /></label>
        <label className="field"><span>E-mail</span><input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} autoComplete="off" placeholder="ali.khan@company.com" required />
          <FieldNote check={check.email} takenText="another account uses this e-mail" /></label>
        <label className="field"><span>Phone (optional)</span><input value={form.phone} onChange={(e) => setForm({ ...form, phone: e.target.value })} autoComplete="off" placeholder="+92 300 1234567" />
          <FieldNote check={check.phone} takenText="another account uses this phone" /></label>
        <label className="field"><span>First password</span><PasswordInput value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} minLength={8} autoComplete="new-password" placeholder="At least 8 characters" required />
          <small className="muted">The user chooses their own at the first sign-in.</small></label>
        <div className="field"><span>What this account may open</span>
          <RightsPicker rights={form.rights} superAdmin={form.superAdmin} allRights={allRights} canGrantAdmin={isSuper} onChange={(rights) => setForm({ ...form, rights })} />
          <small className="muted">{allRights.map((right) => `${right.label}: ${RIGHT_HELP[right.id]}`).join(' · ')}</small>
        </div>
        {isSuper && (
          <label className="right-chip"><input type="checkbox" checked={form.superAdmin} onChange={(e) => setForm({ ...form, superAdmin: e.target.checked })} /> Super admin (every right, manages administrators)</label>
        )}
        <div className="row"><button className="btn primary" type="submit" disabled={busy || blocked}>{busy ? 'Creating…' : 'Create user'}</button></div>
        <Notice message={formMessage} />
      </form>
      )}
    </div>
      )}
    </div>
  );
}
