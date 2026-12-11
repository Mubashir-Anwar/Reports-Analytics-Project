// Every part opens and works in a real browser without JavaScript errors: Designer, Report Server (run a report),
// Query, Analytics, Admin (Users, Monitoring) and the home page.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { signIn, startAll, stopAll, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await startAll(); });
after(async () => { await stopAll(service, browser); });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });

describe('every part opens without errors', () => {
  for (const path of ['/home', '/designer', '/server', '/query', '/analytics', '/admin']) {
    it(`${path} for a super admin`, () => withPage(browser, `open${path}`, async (page) => {
      await signIn(page, service, service.accounts.boss, path);
      assert.equal(new URL(await page.url()).pathname, path);
      await settle(page);
      await page.waitFor(`document.querySelectorAll('button, a').length > 3`, { what: 'the page to draw' });
      await new Promise((done) => setTimeout(done, 800));          // late requests (lists, counts) come back
      assert.doesNotMatch(await page.text(), /No access|Something went wrong/);
      assert.deepEqual(page.errors, [], 'JavaScript errors');
      assert.deepEqual(page.failedRequests, [], 'server errors');
    }));
  }
});

describe('Report Server', () => {
  it('says who deployed a report and who changed it last, and shows no link to the source code', () => withPage(browser, 'server-deployed', async (page) => {
    await signIn(page, service, service.accounts.sam, '/server');
    await page.waitForText('Sales by customer');
    const row = await page.eval(`(() => { const el = [...document.querySelectorAll('button.srv-row')].find((b) => b.innerText.includes('Sales by customer'));
      return { title: el.title, who: [...el.querySelectorAll('.srv-who b')].map((b) => b.innerText) }; })()`);
    assert.match(row.title, /Last modified by .+ on .+\nDeployed by .+ on .+/);
    assert.equal(row.who.length, 2);
    assert.equal(await page.count('footer a', 'Source code'), 0);
    await page.click('button.report-card', 'Sales by customer');
    await page.click('button', 'Overview');
    for (const label of ['Last modified by', 'Last modified date', 'Deployed by', 'Deployed date']) await page.waitForText(label);
    assert.deepEqual(page.errors, []);
  }));

  it('lists the published report and runs it as a PDF', () => withPage(browser, 'server-run', async (page) => {
    await signIn(page, service, service.accounts.sam, '/server');
    await page.waitForText('Sales by customer');
    await page.click('button.report-card', 'Sales by customer');
    await page.waitForText('Run report');
    await page.select('select', 'pdf');
    await page.click('button', 'Run report');
    await page.waitForText('Downloaded SALES1.pdf', { timeout: 30000 });
    assert.deepEqual(page.errors, []);
  }));
});

describe('Admin', () => {
  it('Users lists the test accounts', () => withPage(browser, 'admin-users', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#users');
    for (const name of ['dina', 'rana', 'sam']) await page.waitForText(name);
    assert.deepEqual(page.errors, []);
  }));

  it('Monitoring shows the checks and the report run of this test', () => withPage(browser, 'admin-monitoring', async (page) => {
    await service.api('GET', '/generate/SALES1.csv');                // one run for the table
    await signIn(page, service, service.accounts.boss, '/admin#monitoring');
    await page.waitForText('All clear');
    await page.click('button', 'Check now');
    await page.waitForText('answering');
    await page.waitForText('Median');
    assert.ok(await page.count('table.data td', 'API') >= 1, 'the run made with the API is in the table');
    assert.deepEqual(page.errors, []);
  }));
});

describe('Designer', () => {
  it('opens the published report from the workspace', () => withPage(browser, 'designer-open', async (page) => {
    await signIn(page, service, service.accounts.dina, '/designer');
    await settle(page);
    await page.waitFor(`document.querySelectorAll('button').length > 10`, { what: 'the designer' });
    assert.deepEqual(page.errors, []);
    const workspace = await page.eval(`fetch('/api/admin/workspace').then((r) => r.json())`);
    assert.ok(workspace.reports.some((r) => r.id === 'SALES1'), 'the published report is in the workspace');
  }));
});
