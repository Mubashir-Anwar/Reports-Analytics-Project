// A small headless Chrome driver over the DevTools protocol: no packages, only Node (22+: WebSocket is built in).
// launch() starts Chrome; browser.page() opens a page in its own context (own cookies); a page can goto, wait for a
// condition, click and type like a person (real mouse and keyboard events), and collects the page's JavaScript errors.
import { spawn } from 'node:child_process';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { delimiter, join } from 'node:path';
import { makeFolder, removeFolder, sleep, stopProcess, track } from './processes.mjs';

const HELP = 'The browser tests need Google Chrome, Chromium or Microsoft Edge on this machine (nothing is downloaded). '
  + 'Install one, or set CHROME_PATH to its program file. docs/TESTING.md, "Browser tests", has the rest.';

export function findChrome() {
  const own = process.env.CHROME_PATH;
  if (own) {
    if (!existsSync(own)) throw new Error(`CHROME_PATH points to a file that does not exist: ${own}\n${HELP}`);
    return own;
  }
  const fixed = [
    'C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', 'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  ];
  const onPath = ['google-chrome', 'google-chrome-stable', 'chromium', 'chromium-browser', 'microsoft-edge']
    .flatMap((name) => (process.env.PATH || '').split(delimiter).filter(Boolean).map((dir) => join(dir, name)));
  const found = [...fixed, ...onPath].find((file) => existsSync(file));
  if (!found) throw new Error(`No Chrome or Edge was found.\n${HELP}`);
  return found;
}

/** Why Chrome did not start, with what is needed to find out: the program, its profile folder, its own last words. */
function notStarted(what, file, profile, words) {
  const said = words.join('').trim().slice(-1500);
  return new Error(`Chrome did not start: ${what}\n  program: ${file}\n  profile: ${profile}\n`
    + `  it said: ${said || '(nothing)'}\n`
    + 'A security program, a sandbox or a policy may keep it from starting, or from writing to the temporary folder.\n'
    + `Try it by hand: "${file}" --headless=new --user-data-dir="${profile}-try" --dump-dom about:blank\n${HELP}`);
}

/** Starts headless Chrome. `before`: arguments ahead of Chrome's own (the driver's tests start other programs with it). */
export async function launch({ file = findChrome(), before = [], timeout = 30000 } = {}) {
  const profile = makeFolder('rs-chrome-');
  const args = [...before, '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--disable-extensions',
    '--disable-background-networking', '--disable-sync', '--password-store=basic', '--remote-debugging-port=0',
    `--user-data-dir=${profile}`, '--window-size=1366,900', ...(process.platform === 'linux' ? ['--no-sandbox'] : []), 'about:blank'];
  const words = [];
  let proc;
  let failed = '';
  try {
    try {
      proc = track(spawn(file, args, { stdio: ['ignore', 'ignore', 'pipe'] }));
    } catch (error) {                                    // Windows refuses some files at once
      throw notStarted(`it could not be run (${error.code || error.message})`, file, profile, words);
    }
    proc.on('error', (error) => { failed = `it could not be run (${error.code || error.message})`; });
    proc.on('exit', (code, signal) => { failed ||= `it ended at once (${signal || `exit code ${code}`})`; });
    proc.stderr?.on('data', (chunk) => { words.push(String(chunk)); if (words.length > 50) words.shift(); });
    const portFile = join(profile, 'DevToolsActivePort');
    const end = Date.now() + timeout;
    let lines = [];
    while (lines.length < 2) {
      if (failed) throw notStarted(failed, file, profile, words);
      if (Date.now() > end) throw notStarted(`it gave no DevTools port in ${timeout / 1000} s`, file, profile, words);
      try { lines = readFileSync(portFile, 'utf8').trim().split('\n'); } catch { lines = []; }
      if (lines.length < 2) await sleep(50);
    }
    const socket = new WebSocket(`ws://127.0.0.1:${lines[0]}${lines[1]}`);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(notStarted('its DevTools port did not answer in 10 s', file, profile, words)), 10000);
      socket.onopen = () => { clearTimeout(timer); resolve(); };
      socket.onerror = () => { clearTimeout(timer); reject(notStarted('its DevTools port refused the connection', file, profile, words)); };
    });
    return new Browser(socket, proc, profile);
  } catch (error) {
    if (proc) await stopProcess(proc);
    await removeFolder(profile, { tries: 10 });
    throw error;
  }
}

