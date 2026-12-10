// /home: where everyone lands after signing in. A bold header (who, what is there, add data, quick actions), one card
// for each part this account may open, then what this person did lately: the week's report runs, their last steps and
// the work they can pick up again. Administration is one line at the bottom.
import SiteFooter from '../shared/SiteFooter.jsx';
import { useEffect, useRef, useState } from 'react';
import { request } from '../api.js';
import { Icon } from '../shared/NavBar.jsx';
import { Topbar } from '../portal/Shell.jsx';
import { AdapterWizard, partsOf } from '../shared/adapters.jsx';
import { SetupAdminBanner } from '../shared/SetupAdmin.jsx';
import { goSignIn, useMe } from '../shared/session.js';
import { showShortcuts } from '../shared/shortcuts.jsx';

const many = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;

/** The parts. big(d) = the number on the card and its word; note(d) = the line under it. */
const PARTS = [
  { right: 'designer', tint: 'v', name: 'Designer', href: '/designer', text: 'Design a report and publish it',
    big: (d) => [d.reports || 0, d.reports === 1 ? 'report' : 'reports'],
    note: (d) => (!d.reports ? 'Make your first one' : d.notPublished ? `${d.notPublished} not published yet` : 'All published'), links: () => [] },
  { right: 'analytics', tint: 'c', name: 'Analytics', href: '/analytics', text: 'Dashboards, maps and predictions',
    big: (d) => [d.dashboards || 0, d.dashboards === 1 ? 'dashboard' : 'dashboards'], note: (d) => (d.datasets ? `From ${many(d.datasets, 'dataset')}` : 'Start with a dataset'),
    links: (d) => [...(d.mayModel ? [['New dataset', '/analytics#ds/new']] : []), ['ML lab', '/analytics#ml']] },
  { right: 'query', tint: 'g', name: 'Query', href: '/query', text: 'Look into a database, try a query',
    big: (d) => [d.dataSources || 0, d.dataSources === 1 ? 'data source' : 'data sources'], note: () => 'Read-only: nothing is changed', links: () => [] },
  { right: 'server', tint: 'b', name: 'Server', href: '/server', text: 'Run, schedule and share reports',
    big: (d) => [d.reports || 0, d.reports === 1 ? 'report to run' : 'reports to run'], note: (d) => (d.reports ? `In ${many(d.folders || 0, 'folder')}` : 'Nothing published yet'), links: () => [] },
];
const PART_NAME = Object.fromEntries(PARTS.map((p) => [p.right, p.name]));

/** Where each part keeps its data sources. */
const CONNECT = { designer: '/designer', analytics: '/analytics#sources', query: '/query#sources', server: '/server#sources' };

/** The quick actions in the header: each only with its right. Ask AI and Team chat open their panel in the bar. */
const press = (label) => () => document.querySelector(`.fx-nav button[aria-label="${label}"]`)?.click();
const QUICK = [
  { right: 'designer', icon: 'designer', tint: 'v', name: 'New report', href: '/designer' },
  { right: 'analytics', icon: 'analytics', tint: 'c', name: 'New dashboard', href: '/analytics' },
  { right: 'query', icon: 'query', tint: 'g', name: 'Try a query', href: '/query' },
  { right: 'server', icon: 'server', tint: 'b', name: 'Run a report', href: '/server' },
  { right: 'ai', mark: '✦', tint: 'v', name: 'Ask AI', run: press('Ask AI') },
  { mark: '◆', tint: 'g', name: 'Team chat', run: press('Team chat') },
  { mark: '?', tint: 'b', name: 'Shortcuts', run: showShortcuts },
];

/** An audit action as a readable line: "datasource.saved" → "Saved a data source". */
const DID = { created: 'Created', added: 'Added', saved: 'Saved', changed: 'Changed', updated: 'Changed', deleted: 'Deleted', removed: 'Removed', published: 'Published', moved: 'Moved',
  shared: 'Shared', uploaded: 'Uploaded', imported: 'Imported', installed: 'Added', run: 'Ran', rotated: 'Renewed', renamed: 'Renamed', requested: 'Asked for', approved: 'Approved', rejected: 'Refused' };
