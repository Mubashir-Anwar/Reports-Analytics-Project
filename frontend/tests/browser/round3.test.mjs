// Round 3 in a real browser: Query disconnects one data adapter or all of them, and report Setup has a "More data
// sources" step where a data source is joined into the report's records (its fields become report fields).
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });

describe('round 3', () => {
  it('Query disconnects a data adapter, and Disconnect all', () => withPage(browser, 'query-disconnect', async (page) => {
    await signIn(page, service, service.accounts.boss, '/query');
    await settle(page);
    const head = `[...document.querySelectorAll('.qt-head')].find((b) => b.innerText.includes('Analytics model'))`;
    await page.waitFor(`Boolean(${head})`, { what: 'the Analytics model in the data sources', timeout: 20000 });
    assert.equal(await page.eval(`document.querySelectorAll('.qt-adapter .qt-dot.on').length`), 0, 'nothing is connected at first');
    await page.eval(`${head}.click()`);
    await page.waitFor(`document.querySelectorAll('.qt-adapter .qt-dot.on').length === 1 && !!document.querySelector('.qt-connected')`, { what: 'the adapter to connect', timeout: 20000 });
    assert.match(await page.eval(`document.querySelector('.qt-connected').innerText`), /1 connected/);

    // ⏏ next to the adapter disconnects it: the tree folds and the dot goes grey
    await page.eval(`document.querySelector('.qt-adapter.connected .qt-disconnect').click()`);
    await page.waitFor(`document.querySelectorAll('.qt-adapter .qt-dot.on').length === 0 && !document.querySelector('.qt-connected') && !document.querySelector('.qt-adapter.open')`, { what: 'the adapter to disconnect' });

    // connect again, then Disconnect all
    await page.eval(`${head}.click()`);
    await page.waitFor(`document.querySelectorAll('.qt-adapter .qt-dot.on').length === 1`, { what: 'the adapter to connect again', timeout: 20000 });
    await page.click('.q-disconnect-all');
    await page.waitFor(`document.querySelectorAll('.qt-adapter .qt-dot.on').length === 0 && !document.querySelector('.q-disconnect-all')`, { what: 'Disconnect all' });
  }));

  it('Setup joins a data source into the report: its fields become report fields, and leave with it', () => withPage(browser, 'setup-sources', async (page) => {
    await signIn(page, service, service.accounts.boss, '/designer');
    await settle(page);
    await page.waitFor(`!!document.querySelector('.seg-chip')`, { what: 'the Setup steps', timeout: 20000 });
    await page.eval(`[...document.querySelectorAll('.seg-chip')].find((b) => b.innerText.includes('Fields')).click()`);
    await page.type('#seg-fields input[placeholder^="Add fields"]', 'OrderId, CustomerId, Amount');
    await page.press('Enter');
    await page.eval(`[...document.querySelectorAll('.seg-chip')].find((b) => b.innerText.includes('More data sources')).click()`);
    await page.click('#seg-sources button', 'Add data source');
    await page.type('#seg-sources label.block input', 'id, name, city');
    await page.waitFor(`!!document.querySelector('#seg-sources .use-choice')`, { what: 'how the report uses it' });
    await page.eval(`document.querySelector('#seg-sources .use-choice input[type=radio]').click()`);
    await page.waitFor(`!!document.querySelector('#seg-sources .join-keys')`, { what: 'the join' });
    await page.select('#seg-sources .join-key select', 'CustomerId');
    const fields = `document.querySelector('#seg-fields').textContent`;
    await page.waitFor(`${fields}.includes('Top level (5)') && ${fields}.includes('Amount×name×city×')`, { what: 'the joined fields among the report fields' });
    assert.equal(await page.eval(`document.querySelector('#seg-sources .join-key select').value`), 'CustomerId');
    // only for a Table / Chart: the joined fields leave the report again
    await page.eval(`document.querySelectorAll('#seg-sources .use-choice input[type=radio]')[1].click()`);
    await page.waitFor(`${fields}.includes('Top level (3)') && !${fields}.includes('city×')`, { what: 'the joined fields to leave' });
  }));
});
