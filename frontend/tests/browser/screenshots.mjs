// Takes the pictures of the documentation again, all of them or the ones named:
//
//     node tests/browser/screenshots.mjs <out folder> [name …]
//
// It starts the same throwaway service as the browser tests (a new temporary data folder, made-up data, nothing real),
// opens each page in headless Chrome and saves <name>.jpg. A picture that cannot be taken is named at the end and the
// exit code is 1. This is not a test (the runner only picks *.test.mjs). The documents use them from docs/screenshots/.
import { mkdirSync, rmSync, writeFileSync } from 'node:fs';
import { hostname } from 'node:os';
import { join, resolve } from 'node:path';
import { openQuerySource, signIn, startAll, stopAll } from './harness.mjs';

const [outArg, ...wanted] = process.argv.slice(2);
if (!outArg) { console.error('node tests/browser/screenshots.mjs <out folder> [name …]'); process.exit(2); }
const out = resolve(outArg);
mkdirSync(out, { recursive: true });
const WIDTH = 1440;
const HEIGHT = 900;
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));

const [service, browser] = await startAll();
const { boss } = service.accounts;

// ---------------------------------------------------------------- made-up data
/** Calls the service from the signed-in page (its cookies). */
const call = (page, method, path, body) => page.eval(`fetch(${JSON.stringify(path)}, { method: ${JSON.stringify(method)},
  headers: { 'Content-Type': 'application/json' }, ${body === undefined ? '' : `body: ${JSON.stringify(JSON.stringify(body))}`} })
  .then(async (r) => { const t = await r.text(); if (!r.ok) throw new Error(r.status + ' ' + t.slice(0, 200)); return t; })`);

async function prepare(page) {
  const tries = {
    folder: () => call(page, 'POST', '/api/server/folders', { path: 'Finance', name: 'Finance' }),
    // published by a person, so "Deployed by" shows a name
    publish: () => call(page, 'POST', '/api/admin/workspace/SALES1/publish', { replace: true }),
    samples: async () => {
      await page.goto(`${service.url}/analytics`);
      await page.waitForText('Sample dashboards', { timeout: 30000 });
      await page.click('button', 'Add all');
      await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the samples', timeout: 40000 });
    },
    // a file as a data source, for Query
    file: async () => {
      const cities = ['Karachi', 'Lahore', 'Islamabad', 'Multan'];
      const rows = Array.from({ length: 60 }, (_, n) => `${1001 + n},Customer ${String(1 + n % 12).padStart(2, '0')},${cities[n % 4]},${1200 + ((n * 737) % 9000)},2026-${String(1 + n % 12).padStart(2, '0')}-15`);
      const csv = ['OrderNo,Customer,City,Amount,OrderDate', ...rows].join('\n');
      await call(page, 'POST', '/api/data-sources/orders_file/files', { kind: 'files', name: 'orders.csv', file: Buffer.from(csv).toString('base64') });
      await call(page, 'POST', '/api/data-sources', { id: 'orders_file', name: 'Orders file', type: 'files', uri: 'files://local/orders_file', database: 'orders_file', area: 'query', create: true });
    },
    // a few runs, so Home, the run log and Monitoring are not empty
    runs: async () => {
      for (const format of ['pdf', 'xlsx', 'csv']) {
        await openReport(page);
        await page.select('select', format);
        await page.click('button', 'Run in background');
        await sleep(2500);
      }
    },
  };
  for (const [name, run] of Object.entries(tries)) await run().catch((error) => console.error(`prepare ${name}: ${String(error.message).slice(0, 400)}`));
}

// ---------------------------------------------------------------- what each picture needs
const js = (text) => JSON.stringify(text);
const has = (selector) => `!!document.querySelector(${js(selector)})`;
const go = (path, ready = '') => async (page) => {
  await page.goto('about:blank');             // so an address that differs only after the # loads again too
  await page.goto(`${service.url}${path}`);
  await page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page', timeout: 30000 });
  if (ready) await page.waitFor(has(ready), { what: ready, timeout: 30000 });
  await sleep(1600);
};
const hash = (path, tab) => async (page) => { await go(`${path}#${tab}`)(page); await sleep(700); };
const click = (selector, text = '') => async (page) => { await page.click(selector, text); await sleep(900); };
const wait = (ms) => () => sleep(ms);
const steps = (...list) => async (page) => { for (const step of list) await step(page); };
const evaluate = (code) => async (page) => { await page.eval(code); await sleep(800); };

