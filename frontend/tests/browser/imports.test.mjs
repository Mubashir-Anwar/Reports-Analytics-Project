// What an import converts, shown before the import: the .jrxml check in the Designer (a real file chosen in the
// File menu) and the full lists in the Designer and Analytics File menus.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { ROOT, signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

const FIXTURE = readFileSync(join(ROOT, 'tests', 'fixtures', 'abpl_accounts_opened.jrxml'), 'utf-8');
const WITH_A_CHART = FIXTURE.replace('<staticText>', '<barChart><chart><reportElement x="0" y="0" width="100" height="40"/></chart></barChart><staticText>');

/** Choose a file in the (open) File menu's file input, as a person would. */
const choose = (page, name, text) => page.eval(`(() => {
  const input = document.querySelector('.rb-menu input[type=file]');
  const files = new DataTransfer();
  files.items.add(new File([${JSON.stringify(text)}], ${JSON.stringify(name)}, { type: 'application/xml' }));
  input.files = files.files;
  input.dispatchEvent(new Event('change', { bubbles: true }));
  return true;
})()`);

describe('Designer: .jrxml', () => {
  it('shows what the file has before it is applied; Cancel leaves the report as it was', () => withPage(browser, 'jrxml-check', async (page) => {
    await signIn(page, service, service.accounts.dina, '/designer');
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the File menu' });
    await page.click('button.rb-doc');
    await choose(page, 'accounts.jrxml', FIXTURE);
    await page.waitForText('Before you import');
    const dialog = await page.eval(`document.querySelector('[aria-labelledby=jrxml-check-title]').innerText`);
    assert.match(dialog, /accounts\.jrxml/);
    assert.match(dialog, /Everything in it can be converted/);
    assert.match(dialog, /Table component/);                        // partly: open at once
    assert.doesNotMatch(dialog, /Text field/);                       // converts as it is: folded
    await page.click('details.sup-group.yes summary');
    await page.waitForText('Text field');
    await page.click('button', 'Cancel');
    await page.waitFor(`!document.querySelector('[aria-labelledby=jrxml-check-title]')`, { what: 'the dialog to close' });
    assert.doesNotMatch(await page.text(), /JRXML imported/);
    assert.deepEqual(page.errors, []);
  }));

  it('lists what is left out, and Import applies the file', () => withPage(browser, 'jrxml-import', async (page) => {
    await signIn(page, service, service.accounts.dina, '/designer');
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the File menu' });
    await page.click('button.rb-doc');
    await choose(page, 'chart.jrxml', WITH_A_CHART);
    await page.waitForText('Before you import');
    const dialog = await page.eval(`document.querySelector('[aria-labelledby=jrxml-check-title]').innerText`);
    assert.match(dialog, /1 part is not converted/);
    assert.match(dialog, /Chart/);
    await page.click('summary', 'Full list');
    await page.waitForText('Variable: StandardDeviation');
    await page.click('button', 'Import');
    await page.waitForText('JRXML imported');
    assert.deepEqual(page.errors, []);
    assert.deepEqual(page.failedRequests, []);
  }));

  it('File → What a .jrxml import converts shows the whole list', () => withPage(browser, 'jrxml-list', async (page) => {
    await signIn(page, service, service.accounts.dina, '/designer');
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the File menu' });
    await page.click('button.rb-doc');
    await page.click('button', 'What a .jrxml import converts');
    await page.waitForText('Subreport');
    for (const text of ['Static text', 'Page footer', 'Hyperlink that opens another report']) await page.waitForText(text);
    assert.deepEqual(page.errors, []);
  }));
});

describe('Analytics: .pbit / .pbix', () => {
  it('File → What a .pbit / .pbix import converts shows the whole list', () => withPage(browser, 'dashboard-list', async (page) => {
    await signIn(page, service, service.accounts.boss, '/analytics');
    await page.waitFor(`!!document.querySelector('button.rb-doc')`, { what: 'the File menu' });
    await page.click('button.rb-doc');
    await page.click('button', 'What a .pbit / .pbix import converts');
    await page.waitForText('Text boxes, images, shapes');
    for (const text of ['Column chart', 'Simple measures', 'Page and report filters']) await page.waitForText(text);
    assert.doesNotMatch(await page.text(), /Power BI/i);
    assert.deepEqual(page.errors, []);
  }));
});
