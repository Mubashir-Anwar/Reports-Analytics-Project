// The Designer's zoom bar keeps out of the way (roadmap point 5), in a real browser: faint and small while idle, full
// on hover or keyboard focus, every control reachable with Tab, moved with the arrow keys, pinned, back in the corner
// with a double-click; the canvas's last line is never under it; on a phone screen and with reduced motion it still
// works.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

/** The Designer with a ready-made layout on the canvas (the zoom bar shows only with a page to zoom). */
async function designerWithPage(page) {
  await signIn(page, service, service.accounts.dina, '/designer');
  await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the Designer' });
  await page.eval(`localStorage.removeItem('zoom-pill')`);
  await page.click('button.rb-doc');
  await page.click('[role=menuitem]', 'Layouts');
  await page.waitFor(`document.querySelectorAll('.lg-card').length >= 15`, { what: 'the layouts' });
  await page.click('.lg-tabs button', 'Letters');
  await page.click('.lg-card', 'Offer letter');
  await page.click('.lg-foot .btn.primary');
  await page.click('button', 'start from the ready-made Offer letter');
  await page.waitFor(`!document.querySelector('.template-modal') && !!document.querySelector('.zoom-pill')`, { what: 'the page and its zoom bar' });
}

const visible = (selector) => `[...document.querySelectorAll(${JSON.stringify(selector)})].filter((el) => el.offsetParent !== null).length`;