async function key(page, name, modifiers = 0) {
  const code = /^[a-z]$/.test(name) ? `Key${name.toUpperCase()}` : name;
  for (const type of ['keyDown', 'keyUp']) {
    await page.send('Input.dispatchKeyEvent', { type, key: name, code, modifiers, windowsVirtualKeyCode: name.length === 1 ? name.toUpperCase().charCodeAt(0) : 27 });
  }
  await sleep(700);
}

/** The Designer with a ready-made layout on the page. */
const layout = (tab, name) => async (page) => {
  await go('/designer', 'button.rb-doc')(page);
  await page.click('button.rb-doc');
  await page.click('[role=menuitem]', 'Layouts');
  await page.waitFor(`document.querySelectorAll('.lg-card').length >= 15`, { what: 'the layouts' });
  if (tab) await page.click('.lg-tabs button', tab);
  await page.click('.lg-card', name);
  await sleep(700);
};
const onCanvas = (tab, name) => async (page) => {
  await layout(tab, name)(page);
  await page.click('.lg-foot .btn.primary');
  await sleep(900);
  await page.eval(`[...document.querySelectorAll('button')].find((b) => /start from the ready-made/.test(b.innerText))?.click()`);
  await page.waitFor(`!document.querySelector('.template-modal') && ${has('.zoom-pill')}`, { what: 'the page' });
  await sleep(900);
};
const ribbon = (name) => steps(onCanvas('Letters', 'Offer letter'), click('[role=tab]', name));

/** A made-up certificate as a picture, chosen in File → Import design. */
const importDesign = async (page) => {
  await page.goto('about:blank');
  await page.eval(`document.body.style.background = '#fff'; document.body.innerHTML = '<div style="background:#fff;margin:60px auto;width:1100px;height:640px;border:10px double #1f3a5f;text-align:center;font:32px Arial;padding-top:50px;color:#000">'
    + '<p style="font-size:54px;margin:10px">Certificate of Completion</p><p>This is to certify that</p><p style="font-size:44px;margin:10px">{{StudentName}}</p><p>has completed the course</p>'
    + '<p style="font-size:36px;margin:10px">{{CourseName}}</p><p>Grade: {{Grade}}</p><p>Date: {{IssueDate}}</p></div>'`);
  await sleep(400);
  const file = join(out, 'certificate.png');
  await page.screenshot(file);
  await onCanvas('Letters', 'Offer letter')(page);
  await page.click('button.rb-doc');
  await page.click('[role=menuitem]', 'Import design');
  await sleep(700);
  const { root } = await page.send('DOM.getDocument', { depth: -1, pierce: true });
  const { nodeId } = await page.send('DOM.querySelector', { nodeId: root.nodeId, selector: '.modal input[type=file], [role=dialog] input[type=file]' });
  await page.send('DOM.setFileInputFiles', { nodeId, files: [file] });
  await sleep(1500);
};
const readDesign = async (page) => {
  await page.click('button', 'Read the file');
  await page.waitFor(`/field|text/i.test(document.querySelector('[role=dialog], .modal')?.innerText || '') && !document.body.innerText.includes('Reading')`, { what: 'the file to be read', timeout: 90000 });
  await sleep(9000);
};

/** One of the sample dashboards. */
const dashboard = (name) => async (page) => {
  await go('/analytics')(page);
  await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the samples', timeout: 30000 });
  await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample')].find((s) => s.innerText.includes(${js(name)})).querySelector('a').getAttribute('href')`);
  await page.waitFor(`document.querySelectorAll('.tile').length >= 4 && !document.body.innerText.includes('Loading…')`, { what: 'the tiles', timeout: 30000 });
  await sleep(2600);
};
const editTile = steps(dashboard('Customers across'), click('button', 'Edit'), click('.tile button', 'Fields'));
const openReport = steps(go('/server'), click('button.report-card', 'Sales by customer'));

/** The form of a new schedule, in a report's panel. */
const scheduleReport = async (page) => {
  await openReport(page);
  await page.eval(`[...document.querySelectorAll('[role=tab], button')].filter((b) => b.innerText.trim() === 'Schedules').at(-1).click()`);
  await sleep(1200);
  await page.eval(`[...document.querySelectorAll('button')].find((b) => /Schedule this report/.test(b.innerText))?.click()`);
  await sleep(1500);
};

