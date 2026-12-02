// Starts what a browser test needs: the service on a free port with a throwaway data folder (serve.py), test accounts
// with random passwords, one published report, and headless Chrome. Nothing touches a real server or real data.
//
// startService() → { url, accounts, adminToken, api(), stop() }; launch Chrome with chrome.mjs; signIn(page, account).
import { spawn } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, mkdtempSync, rmSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
export const ROOT = resolve(here, '../../..');
export const OUTPUT = join(here, 'output');            // screenshots of failed tests (not committed)
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

function python() {
  if (process.env.PYTHON) return process.env.PYTHON;
  for (let dir = ROOT; ; dir = dirname(dir)) {           // a .venv in the project or a folder above it (a worktree)
    for (const file of ['.venv/Scripts/python.exe', '.venv/bin/python']) if (existsSync(join(dir, file))) return join(dir, file);
    if (dirname(dir) === dir) break;
  }
  return process.platform === 'win32' ? 'python' : 'python3';
}

function freePort() {
  return new Promise((done, fail) => {
    const server = createServer();
    server.once('error', fail);
    server.listen(0, '127.0.0.1', () => { const { port } = server.address(); server.close(() => done(port)); });
  });
}

const secret = () => `${randomBytes(12).toString('base64url')}-Aa1`;

/** Who signs in during the tests: each has exactly these rights. */
export const ACCOUNTS = {
  boss: { rights: [], superAdmin: true },
  dina: { rights: ['designer'] },
  rana: { rights: ['runner'] },
  sam: { rights: ['server', 'runner'] },
  ana: { rights: ['analytics'] },
  quinn: { rights: ['query'] },
  newbie: { rights: ['runner'] },          // keeps the password the administrator gave
};

export async function startService() {
  const data = mkdtempSync(join(tmpdir(), 'rs-browser-'));
  const adminToken = `browser-${randomBytes(24).toString('hex')}`;
  const port = await freePort();
  const url = `http://127.0.0.1:${port}`;
  const log = [];
  const proc = spawn(python(), [join(here, 'serve.py'), String(port)], {
    cwd: ROOT, env: { ...process.env, REPORTING_DATA_DIR: data, REPORTING_ADMIN_TOKEN: adminToken, PYTHONUNBUFFERED: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  for (const stream of [proc.stdout, proc.stderr]) stream.on('data', (chunk) => { log.push(String(chunk)); if (log.length > 200) log.shift(); });
  let exited = null;
  proc.on('exit', (code) => { exited = code; });

  const api = async (method, path, body) => {
    const response = await fetch(url + path, {
      method, headers: { 'X-Admin-Token': adminToken, ...(body ? { 'Content-Type': 'application/json' } : {}) },
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await response.text();
    if (!response.ok) throw new Error(`${method} ${path} → ${response.status}: ${text.slice(0, 300)}`);
    return (response.headers.get('content-type') || '').includes('json') ? JSON.parse(text) : text;
  };

  for (let i = 0; ; i += 1) {
    if (exited !== null) throw new Error(`The service stopped (${exited}):\n${log.join('').slice(-3000)}`);
    try { if ((await fetch(`${url}/health`)).status < 500) break; } catch { /* not yet */ }
    if (i > 600) { proc.kill(); throw new Error(`The service did not start:\n${log.join('').slice(-3000)}`); }
    await sleep(100);
  }

  // An account an administrator makes must choose its own password at the first sign-in. The test accounts do that
  // here (as their owner would), except "newbie", whose first sign-in is a test of its own.
  const accounts = {};
  for (const [username, account] of Object.entries(ACCOUNTS)) {
    const first = secret();
    await api('POST', '/api/admin/users', { username, email: `${username}@example.com`, password: first, ...account });
    accounts[username] = { username, password: first, ...account };
    if (username === 'newbie') continue;
    const json = { 'Content-Type': 'application/json' };
    const login = await fetch(`${url}/api/server/login`, { method: 'POST', headers: json, body: JSON.stringify({ username, password: first }) });
    const cookie = (login.headers.getSetCookie?.() || []).map((c) => c.split(';')[0]).join('; ');
    const own = secret();
    const changed = await fetch(`${url}/api/server/account/password`, { method: 'POST', headers: { ...json, Cookie: cookie },
      body: JSON.stringify({ currentPassword: first, newPassword: own }) });
    if (!login.ok || !changed.ok) throw new Error(`${username}: could not choose a password (${login.status}, ${changed.status} ${await changed.text()})`);
    accounts[username].password = own;
  }
  const report = {
    id: 'SALES1', title: 'Sales by customer', collection: 'orders', connectionId: 'default', parameters: [],
    queryLanguage: 'aggregation-json', querySource: '[{"$project": {"Name": 1, "City": 1, "Amount": 1}}]',
    columns: ['Name', 'City', 'Amount'], formats: ['csv', 'pdf', 'xlsx'], folder: 'General',
  };
  await api('PUT', '/api/admin/workspace/SALES1?create=true', report);
  await api('POST', '/api/admin/workspace/SALES1/publish', {});

  return {
    url, accounts, adminToken, api, log,
    async stop() {
      proc.kill();
      for (let i = 0; i < 30 && exited === null; i += 1) await sleep(100);
      for (let i = 0; i < 20; i += 1) { try { rmSync(data, { recursive: true, force: true }); break; } catch { await sleep(200); } }
    },
  };
}

/** Signs in on /login like a person and waits until the page after it has loaded. */
export async function signIn(page, service, account, next = '') {
  await page.goto(`${service.url}/login${next ? `?next=${encodeURIComponent(next)}` : ''}`);
  await page.type('input[name="username"]', account.username);
  await page.type('input[name="password"]', account.password);
  await page.click('button[type="submit"]', 'Sign in');
  await page.waitFor(`!location.pathname.startsWith('/login')`, { what: `${account.username} to be signed in` });
  await page.waitFor(`document.readyState === 'complete'`);
}

/** Query: opens a saved data source from "▤ Open" (the list on the left shows only the open ones). */
export async function openQuerySource(page, name) {
  await page.click('.q-open-source', 'Open');
  await page.click('.q-open-list button', name);
  await page.waitFor(`[...document.querySelectorAll('.qt-adapter.connected .qt-head')].some((b) => b.innerText.includes(${JSON.stringify(name)}))`,
    { what: `${name} to connect`, timeout: 20000 });
}

/** Runs `body(page)` in a fresh page; on failure saves a screenshot to tests/browser/output/<name>.png. */
export async function withPage(browser, name, body) {
  const page = await browser.page();
  try {
    await body(page);
  } catch (error) {
    mkdirSync(OUTPUT, { recursive: true });
    const file = join(OUTPUT, `${name.replace(/[^a-z0-9]+/gi, '-')}.png`);
    await page.screenshot(file).catch(() => {});
    error.message += `\n(screenshot: ${file})${page.errors.length ? `\nPage errors:\n${page.errors.join('\n')}` : ''}`;
    throw error;
  } finally {
    await page.close();
  }
}