const WHAT = { report: 'a report', dashboard: 'a dashboard', dataset: 'a dataset', datasource: 'a data source', data_source: 'a data source', connection: 'a data source', user: 'an account', group: 'a group',
  apikey: 'an API key', flow: 'a flow', automation: 'an automation', schedule: 'a schedule', folder: 'a folder', permissions: 'folder permissions', font: 'a font', pattern: 'a format', limits: 'the limits',
  branding: 'the name and look', view: 'a view', data: 'data', pipeline: 'a pipeline', python: 'a Python script', relationship: 'a relationship', query: 'a query', samples: 'the samples' };
const SAID = { 'ai.ask': 'Asked the AI', 'user.requestApproved': 'Approved an account request', 'user.requestRejected': 'Refused an account request', 'user.requested': 'Asked for an account',
  'user.bulkCreated': 'Created several accounts', 'auth.password_changed': 'Changed the password', 'deploy.record_downloaded': 'Downloaded the deployment record', 'query.data.changed': 'Changed a value in Query' };
/** [icon of a part (or a mark), tint]: what a step was about */
const KIND = [[/^analytics|dashboard|dataset/, 'analytics', 'c'], [/query|view/, 'query', 'g'], [/^report|designer|pattern|font/, 'designer', 'v'], [/server|schedule|folder|permission/, 'server', 'b'],
  [/^(user|group|auth|apikey|deploy|limits|branding|storage|ui_style)/, 'admin', 'a'], [/source|connection/, 'query', 'g']];
function step(action) {
  const words = action.split('.');
  const verb = DID[words.at(-1)];
  const thing = WHAT[words.at(-2)];
  const text = SAID[action] || (verb && thing ? `${verb} ${thing}` : action.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/[._]/g, ' ').toLowerCase().replace(/^./, (c) => c.toUpperCase()));
  const [, icon, tint] = KIND.find(([re]) => re.test(action)) || [null, 'home', 'b'];
  return { text, icon, tint };
}
/** The last steps, with the same step done several times in a row as one line ("× 3"). */
function stepsOf(events) {
  const out = [];
  events.forEach((item) => {
    const last = out.at(-1);
    if (last && last.action === item.action && (last.target === item.target || !item.target)) last.times += 1;
    else out.push({ ...item, times: 1, ...step(item.action) });
  });
  return out;
}

function greeting() {
  const hour = new Date().getHours();
  return hour < 5 ? 'Up late' : hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening';
}

function ago(iso) {
  const then = Date.parse(iso);
  if (!then) return '';
  const minutes = Math.round((Date.now() - then) / 60000);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  return `${Math.round(hours / 24)} d ago`;
}

/** Report runs of the last 7 days, one bar a day, its number above it (point at a bar for the date). Failed runs are
    said in words and in the bar's label, never by colour alone. */
function WeekChart({ days = [], total = 0, failed = 0, earlier = 0, mayRun }) {
  const top = Math.max(1, ...days.map((d) => d.runs));
  const diff = total - earlier;
  return (
    <figure className="hm-week" aria-label={`Your report runs in the last 7 days: ${total}, ${failed} failed`}>
      <figcaption>
        <b>{total.toLocaleString()}</b><span>report {total === 1 ? 'run' : 'runs'}</span>
        {(total > 0 || earlier > 0) && <em className={`hm-chip ${failed ? 'bad' : ''}`}>{failed ? `${failed} failed` : diff === 0 ? 'same as last week' : `${diff > 0 ? '↑' : '↓'} ${Math.abs(diff)} against last week`}</em>}
      </figcaption>
      <div className="hm-bars" role="list">
        {days.map((d, i) => {
          const date = new Date(`${d.day}T12:00:00`);
          const label = i === days.length - 1 ? 'Today' : date.toLocaleDateString(undefined, { weekday: 'short' });
          const full = `${date.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}: ${many(d.runs, 'run')}${d.failed ? `, ${d.failed} failed` : ''}`;
          return (
            <div key={d.day} role="listitem" aria-label={full} className={`hm-bar ${i === days.length - 1 ? 'today' : ''}`} data-tip={full} tabIndex={0}>
              <span className="hm-bar-track">
                {d.runs > 0 && <b>{d.runs}</b>}
                <span className={`hm-bar-fill ${d.runs ? '' : 'zero'}`} style={{ height: d.runs ? `${Math.max(8, (d.runs / top) * 100)}%` : '4px' }} />
              </span>
              <small>{label}</small>
            </div>
          );
        })}
      </div>
      {total === 0 && <p className="hm-none">No runs in the last 7 days.{mayRun && <> <a href="/server">Run a report →</a></>}</p>}
    </figure>
  );
}

