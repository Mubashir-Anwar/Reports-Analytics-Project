// Page styles in a real browser: the Style button next to Day / night switches PixelFX, Studio and Bold; the choice is
// the user's own (kept on the server), so it survives a reload and a fresh sign-in in another browser; it covers every
// page, by day and by night; an admin sets the default for everyone else, which the sign-in page shows too.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { signIn, startAll, stopAll, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await startAll(); });
after(async () => { await stopAll(service, browser); });

const style = (page) => page.eval(`document.documentElement.dataset.style || ''`);
const token = (page, name) => page.eval(`getComputedStyle(document.documentElement).getPropertyValue(${JSON.stringify(name)}).trim()`);
const navColour = (page) => page.eval(`getComputedStyle(document.querySelector('.fx-nav')).backgroundColor`);

/** Opens the Style menu in the bar and picks one ('' = the default for everyone); waits until the server has it. */
async function pick(page, id) {
  await page.click('.fx-style-btn');
  await page.waitFor(`!!document.querySelector('.st-panel')`, { what: 'the Style menu' });
  await page.click(`.st-panel [data-style-id="${id}"]`);
  await page.waitFor(`fetch('/api/server/me', { cache: 'no-store' }).then((r) => r.json()).then((me) => (me.style || '') === ${JSON.stringify(id)})`,
    { what: `the server to keep "${id || 'default'}"` });
  await page.press('Escape');
}

