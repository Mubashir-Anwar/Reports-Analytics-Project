// Several data sources in one dashboard, in a real browser: the sample dashboards install and draw, each tile
// tells where its data comes from (keyboard: Tab to the ⓘ, Enter opens it), a filter that cannot reach a tile says
// why, the model works as a list on a narrow screen, and nothing breaks with reduced motion.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });

describe('sample dashboards and data sources', () => {
  it('installs the samples and shows the multi-source dashboard with its sources', () => withPage(browser, 'samples', async (page) => {
    await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await signIn(page, service, service.accounts.boss, '/analytics');
    await settle(page);
    await page.waitForText('Sample dashboards');
    await page.click('button', 'Add all');
    await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the four samples to be added', timeout: 30000 });
    await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample')].find((s) => s.innerText.includes('Customers across')).querySelector('a').getAttribute('href')`);
    await page.waitFor(`document.querySelectorAll('.tile .tile-info').length >= 4`, { what: 'the tiles to answer', timeout: 30000 });
    assert.doesNotMatch(await page.text(), /could not run|Something went wrong/);
    // keyboard: focus the first tile's ⓘ and open it with Enter
    await page.eval(`document.querySelector('.tile .tile-info > summary').focus()`);
    await page.press('Enter');
    await page.waitFor(`document.querySelector('.tile .tile-info').open === true`, { what: 'the details to open with Enter' });
    const info = await page.eval(`document.querySelector('.tile .tile-info-body').innerText`);
    assert.match(info, /Demo SQL database \(synthetic\)/);
    assert.match(info, /Demo MongoDB \(synthetic\)/);
    assert.match(info, /Joined: .*Orders → Customers/);
    assert.doesNotMatch(info, /mongodb:\/\/|password/i, 'no address or password on screen');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));

  it('a filter says why it does not apply to an unrelated tile', () => withPage(browser, 'filter-reason', async (page) => {
    await signIn(page, service, service.accounts.boss, '/analytics');
    await settle(page);
    await page.waitFor(`[...document.querySelectorAll('.bi-sample a')].length === 4`, { what: 'the samples', timeout: 30000 });
    await page.eval(`location.hash = [...document.querySelectorAll('.bi-sample')].find((s) => s.innerText.includes('Branches and products')).querySelector('a').getAttribute('href')`);
    await page.waitFor(`document.querySelectorAll('.tile .tile-info').length >= 4`, { what: 'the tiles', timeout: 30000 });
    await page.click('.tile.slicer label, .tile.slicer button', 'Accessories');
    await page.waitFor(`document.body.innerText.includes('filter not applied')`, { what: 'the unrelated tile to say so', timeout: 15000 });
    await page.eval(`[...document.querySelectorAll('.tile-info.skips > summary')][0].click()`);
    assert.match(await page.text(), /does not apply here: .*not related/);
    assert.deepEqual(page.errors, []);
  }));

  it('the model is a list on a narrow screen and works with the keyboard', () => withPage(browser, 'model-narrow', async (page) => {
    await page.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
    await signIn(page, service, service.accounts.boss, '/analytics#model');
    await settle(page);
    await page.waitFor(`document.querySelector('table.rel-table') !== null`, { what: 'the relationship table', timeout: 20000 });
    const wide = await page.eval(`document.documentElement.scrollWidth <= window.innerWidth + 1`);
    assert.equal(wide, true, 'no sideways scrolling of the page');
    assert.ok(await page.count('table.rel-table tbody tr') >= 4, 'the sample relationships are listed');
    assert.equal(await page.eval(`document.querySelector('table.rel-table input[type=checkbox]').getAttribute('aria-label').startsWith('Active')`), true);
    // keyboard, not a mouse click: the list may still move while the rest of the page loads (slow CI machines)
    await page.waitFor(`[...document.querySelectorAll('.model-check button')].some((b) => b.innerText.trim() === 'Check' && !b.disabled)`,
      { what: 'the model check button', timeout: 20000 });
    await page.eval(`[...document.querySelectorAll('.model-check button')].find((b) => b.innerText.trim() === 'Check').focus()`);
    assert.equal(await page.eval(`document.activeElement?.innerText.trim()`), 'Check', 'the Check button has the keyboard focus');
    await page.press('Enter');
    await page.waitFor(`/No problems|Warning|Error/.test(document.querySelector('.model-check')?.innerText || '')`, { what: 'the model check', timeout: 20000 });
    assert.deepEqual(page.errors, []);
  }));

  it('the Query workspace joins datasets of two data adapters through the Analytics model', () => withPage(browser, 'query-model', async (page) => {
    await signIn(page, service, service.accounts.boss, '/query');
    await settle(page);
    const head = `[...document.querySelectorAll('.qt-head')].find((b) => b.innerText.includes('Analytics model'))`;
    await page.waitFor(`Boolean(${head})`, { what: 'the Analytics model in the data sources', timeout: 20000 });
    await page.eval(`${head}.click()`);
    await page.waitFor(`[...document.querySelectorAll('.qt-actions button')].some((b) => b.innerText.includes('Join datasets'))`, { what: 'the join button', timeout: 20000 });
    await page.eval(`[...document.querySelectorAll('.qt-actions button')].find((b) => b.innerText.includes('Join datasets')).click()`);
    await page.waitFor(`document.querySelectorAll('.ms-pick label').length >= 4`, { what: 'the datasets to pick', timeout: 20000 });
    const tick = (name) => page.eval(`[...document.querySelectorAll('.ms-pick label')].find((l) => l.querySelector('b').innerText === ${JSON.stringify(name)}).querySelector('input').click()`);
    await tick('Orders');                 // the rows come from here
    await tick('Customers');              // a MongoDB dataset joined to the SQL one
    await page.waitFor(`[...document.querySelectorAll('.ms-pick label.on')].map((l) => l.querySelector('b').textContent + ':' + l.querySelector('.ms-order').textContent).sort().join() === 'Customers:+1,Orders:rows'`, { what: 'Orders to give the rows, Customers added' });
    // keyboard: the button takes Enter
    await page.eval(`[...document.querySelectorAll('.ms-join button')].find((b) => b.innerText === 'Write the SQL').focus()`);
    await page.press('Enter');
    await page.waitFor(`/rows ·/.test(document.querySelector('.qs-status')?.innerText || '')`, { what: 'the joined rows', timeout: 30000 });
    const text = await page.text();
    assert.match(text, /LEFT JOIN "Customers"/);
    assert.match(text, /Data from 2 datasets · 2 data adapters/);
    assert.doesNotMatch(text, /mongodb:\/\/|password/i, 'no address or password on screen');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));
});
