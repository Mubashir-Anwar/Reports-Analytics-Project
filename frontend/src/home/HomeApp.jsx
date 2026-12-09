// /home: where everyone lands after signing in. One screen, no scrolling on a laptop: a short header with the next
// step and quick actions, the parts this account may open (with their data sources), and on the side what this
// person did lately (report runs of the week, their last steps, their recent work). Administration is one small line.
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

const PARTS = [
  { right: 'designer', tint: 'v', name: 'Designer', href: '/designer', text: 'Design a report, preview it, publish it.',
    fact: (d) => (d.reports ? `${many(d.reports, 'report')}${d.notPublished ? ` · ${d.notPublished} not published` : ''}` : 'No reports yet'),
    links: () => [] },
  { right: 'analytics', tint: 'c', name: 'Analytics', href: '/analytics', text: 'Dashboards, maps and predictions.',
    fact: (d) => (d.dashboards || d.datasets ? `${many(d.dashboards || 0, 'dashboard')} · ${many(d.datasets || 0, 'dataset')}` : 'No dashboards yet'),
    links: (d) => [...(d.mayModel ? [['New dataset', '/analytics#ds/new']] : []), ['ML lab', '/analytics#ml']] },
  { right: 'query', tint: 'g', name: 'Query', href: '/query', text: 'Look into a database and try a query.',
    fact: () => 'Read-only', links: () => [] },
  { right: 'server', tint: 'b', name: 'Server', href: '/server', text: 'Run, schedule and share what was published.',
    fact: (d) => (d.reports ? `${many(d.reports, 'report')} in ${many(d.folders || 0, 'folder')}` : 'Nothing published yet'),
    links: () => [] },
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

/** A readable line for an audit action ("report.published" → "Published a report"). */
const ACTIONS = {
  'report.published': 'Published a report', 'report.deleted': 'Deleted a report', 'report.saved': 'Saved a report',
  'dashboard.saved': 'Saved a dashboard', 'dashboard.deleted': 'Deleted a dashboard', 'dataset.saved': 'Saved a dataset',
  'data_source.created': 'Connected a data source', 'data_source.area': 'Moved a data source', 'data_source.shared': 'Shared a data source',
  'user.created': 'Created an account', 'user.changed': 'Changed an account', 'user.deleted': 'Deleted an account',
  'user.requested': 'Asked for an account', 'schedule.created': 'Made a schedule', 'schedule.changed': 'Changed a schedule',
  'auth.password_changed': 'Changed the password', 'api_key.created': 'Made an API key', 'permissions.changed': 'Changed folder permissions',
};
const actionText = (action) => ACTIONS[action] || action.replace(/[._]/g, ' ').replace(/^./, (c) => c.toUpperCase());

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

/** Report runs of the last 7 days, one bar a day (hover a bar for the numbers). Failed runs are named in the
    caption and the bar's label, never by colour alone. */
function WeekChart({ days = [], total = 0, failed = 0 }) {
  const top = Math.max(1, ...days.map((d) => d.runs));
  return (
    <figure className="hm-week" aria-label={`Your report runs in the last 7 days: ${total}, ${failed} failed`}>
      <figcaption><b>{total.toLocaleString()}</b> runs this week{failed ? <span className="hm-bad"> · {failed} failed</span> : ''}</figcaption>
      <div className="hm-bars" role="list">
        {days.map((d) => {
          const label = new Date(`${d.day}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short' });
          return (
            <div key={d.day} role="listitem" className="hm-bar" title={`${label} ${d.day}: ${many(d.runs, 'run')}${d.failed ? `, ${d.failed} failed` : ''}`}>
              <span className="hm-bar-fill" style={{ height: `${d.runs ? Math.max(6, (d.runs / top) * 100) : 0}%` }}>{d.failed ? <i className="hm-bar-bad" aria-hidden="true">!</i> : null}</span>
              <small>{label.slice(0, 2)}</small>
            </div>
          );
        })}
      </div>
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
    ...(data.designer?.recent || []).map((r) => ({ key: `r${r.folder}/${r.id}`, icon: 'designer', tint: 'v', name: r.title, note: r.folder ? `Report · /${r.folder}` : 'Report',
      href: `/designer?open=${encodeURIComponent(r.id)}&folder=${encodeURIComponent(r.folder || '')}` })),
    ...(data.analytics?.recent || []).map((d) => ({ key: d.id, icon: 'analytics', tint: 'c', name: d.name, note: `Dashboard · ${many(d.tiles, 'visual')}`, href: `/analytics#dash/${d.id}` })),
  ].slice(0, 4) : [];
  const act = data?.activity || { events: [], days: [], runs7d: 0, failed7d: 0 };

  return (
    <div className="hm-shell">
      <Topbar current="/home" />
      <main className="hm">
        {me?.temporary && <SetupAdminBanner me={me} />}
        {me && (
          <header className="hm-head">
            <div className="hm-hello">
              <p className="hm-hi">{greeting()}, <b>{me.fullName || me.username}</b></p>
              <h1>{noData ? 'Start by adding your data' : 'Your workspace'}</h1>
              <p className="muted">{noData ? 'Connect a database, upload Excel, CSV or JSON, or link a Google Sheet. Choose the part it is for.' : 'What you worked on lately, and a way into each part.'}</p>
            </div>
            <div className="hm-head-side">
              <AddData parts={connectable} onPick={setConnecting} />
              <nav className="hm-quick" aria-label="Quick actions">
                {QUICK.filter((q) => !q.right || rights.includes(q.right)).map((q) => {
                  const inner = <><span className={`hm-qi tint-${q.tint}`} aria-hidden="true">{q.icon ? <Icon name={q.icon} size={14} /> : q.mark}</span>{q.name}</>;
                  return q.href ? <a key={q.name} href={q.href}>{inner}</a> : <button key={q.name} type="button" onClick={q.run}>{inner}</button>;
                })}
              </nav>
            </div>
          </header>
        )}
        {problem && <div className="notice error">{problem}</div>}

        <div className="hm-board">
          <div className="hm-parts" data-count={parts.length}>
            {parts.map((part, i) => {
              const info = data?.[part.right];
              return (
                <section key={part.right} className={`hm-part tint-${part.tint}`} style={{ '--i': i }}>
                  {part.right === lastPart && <em className="hm-last">Last used</em>}
                  <div className="hm-part-top">
                    <span className="hm-ico"><Icon name={part.right} size={20} /></span>
                    <div><h2>{part.name}</h2><p>{part.text}</p></div>
                  </div>
                  <small className="hm-fact">{info ? part.fact(info) : ' '}</small>
                  {info && connectable.includes(part.right) && (
                    <div className={`hm-data ${info.dataSources ? '' : 'none'}`}>
                      <a href={CONNECT[part.right]}>{info.dataSources ? many(info.dataSources, 'data source') : 'No data source'}</a>
                      <button type="button" onClick={() => setConnecting(part.right)} title={`Connect a database for ${part.name}`}>＋ Connect</button>
                    </div>
                  )}
                  <div className="hm-links">
                    <a className="hm-open" href={part.href}>Open {part.name} →</a>
                    {part.links(info || {}).map(([text, href]) => <a key={href} className="hm-more" href={href}>{text}</a>)}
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
                <WeekChart days={act.days} total={act.runs7d} failed={act.failed7d} />
              </section>
              <section className="hm-card hm-grow">
                <h2>Your last steps</h2>
                {act.events.length ? (
                  <ol className="hm-events">
                    {act.events.map((item) => (
                      <li key={`${item.at}${item.action}${item.target}`}><span><b>{actionText(item.action)}</b>{item.target ? <small>{item.target}</small> : null}</span><time dateTime={item.at}>{ago(item.at)}</time></li>
                    ))}
                  </ol>
                ) : <p className="muted hm-none">Nothing yet. What you publish, save or connect shows here.</p>}
              </section>
              {recent.length > 0 && (
                <section className="hm-card">
                  <h2>Recent work</h2>
                  <div className="hm-recent">{recent.map((item) => <a key={item.key} href={item.href}><span className={`hm-dot tint-${item.tint}`}><Icon name={item.icon} size={14} /></span><span><b>{item.name}</b><small>{item.note}</small></span></a>)}</div>
                </section>
              )}
            </aside>
          )}
        </div>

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