const ANSWER_MS = 60000;         // the longest one command may take

class Browser {
  constructor(socket, proc, profile) {
    Object.assign(this, { socket, proc, profile, next: 1, waiting: new Map(), listeners: new Set() });
    // Chrome that ends (or is ended) must fail the test that waits for it, not leave it waiting
    socket.onclose = () => {
      this.closed = true;
      for (const { reject, method } of this.waiting.values()) reject(new Error(`${method}: Chrome has ended`));
      this.waiting.clear();
    };
    socket.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.waiting.has(message.id)) {
        const { resolve, reject, method } = this.waiting.get(message.id);
        this.waiting.delete(message.id);
        if (message.error) reject(new Error(`${method}: ${message.error.message}`)); else resolve(message.result);
      } else if (message.method) {
        for (const listener of this.listeners) listener(message);
      }
    };
  }

  send(method, params = {}, sessionId = undefined) {
    if (this.closed) return Promise.reject(new Error(`${method}: Chrome has ended`));
    const id = this.next++;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.waiting.delete(id); reject(new Error(`${method}: Chrome did not answer in ${ANSWER_MS / 1000} s`)); }, ANSWER_MS);
      const done = (end) => (value) => { clearTimeout(timer); end(value); };
      this.waiting.set(id, { resolve: done(resolve), reject: done(reject), method });
      this.socket.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
    });
  }

  /** A new page in a context of its own: its own cookies and storage, like a new private window. */
  async page() {
    const { browserContextId } = await this.send('Target.createBrowserContext', { disposeOnDetach: true });
    const { targetId } = await this.send('Target.createTarget', { url: 'about:blank', browserContextId });
    const { sessionId } = await this.send('Target.attachToTarget', { targetId, flatten: true });
    const page = new Page(this, sessionId, targetId, browserContextId);
    await Promise.all(['Page.enable', 'Runtime.enable', 'Network.enable'].map((m) => page.send(m)));
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
    // BROWSER_TEST_SLOW=4 runs the page on a 4× slower CPU, like a small CI machine (to find timing problems locally)
    const slow = Number(process.env.BROWSER_TEST_SLOW || 0);
    if (slow > 1) await page.send('Emulation.setCPUThrottlingRate', { rate: slow });
    return page;
  }

  async close() {
    try { await Promise.race([this.send('Browser.close'), sleep(3000)]); } catch { /* already gone */ }
    try { this.socket.close(); } catch { /* already closed */ }
    await stopProcess(this.proc);
    await removeFolder(this.profile);
  }
}

