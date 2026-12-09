// Records a demonstration of every part of the product, for the presentation and the guides:
//
//     node tests/browser/demo-record.mjs <out folder>
//
// It starts the same throwaway service as the browser tests (a new temporary data folder, a made-up data source,
// nothing real), drives headless Chrome through each part, and saves the screen as JPEG frames plus scenes.json:
// for every scene its title and timed captions. tools/demo_video.py turns that folder into WebM clips.
// This is not a test (the runner only picks *.test.mjs).
import { mkdirSync, writeFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { launch } from './chrome.mjs';
import { signIn, startService } from './harness.mjs';

const out = resolve(process.argv[2] || 'demo-frames');
mkdirSync(out, { recursive: true });
const WIDTH = 1600;
const HEIGHT = 900;
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const now = () => Date.now() / 1000;

const scenes = [];
let frameNo = 0;

/** A pointer ring the viewer can follow (the page has no visible mouse in headless Chrome). */
const CURSOR = `(() => {
  if (document.getElementById('demo-cursor')) return true;
  const ring = document.createElement('div');
  ring.id = 'demo-cursor';
  ring.style.cssText = 'position:fixed;left:-60px;top:-60px;width:30px;height:30px;margin:-15px 0 0 -15px;border:3px solid #f97316;border-radius:50%;'
    + 'background:rgba(249,115,22,.18);z-index:2147483647;pointer-events:none;transition:left .45s ease,top .45s ease,transform .15s;';
  document.body.appendChild(ring);
  // the recording signs the same account in for every scene: its "also signed in elsewhere" note is not part of the demo
  const quiet = document.createElement('style');
  quiet.textContent = '.tm-toast.info { display: none !important; }';
  document.head.appendChild(quiet);
  // headless Chrome resizes its window for the browser's own full screen; the app's full screen (bar hidden) is what is shown
  document.documentElement.requestFullscreen = () => Promise.reject(new Error('not in the recording'));
  return true;
})()`;

async function pointAt(page, selector, text = '') {
  await page.eval(CURSOR).catch(() => {});
  const at = await page.eval(`(() => {
    const items = [...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.offsetParent !== null || el.getClientRects().length);
    const el = ${JSON.stringify(text)} ? items.find((e) => (e.innerText || e.value || e.getAttribute('aria-label') || '').includes(${JSON.stringify(text)})) : items[0];
    if (!el) return null;
    el.scrollIntoView({ block: 'center', inline: 'nearest' });
    const box = el.getBoundingClientRect();
    const ring = document.getElementById('demo-cursor');
    ring.style.left = (box.left + box.width / 2) + 'px'; ring.style.top = (box.top + box.height / 2) + 'px';
    return true;
  })()`);
  await sleep(650);
  return at;
}

async function tap(page, selector, text = '') {
  await pointAt(page, selector, text);
  await page.eval(`(() => { const r = document.getElementById('demo-cursor'); if (r) { r.style.transform = 'scale(.7)'; setTimeout(() => { r.style.transform = ''; }, 180); } })()`).catch(() => {});
  await page.click(selector, text);
}

/** The Style menu, open (it may still be open from the last pick). */
async function openStyles(page) {
  if (!await page.eval(`!!document.querySelector('.st-panel')`)) await tap(page, '.fx-style-btn');
  await page.waitFor(`!!document.querySelector('.st-panel')`, { what: 'the Style menu' });
}

async function startCapture(page, scene) {
  await page.send('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: HEIGHT, deviceScaleFactor: 1, mobile: false });
  page.browser.listeners.add((message) => {
    if (message.sessionId !== page.sessionId || message.method !== 'Page.screencastFrame') return;
    const { data, sessionId } = message.params;
    const file = `f${String(frameNo += 1).padStart(6, '0')}.jpg`;
    writeFileSync(join(out, file), Buffer.from(data, 'base64'));
    scene.frames.push([now(), file]);
    page.send('Page.screencastFrameAck', { sessionId }).catch(() => {});
  });
  await page.send('Page.startScreencast', { format: 'jpeg', quality: 82, maxWidth: WIDTH, maxHeight: HEIGHT, everyNthFrame: 1 });
}

/** One scene: its own page (and sign-in), captions said as it goes, a failure noted and the scene kept. */
async function scene(browser, service, id, title, account, path, body) {
  const record = { id, title, started: now(), frames: [], captions: [], problems: [] };
  scenes.push(record);
  const page = await browser.page();
  const say = async (text, hold = 2200) => { record.captions.push([now(), text]); await sleep(hold); };
  try {
    await startCapture(page, record);
    await signIn(page, service, account, path);
    await page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page', timeout: 30000 });
    await page.eval(CURSOR);
    // the same account signed in again for each scene: close the "also signed in elsewhere" note
    await page.eval(`document.querySelectorAll('.tm-toast .tm-x').forEach((b) => b.click())`).catch(() => {});
    await sleep(900);
    await body(page, say);
    await sleep(1200);
  } catch (error) {
    record.problems.push(String(error.message || error).split('\n')[0]);
    console.error(`[${id}] ${record.problems[0]}`);
    await sleep(800);
  } finally {
    record.ended = now();
    await page.send('Page.stopScreencast').catch(() => {});
    await page.close().catch(() => {});
  }
  console.log(`${id}: ${record.frames.length} frames, ${record.captions.length} captions${record.problems.length ? ' (with a problem)' : ''}`);
}

const service = await startService();
const browser = await launch();
const { boss, dina, sam } = service.accounts;
try {
  await scene(browser, service, '01-home', 'Home and the look', boss, '/home', async (page, say) => {
    await say('Home: your parts, what changed lately and quick actions, on one screen with no scrolling.', 3200);
    await pointAt(page, '.hm-part');
    await say('Each part shows its own numbers and its data sources, with a link straight in.', 2800);
    await pointAt(page, '.hm-side');
    await say('On the right: your report runs this week and your latest activity.', 2600);
    await pointAt(page, '.fx-nav');
    await say('The navigation bar opens on hover: Designer, Server, Query, Analytics and Admin.');
    await openStyles(page);
    await say('Look: one menu for the style and the theme. Unikrew is the default style.', 2800);
    await tap(page, '.st-panel [data-style-id="studio"]');
    await say('Studio: calm and professional. The choice is saved for this account.', 2400);
    await openStyles(page);
    await tap(page, '.st-panel [data-style-id="bold"]');
    await say('Bold: high contrast and loud. PixelFX is there too.', 2400);
    await openStyles(page);
    await tap(page, '.st-panel [data-style-id="unikrew"]');
    await pointAt(page, '.lk-panel');
    await say('Under the styles: theme, light or dark, accent colour and spacing. They work with every style.', 3000);
    await page.press('Escape').catch(() => {});
  });

  await scene(browser, service, '02-designer', 'Designer: build a report', dina, '/designer', async (page, say) => {
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the Designer' });
    await say('The Designer: a ribbon, the panels on the left and right, and the page in the middle.', 2800);
    await tap(page, 'button.rb-doc');
    await tap(page, '[role=menuitem]', 'Layouts');
    await page.waitFor(`document.querySelectorAll('.lg-card').length >= 15`, { what: 'the layouts' });
    await say('Layouts: ready-made pages, each drawn as a small preview.', 2600);
    await say('Keys work as soon as the gallery opens: arrows move, / searches, Enter opens, Esc closes.', 3000);
    await tap(page, '.lg-tabs button', 'Letters');
    await tap(page, '.lg-card', 'Offer letter');
    await say('Pick one, for example an offer letter.', 1600);
    await tap(page, '.lg-foot .btn.primary');
    await tap(page, 'button', 'start from the ready-made Offer letter');
    await page.waitFor(`!document.querySelector('.template-modal') && !!document.querySelector('.zoom-pill')`, { what: 'the page' });
    await say('The layout is on the canvas: bands, text and fields, ready to change.', 2800);
    await pointAt(page, '.zoom-pill');
    await say('The zoom bar rests small and faint in the corner, and wakes on hover or keyboard focus.', 2800);
    await page.eval(`document.querySelector('.zoom-pill .zp-grip').focus()`);
    await sleep(500);
    await tap(page, '.zoom-pill button', '+');
    await tap(page, '.zoom-pill button', '+');
    await say('Zoom in and out, grid, snap, guides and rulers. It can be pinned or moved anywhere.', 2800);
    await tap(page, '.zoom-pill .zp-pct');
    await page.eval(`document.querySelector('.canvas-scroll').scrollTo({ top: 99999, behavior: 'smooth' })`);
    await say('Scrolled to the end, the last line of the page stays above the bar.', 2600);
    await pointAt(page, '.side-resizer');
    await say('The side panels have a grip: drag it, or focus it and use the arrow keys.', 2800);
    await tap(page, '[role=tab]', 'Setup');
    await sleep(900);
    await say('Setup in order: report details, parameters, the data adapter and query, fields, then the layout.', 3200);
    await tap(page, 'button', '2. Parameters').catch(() => {});
    await sleep(700);
    await pointAt(page, '[data-guide="parameters"]');
    await say('Dates: the start is 00:00, the end takes the whole day (or until now, for today), and the end is never before the start.', 3600);
    await pointAt(page, '.fx-full-btn');   // fixed in the corner: no offsetParent, so click it from the page
    await page.eval(`document.querySelector('.fx-full-btn').click()`);
    await sleep(500);
    await say('Full screen hides the navigation bar. Press Esc to come back.', 2600);
    await page.press('Escape').catch(() => {});
    await sleep(600);
  });

  await scene(browser, service, '03-server', 'Report Server: run a report', sam, '/server', async (page, say) => {
    await page.waitForText('Sales by customer');
    await say('The Report Server lists the published reports this person may run.', 2600);
    await tap(page, 'button.report-card', 'Sales by customer');
    await page.waitForText('Run report');
    await say('Open a report: its parameters, the file type, and Run.', 2400);
    await page.select('select', 'pdf');
    await tap(page, 'button', 'Run report');
    await page.waitForText('Downloaded SALES1.pdf', { timeout: 30000 });
    await say('The PDF is made and downloaded. Every run is in the run log, with who ran it.', 3000);
  });

  await scene(browser, service, '04-query', 'Query: ask the data', boss, '/query', async (page, say) => {
    await say('Query: open a data source and look at its tables, or write SQL and run it.', 2800);
    await tap(page, '.q-open-source', 'Open');
    await sleep(600);
    await say('Saved data sources: Open connects one here. Only the open ones are listed on the left.', 2800);
    await page.press('Escape').catch(() => {});
    await page.eval(`document.querySelector('.q-open-list')?.closest('[role=dialog], .modal, .pop')?.querySelector('button[aria-label=Close], .x, button.close')?.click()`).catch(() => {});
    await sleep(500);
    await tap(page, 'button.q-home-card.add');
    await sleep(1400);
    await say('Connect a database: 26 kinds, from PostgreSQL, SQL Server and Oracle to Snowflake, MongoDB and Redis, or a file.', 3400);
    await page.press('Escape').catch(() => {});
    await sleep(600);
    await say('Query is read-only: it never changes the data. SQL runs in tabs; Ctrl+Enter runs the query.', 3000);
    await pointAt(page, '.side-resizer, .rz-handle, [role=separator]');
    await say('The side panel can be made wider or narrower; full screen works here too.', 2600);
  });

  await scene(browser, service, '05-analytics', 'Analytics: dashboards from many sources', boss, '/analytics', async (page, say) => {
    await page.waitForText('Sample dashboards', { timeout: 30000 });
    await say('Analytics: datasets, a model that relates them, and dashboards.', 2600);
    await tap(page, 'button', 'Add all');
    await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the samples', timeout: 30000 });
    await say('Four sample dashboards with synthetic demo data (demo data lives only in Analytics).', 2800);
    await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample')].find((s) => s.innerText.includes('Customers across')).querySelector('a').getAttribute('href')`);
    await page.waitFor(`document.querySelectorAll('.tile .tile-info').length >= 4`, { what: 'the tiles', timeout: 30000 });
    await sleep(800);
    await say('A dashboard joining data from a SQL database and MongoDB.', 2600);
    await pointAt(page, '.dash-age');
    await say('Under the name: how old the data is. An out-of-date dataset turns this into a warning.', 3000);
    await page.eval(`document.querySelector('.tile .tile-info > summary').click()`);
    await sleep(500);
    await say('Each visual tells where its data comes from, how it is joined, and its last refresh.', 3000);
    await page.eval(`document.querySelector('.tile .tile-info > summary').click()`);
    await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample a')][0]?.getAttribute('href') || location.hash`);
    await sleep(600);
    await page.goto(`${service.url}/analytics`);
    await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the samples', timeout: 30000 });
    await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample')].find((s) => s.innerText.includes('Branches and products')).querySelector('a').getAttribute('href')`);
    await page.waitFor(`document.querySelectorAll('.tile .tile-info').length >= 4`, { what: 'the tiles', timeout: 30000 });
    await page.eval(CURSOR);
    await sleep(600);
    await tap(page, '.tile.slicer label, .tile.slicer button', 'Accessories');
    await say('A click filters the other visuals; a visual the filter cannot reach says why.', 3000);
    await tap(page, '.bi-side-toggle');
    await say('The list on the left can hide, for more room. The same button brings it back.', 2600);
    await tap(page, '.bi-side-toggle');
    if (await page.eval(`!![...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Edit')`)) {
      await tap(page, 'button', 'Edit');
      await sleep(900);
      await tap(page, '.tile button', 'Fields');
      await sleep(700);
      await pointAt(page, '.viz-tabs');
      await say('Editing a visual: Build (what it shows), Format (how it looks) and Theme (the whole dashboard).', 3200);
      await tap(page, '.viz-tabs [role=tab], .viz-tabs button', 'Format');
      await say("Format: numbers, order, labels, and each visual's own shadow, corners and background.", 3000);
      await tap(page, '.viz-tabs [role=tab], .viz-tabs button', 'Theme');
      await say('Theme sets the data colours, text, visuals, page and filters for every visual at once.', 3000);
      await page.eval(`[...document.querySelectorAll('button')].find((b) => /^(Cancel|Discard|Done)$/.test(b.innerText.trim()))?.click()`).catch(() => {});
      await sleep(700);
      await page.eval(`[...document.querySelectorAll('[role=dialog] button')].find((b) => /Discard|Leave|Yes/.test(b.innerText))?.click()`).catch(() => {});
    }
    await page.eval(`location.hash = '#model'`);
    await page.waitFor(`document.querySelector('table.rel-table, .model-canvas, svg') !== null`, { what: 'the model', timeout: 20000 });
    await sleep(900);
    await say('The model: relationships between datasets from different sources.', 2800);
  });

  await scene(browser, service, '06-admin', 'Admin: people, keys, AI, capacity, audit', boss, '/admin#users', async (page, say) => {
    await sleep(800);
    await say('Admin → Users & rights: each account gets only the parts it needs.', 2800);
    await tap(page, '.ut-tabs button', 'Add many');
    await say('Add many: paste rows from a spreadsheet; each person gets their own rights.', 2800);
    await tap(page, '.ut-tabs button', 'Requests');
    await say('Requests: people who asked for an account from the sign-in page. An admin picks the rights and approves.', 3200);
    for (const [hash, text, hold] of [
      ['keys', 'API keys: folders, scopes, a rate limit and a daily quota per key; one count for every instance.', 3000],
      ['ai', 'AI & MCP: the model server stays inside your network; changes need the person\'s Yes.', 3000],
      ['capacity', 'Capacity: how many reports and queries run at once, and how busy each instance is.', 3000],
      ['monitoring', 'Monitoring: checks of every part, with alerts.', 2400],
      ['deployrecord', 'Deployment record: version, settings and secrets as fingerprints only.', 2800],
      ['logs', 'Logs and the audit trail: every change, and every AI proposal with its Yes or No.', 3000],
    ]) {
      await page.eval(`location.hash = '#${hash}'`);
      await sleep(1200);
      await say(text, hold);
    }
  });
} finally {
  writeFileSync(join(out, 'scenes.json'), JSON.stringify({ width: WIDTH, height: HEIGHT, scenes }, null, 1));
  await browser.close();
  await service.stop();
}
