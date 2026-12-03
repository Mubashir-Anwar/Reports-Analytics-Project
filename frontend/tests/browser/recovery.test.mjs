// Password recovery in a real browser: a super admin makes recovery codes in My account, and one of them sets a new
// password on the sign-in page (Forgot password → I am a super admin).
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

describe('recovery codes', () => {
  it('a super admin makes 10 codes, and one sets a new password once', () => withPage(browser, 'recovery-codes', async (page) => {
    const boss = service.accounts.boss;
    await signIn(page, service, boss, '/home');
    await page.waitFor(`fetch('/api/server/me').then((r) => r.json()).then((me) => me.recoveryCodesLeft === 0)`, { what: 'no codes yet' });
    await page.click('.fx-user-btn');
    await page.click('[role="menuitem"]', 'Make your recovery codes');            // the menu warns while there are none
    await page.waitForText('You have no recovery codes yet');
    await page.eval(`[...document.querySelectorAll('.acct-part')].pop().querySelector('input[type="password"]').focus()`);
    await page.send('Input.insertText', { text: boss.password });
    await page.click('.acct-btn', 'Make 10 codes');
    await page.waitFor(`document.querySelectorAll('.acct-codes code').length === 10`, { what: '10 codes' });
    const codes = await page.eval(`[...document.querySelectorAll('.acct-codes code')].map((e) => e.innerText)`);
    assert.equal(new Set(codes).size, 10);
    assert.match(codes[0], /^[A-Z2-9]{5}-[A-Z2-9]{5}$/);
    assert.deepEqual(page.errors, []);

    await page.eval(`fetch('/api/server/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then((r) => r.status)`);
    await page.goto(`${service.url}/login`);
    await page.click('button', 'Forgot your password?');
    await page.click('button', 'I am a super admin: use a recovery code');
    const own = `Boss-${Date.now()}-pass`;
    await page.type('input[name="username"]', 'boss');
    await page.type('input[name="recovery-code"]', codes[0].toLowerCase());
    await page.type('input[name="new-password"]', own);
    await page.type('input[name="new-password-again"]', own);
    await page.click('button[type="submit"]', 'Save the new password');
    await page.waitForText('9 recovery codes left');
    const status = (password) => page.eval(`fetch('/api/server/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'boss', password: ${JSON.stringify(password)} }) }).then((r) => r.status)`);
    assert.equal(await status(boss.password), 401, 'the old password no longer works');
    assert.equal(await status(own), 200);
    boss.password = own;
    const again = await page.eval(`fetch('/api/server/recover', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'boss', code: ${JSON.stringify(codes[0])}, password: 'Another-passw0rd-9' }) }).then((r) => r.status)`);
    assert.equal(again, 400, 'a code works once');
    assert.deepEqual(page.errors, []);
  }));
});