export class Page {
  constructor(browser, sessionId, targetId, contextId) {
    Object.assign(this, { browser, sessionId, targetId, contextId, errors: [], failedRequests: [], loads: 0 });
    browser.listeners.add((message) => {
      if (message.sessionId !== sessionId) return;
      const { method, params } = message;
      if (method === 'Page.loadEventFired') this.loads += 1;
      if (method === 'Runtime.exceptionThrown') {
        const d = params.exceptionDetails;
        this.errors.push(`${d.exception?.description || d.text} (${d.url || ''}:${d.lineNumber})`);
      }
      if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
        this.errors.push(`console.error: ${params.args.map((a) => a.value ?? a.description ?? '').join(' ')}`);
      }
      if (method === 'Network.responseReceived' && params.response.status >= 500) {
        this.failedRequests.push(`${params.response.status} ${params.response.url}`);
      }
    });
  }

  send(method, params = {}) { return this.browser.send(method, params, this.sessionId); }

  async goto(url) {
    const before = this.loads;
    const { errorText } = await this.send('Page.navigate', { url });
    if (errorText) throw new Error(`${url}: ${errorText}`);
    await this.waitFor(() => this.loads > before, { what: `load of ${url}`, local: true });
  }

  /** Runs an expression in the page and returns its (JSON) value. */
  async eval(expression) {
    const { result, exceptionDetails } = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true });
    if (exceptionDetails) throw new Error(`${expression}: ${exceptionDetails.exception?.description || exceptionDetails.text}`);
    return result.value;
  }

  /** Waits until `condition` (an expression in the page, or a local function with local: true) is truthy. */
  async waitFor(condition, { timeout = 15000, what = String(condition), local = false } = {}) {
    const end = Date.now() + timeout;
    let last;
    while (Date.now() < end) {
      try { last = local ? await condition() : await this.eval(condition); } catch { last = undefined; }
      if (last) return last;
      await sleep(100);
    }
    const text = local ? '' : await this.text().catch(() => '');
    throw new Error(`Timed out waiting for ${what}\nPage: ${await this.url().catch(() => '?')}\n${text.slice(0, 600)}`);
  }

  url() { return this.eval('location.href'); }

  text(selector = 'body') { return this.eval(`(document.querySelector(${JSON.stringify(selector)})?.innerText || '')`); }

  waitForText(text, options = {}) {
    return this.waitFor(`document.body && document.body.innerText.includes(${JSON.stringify(text)})`, { what: `the text "${text}"`, ...options });
  }

  /** The visible elements matching `selector` whose text contains `text` (all of them when text is empty). */
  count(selector, text = '') {
    return this.eval(`[...document.querySelectorAll(${JSON.stringify(selector)})].filter((e) => e.offsetParent !== null && e.innerText.includes(${JSON.stringify(text)})).length`);
  }

  /** Clicks the first visible element matching `selector` (and containing `text`) with a real mouse click.
      Like a person, it waits until the element has stopped moving (dialogs and panels fold into place in 3D). */
  async click(selector, text = '') {
    const where = `(() => {
      const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((e) => e.offsetParent !== null && !e.disabled && e.innerText.includes(${JSON.stringify(text)}));
      if (!el) return null;
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const r = el.getBoundingClientRect();
      return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
    })()`;
    let last = null;
    const box = await this.waitFor(async () => {
      const now = await this.eval(where).catch(() => null);
      const still = now && last && Math.abs(now.x - last.x) < 0.5 && Math.abs(now.y - last.y) < 0.5;
      last = now;
      return still ? now : null;
    }, { local: true, what: `${selector} "${text}" to click (in place)` });
    for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) {
      await this.send('Input.dispatchMouseEvent', { type, x: box.x, y: box.y, button: 'left', clickCount: 1 });
    }
  }

  /** Types into a field like a person: focus it, select what is there, insert the text. */
  async type(selector, value) {
    await this.waitFor(`!!document.querySelector(${JSON.stringify(selector)})`, { what: `${selector} to type into` });
    await this.eval(`(() => { const el = document.querySelector(${JSON.stringify(selector)}); el.focus(); el.select?.(); })()`);
    await this.send('Input.insertText', { text: value });
  }

  /** Chooses an option of a <select> (the first visible one matching `selector` that has this option). */
  async select(selector, value) {
    await this.waitFor(`(() => {
      const el = [...document.querySelectorAll(${JSON.stringify(selector)})].find((e) => e.offsetParent !== null && [...e.options].some((o) => o.value === ${JSON.stringify(value)}));
      if (!el) return false;
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, ${JSON.stringify(value)});
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`, { what: `${selector} with the option ${value}` });
  }

  async press(key) {
    const codes = { Enter: 13, Escape: 27, Tab: 9 };
    for (const type of ['keyDown', 'keyUp']) {
      await this.send('Input.dispatchKeyEvent', { type, key, code: key, windowsVirtualKeyCode: codes[key], ...(key === 'Enter' && type === 'keyDown' ? { text: '\r' } : {}) });
    }
  }

  async screenshot(file) {
    const { data } = await this.send('Page.captureScreenshot', { format: 'png' });
    writeFileSync(file, Buffer.from(data, 'base64'));
  }

  async close() {
    try { await this.browser.send('Target.disposeBrowserContext', { browserContextId: this.contextId }); } catch { /* gone */ }
  }
}