/** No real machine name in a public picture. */
const hideMachineName = `(() => {
  const name = new RegExp(${js(hostname())}, 'gi');
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (walk.nextNode()) if (name.test(walk.currentNode.data)) walk.currentNode.data = walk.currentNode.data.replace(name, 'reports-1');
})()`;

const SHOTS = {
  home: go('/home', '.hm-part'),
  look: steps(go('/home', '.hm-part'), click('.fx-style-btn')),
  'designer-setup': steps(go('/designer', 'button.rb-doc'), click('[role=tab]', 'Setup')),
  'designer-gallery': layout('', 'Invoice'),
  'designer-own-design-question': steps(layout('', 'Invoice'), click('.lg-foot .btn.primary')),
  'designer-design': onCanvas('Letters', 'Offer letter'),
  'designer-invoice': onCanvas('', 'Invoice'),
  'designer-palette': steps(onCanvas('Letters', 'Offer letter'), (page) => key(page, 'k', 2)),
  'designer-filemenu': steps(onCanvas('Letters', 'Offer letter'), click('button.rb-doc')),
  'designer-insert': ribbon('Insert'),   // the widest ribbon
  'designer-format': ribbon('Format'),
  'designer-arrange': ribbon('Arrange'),
  'designer-page': ribbon('Page'),
  'designer-data': ribbon('Data'),
  'designer-review': ribbon('Review'),
  'designer-zoombar': steps(onCanvas('Letters', 'Offer letter'), evaluate(`document.querySelector('.zoom-pill .zp-grip').focus()`)),
  'designer-import': steps(onCanvas('Letters', 'Offer letter'), click('button.rb-doc'), click('[role=menuitem]', 'Import design')),
  'designer-import-file': importDesign,
  'designer-import-result': steps(importDesign, readDesign),
  'designer-import-applied': steps(importDesign, readDesign, evaluate(`[...document.querySelectorAll('[role=dialog] button, .modal button')].find((b) => /^(Put|Apply|Use|Add|Place)/.test(b.innerText.trim()))?.click()`), wait(2500)),
  'designer-source': steps(onCanvas('Letters', 'Offer letter'), click('[role=tab]', 'Source')),
  'server-repo': go('/server'),
  'server-resource': openReport,
  'server-contextmenu': steps(go('/server'), evaluate(`(() => { const el = [...document.querySelectorAll('button.report-card')].find((b) => b.innerText.includes('Sales by customer')); const r = el.getBoundingClientRect();
    el.dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: r.left + 60, clientY: r.top + 30 })); })()`)),
  'server-schedules': scheduleReport,
  'server-runs': steps(go('/server'), click('[role=tab]', 'Runs')),
  'server-sources': hash('/server', 'sources'),
  'server-permissions': steps(go('/server'), click('button', 'Permissions')),
  'query-start': go('/query'),
  query: async (page) => {
    await go('/query')(page);
    await openQuerySource(page, 'Orders file');
    await page.waitForText('orders');
    await page.eval(`[...document.querySelectorAll('.qt-adapter.connected *')].filter((e) => e.children.length === 0 && e.innerText?.trim() === 'orders')[0]?.click()`);
    await sleep(3500);
  },
  'analytics-start': go('/analytics'),
  'analytics-dashboard': dashboard('Customers across'),
  'analytics-theme': steps(editTile, click('.viz-tabs [role=tab], .viz-tabs button', 'Theme')),
  'analytics-look': steps(editTile, click('.viz-tabs [role=tab], .viz-tabs button', 'Format')),
  'analytics-edit': editTile,
  'analytics-filters': async (page) => {
    await dashboard('Customers across')(page);
    await page.click('button', 'Filters');
    await page.click('button', 'Add a filter');
    await sleep(700);
    await page.eval(`(() => { const el = document.querySelector('.fp-pane select, .filter-pane select, aside select');
      if (el) { const o = [...el.options].find((x) => /^City$/.test(x.text.trim())); if (o) { Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, o.value); el.dispatchEvent(new Event('change', { bubbles: true })); } }
      else [...document.querySelectorAll('button, [role=option], [role=menuitem]')].find((b) => b.innerText.trim() === 'City')?.click(); })()`);
    await sleep(1800);
    await page.eval(`[...document.querySelectorAll('label')].filter((l) => /^(Karachi|Lahore)\\b/.test(l.innerText.trim())).forEach((l) => l.click())`);
    await sleep(2500);
  },
  'analytics-hover': async (page) => {
    await dashboard('Branches and products')(page);
    const at = await page.eval(`(() => { const r = document.querySelector('.tile canvas').getBoundingClientRect(); return { x: r.left + r.width * 0.45, y: r.top + r.height * 0.28 }; })()`);
    for (const dx of [-30, -10, 0]) { await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: at.x + dx, y: at.y }); await sleep(250); }
    await sleep(2500);
  },
  'analytics-data-age': steps(dashboard('Customers across'), evaluate(`document.querySelector('.tile .tile-info > summary').click()`)),
  'analytics-dataset': steps(go('/analytics'), click('a[href^="#ds/"], .bi-side a, .bi-side button', 'Orders'), wait(1800)),
  'analytics-model': hash('/analytics', 'model'),
  'analytics-query': hash('/analytics', 'q'),
  'analytics-etl': hash('/analytics', 'etl'),
  'analytics-python': hash('/analytics', 'py'),
  'analytics-ml': async (page) => {
    await hash('/analytics', 'ml')(page);
    const orders = await page.eval(`(() => { const el = [...document.querySelectorAll('select')].find((s) => [...s.options].some((o) => o.text.includes('Orders'))); return [...el.options].find((o) => o.text.includes('Orders')).value; })()`);
    await page.select('select', orders);
    await sleep(1500);
    await page.eval(`(() => { const el = [...document.querySelectorAll('select')].find((s) => [...s.options].some((o) => o.value === 'kmeans')); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, 'kmeans'); el.dispatchEvent(new Event('change', { bubbles: true })); })()`);
    await sleep(7000);
  },
  'analytics-sources': hash('/analytics', 'sources'),
  'analytics-embed': hash('/analytics', 'embed'),
  'admin-overview': hash('/admin', 'overview'),
  'admin-users': hash('/admin', 'users'),
  'admin-users-bulk': steps(hash('/admin', 'users'), click('.ut-tabs button', 'Add many')),
  'admin-users-folders': steps(hash('/admin', 'users'), click('.ut-tabs button', 'Who can open'), click('button', 'Show'), wait(1500)),
  'admin-apikeys': steps(hash('/admin', 'keys'), click('button', 'New key'), wait(900)),
  'admin-automations': hash('/admin', 'automations'),
  'admin-flows': steps(hash('/admin', 'flows'), click('button', 'New flow'), wait(900)),
  'admin-postman': hash('/admin', 'developer'),
  'admin-ai': hash('/admin', 'ai'),
  'admin-datasources': hash('/admin', 'sources'),
  'admin-analytics': hash('/admin', 'analytics'),
  'admin-sysdb': hash('/admin', 'systemdb'),
  'admin-limits': hash('/admin', 'limits'),
  'admin-monitoring': hash('/admin', 'monitoring'),
  'admin-traffic': hash('/admin', 'traffic'),
  'admin-capacity': hash('/admin', 'capacity'),
  'admin-look': hash('/admin', 'branding'),
  'admin-logs': steps(hash('/admin', 'logs'), click('button', 'Audit trail'), wait(1200)),
};

