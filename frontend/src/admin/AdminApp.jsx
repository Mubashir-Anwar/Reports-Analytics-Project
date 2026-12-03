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
import LogsTab from './LogsTab.jsx';
import MonitoringTab from './MonitoringTab.jsx';
import CapacityTab from './CapacityTab.jsx';
import OverviewTab from './OverviewTab.jsx';
import UsersTab from './UsersTab.jsx';
import { SetupAdminBanner } from '../shared/SetupAdmin.jsx';
import { signOut, useMe } from '../shared/session.js';

const TABS = [['overview', 'Overview'], ['users', 'Users & rights'], ['keys', 'API keys'], ['automations', 'Automations'], ['flows', 'Flows'], ['developer', 'API & Postman'], ['ai', 'AI & MCP'], ['sources', 'Data sources'], ['analytics', 'Analytics'], ['systemdb', 'System database'], ['limits', 'Limits'], ['monitoring', 'Monitoring'], ['capacity', 'Capacity'], ['deployrecord', 'Deployment record'], ['branding', 'Name & look'], ['logs', 'Logs']];
/** Side navigation of the new look: icon (SVG path), colour tint and the group a tab sits in. */
export const TAB_LOOK = {
  overview: { tint: 'b', group: '', path: 'M4 13h6V4H4zM14 20h6v-9h-6zM4 20h6v-4H4zM14 7h6V4h-6z' },
  users: { tint: 'v', group: 'People', path: 'M16 19v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1M9.5 10a3 3 0 1 0 0-6 3 3 0 0 0 0 6M21 19v-1a4 4 0 0 0-3-3.8M15.5 4.2a3 3 0 0 1 0 5.6' },
  keys: { tint: 'b', group: 'Apps', path: 'M15 7a4 4 0 1 1-3.9 4.9L4 19v-3h3v-2h2l1.1-1.1A4 4 0 0 1 15 7zM16 10h.01' },
  automations: { tint: 'g', group: 'Apps', path: 'M13 3L4 14h7l-1 7 9-11h-7l1-7z' },
  flows: { tint: 'b', group: 'Apps', path: 'M5 4h6v5H5zM13 15h6v5h-6zM8 9v4h8v2' },
  developer: { tint: 'b', group: 'Apps', path: 'M8 8l-4 4 4 4M16 8l4 4-4 4M13.5 5l-3 14' },
  ai: { tint: 'v', group: 'Apps', path: 'M12 3l1.8 4.6L18.5 9l-4.7 1.6L12 15l-1.8-4.4L5.5 9l4.7-1.4zM18 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z' },
  sources: { tint: 'g', group: 'Data', path: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6' },
  analytics: { tint: 'c', group: 'Data', path: 'M4 20V10M10 20V4M16 20v-7M22 20H2' },
  systemdb: { tint: 'c', group: 'Service', path: 'M3 5h18v6H3zM3 13h18v6H3zM7 8h.01M7 16h.01' },
  limits: { tint: 'v', group: 'Service', path: 'M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6' },
  monitoring: { tint: 'g', group: 'Service', path: 'M3 12h4l3-8 4 16 3-8h4' },
  capacity: { tint: 'c', group: 'Service', path: 'M3 20h18M5 20V9h4v11M10 20V4h4v16M15 20v-7h4v7' },
  deployrecord: { tint: 'b', group: 'Service', path: 'M6 3h12v18H6zM9 7h6M9 11h6M9 15h3M15 17l1.5 1.5L19 16' },
  branding: { tint: 'a', group: 'Service', path: 'M12 3a9 9 0 1 0 0 18c1 0 1.5-.8 1.5-1.6 0-.9-.7-1.4-.7-2.2 0-.9.7-1.7 1.7-1.7H17a4 4 0 0 0 4-4c0-4.7-4-8.5-9-8.5zM7.5 11h.01M10 7h.01M15 7.5h.01' },
  logs: { tint: 'a', group: 'Service', path: 'M6 3h9l4 4v14H6zM14 3v5h5M9 12h7M9 16h7' },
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
  const notify = useCallback((text, kind = 'ok') => setMessage(text ? { text, kind } : null), []);

  return (
    <>
      <Topbar current="/admin" />
      {state === 'checking' && <div className="login-wrap"><p className="muted">Connecting…</p></div>}
      {state === 'denied' && <div className="login-wrap"><div className="card login"><Notice message={message} /><button className="btn" onClick={signOut}>Sign out and use another account</button></div></div>}
      {state === 'ready' && (
        <main className="page adm-new">
          <div className="adm-split">
            <nav className="adm-nav" role="tablist" aria-label="Administration" aria-orientation="vertical">
              <div className="adm-nav-head"><p className="eyebrow">Administration</p><b>Control room</b><small>{who.version}</small></div>
              {tabs.map(([id, label], index) => {
                const look = TAB_LOOK[id];
                const groupStart = look.group && TAB_LOOK[tabs[index - 1]?.[0]]?.group !== look.group;
                return (
                  <div key={id} className="adm-nav-item" style={{ '--i': index }}>
                    {groupStart && <p className="adm-nav-group">{look.group}</p>}
                    <button role="tab" aria-selected={tab === id} className={`tint-${look.tint} ${tab === id ? 'on' : ''}`} onClick={() => { setTab(id); setMessage(null); }}>
                      <span className="adm-ico"><TabIcon id={id} /></span>{label}
                    </button>
                  </div>
                );
              })}
            </nav>
            <div className="adm-main" key={tab}>
              <div className="page-head adm-head">
                <div>
                  <p className="eyebrow">{tab === 'overview' ? 'Administration' : TAB_LOOK[tab].group || 'Administration'}</p>
                  <h1>{tab === 'overview' ? 'Server administration' : TABS.find(([id]) => id === tab)[1]}</h1>
                  {tab === 'overview' && <p className="muted">Users and rights, API keys and Postman, analytics datasets and dashboards, the system database the service keeps its own data in, and the logs. Reports are designed in the <a href="/designer">Designer</a> and published to the <a href="/server">Server</a>.</p>}
                </div>
                <span className={`adm-head-ico tint-${TAB_LOOK[tab].tint}`} aria-hidden="true"><TabIcon id={tab} /></span>
              </div>
              {me?.temporary && <SetupAdminBanner me={me} />}
              {message && <div style={{ marginBottom: 14 }}><Notice message={message} /></div>}
              {tab === 'overview' && <OverviewTab who={who} notify={notify} onOpen={(id) => { setTab(id); setMessage(null); }} />}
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
