// The new look in a real browser: the navigation bar opens on hover and has Day / night, the 3D pixel chart draws,
// the ? list and the ribbon KeyTips work from the keyboard, and the layout gallery applies a layout and saves the
// design as a team layout.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const settle = (page) => page.waitFor(`document.readyState === 'complete' && !document.body.innerText.includes('Loading…')`, { what: 'the page to finish loading' });
/** A real key event on the page (the DevTools key input has no "?" or a bare Alt). */
const key = (page, type, init) => page.eval(`document.body.dispatchEvent(new KeyboardEvent(${JSON.stringify(type)}, { bubbles: true, cancelable: true, ...${JSON.stringify(init)} }))`);

describe('the new look', () => {
  it('the navigation bar opens on hover, Day / night lives in it, the 3D chart draws on Query', () => withPage(browser, 'look-nav', async (page) => {
    await signIn(page, service, service.accounts.boss, '/home');
    await settle(page);
    await page.waitFor(`!!document.querySelector('.fx-nav.slim') && !document.querySelector('.fx-nav.wide')`, { what: 'the slim bar' });
    assert.equal(await page.eval(`document.querySelectorAll('.fx-slim-btn').length`), 0, 'no open / close button any more');
    const box = await page.eval(`(() => { const r = document.querySelector('.fx-nav .fx-links').getBoundingClientRect(); return { x: r.left + 10, y: r.top + r.height / 2 }; })()`);
    await page.waitFor(`!!document.querySelector('.hm-head')`, { what: 'the home page' });
    const below = await page.eval(`document.querySelector('.hm-head').getBoundingClientRect().top`);
    // places of the links (from the left) and the buttons on the right (from the right edge: the page's scrollbar may
    // appear while the home page loads, which moves them, but that is not the bar opening)
    const places = `[...document.querySelectorAll('.fx-nav .fx-link, .fx-nav .fx-actions .fx-icon-btn')].map((el) => { const r = el.getBoundingClientRect(); const right = el.closest('.fx-actions'); return [Math.round(right ? document.documentElement.clientWidth - r.left : r.left), Math.round(r.top)].join(','); }).join(' ')`;
    const placesBefore = await page.eval(places);
    await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box.x, y: 500 });      // the mouse comes from the page
    await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box.x, y: box.y - 4 });
    await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box.x, y: box.y });
    await page.waitFor(`!!document.querySelector('.fx-nav.wide')`, { what: 'the bar to open on hover' });
    await new Promise((done) => setTimeout(done, 300));
    assert.equal(await page.eval(`document.querySelector('.hm-head')?.getBoundingClientRect().top`), below, 'the page under the bar does not move');
    assert.equal(await page.eval(places), placesBefore, 'opening moves no link or button (the one the mouse heads for stays under it)');
    assert.match(await page.eval(`document.querySelector('.fx-nav').innerText`), /Designer/);
    await page.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: box.x, y: 500 });
    await page.waitFor(`!document.querySelector('.fx-nav.wide')`, { what: 'the bar to close again' });
    // Day / night in the bar
    const before = await page.eval(`document.documentElement.dataset.theme || ''`);
    await page.click('.fx-daynight');
    await page.waitFor(`(document.documentElement.dataset.theme || '') !== ${JSON.stringify(before)}`, { what: 'the theme to change' });
    await page.click('.fx-daynight');
    // the 3D pixel chart has drawn something (on Query; Home is now a one-screen dashboard of your own work)
    await page.goto(`${service.url}/query`);
    await page.waitFor(`(() => { const c = document.querySelector('canvas.vx3d'); if (!c || !c.width) return false;
      const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; for (let i = 3; i < d.length; i += 4) if (d[i]) return true; return false; })()`, { what: 'the 3D chart to draw' });
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));

  it('? lists the shortcuts; Alt shows KeyTips on the ribbon and a letter picks the tab', () => withPage(browser, 'look-keys', async (page) => {
    await signIn(page, service, service.accounts.dina, '/designer');
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the Designer' });
    assert.equal(await page.eval(`document.querySelectorAll('.rb-moon').length`), 0, 'Day / night is no longer in the Designer');
    await key(page, 'keydown', { key: 'Alt', code: 'AltLeft', altKey: true });
    await key(page, 'keyup', { key: 'Alt', code: 'AltLeft' });
    await key(page, 'keydown', { key: 'Escape', code: 'Escape' });
    await key(page, 'keydown', { key: '!', code: 'Digit1', altKey: true, shiftKey: true });          // Alt+Shift+1: Design
    await page.waitFor(`!!document.querySelector('.rb-tabs [role=tab]')`, { what: 'the ribbon tabs' });
    await key(page, 'keydown', { key: 'Alt', code: 'AltLeft', altKey: true });
    await key(page, 'keyup', { key: 'Alt', code: 'AltLeft' });
    await page.waitFor(`document.querySelectorAll('.rb-tabs .keytip').length === 8`, { what: 'a KeyTip on each tab' });
    await key(page, 'keydown', { key: 'p', code: 'KeyP' });
    await page.waitFor(`document.querySelector('.rb-tabs [aria-selected=true]')?.innerText.startsWith('Page') && !document.querySelector('.keytip')`, { what: 'P to pick the Page tab' });
    await key(page, 'keydown', { key: 'O', code: 'KeyO', altKey: true, shiftKey: true });
    await page.waitFor(`document.querySelector('.rb-tabs [aria-selected=true]')?.innerText.startsWith('Format')`, { what: 'Alt+Shift+O to pick Format' });
    await page.eval(`document.activeElement?.blur()`);
    await key(page, 'keydown', { key: '?', code: 'Slash', shiftKey: true });
    await page.waitFor(`!!document.querySelector('.ks')`, { what: 'the shortcut list' });
    const groups = await page.eval(`[...document.querySelectorAll('.ks-group h3')].map((h) => h.textContent).join('|')`);
    assert.match(groups, /Everywhere/);
    assert.match(groups, /Ribbon \(Designer\)/);
    await page.press('Escape');
    await page.waitFor(`!document.querySelector('.ks')`, { what: 'Esc to close the list' });
    assert.deepEqual(page.errors, [], 'JavaScript errors');
  }));

  it('the layout gallery applies the offer letter and keeps it as a team layout', () => withPage(browser, 'look-layouts', async (page) => {
    await signIn(page, service, service.accounts.dina, '/designer');
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the Designer' });
    await page.click('button.rb-doc');
    await page.click('[role=menuitem]', 'Layouts');
    await page.waitFor(`document.querySelectorAll('.lg-card').length >= 15`, { what: 'the layouts' });
    assert.ok(await page.eval(`document.querySelectorAll('.lg-card svg.mini-page').length`) >= 15, 'every card shows its page');
    await page.click('.lg-tabs button', 'Letters');
    await page.waitFor(`[...document.querySelectorAll('.lg-card b')].map((b) => b.textContent).join() === 'Letter,Certificate / image page,Offer letter'`, { what: 'the Letters group' });
    await page.click('.lg-card', 'Offer letter');
    await page.click('.lg-foot .btn.primary');
    await page.click('button', 'start from the ready-made Offer letter');
    await page.waitFor(`!document.querySelector('.template-modal')`, { what: 'the layout to be applied' });
    await page.click('button.rb-doc');
    await page.click('[role=menuitem]', 'Save as my layout');
    await page.type('.lg-save input[required]', 'Branch offer letter');
    await page.eval(`document.querySelectorAll('.lg-who input')[1].click()`);
    await page.click('.lg-save button[type=submit]');
    await page.waitFor(`[...document.querySelectorAll('.lg-card')].some((c) => c.innerText.includes('Branch offer letter') && /Mine · team/i.test(c.innerText))`, { what: 'the saved team layout' });
    assert.deepEqual(page.errors, [], 'JavaScript errors');
    assert.deepEqual(page.failedRequests, [], 'server errors');
  }));
});