/** "Add your data": choose the part first (only those this account may connect in), then the wizard. */
function AddData({ parts, onPick }) {
  const [open, setOpen] = useState(false);
  const box = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const away = (event) => { if (!box.current?.contains(event.target)) setOpen(false); };
    const esc = (event) => { if (event.key === 'Escape') setOpen(false); };
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => { document.removeEventListener('mousedown', away); document.removeEventListener('keydown', esc); };
  }, [open]);
  if (!parts.length) return null;
  return (
    <div className="hm-add" ref={box}>
      <button type="button" className="btn primary" aria-expanded={open} onClick={() => (parts.length === 1 ? onPick(parts[0]) : setOpen(!open))}>＋ Add your data</button>
      {open && (
        <div className="hm-add-menu" role="menu" aria-label="Connect data for which part">
          <p>Connect it for…</p>
          {parts.map((key) => (
            <button key={key} type="button" role="menuitem" onClick={() => { setOpen(false); onPick(key); }}>
              <Icon name={key} size={15} /><span><b>{PART_NAME[key]}</b><small>Private to you; use it in other parts later with “Use in…”.</small></span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export default function HomeApp() {
  const me = useMe();
  const [data, setData] = useState(null);
  const [problem, setProblem] = useState('');
  useEffect(() => { if (me === null) goSignIn(); }, [me]);
  useEffect(() => { if (me) request('/api/home').then(setData).catch((error) => setProblem(error.message)); }, [me]);

  const rights = me?.rights || [];
  const parts = PARTS.filter((part) => rights.includes(part.right));
  const connectable = partsOf(me).filter((key) => rights.includes(key) || rights.includes('admin'));
  const [lastPart] = useState(() => { try { return localStorage.getItem('last-part') || ''; } catch { return ''; } });
  const [connecting, setConnecting] = useState('');       // the part a data source is being connected for
  const noData = data && connectable.length > 0 && connectable.every((key) => !data[key]?.dataSources);
  const recent = data ? [
    ...(data.designer?.recent || []).map((r) => ({ key: `r${r.folder}/${r.id}`, icon: 'designer', tint: 'v', name: r.title, at: r.updatedAt, note: r.folder ? `Report in ${r.folder}` : 'Report',
      href: `/designer?open=${encodeURIComponent(r.id)}&folder=${encodeURIComponent(r.folder || '')}` })),
    ...(data.analytics?.recent || []).map((d) => ({ key: d.id, icon: 'analytics', tint: 'c', name: d.name, at: d.updatedAt, note: `Dashboard, ${many(d.tiles, 'visual')}`, href: `/analytics#dash/${d.id}` })),
  ].sort((a, b) => String(b.at || '').localeCompare(String(a.at || ''))).slice(0, 5) : [];
  const steps = stepsOf(data?.activity?.events || []);
  const sources = connectable.reduce((sum, key) => sum + (data?.[key]?.dataSources || 0), 0);
  const act = data?.activity || { events: [], days: [], runs7d: 0, failed7d: 0 };

  return (
    <div className="hm-shell">
      <Topbar current="/home" />
      <main className="hm">
        {me?.temporary && <SetupAdminBanner me={me} />}
        {me && (
          <header className="hm-head">
            <div className="hm-hello">
              <p className="hm-hi">{new Date().toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' })}</p>
              <h1>{greeting()}, <b>{me.fullName || me.username}</b></h1>
              {noData ? <p className="hm-lead">Start by adding your data: a database, an Excel, CSV or JSON file, or a Google Sheet.</p> : data && (
                <ul className="hm-stats" aria-label="What is in your workspace">
                  {parts.filter((p) => p.right !== 'query' && data[p.right]).map((p) => { const [n, word] = p.big(data[p.right]); return <li key={p.right}><b>{n.toLocaleString()}</b> {word}</li>; })}
                  {sources > 0 && <li><b>{sources}</b> data {sources === 1 ? 'source' : 'sources'}</li>}
                </ul>
              )}
            </div>
            <div className="hm-head-side">
              <AddData parts={connectable} onPick={setConnecting} />
              <nav className="hm-quick" aria-label="Quick actions">
                {QUICK.filter((q) => !q.right || rights.includes(q.right)).map((q) => {
                  const inner = <><span className="hm-qi" aria-hidden="true">{q.icon ? <Icon name={q.icon} size={14} /> : q.mark}</span>{q.name}</>;
                  return q.href ? <a key={q.name} href={q.href}>{inner}</a> : <button key={q.name} type="button" onClick={q.run}>{inner}</button>;
                })}
              </nav>
            </div>
          </header>
        )}
        {problem && <div className="notice error">{problem}</div>}

        <div className="hm-parts" data-count={parts.length}>
          {parts.map((part, i) => {
            const info = data?.[part.right];
            const [n, word] = info ? part.big(info) : ['–', ''];
            return (
              <section key={part.right} className={`hm-part tint-${part.tint}`} style={{ '--i': i }}>
                <div className="hm-part-top">
                  <span className="hm-ico"><Icon name={part.right} size={22} /></span>
                  <div><h2><a className="hm-open" href={part.href}>{part.name}</a></h2><p>{part.text}</p></div>
                  {part.right === lastPart && <em className="hm-last">Last used</em>}
                </div>
                <div className="hm-count"><b>{n.toLocaleString()}</b><span>{word}<small>{info ? part.note(info) : ''}</small></span></div>
                <div className="hm-foot">
                  {info && connectable.includes(part.right) && part.right !== 'query' && <a href={CONNECT[part.right]}>{info.dataSources ? many(info.dataSources, 'data source') : 'No data source'}</a>}
                  {part.links(info || {}).map(([text, href]) => <a key={href} href={href}>{text}</a>)}
                  <span className="grow" />
                  {info && connectable.includes(part.right) && <button type="button" onClick={() => setConnecting(part.right)} title={`Connect a database, file or sheet for ${part.name}`}>＋ Connect</button>}
                </div>
              </section>
            );
          })}
          {me && !parts.length && !rights.includes('admin') && <div className="empty">Your account may not open any part yet. Ask an administrator.</div>}
        </div>

        {me && (
          <aside className="hm-side" aria-label="Your activity">
            <section className="hm-card">
              <h2>This week</h2>
              <WeekChart days={act.days} total={act.runs7d} failed={act.failed7d} earlier={act.earlier7d} mayRun={rights.includes('server')} />
            </section>
            <section className="hm-card">
              <h2>Your last steps</h2>
              {steps.length ? (
                <ol className="hm-events" tabIndex={0} aria-label="Your last steps">
                  {steps.map((item) => (
                    <li key={`${item.at}${item.action}${item.target}`} className={`tint-${item.tint}`}>
                      <span className="hm-dot" aria-hidden="true"><Icon name={item.icon} size={14} /></span>
                      <span><b>{item.text}{item.times > 1 && <em className="hm-chip">× {item.times}</em>}</b>{item.target ? <small title={item.target}>{item.target}</small> : null}</span>
                      <time dateTime={item.at} title={new Date(item.at).toLocaleString()}>{ago(item.at)}</time>
                    </li>
                  ))}
                </ol>
              ) : <p className="hm-none">Nothing yet. What you publish, save or connect shows here.</p>}
            </section>
            <section className="hm-card">
              <h2>Pick up where you left off</h2>
              {recent.length ? (
                <div className="hm-recent">{recent.map((item) => (
                  <a key={item.key} href={item.href} className={`tint-${item.tint}`}><span className="hm-dot"><Icon name={item.icon} size={14} /></span><span><b>{item.name}</b><small>{item.note}</small></span>{item.at && <time dateTime={item.at}>{ago(item.at)}</time>}</a>
                ))}</div>
              ) : <p className="hm-none">Your reports and dashboards show here.{rights.includes('designer') && <> <a href="/designer">Make a report →</a></>}</p>}
            </section>
          </aside>
        )}

        {rights.includes('admin') && (
          <section className="hm-admin"><Icon name="admin" size={16} />
            <span>{data?.admin ? <>{many(data.admin.users ?? 0, 'user')}{data.admin.failedRuns24h ? <> · <b className="hm-bad">{many(data.admin.failedRuns24h, 'failed run')}</b> in 24 hours</> : ' · no failed runs in 24 hours'}</> : 'Administration'}</span>
            <a href="/admin#users">Users</a>{data?.admin?.failedRuns24h > 0 && <a href="/admin#logs">Logs</a>}<a href="/admin">Admin →</a>
          </section>
        )}

        {connecting && (
          <AdapterWizard initial={{}} area={connecting} onClose={() => setConnecting('')}
            onSaved={() => { window.location.assign(connecting === 'query' ? '/query' : CONNECT[connecting]); }} />
        )}
      </main>
      <SiteFooter slim />
    </div>
  );
}