const missed = [];
try {
  const page = await browser.page();
  await page.send('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false });
  browser.listeners.add((message) => {       // "Leave this page?": yes, so no picture waits for ever
    if (message.sessionId === page.sessionId && message.method === 'Page.javascriptDialogOpening') page.send('Page.handleJavaScriptDialog', { accept: true }).catch(() => {});
  });
  await signIn(page, service, boss, '/home');
  await prepare(page);
  const names = wanted.length ? wanted : Object.keys(SHOTS);
  for (const name of names) {
    try {
      if (!SHOTS[name]) throw new Error('no such picture');
      await SHOTS[name](page);
      await page.eval(`document.querySelectorAll('.tm-toast').forEach((el) => el.remove())`);
      await page.eval(hideMachineName);
      if ((await page.text()).toLowerCase().includes(hostname().toLowerCase())) throw new Error('the name of this computer is on the page');
      const { data } = await page.send('Page.captureScreenshot', { format: 'jpeg', quality: 84 });
      writeFileSync(join(out, `${name}.jpg`), Buffer.from(data, 'base64'));
      console.log(name);
    } catch (error) {
      missed.push(`${name}: ${String(error.message || error).split('\n')[0]}`);
      console.error(`MISSED ${missed.at(-1)}`);
    }
  }
} finally {
  await stopAll(service, browser);
  rmSync(join(out, 'certificate.png'), { force: true });
}
if (missed.length) { console.error(`\n${missed.length} not taken`); process.exitCode = 1; }