describe('the zoom bar', () => {
  it('rests small and faint, wakes with the keyboard, moves, pins and never covers the last line', () => withPage(browser, 'zoompill', async (page) => {
    await designerWithPage(page);
    await page.eval(`document.activeElement?.blur()`);
    await page.waitFor(`document.querySelector('.zoom-pill').classList.contains('quiet')`, { what: 'the bar to rest when not in use', timeout: 8000 });
    assert.equal(await page.eval(visible('.zoom-pill .zp-more')), 0, 'only the zoom % and the grip while resting');
    await page.waitFor(`Number(getComputedStyle(document.querySelector('.zoom-pill')).opacity) < 0.7`, { what: 'the bar to be faint while resting' });

    // keyboard: focus wakes it, and Tab reaches every control
    await page.eval(`document.querySelector('.zoom-pill .zp-grip').focus()`);
    await page.waitFor(`!document.querySelector('.zoom-pill').classList.contains('quiet')`, { what: 'focus to wake the bar' });
    const names = [];
    for (let n = 0; n < 9; n += 1) {
      await page.press('Tab');
      names.push(await page.eval(`document.activeElement?.closest('.zoom-pill') ? (document.activeElement.getAttribute('aria-label') || document.activeElement.innerText.trim()) : ''`));
    }
    for (const name of ['Zoom out', 'Zoom in', 'Grid', 'Snap', 'Guides', 'Rulers']) assert.ok(names.includes(name), `Tab reaches ${name} (got ${names.join(', ')})`);
    assert.ok(names.some((name) => /Pin/.test(name)), 'Tab reaches Pin');
    const before = Number(await page.eval(`document.querySelector('.zoom-pill .zp-pct').innerText.replace('%', '')`));
    await page.eval(`[...document.querySelectorAll('.zoom-pill button')].find((b) => b.getAttribute('aria-label') === 'Zoom in').focus()`);
    await page.press('Enter');
    await page.waitFor(`Number(document.querySelector('.zoom-pill .zp-pct').innerText.replace('%', '')) > ${before}`, { what: 'Enter on Zoom in to zoom' });

    // arrow keys on the grip move it; the place is remembered; a double-click puts it back in the corner
    await page.eval(`document.querySelector('.zoom-pill .zp-grip').focus()`);
    const left = await page.eval(`document.querySelector('.zoom-pill').offsetLeft`);
    for (let n = 0; n < 3; n += 1) await page.press('ArrowLeft');
    await page.waitFor(`document.querySelector('.zoom-pill').classList.contains('moved') && document.querySelector('.zoom-pill').offsetLeft <= ${left - 40}`, { what: 'the arrows to move it' });
    assert.ok(JSON.parse(await page.eval(`localStorage.getItem('zoom-pill')`)).at, 'the place is kept');
    await page.eval(`document.querySelector('.zoom-pill .zp-grip').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))`);
    await page.waitFor(`!document.querySelector('.zoom-pill').classList.contains('moved')`, { what: 'a double-click to put it back' });

    // pinned: it stays full when nobody uses it
    await page.eval(`document.querySelector('.zoom-pill .zp-pin').click()`);
    assert.equal(await page.eval(`document.querySelector('.zoom-pill .zp-pin').getAttribute('aria-pressed')`), 'true');
    await page.eval(`document.activeElement?.blur(); document.querySelector('.zoom-pill').dispatchEvent(new PointerEvent('pointerleave'))`);
    await new Promise((done) => setTimeout(done, 3200));
    assert.equal(await page.eval(`document.querySelector('.zoom-pill').classList.contains('quiet')`), false, 'pinned: not faded');
    await page.eval(`document.querySelector('.zoom-pill .zp-pin').click()`);

    // the last line of the page, scrolled to the end, is above the bar
    const clear = await page.eval(`(() => {
      const scroll = document.querySelector('.canvas-scroll'); scroll.scrollTop = scroll.scrollHeight;
      const pageBox = document.querySelector('.canvas-scroll .page').getBoundingClientRect();
      const pill = document.querySelector('.zoom-pill').getBoundingClientRect();
      const ok = pageBox.bottom <= pill.top || pageBox.right <= pill.left || pageBox.left >= pill.right;
      return ok ? 'clear' : JSON.stringify({ page: pageBox, pill, scroll: scroll.className, pad: getComputedStyle(scroll).paddingBottom, top: scroll.scrollTop, max: scroll.scrollHeight - scroll.clientHeight });
    })()`);
    assert.equal(clear, 'clear', 'the bar does not cover the end of the page');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
  }));

  it('on a phone screen with reduced motion it fits and still answers', () => withPage(browser, 'zoompill-phone', async (page) => {
    await page.send('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
    await designerWithPage(page);
    await page.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: false });
    await page.waitFor(`window.innerWidth <= 400`, { what: 'the phone screen' });
    const box = JSON.parse(await page.eval(`JSON.stringify(document.querySelector('.zoom-pill').getBoundingClientRect())`));
    assert.ok(box.left >= 0 && box.right <= 390 && box.bottom <= 844, `inside the screen (${JSON.stringify(box)})`);
    assert.equal(await page.eval(`getComputedStyle(document.querySelector('.zoom-pill')).transitionDuration.split(',').every((d) => parseFloat(d) === 0)`), true, 'no animation with reduced motion');
    await page.eval(`document.querySelector('.zoom-pill .zp-pct').focus()`);
    await page.waitFor(`!document.querySelector('.zoom-pill').classList.contains('quiet')`, { what: 'a tap (focus) to wake it' });
    assert.ok(await page.eval(visible('.zoom-pill button')) >= 4, 'zoom out, %, zoom in and pin are there');
    assert.deepEqual(page.errors, [], 'JavaScript errors');
  }));
});

describe('the ribbon', () => {
  it('never makes the page wider than the window: Publish stays in view, a long tab scrolls inside itself', () => withPage(browser, 'ribbonwidth', async (page) => {
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await designerWithPage(page);
    await page.click('.rb-tabs button', 'Insert');
    await page.waitFor(`document.querySelector('.rb-body').scrollWidth > document.querySelector('.rb-body').clientWidth`, { what: 'the Insert tab to be longer than the window' });
    const found = await page.eval(`({ page: document.documentElement.scrollWidth, app: document.querySelector('.app').scrollWidth, window: innerWidth, publish: document.querySelector('.rb-publish').getBoundingClientRect().right })`);
    assert.ok(found.page <= found.window && found.app <= found.window, JSON.stringify(found));
    assert.ok(found.publish <= found.window, `Publish is cut off: ${JSON.stringify(found)}`);
  }));
});
