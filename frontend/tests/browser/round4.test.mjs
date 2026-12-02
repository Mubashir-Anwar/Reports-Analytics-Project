// Round 4 in a real browser: an administrator adds an automation (signed webhook), sends a test, reads the log.
import assert from 'node:assert/strict';
import { createHmac } from 'node:crypto';
import { createServer } from 'node:http';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
let receiver;
const calls = [];
before(async () => {
  process.env.REPORTING_WEBHOOK_ALLOW_PRIVATE = 'true';      // the receiver below is on 127.0.0.1
  receiver = createServer((req, res) => {
    let body = '';
    req.on('data', (chunk) => { body += chunk; });
    req.on('end', () => { calls.push({ headers: req.headers, body }); res.writeHead(200); res.end('ok'); });
  });
  await new Promise((done) => receiver.listen(0, '127.0.0.1', done));
  [service, browser] = await Promise.all([startService(), launch()]);
});
after(async () => { await browser?.close(); await service?.stop(); receiver?.close(); delete process.env.REPORTING_WEBHOOK_ALLOW_PRIVATE; });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });

describe('round 4', () => {
  it('Admin adds an automation, sends a signed test and sees it in the log', () => withPage(browser, 'automations', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#automations');
    await settle(page);
    await page.waitFor(`!!document.querySelector('.au-pick input')`, { what: 'the Automations tab', timeout: 20000 });
    await page.type('input[placeholder="e.g. n8n failed reports"]', 'n8n failures');
    await page.type('input[placeholder^="https://n8n.example.com"]', `http://127.0.0.1:${receiver.address().port}/hook`);
    await page.click('button[type=submit]', 'Add automation');
    await page.waitFor(`!!document.querySelector('.key-once .key-value') && !!document.querySelector('.au-item')`, { what: 'the automation and its secret' });
    const secret = await page.eval(`document.querySelector('.key-once .key-value').innerText`);
    assert.match(secret, /^whsec_/);

    await page.click('.au-item button', 'Send a test');
    await page.waitFor(`!!document.querySelector('.au-log tr.sent')`, { what: 'the test in the log', timeout: 15000 });
    assert.equal(calls.length, 1);
    const call = calls[0];
    assert.equal(call.headers['x-reporting-event'], 'automation.test');
    const stamp = call.headers['x-reporting-timestamp'];
    const expected = `sha256=${createHmac('sha256', secret).update(`${stamp}.${call.body}`).digest('hex')}`;
    assert.equal(call.headers['x-reporting-signature'], expected, 'the call is signed with the secret shown once');
    await page.waitFor(`/working/i.test(document.querySelector('.au-item')?.innerText || '')`, { what: 'the automation to show it works' });

    // pause it
    await page.click('.au-item button', 'Pause');
    await page.waitFor(`/paused/i.test(document.querySelector('.au-item').innerText)`, { what: 'the automation to pause' });
  }));

  it('Admin builds a flow (run a report → check its rows → signed webhook), runs it and reads each step', () => withPage(browser, 'flows', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#flows');
    await settle(page);
    await page.click('button', 'New flow');
    await page.type('.fl-name input', 'Sales to n8n');

    await page.click('.fl-plus');
    await page.click('.fl-menu button', 'Run a report');
    const option = await page.waitFor(`[...document.querySelectorAll('.fl-panel select option')].find((o) => o.value.endsWith('::SALES1'))?.value`, { what: 'SALES1 among the reports' });
    await page.select('.fl-panel select', option);
    await page.select('.fl-panel select', 'csv');

    await page.click('.fl-canvas > li:last-child .fl-plus');
    await page.click('.fl-menu button', 'Check a value');
    await page.click('.fl-panel input[placeholder="{{steps.s1.rowCount}}"]');
    await page.click('.fl-token', 's1 rows');               // put {{steps.s1.rowCount}} into the box clicked last
    assert.equal(await page.eval(`document.querySelector('.fl-panel input[placeholder="{{steps.s1.rowCount}}"]').value`), '{{steps.s1.rowCount}}');

    await page.click('.fl-canvas > li:last-child .fl-plus');
    await page.click('.fl-menu button', 'Call a webhook');
    await page.type('.fl-panel input[placeholder^="https://n8n"]', `http://127.0.0.1:${receiver.address().port}/flow`);
    assert.equal(await page.count('.fl-node'), 4, 'the trigger and three steps on the canvas');

    await page.click('.fl-designer button', 'Add flow');
    await page.waitFor(`!!document.querySelector('.key-once .key-value') && !!document.querySelector('.fl-history')`, { what: 'the flow and its secret' });
    const secret = await page.eval(`document.querySelector('.key-once .key-value').innerText`);
    await page.click('.fl-history button', 'Run now');
    await page.waitFor(`/success/i.test(document.querySelector('.fl-run .fl-state')?.innerText || '')`, { what: 'the run to succeed', timeout: 30000 });

    const call = calls.find((c) => c.headers['x-reporting-event'] === 'flow.step');
    assert.ok(call, 'the webhook step called the receiver');
    const expected = `sha256=${createHmac('sha256', secret).update(`${call.headers['x-reporting-timestamp']}.${call.body}`).digest('hex')}`;
    assert.equal(call.headers['x-reporting-signature'], expected);
    assert.equal(JSON.parse(call.body).data.steps.s2.passed, true);

    await page.click('.fl-run-head');
    await page.waitFor(`document.querySelectorAll('.fl-run-steps li').length === 3`, { what: 'the three steps of the run' });
    assert.match(await page.eval(`document.querySelector('.fl-run-steps').innerText`), /records, CSV/);
  }));
});
