import { useCallback, useEffect, useState } from 'react';
import SiteFooter from '../shared/SiteFooter.jsx';
import { api } from '../api.js';
import AnalyticsTab from './AnalyticsTab.jsx';
import ApiKeysPanel from '../shared/ApiKeysPanel.jsx';
import AutomationsTab from './AutomationsTab.jsx';
import AiTab from './AiTab.jsx';
import '../shared/ask-ai.css';
import FlowsTab from './FlowsTab.jsx';
import { Notice, Topbar } from '../portal/Shell.jsx';
import DataSourcesPanel from '../shared/DataSourcesPanel.jsx';
import DeveloperTab from './DeveloperTab.jsx';
import DeployRecordTab from './DeployRecordTab.jsx';
import SystemDbTab from './SystemDbTab.jsx';
import BrandingTab from './BrandingTab.jsx';
import LimitsTab from './LimitsTab.jsx';
import TrafficTab from './TrafficTab.jsx';
import LogsTab from './LogsTab.jsx';
import MonitoringTab from './MonitoringTab.jsx';
import CapacityTab from './CapacityTab.jsx';
import OverviewTab from './OverviewTab.jsx';
import UsersTab from './UsersTab.jsx';
import { SetupAdminBanner } from '../shared/SetupAdmin.jsx';
import { signOut, useMe } from '../shared/session.js';