describe('page styles', () => {
  it('the Style button switches the look at once, and a reload keeps it', () => withPage(browser, 'styles-switch', async (page) => {
    await signIn(page, service, service.accounts.sam, '/home');
    await page.waitFor(`!!document.querySelector('.hm-head')`, { what: 'the home page' });
    assert.equal(await style(page), 'unikrew', 'Unikrew until somebody chooses');
    const pixelNav = await navColour(page);
    await pick(page, 'bold');
    assert.equal(await style(page), 'bold');
    assert.equal(await token(page, '--radius-lg'), '24px', 'large rounded cards');
    assert.equal(await navColour(page), 'rgb(17, 17, 17)', 'the ink black bar');
    assert.notEqual(pixelNav, await navColour(page));
    await page.goto(`${service.url}/server`);
    await page.waitFor(`document.readyState === 'complete' && !!document.querySelector('.fx-nav')`);
    assert.equal(await style(page), 'bold', 'a reload (another page) keeps the choice');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
  }));

  it('a fresh sign-in in another browser shows the same style (kept on the server)', () => withPage(browser, 'styles-fresh', async (page) => {
    await signIn(page, service, service.accounts.sam, '/home');
    await page.waitFor(`document.documentElement.dataset.style === 'bold'`, { what: 'the style of this user from the server' });
    await pick(page, '');                       // back to the default for everyone
    assert.equal(await style(page), 'unikrew');
  }));

  it('Studio and Bold cover every page, by day and by night', () => withPage(browser, 'styles-pages', async (page) => {
    await signIn(page, service, service.accounts.boss, '/home');
    await pick(page, 'studio');
    const pages = ['/home', '/designer', '/server', '/analytics', '/query', '/admin'];
    const expect = { studio: { light: '#d4480b', dark: '#ff8a4c' }, bold: { light: '#e6005c', dark: '#ff4f93' } };
    for (const id of ['studio', 'bold']) {
      if (id === 'bold') await pick(page, 'bold');
      for (const mode of ['light', 'dark']) {
        await page.eval(`window.ReportingLook.save({ mode: ${JSON.stringify(mode)}, accent: 'bright' })`);
        for (const path of pages) {
          await page.goto(`${service.url}${path}`);
          await page.waitFor(`document.readyState === 'complete' && !!document.querySelector('.fx-nav .fx-style-btn')`, { what: `${path} with the Style button` });
          assert.equal(await style(page), id, `${path} in ${id}`);
          assert.equal(await page.eval(`document.documentElement.dataset.theme`), mode, `${path} ${mode}`);
          assert.equal(await token(page, '--accent'), expect[id][mode], `${path}: the ${id} accent by ${mode === 'dark' ? 'night' : 'day'}`);
        }
      }
    }
    // Day / night in the bar still works with a style
    await page.click('.fx-daynight');
    await page.waitFor(`document.documentElement.dataset.theme === 'light'`, { what: 'day mode' });
    assert.equal(await token(page, '--accent'), '#e6005c');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));

  it('the theme is there before anything is drawn: sign-in, every page and an embedded dashboard', () => withPage(browser, 'styles-theme-first', async (page) => {
    // The whole page's script (type="module") runs after the HTML was read; the theme must be there earlier, in <head>
    const look = (path) => page.waitFor(`(() => {
      const scripts = [...document.scripts].map((s) => ({ src: s.src, module: s.type === 'module', head: !!s.closest('head') }));
      const theme = scripts.findIndex((s) => s.src.endsWith('/assets/brand/theme.js'));
      const got = performance.getEntriesByName(location.origin + '/assets/brand/theme.js')[0];
      return document.readyState === 'complete' && !!window.ReportingLook && !!document.documentElement.dataset.theme
        && theme >= 0 && scripts[theme].head && !scripts[theme].module && theme < scripts.findIndex((s) => s.module)
        && !!got && got.responseStatus === 200;
    })()`, { what: `${path} with its theme loaded first` });
    await page.goto(`${service.url}/login`);
    await look('/login');
    await signIn(page, service, service.accounts.boss, '/home');
    for (const path of ['/home', '/designer', '/server', '/analytics', '/query', '/admin']) {
      await page.goto(`${service.url}${path}`);
      await look(path);
    }
    const made = await page.eval(`fetch('/api/analytics/dashboards', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: 'Embedded', folder: 'Shown', tiles: [] }) }).then((r) => r.json())`);
    const key = await service.api('POST', '/api/admin/api-keys', { name: 'Portal', folders: ['Shown'] });
    await service.api('PUT', `/api/admin/api-keys/${key.key.id}`, { embedOrigins: ['https://portal.example.com'] });
    const issued = await fetch(`${service.url}/api/v1/embed-tokens`, { method: 'POST',
      headers: { 'X-API-Key': key.secret, 'Content-Type': 'application/json' }, body: JSON.stringify({ dashboard: made.dashboard.id }) });
    assert.equal(issued.status, 200);
    await page.goto(service.url + (await issued.json()).viewUrl);
    await look('the embedded dashboard');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
  }));

  it('an admin sets the default style; people without their own and the sign-in page show it', () => withPage(browser, 'styles-default', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#branding');
    await page.waitFor(`!!document.querySelector('.style-default-card [data-style-id="studio"]')`, { what: 'Admin → Name & look → Default style' });
    await page.click('.style-default-card [data-style-id="studio"]');
    await page.waitFor(`fetch('/api/branding').then((r) => r.json()).then((b) => b.style === 'studio')`, { what: 'the default to be saved' });
    assert.equal(await style(page), 'bold', 'the admin keeps their own choice');
    await withPage(browser, 'styles-default-login', async (fresh) => {
      await fresh.goto(`${service.url}/login`);
      await fresh.waitFor(`document.documentElement.dataset.style === 'studio'`, { what: 'the sign-in page in the default style' });
      await fresh.waitFor(`!!document.querySelector('.fx-style-btn')`, { what: 'the Style button on the sign-in page' });
    });
    await withPage(browser, 'styles-default-user', async (fresh) => {
      await signIn(fresh, service, service.accounts.ana, '/analytics');
      await fresh.waitFor(`document.documentElement.dataset.style === 'studio'`, { what: 'a user without their own style to get the default' });
      await fresh.click('.fx-style-btn');
      await fresh.waitFor(`document.querySelector('.st-panel .st-reset')?.getAttribute('aria-checked') === 'true'`, { what: '"Use the default" to be chosen' });
    });
  }));
});
