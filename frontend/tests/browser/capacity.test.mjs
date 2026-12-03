// Admin → Capacity in a real browser: this instance is listed from its heartbeat, and the plan for many people
// asks for web and worker instances.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

describe('capacity', () => {
  it('lists this instance and plans instances for many people', () => withPage(browser, 'capacity', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#capacity');
    await page.waitForText('From their heartbeats');
    await page.waitForText('this one');
    await page.waitForText('Web instances');
    const plan = await page.eval(`[...document.querySelectorAll('.cap-plan .cap-stat b')].map((e) => e.innerText)`);
    assert.deepEqual(plan, ['14', '4', '18']);
    assert.deepEqual(page.errors, []);
  }));
});