const TABS = [['overview', 'Overview'], ['users', 'Users & rights'], ['keys', 'API keys'], ['automations', 'Automations'], ['flows', 'Flows'], ['developer', 'API & Postman'], ['ai', 'AI & MCP'], ['sources', 'Data sources'], ['analytics', 'Analytics'], ['monitoring', 'Monitoring'], ['traffic', 'Traffic'], ['capacity', 'Capacity'], ['logs', 'Logs'], ['systemdb', 'System database'], ['limits', 'Limits'], ['branding', 'Name & look'], ['deployrecord', 'Deployment record']];
/** The side menu: icon (SVG path), the group a tab sits in, and what the tab is for in one line. */
export const TAB_LOOK = {
  overview: { group: '', about: 'How the server is doing, and what still needs you.', path: 'M4 13h6V4H4zM14 20h6v-9h-6zM4 20h6v-4H4zM14 7h6V4h-6z' },
  users: { group: 'People', about: 'Who may sign in, and what each person may open.', path: 'M16 19v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1M9.5 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6M21 19v-1a4 4 0 0 0-3-3.8M15.5 4.2a3 3 0 0 1 0 5.6' },
  keys: { group: 'Apps', about: 'Let other apps run your reports, each with its own key.', path: 'M15 7a4 4 0 1 1-3.9 4.9L4 19v-3h3v-2h2l1.1-1.1A4 4 0 0 1 15 7zM16 10h.01' },
  automations: { group: 'Apps', about: 'Tell other tools when something happens here.', path: 'M13 3L4 14h7l-1 7 9-11h-7l1-7z' },
  flows: { group: 'Apps', about: 'When this happens, do that: chain work without code.', path: 'M5 4h6v5H5zM13 15h6v5h-6zM8 9v4h8v2' },
  developer: { group: 'Apps', about: 'Every endpoint with examples, and the Postman collection.', path: 'M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14' },
  ai: { group: 'Apps', about: 'The assistant, its model, and the tools it may use.', path: 'M12 3l1.8 4.6L18.5 9l-4.7 1.6L12 15l-1.8-4.4L5.5 9l4.7-1.4zM18 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z' },
  sources: { group: 'Data', about: 'The databases, files and sheets every part reads from.', path: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6' },
  analytics: { group: 'Data', about: 'Datasets, dashboards, and who may see them.', path: 'M4 20V10M10 20V4M16 20v-7M22 20H2' },
  systemdb: { group: 'Setup', about: 'Where the service keeps its own data.', path: 'M3 5h18v6H3zM3 13h18v6H3zM7 8h.01M7 16h.01' },
  limits: { group: 'Setup', about: 'How much one person, report or query may use.', path: 'M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6' },
  monitoring: { group: 'Health', about: 'Alerts and the state of the service right now.', path: 'M3 12h4l3-8 4 16 3-8h4' },
  traffic: { group: 'Health', about: 'Who is calling the server, how often, and who is blocked.', path: 'M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6zM8.5 13v2M12 10v5M15.5 8v7' },
  capacity: { group: 'Health', about: 'How many people this server can carry.', path: 'M3 20h18M5 20V9h4v11M10 20V4h4v16M15 20v-7h4v7' },
  deployrecord: { group: 'Setup', about: 'What runs here, and what changed at each start.', path: 'M6 3h12v18H6zM9 7h6M9 11h6M9 15h3M15 17l1.5 1.5L19 16' },
  branding: { group: 'Setup', about: 'Your product name, logo and colours.', path: 'M12 3a9 9 0 1 0 0 18c1 0 1.5-.8 1.5-1.6 0-.9-.7-1.4-.7-2.2 0-.9.7-1.7 1.7-1.7H17a4 4 0 0 0 4-4c0-4.7-4-8.5-9-8.5zM7.5 11h.01M10 7h.01M15 7.5h.01' },
  logs: { group: 'Health', about: 'Requests, report runs, sign-ins and changes.', path: 'M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7' },
};
export function TabIcon({ id }) {
  return <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={TAB_LOOK[id].path} /></svg>;
}

/** /admin needs a signed-in account with the Admin right (the server sends anyone else to /login or a "no access" page). */

export default function AdminApp() {
  const [state, setState] = useState('checking'); // checking | denied | ready
  const [who, setWho] = useState(null);
  const me = useMe();
  const [message, setMessage] = useState(null);
  const [tab, setTab] = useState(() => (TABS.some(([id]) => `#${id}` === window.location.hash) ? window.location.hash.slice(1) : 'overview'));

  const connect = useCallback(async () => {
    setState('checking');
    try {
      const me = await api.whoami();
      if (me.role !== 'admin') throw new Error('Your account does not have the Admin right.');
      setWho(me);
      setState('ready');
    } catch (error) {
      setMessage({ text: error.message, kind: 'error' });
      setState('denied');
    }
  }, []);
  useEffect(() => { connect(); }, [connect]);
  useEffect(() => {   // links such as /admin#developer from the account menu, or #keys inside a tab
    const follow = () => { const id = window.location.hash.slice(1); if (TABS.some(([tabId]) => tabId === id)) { setTab(id); setMessage(null); } };
    window.addEventListener('hashchange', follow);
    return () => window.removeEventListener('hashchange', follow);
  }, []);
  useEffect(() => { if (state === 'ready') window.history.replaceState(null, '', `#${tab}`); }, [tab, state]);

  const tabs = TABS.filter(([id]) => id !== 'deployrecord' || who?.superAdmin);   // super admins only
  const [find, setFind] = useState('');
  const word = find.trim().toLowerCase();
  const shown = tabs.filter(([id, label]) => !word || `${label} ${TAB_LOOK[id].group} ${TAB_LOOK[id].about}`.toLowerCase().includes(word));
  const open = (id) => { setTab(id); setMessage(null); setFind(''); window.scrollTo({ top: 0 }); };
  const notify = useCallback((text, kind = 'ok') => setMessage(text ? { text, kind } : null), []);

  return (
    <>
      <Topbar current="/admin" />
      {state === 'checking' && <div className="login-wrap"><p className="muted">Connecting…</p></div>}
      {state === 'denied' && <div className="login-wrap"><div className="card login"><Notice message={message} /><button className="btn" onClick={signOut}>Sign out and use another account</button></div></div>}
      {state === 'ready' && (
        <main className="adm-new">
          <div className="adm-split">
            <div className="adm-nav">
              <div className="adm-nav-head"><b>Control room</b><small>{who.version}</small></div>
              <input type="search" className="adm-find" value={find} placeholder="Find a setting" aria-label="Find a setting" onChange={(e) => setFind(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter' && shown.length) open(shown[0][0]); if (e.key === 'Escape') setFind(''); }} />
              <nav className="adm-nav-list" role="tablist" aria-label="Administration" aria-orientation="vertical">
                {shown.map(([id, label], index) => {
                  const look = TAB_LOOK[id];
                  const groupStart = look.group && TAB_LOOK[shown[index - 1]?.[0]]?.group !== look.group;
                  return (
                    <div key={id} className="adm-nav-item">
                      {groupStart && <p className="adm-nav-group">{look.group}</p>}
                      <button role="tab" aria-selected={tab === id} className={tab === id ? 'on' : ''} onClick={() => open(id)}><TabIcon id={id} />{label}</button>
                    </div>
                  );
                })}
                {!shown.length && <p className="adm-nav-group">Nothing matches</p>}
              </nav>
            </div>
            <div className="adm-main" key={tab}>
              <header className="adm-head">
                <h1>{TABS.find(([id]) => id === tab)[1]}</h1>
                <p>{TAB_LOOK[tab].about}</p>
              </header>
              {me?.temporary && <SetupAdminBanner me={me} />}
              {message && <div style={{ marginBottom: 14 }}><Notice message={message} /></div>}
              {tab === 'overview' && <OverviewTab who={who} notify={notify} onOpen={open} />}
              {tab === 'users' && <UsersTab notify={notify} />}
              {tab === 'keys' && <ApiKeysPanel notify={notify} me={who.user} />}
              {tab === 'automations' && <AutomationsTab notify={notify} />}
              {tab === 'flows' && <FlowsTab notify={notify} />}
              {tab === 'sources' && <DataSourcesPanel notify={notify} />}
              {tab === 'analytics' && <AnalyticsTab notify={notify} />}
              {tab === 'developer' && <DeveloperTab notify={notify} />}
              {tab === 'ai' && <AiTab notify={notify} />}
              {tab === 'systemdb' && <SystemDbTab notify={notify} />}
              {tab === 'limits' && <LimitsTab notify={notify} />}
              {tab === 'branding' && <BrandingTab who={who} notify={notify} />}
              {tab === 'monitoring' && <MonitoringTab notify={notify} />}
              {tab === 'traffic' && <TrafficTab notify={notify} />}
              {tab === 'capacity' && <CapacityTab notify={notify} />}
              {tab === 'deployrecord' && (who.superAdmin ? <DeployRecordTab notify={notify} /> : <section className="card"><p className="muted">Only a super admin can open the deployment record.</p></section>)}
              {tab === 'logs' && <LogsTab />}
            </div>
          </div>
        </main>
      )}
      <SiteFooter />
    </>
  );
}
