// Round 3 in a real browser: Query disconnects one data adapter or all of them, and report Setup has a "More data
// sources" step where a data source is joined into the report's records (its fields become report fields).
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { openQuerySource, signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });

describe('round 3', () => {
  it('Query lists only the open data sources: Open, Disconnect, Disconnect all', () => withPage(browser, 'query-disconnect', async (page) => {
    await signIn(page, service, service.accounts.boss, '/query');
    await settle(page);
    await page.waitFor(`!!document.querySelector('.qt-empty')`, { what: 'the empty list with "Open data source"', timeout: 20000 });
    assert.equal(await page.eval(`document.querySelectorAll('.qt-adapter').length`), 0, 'nothing is open at first');
    await openQuerySource(page, 'Analytics model');
    assert.match(await page.eval(`document.querySelector('.qt-connected').innerText`), /1 connected/);
    assert.equal(await page.eval(`document.querySelectorAll('.qt-adapter').length`), 1, 'only the open one is listed');

    // it stays open after a reload
    await page.goto(await page.url());
    await settle(page);
    await page.waitFor(`document.querySelectorAll('.qt-adapter.connected').length === 1`, { what: 'the open data source to come back', timeout: 20000 });

    // ⏏ next to the adapter disconnects it: it leaves the list
    await page.eval(`document.querySelector('.qt-adapter.connected .qt-disconnect').click()`);
    await page.waitFor(`document.querySelectorAll('.qt-adapter').length === 0 && !document.querySelector('.qt-connected') && !!document.querySelector('.qt-empty')`, { what: 'the adapter to leave the list' });

    // open again, then Disconnect all
    await openQuerySource(page, 'Analytics model');
    await page.click('.q-disconnect-all');
    await page.waitFor(`document.querySelectorAll('.qt-adapter').length === 0 && !document.querySelector('.q-disconnect-all')`, { what: 'Disconnect all' });
  }));

  it('Setup joins a data source into the report: its fields become report fields, and leave with it', () => withPage(browser, 'setup-sources', async (page) => {
    await signIn(page, service, service.accounts.boss, '/designer');
    await settle(page);
    await page.waitFor(`!!document.querySelector('.seg-chip')`, { what: 'the Setup steps', timeout: 20000 });
    await page.eval(`[...document.querySelectorAll('.seg-chip')].find((b) => b.innerText.includes('Fields')).click()`);
    await page.type('#seg-fields input[placeholder^="Add fields"]', 'OrderId, CustomerId, Amount');
    await page.press('Enter');
    // More data sources is hidden until it is switched on
    assert.equal(await page.eval(`[...document.querySelectorAll('.seg-chip')].some((b) => b.innerText.includes('More data sources'))`), false);
    await page.eval(`document.querySelector('.seg-switch input').click()`);
    await page.waitFor(`[...document.querySelectorAll('.seg-chip')].some((b) => b.innerText.includes('More data sources'))`, { what: 'the switch to show More data sources' });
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
    // the relation is drawn: main data = the other source, and the switch stays on while a source is in use
    await page.waitFor(`/CustomerId = id/.test(document.querySelector('#seg-sources .rel-link')?.innerText || '')`, { what: 'the relation line' });
    assert.equal(await page.eval(`document.querySelector('.seg-switch input').disabled`), true);
    // only for a Table / Chart: the joined fields leave the report again
    await page.eval(`document.querySelectorAll('#seg-sources .use-choice input[type=radio]')[1].click()`);
    await page.waitFor(`${fields}.includes('Top level (3)') && !${fields}.includes('city×')`, { what: 'the joined fields to leave' });
  }));
});
