// Signing in and out, and what each account sees (rights), in a real browser.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const parts = (page) => page.eval(`[...document.querySelectorAll('.hm-part h2')].map((h) => h.innerText)`);

describe('sign-in', () => {
  it('a page opened without signing in goes to sign-in and comes back after it', () => withPage(browser, 'next', async (page) => {
    await page.goto(`${service.url}/designer`);
    await page.waitFor(`location.pathname === '/login'`);
    assert.match(await page.url(), /next=%2Fdesigner/);
    await page.type('input[name="username"]', 'dina');
    await page.type('input[name="password"]', service.accounts.dina.password);
    await page.click('button[type="submit"]', 'Sign in');
    await page.waitFor(`location.pathname === '/designer'`);
  }));

  it('a wrong password is refused with a message and the form stays', () => withPage(browser, 'wrong-password', async (page) => {
    await page.goto(`${service.url}/login`);
    await page.type('input[name="username"]', 'rana');
    await page.type('input[name="password"]', 'not-the-password');
    await page.click('button[type="submit"]', 'Sign in');
    await page.waitFor(`!!document.querySelector('.notice, [role="alert"], .error')`, { what: 'an error message' });
    assert.equal(new URL(await page.url()).pathname, '/login');
    assert.equal(await page.eval(`document.querySelector('input[name="password"]').value`), '', 'the password is cleared');
    const me = await page.eval(`fetch('/api/server/me').then((r) => r.status)`);
    assert.ok([401, 403].includes(me), `not signed in (${me})`);
  }));

  it('the first sign-in asks for an own password, and only the new one works afterwards', () => withPage(browser, 'first-sign-in', async (page) => {
    const given = service.accounts.newbie.password;
    const own = `Own-${Date.now()}-pass`;
    await signIn(page, service, service.accounts.newbie);
    await page.waitForText('Choose your own password');
    const fill = async (index, value) => {             // the dialog's password fields: current, new, new again
      await page.eval(`[...document.querySelectorAll('input[type="password"]')].filter((e) => e.offsetParent !== null)[${index}].focus()`);
      await page.send('Input.insertText', { text: value });
    };
    await fill(0, given);
    await fill(1, own);
    await fill(2, own);
    await page.click('button', 'Change password');
    await page.waitFor(`!document.body.innerText.includes('Choose your own password')`, { what: 'the dialog to close' });
    assert.deepEqual(page.errors, []);
    const status = (password) => page.eval(`fetch('/api/server/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: 'newbie', password: ${JSON.stringify(password)} }) }).then((r) => r.status)`);
    assert.equal(await status(given), 401, 'the given password no longer works');
    assert.equal(await status(own), 200);
    service.accounts.newbie.password = own;
  }));

  it('signing out ends the session',() => withPage(browser, 'sign-out', async (page) => {
    await signIn(page, service, service.accounts.sam);
    // the page may still move on after signing in (or leave once the session ends): look again until it answers
    await page.waitFor(`fetch('/api/server/me').then((r) => r.status === 200)`, { what: 'the session' });
    try {
      await page.eval(`fetch('/api/server/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).then((r) => r.status)`);
    } catch (error) {
      if (!/navigated or closed/.test(error.message)) throw error;    // the page left after the request was sent
    }
    await page.goto(`${service.url}/server`);
    await page.waitFor(`!!document.querySelector('input[name="password"]')`, { what: 'the sign-in form' });
    await page.goto(`${service.url}/designer`);
    await page.waitFor(`location.pathname === '/login'`);
    // signed out, /admin looks like an address that does not exist (no sign-in page that gives it away)
    await page.goto(`${service.url}/admin`);
    await page.waitFor(`location.pathname === '/admin' && document.body.innerText.includes('Not Found')`, { what: 'the 404 of /admin' });
  }));
});

describe('rights', () => {
  const cases = [
    ['dina', ['Designer']],
    ['rana', []],
    ['sam', ['Server']],
    ['ana', ['Analytics']],
    ['quinn', ['Query']],
    ['boss', ['Designer', 'Analytics', 'Query', 'Server']],
  ];
  for (const [name, expected] of cases) {
    it(`${name} sees only the parts of their rights on the home page`, () => withPage(browser, `home-${name}`, async (page) => {
      await signIn(page, service, service.accounts[name]);
      await page.goto(`${service.url}/home`);
      await page.waitFor(`!!document.querySelector('.hm-parts, .empty')`, { what: 'the home page' });
      if (expected.length) await page.waitFor(`document.querySelectorAll('.hm-part').length > 0`);
      assert.deepEqual(await parts(page), expected);
      assert.deepEqual(page.errors, []);
    }));
  }

  it('a part without the right shows "No access", not the part', () => withPage(browser, 'no-access', async (page) => {
    await signIn(page, service, service.accounts.dina);
    for (const path of ['/admin', '/analytics', '/query']) {
      await page.goto(`${service.url}${path}`);
      await page.waitForText('No access');
    }
    await page.goto(`${service.url}/designer`);
    await page.waitFor(`!document.body.innerText.includes('No access') && document.querySelectorAll('button').length > 5`, { what: 'the designer' });
  }));
});
