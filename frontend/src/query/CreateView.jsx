// Query → Create view: makes a view in the data source's own database from the query in this tab (SQL: CREATE VIEW,
// MongoDB: db.createView). This is the one place where Query writes to a database, so it needs the Create views
// right, shows the exact statement and asks first. No data is copied: a view is a saved query inside the database.
import { useEffect, useState } from 'react';
import { api } from '../api.js';
import { useMe } from '../shared/session.js';

const NAME = /^[A-Za-z_][A-Za-z0-9_]{0,62}$/;
const SQL_KINDS = ['postgresql', 'mysql', 'mariadb', 'sqlserver', 'oracle'];
const quote = (kind, name) => (['mysql', 'mariadb'].includes(kind) ? `\`${name}\`` : kind === 'sqlserver' ? `[${name}]` : `"${name}"`);

/** May this person create views? (Create views right, or Admin; a super admin has every right.) */
export function useCanCreateViews() {
  const me = useMe();
  return Boolean(me && (me.superAdmin || (me.rights || []).some((r) => r === 'views' || r === 'admin')));
}

/** The button for a tab's toolbar. kind: 'sql' (with dialect) or 'mongo' (with collection and stages). */
export function CreateViewButton({ kind, dialect, connectionId, adapterName, sql, collection, stages, disabled, notify }) {
  const can = useCanCreateViews();
  const [open, setOpen] = useState(false);
  if (!can) return null;
  const unsupported = kind === 'sql' && !SQL_KINDS.includes(dialect);
  return (
    <>
      <button type="button" className="btn sm q-create-view" disabled={disabled || unsupported}
        title={unsupported ? 'Views can be created in PostgreSQL, MySQL / MariaDB, SQL Server, Oracle and MongoDB databases' : 'Create a view in this database from the query (asks first)'}
        onClick={() => setOpen(true)}>⊕ Create view</button>
      {open && <CreateViewDialog kind={kind} dialect={dialect} connectionId={connectionId} adapterName={adapterName} sql={sql}
        collection={collection} stages={stages} notify={notify} onClose={() => setOpen(false)} />}
    </>
  );
}

function CreateViewDialog({ kind, dialect, connectionId, adapterName, sql, collection, stages, notify, onClose }) {
  const [name, setName] = useState('');
  const [schema, setSchema] = useState('');
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const key = (e) => { if (e.key === 'Escape' && !busy) onClose(); };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [busy, onClose]);
  const okName = NAME.test(name);
  const okSchema = !schema || NAME.test(schema);
  const body = String(sql || '').trim().replace(/;\s*$/, '');
  const target = kind === 'sql' ? `${schema ? `${quote(dialect, schema)}.` : ''}${quote(dialect, name || 'view_name')}` : (name || 'view_name');
  const statement = kind === 'sql'
    ? `CREATE VIEW ${target} AS\n${body}`
    : `db.createView("${target}", "${collection}", [ ${stages.length} stage${stages.length === 1 ? '' : 's'} of this pipeline ])`;
  const create = async () => {
    setBusy(true); setError('');
    try {
      const made = kind === 'sql'
        ? await api.createSqlView({ connectionId, schema, name, sql: body })
        : await api.createMongoView({ connectionId, collection, name, stages });
      notify(`View ${made.name} created in ${adapterName || connectionId}`);
      window.dispatchEvent(new CustomEvent('q-view-created', { detail: { connectionId, name: made.name } }));
      onClose();
    } catch (e) { setError(e.message); setBusy(false); }
  };
  return (
    <div className="sq-back" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget && !busy) onClose(); }}>
      <div className="sq-dialog q-view-dialog" role="dialog" aria-modal="true" aria-labelledby="qv-title">
        <h3 id="qv-title">Create a view in {adapterName || connectionId}</h3>
        <p className="q-view-warn">
          This <b>writes to the database</b>: it adds a view there. A view is a saved query inside the database; no data
          is copied and nothing else is changed. The database user of this data source needs the right to create views.
        </p>
        <div className="q-view-fields">
          <label>View name<input autoFocus value={name} placeholder="v_monthly_sales" aria-invalid={Boolean(name) && !okName}
            onChange={(e) => setName(e.target.value.trim())} /></label>
          {kind === 'sql' && <label>Schema <small>(optional)</small><input value={schema} placeholder={dialect === 'sqlserver' ? 'dbo' : dialect === 'postgresql' ? 'public' : ''}
            aria-invalid={!okSchema} onChange={(e) => setSchema(e.target.value.trim())} /></label>}
        </div>
        {name && !okName && <p className="err">Letters, digits and _ only, starting with a letter (e.g. v_monthly_sales).</p>}
        <div className="q-view-statement"><small>What will run</small><pre>{statement}</pre></div>
        {kind === 'sql' && /\$[PX]!?\{/.test(body) && <p className="err">A view cannot take parameters: put fixed values in place of $P{'{…}'}.</p>}
        <label className="q-view-sure"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} /> I want to create this view in the database</label>
        {error && <p className="err" role="alert">{error}</p>}
        <div className="q-view-actions">
          <button type="button" className="btn" disabled={busy} onClick={onClose}>Cancel</button>
          <button type="button" className="btn primary" disabled={busy || !okName || !okSchema || !sure} onClick={create}>{busy ? 'Creating…' : 'Create view'}</button>
        </div>
      </div>
    </div>
  );
}
