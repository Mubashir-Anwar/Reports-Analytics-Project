// Round 2 in a real browser: Query asks before closing a changed tab (Cancel / Don't save / Save, and Close all),
// a dashboard goes full screen and fits the screen, and an administrator adds many users from pasted cells.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });

/** A new SQL editor tab on the Analytics model, with `sql` typed into it. */
async function sqlTab(page, sql) {
  await page.eval(`[...document.querySelectorAll('.qt-actions button')].find((b) => b.innerText.includes('＋ SQL')).click()`);
  await page.waitFor(`!!document.querySelector('.q-body .ce textarea')`, { what: 'the SQL editor' });
  await page.type('.q-body .ce textarea', sql);
}

describe('round 2', () => {
  it('Query asks before closing changed tabs: Cancel, Don\'t save, Close all and Save', () => withPage(browser, 'query-close', async (page) => {
    // the question wipes in; a click during the wipe would land on the backdrop
    await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await signIn(page, service, service.accounts.boss, '/query');
    await settle(page);
    const head = `[...document.querySelectorAll('.qt-head')].find((b) => b.innerText.includes('Analytics model'))`;
    await page.waitFor(`Boolean(${head})`, { what: 'the Analytics model in the data sources', timeout: 20000 });
    await page.eval(`${head}.click()`);
    await page.waitFor(`[...document.querySelectorAll('.qt-actions button')].some((b) => b.innerText.includes('＋ SQL'))`, { what: 'the SQL button', timeout: 20000 });

    // an empty editor closes without asking
    await page.eval(`[...document.querySelectorAll('.qt-actions button')].find((b) => b.innerText.includes('＋ SQL')).click()`);
    await page.waitFor(`document.querySelectorAll('.q-tab:not(.home)').length === 1`, { what: 'one tab' });
    await page.click('.q-tab-x');
    await page.waitFor(`document.querySelectorAll('.q-tab:not(.home)').length === 0 && !document.querySelector('.q-close')`, { what: 'the empty tab to close without a question' });

    // a changed tab: the dot, then Cancel keeps it
    await sqlTab(page, 'SELECT 1 AS one');
    await page.waitFor(`!!document.querySelector('.q-tab.changed')`, { what: 'the tab to show it has changes' });
    await page.click('.q-tab.changed .q-tab-x');
    await page.waitFor(`!!document.querySelector('.q-close')`, { what: 'the question' });
    assert.match(await page.eval(`document.querySelector('.q-close').innerText`), /Save the changes to “SQL 1”\?/);
    await page.click('.q-close button', 'Cancel');
    await page.waitFor(`!document.querySelector('.q-close') && document.querySelectorAll('.q-tab.changed').length === 1`, { what: 'Cancel to keep the tab' });

    // Close all with two changed tabs and one unchanged: Don't save closes them all
    await sqlTab(page, 'SELECT 2 AS two');
    await page.eval(`[...document.querySelectorAll('.qt-actions button')].find((b) => b.innerText.includes('Diagram')).click()`);
    await page.waitFor(`document.querySelectorAll('.q-tab:not(.home)').length === 3`, { what: 'three tabs' });
    await page.click('.q-close-all');
    await page.waitFor(`document.querySelectorAll('.q-close-list li').length === 2`, { what: 'the two changed tabs listed' });
    assert.match(await page.eval(`document.querySelector('.q-close').innerText`), /The other 1 tab will just close/);
    await page.click('.q-close button', 'Don\'t save');
    await page.waitFor(`document.querySelectorAll('.q-tab:not(.home)').length === 0`, { what: 'every tab to close' });

    // Save: a new query asks for a name, is kept in My queries, and the tab closes
    await sqlTab(page, 'SELECT 3 AS three');
    await page.eval(`document.activeElement?.blur()`);
    await page.eval(`window.dispatchEvent(new KeyboardEvent('keydown', { key: 'w', code: 'KeyW', altKey: true, bubbles: true, cancelable: true }))`);   // Alt + W
    await page.waitFor(`!!document.querySelector('.q-close')`, { what: 'Alt + W to ask' });
    await page.click('.q-close button.primary', 'Save');
    await page.waitFor(`!!document.querySelector('.sq-dialog input')`, { what: 'the name question' });
    assert.match(await page.eval(`document.querySelector('#sq-title').innerText`), /before closing/);
    await page.type('.sq-dialog input', 'Three before closing');
    await page.click('.sq-dialog button[type=submit]');
    await page.waitFor(`document.querySelectorAll('.q-tab:not(.home)').length === 0 && !document.querySelector('.sq-dialog')`, { what: 'the tab to be saved and closed' });
    const mine = await page.eval(`fetch('/api/query/saved').then((r) => r.text())`);
    assert.ok(mine.includes('Three before closing') && mine.includes('SELECT 3 AS three'), 'the query is in My queries');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));

  it('a dashboard goes full screen, fits the screen and comes back', () => withPage(browser, 'dash-full', async (page) => {
    await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await signIn(page, service, service.accounts.boss, '/analytics');
    await settle(page);
    await page.waitForText('Sample dashboards');
    if (await page.eval(`[...document.querySelectorAll('.bi-sample a')].length < 4`)) {
      await page.click('button', 'Add all');
      await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the samples to be added', timeout: 30000 });
    }
    await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample a')][0].getAttribute('href')`);
    await page.waitFor(`document.querySelectorAll('.tile .tile-info').length >= 2`, { what: 'the tiles to answer', timeout: 30000 });
    await page.click('.dash-full-btn');
    await page.waitFor(`!!document.querySelector('.dash.dash-full .dash-full-bar')`, { what: 'full screen' });
    await page.waitFor(`(() => { const g = document.querySelector('.dash-full .dash-grid'); return !!g && g.getBoundingClientRect().bottom <= window.innerHeight + 2; })()`,
      { what: 'the whole dashboard to fit the screen' });
    assert.equal(await page.eval(`document.querySelector('.dash-head').hidden`), true, 'the normal head is hidden');
    await page.click('.dash-full-bar button', 'Exit');
    await page.waitFor(`!document.querySelector('.dash-full') && !document.fullscreenElement`, { what: 'full screen to end' });
    // F (not while typing) opens it again, F again closes it
    await page.eval(`document.activeElement?.blur()`);
    await page.eval(`window.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', code: 'KeyF', bubbles: true, cancelable: true }))`);
    await page.waitFor(`!!document.querySelector('.dash-full')`, { what: 'F to open full screen' });
    await page.eval(`window.dispatchEvent(new KeyboardEvent('keydown', { key: 'f', code: 'KeyF', bubbles: true, cancelable: true }))`);
    await page.waitFor(`!document.querySelector('.dash-full')`, { what: 'F to close it' });
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));

  it('an administrator adds many users from pasted cells, each with its own rights', () => withPage(browser, 'bulk-users', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#users');
    await settle(page);
    await page.click('.ut-tabs button', 'Add many');
    await page.waitFor(`!!document.querySelector('.bu-table')`, { what: 'the table' });
    const cells = 'username\tfull name\temail\trights\nbulk.one\tBulk One\tbulk.one@example.com\tdesigner; query\nbulk.two\tBulk Two\tbulk.two@example.com\tReport Server\nsam\tTaken Name\tsam2@example.com\tserver';
    await page.eval(`(() => {
      const box = document.querySelector('.bu-table input');
      const data = new DataTransfer(); data.setData('text/plain', ${JSON.stringify(cells)});
      box.dispatchEvent(new ClipboardEvent('paste', { clipboardData: data, bubbles: true, cancelable: true }));
    })()`);
    await page.waitFor(`document.querySelectorAll('.bu-table tbody tr').length === 4`, { what: 'three rows and an empty one' });
    const rights = await page.eval(`[...document.querySelectorAll('.bu-table tbody tr')].slice(0, 2).map((tr) => [...tr.querySelectorAll('.bu-right.on')].map((b) => b.innerText).join('+')).join('|')`);
    assert.equal(rights, 'Designer+Query|Server');
    await page.click('.bu-foot button', 'Check');
    await page.waitFor(`document.querySelectorAll('.bu-ok').length === 2 && document.querySelectorAll('.bu-table tr.bad').length === 1`, { what: 'two ready, one taken' });
    assert.match(await page.eval(`document.querySelector('tr.bad .bu-status').innerText`), /already exists/);
    await page.eval(`document.querySelector('tr.bad .bu-x').click()`);
    await page.click('.bu-foot button.primary', 'Create 2 users');
    await page.waitFor(`!!document.querySelector('.bu-done')`, { what: 'the accounts to be created' });
    assert.equal(await page.eval(`document.querySelectorAll('.bu-done-list code').length`), 2, 'each generated password is shown once');
    const users = (await service.api('GET', '/api/admin/users')).users;
    const one = users.find((u) => u.username === 'bulk.one');
    const two = users.find((u) => u.username === 'bulk.two');
    assert.deepEqual([...one.rights].sort(), ['designer', 'query']);
    assert.deepEqual(two.rights, ['server']);
    assert.ok(one.mustChangePassword && two.mustChangePassword);
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));
});
