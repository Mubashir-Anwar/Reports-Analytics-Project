// Who is signed in, for every page. The session is an HttpOnly cookie set by /api/server/login,
// so no token is kept in the page; the server checks the same rights on every API call.
import { useEffect, useState } from 'react';

let mePromise = null;

/** { username, rights: [...], superAdmin, role } or null when signed out. Asked once per page load. */
export function getMe() {
  if (!mePromise) {
    mePromise = fetch('/api/server/me', { credentials: 'same-origin', cache: 'no-store' })
      .then((response) => (response.ok ? response.json() : null))
      .then((me) => { syncMyStyle(me); return me; })
      .catch(() => null);
  }
  return mePromise;
}

/** The page style follows the user: their own choice from the server ("" = the admin's default). A temporary setup
 * account has no row on the server, so its choice stays in this browser only. */
function syncMyStyle(me) {
  const look = window.ReportingLook;
  if (!me || !look?.syncStyle) return;
  look.syncStyle(me.temporary || !('style' in me) ? { defaultStyle: me.defaultStyle } : { own: me.style || '', defaultStyle: me.defaultStyle });
}

/** Keep the user's page style on the server ('' = back to the default) and show it at once. */
export async function saveMyStyle(style) {
  window.ReportingLook?.saveStyle(style);
  const me = await getMe();
  if (!me || me.temporary) return;
  try {
    await fetch('/api/server/me/style', { method: 'PUT', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ style }) });
  } catch { /* offline: this browser keeps it; the next sign-in shows the server's choice */ }
  mePromise = Promise.resolve({ ...me, style: style || null });
}

export function useMe() {
  const [me, setMe] = useState(undefined); // undefined = still asking
  useEffect(() => { let live = true; getMe().then((value) => { if (live) setMe(value); }); return () => { live = false; }; }, []);
  return me;
}

export { safeNext } from './safeNext.js';

/** Send the browser to the sign-in page and come back here afterwards. */
export function goSignIn() {
  const here = window.location.pathname + window.location.search;
  window.location.assign(`/login?next=${encodeURIComponent(here)}`);
}

export async function signOut() {
  try {
    await fetch('/api/server/logout', { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  } finally {
    mePromise = null;
    window.location.assign('/login');
  }
}

/** fetch(), but a server that does not answer (stopped, restarting, network down) gives a clear message
 * instead of the browser's "Failed to fetch". */
export async function reach(path, options) {
  try {
    return await fetch(path, options);
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    const failure = new Error('Cannot reach the reporting server: it is not running, is restarting, or the network is down. Start the service (uvicorn) and try again.');
    failure.status = 0;
    throw failure;
  }
}
