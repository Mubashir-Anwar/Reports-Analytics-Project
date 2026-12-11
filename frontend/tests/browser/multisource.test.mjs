// Several data sources in one dashboard, in a real browser: the sample dashboards install and draw, each tile
// tells where its data comes from (keyboard: Tab to the ⓘ, Enter opens it), a filter that cannot reach a tile says
// why, the model works as a list on a narrow screen, and nothing breaks with reduced motion.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { openQuerySource, signIn, startService, withPage } from './harness.mjs';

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
    // under the name: how old the data is (the samples were just made, nothing is out of date)
    await page.waitFor(`/Data as of (just now|\\d+ min ago)/.test(document.querySelector('.dash-age')?.innerText || '')`, { what: 'the age of the data' });
    assert.equal(await page.eval(`document.querySelector('.dash-age.stale')`), null);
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

  // The demo data stays in Analytics: the Query workspace's Analytics model does not offer the sample datasets (a join
  // of datasets from two data adapters is tested with real datasets in tests/test_reports_analytics_model.py).
  it('the demo datasets stay in Analytics: the Query workspace does not list them', () => withPage(browser, 'query-model', async (page) => {
    await signIn(page, service, service.accounts.boss, '/query');
    await settle(page);
    await openQuerySource(page, 'Analytics model');
    await new Promise((done) => setTimeout(done, 1500));          // the table tree of the model has been read
    const tree = await page.eval(`[...document.querySelectorAll('.qt-adapter.connected')].map((el) => el.innerText).join(' | ')`);
    for (const name of ['Orders', 'Customers', 'Support tickets', 'Monthly targets']) {
      assert.doesNotMatch(tree, new RegExp(`\\b${name}\\b`), `${name} (demo data) is not offered in Query`);
    }
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));

  it('ML lab: the correlation after a forecast is drawn afresh, in shades of its own', () => withPage(browser, 'mlcharts', async (page) => {
    await signIn(page, service, service.accounts.boss, '/analytics');
    await settle(page);
    // the samples: from the tests before this one, or (run alone) added now
    const samples = `[...document.querySelectorAll('.bi-sample a')].length === 4`;
    const addAll = `[...document.querySelectorAll('button')].some((b) => b.innerText.trim() === 'Add all')`;
    await page.waitFor(`${samples} || ${addAll}`, { what: 'the sample dashboards', timeout: 30000 });
    if (!await page.eval(samples)) await page.click('button', 'Add all');
    await page.waitFor(samples, { what: 'the four samples', timeout: 30000 });
    await page.goto('about:blank');
    await page.goto(`${service.url}/analytics#ml`);
    const pick = (label, text) => page.eval(`(() => { const el = [...document.querySelectorAll('label.field')].find((l) => l.querySelector('span')?.innerText === ${JSON.stringify(label)}).querySelector('select');
      const value = [...el.options].find((o) => o.text.startsWith(${JSON.stringify(text)})).value;
      Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value').set.call(el, value); el.dispatchEvent(new Event('change', { bubbles: true })); })()`);
    await page.waitFor(`[...document.querySelectorAll('label.field span')].some((s) => s.innerText === 'Analysis')`, { what: 'the ML lab', timeout: 30000 });
    await pick('Dataset', 'Orders');
    await pick('Analysis', 'Forecast');
    await page.waitFor(`document.querySelector('.ml-chart .viz-chart[aria-busy="false"] canvas')`, { what: 'the forecast', timeout: 30000 });
    await pick('Analysis', 'Correlation');
    await page.waitForText('Strongest:', { timeout: 30000 });
    // the middle of the two cells of the first row, a little off the numbers: 1.00 and something else are two colours
    // (the chart may be several canvases over each other)
    await page.waitFor(`(() => { const all = [...document.querySelectorAll('.ml-chart canvas')]; if (!all.length) return false;
      const flat = document.createElement('canvas'); flat.width = all[0].width; flat.height = all[0].height;
      const ink = flat.getContext('2d'); all.forEach((c) => ink.drawImage(c, 0, 0));
      const at = (x, y) => [...ink.getImageData(Math.round(flat.width * x), Math.round(flat.height * y), 1, 1).data].slice(0, 3).join();
      return at(0.2, 0.15) === at(0.2, 0.35) && at(0.2, 0.15) !== at(0.85, 0.15); })()`, { what: 'two shades in the correlation', timeout: 10000 });
  }));
});
