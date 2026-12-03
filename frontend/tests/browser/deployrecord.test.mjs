// Admin → Deployment record in a real browser: a super admin sees the record (secrets only as set / fingerprint),
// saves a note, and the Markdown download holds the note but never the admin token.
import assert from 'node:assert/strict';
import { after, before, describe, it } from 'node:test';
import { launch } from './chrome.mjs';
import { signIn, startService, withPage } from './harness.mjs';

let service;
let browser;
before(async () => { [service, browser] = await Promise.all([startService(), launch()]); });
after(async () => { await browser?.close(); await service?.stop(); });

describe('deployment record', () => {
  it('a super admin reads the record and keeps a note with it', () => withPage(browser, 'deploy-record', async (page) => {
    await signIn(page, service, service.accounts.boss, '/admin#deployrecord');
    await page.waitForText('What you need to run, restore or move this service');
    await page.waitForText('REPORTING_ADMIN_TOKEN');
    const fingerprint = await page.eval(`[...document.querySelectorAll('.dr-print')].map((e) => e.innerText)[0] || ''`);
    assert.match(fingerprint, /^[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}$/);
    await page.waitForText('First start recorded');

    await page.eval(`document.querySelector('textarea[placeholder^="Who issues it"]').focus()`);
    await page.send('Input.insertText', { text: 'Renew before 2027-03-01' });
    await page.click('button', 'Save notes');
    await page.waitForText('Notes saved with the record.');

    const markdown = await page.eval(`fetch('/api/admin/deploy-record/download?format=md').then((r) => r.text())`);
    assert.match(markdown, /Renew before 2027-03-01/);
    assert.ok(markdown.includes(fingerprint));
    assert.ok(!markdown.includes(service.adminToken), 'the admin token is never in the record');
    assert.deepEqual(page.errors, []);
  }));
});
