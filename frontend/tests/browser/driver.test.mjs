// The test driver itself: when Chrome is missing, blocked or dies, the run says why and ends; it never hangs, and it
// never counts as passed.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { after, describe, it } from 'node:test';
import { fileURLToPath } from 'node:url';
import { findChrome, launch } from './chrome.mjs';
import { startAll, stopAll } from './harness.mjs';
import { makeFolder, removeFolder, sleep, stopProcess } from './processes.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const work = mkdtempSync(join(tmpdir(), 'rs-driver-'));
after(() => rmSync(work, { recursive: true, force: true }));

const file = (name, text) => { const path = join(work, name); writeFileSync(path, text); return path; };
const within = async (ms, what) => {
  const start = Date.now();
  const result = await what();
  assert.ok(Date.now() - start < ms, `took ${Date.now() - start} ms, at most ${ms}`);
  return result;
};
async function withEnv(values, body) {
  const kept = Object.fromEntries(Object.keys(values).map((name) => [name, process.env[name]]));
  Object.assign(process.env, values);
  try { return await body(); } finally {
    for (const [name, value] of Object.entries(kept)) { if (value === undefined) delete process.env[name]; else process.env[name] = value; }
  }
}
const alive = (pid) => { try { process.kill(pid, 0); return true; } catch { return false; } };

describe('a Chrome that cannot be used', () => {
  it('CHROME_PATH that points nowhere: says so, and how to set it', () => withEnv({ CHROME_PATH: join(work, 'no-such-chrome') }, async () => {
    assert.throws(findChrome, /CHROME_PATH points to a file that does not exist.*no-such-chrome[\s\S]*TESTING\.md/);
    await assert.rejects(async () => launch(), /CHROME_PATH/);
  }));

  it('a file that is no program: says it could not be run, and leaves no profile behind', async () => {
    const before = readdirSync(tmpdir()).filter((name) => name.startsWith('rs-chrome-'));
    const error = await within(15000, () => launch({ file: file('chrome.exe', 'not a program') }).then(() => null, (e) => e));
    assert.match(error.message, /Chrome did not start: it could not be run \(\w+\)[\s\S]*profile:[\s\S]*TESTING\.md/);
    const folder = error.message.match(/profile: (.*)/)[1].trim();
    assert.equal(existsSync(folder), false, `${folder} is left (${before.length} before)`);
  });

  it('one that ends at once: shows its exit code and its own words', async () => {
    const script = file('ends.mjs', "process.stderr.write('blocked by the policy of this machine'); process.exitCode = 7;");
    await within(15000, () => assert.rejects(launch({ file: process.execPath, before: [script] }), /exit code 7[\s\S]*blocked by the policy/));
  });

  it('one that starts and stays silent: given up after the time limit, and stopped', async () => {
    const script = file('silent.mjs', "process.stderr.write(`pid ${process.pid};`); setInterval(() => {}, 1000);");
    const error = await within(20000, () => launch({ file: process.execPath, before: [script], timeout: 2500 }).then(() => null, (e) => e));
    assert.match(error.message, /no DevTools port in 2\.5 s/);
    assert.equal(alive(Number(error.message.match(/pid (\d+);/)[1])), false);
  });

  it('a temporary folder that cannot be written to: says which setting to change', () => {
    const closed = file('closed', 'a file, so no folder can be made in it');
    return withEnv({ TMPDIR: closed, TEMP: closed, TMP: closed }, () => {
      assert.throws(() => makeFolder('rs-x-'), /temporary folder .* cannot be written to[\s\S]*(TMPDIR|TEMP and TMP)/);
    });
  });
});

describe('ending', () => {
  it('Chrome fails while the service is fine: the service is stopped, the error is Chrome’s', async () => {
    let stopped = 0;
    const service = async () => { await sleep(50); return { stop: async () => { stopped += 1; } }; };
    await within(5000, () => assert.rejects(startAll({ service, browser: async () => { throw new Error('no Chrome here'); } }), /no Chrome here/));
    assert.equal(stopped, 1);
  });

  it('the service fails while Chrome is fine: Chrome is closed', async () => {
    let closed = 0;
    await assert.rejects(startAll({ service: async () => { throw new Error('no service'); }, browser: async () => ({ close: async () => { closed += 1; } }) }), /no service/);
    assert.equal(closed, 1);
  });

  it('one that fails to stop does not keep the other running', async () => {
    let stopped = 0;
    await stopAll({ stop: async () => { stopped += 1; } }, { close: async () => { throw new Error('stuck'); } });
    assert.equal(stopped, 1);
  });

  it('a program that ignores the polite signal is stopped all the same', async () => {
    const proc = spawn(process.execPath, [file('stubborn.mjs', "process.on('SIGTERM', () => {}); console.log('up'); setInterval(() => {}, 1000);")], { stdio: ['ignore', 'pipe', 'ignore'] });
    await new Promise((done) => proc.stdout.once('data', done));
    assert.equal(await within(6000, () => stopProcess(proc, 1000)), true);
    assert.equal(alive(proc.pid), false);
  });

  it('a folder that stays locked is named and left, without an error and in time', async () => {
    let tries = 0;
    const remove = () => { tries += 1; throw Object.assign(new Error('locked'), { code: 'EBUSY' }); };
    assert.equal(await within(3000, () => removeFolder(join(work, 'locked'), { tries: 4, wait: 50, remove })), false);
    assert.equal(tries, 4);
  });

  it('a whole test file without Chrome fails, with the reason, and ends by itself', async () => {
    // a real service starts here; before, it kept the run waiting for ever
    const env = { ...process.env, CHROME_PATH: join(work, 'no-such-chrome') };
    for (const name of Object.keys(env)) if (name.startsWith('NODE_TEST')) delete env[name];
    const proc = spawn(process.execPath, ['--test', join(here, 'capacity.test.mjs')], { env, stdio: ['ignore', 'pipe', 'pipe'] });
    let text = '';
    for (const stream of [proc.stdout, proc.stderr]) stream.on('data', (chunk) => { text += chunk; });
    const code = await Promise.race([new Promise((done) => proc.once('exit', done)), sleep(90000).then(() => 'still running')]);
    if (code === 'still running') await stopProcess(proc);
    assert.equal(code, 1, `${code}\n${text.slice(-1500)}`);
    assert.match(text, /CHROME_PATH points to a file that does not exist/);
    assert.match(text, /pass 0/);
  });

  it('Chrome that dies in the middle fails what waits for it, and closing still works', async () => {
    const browser = await launch();
    const page = await browser.page();
    const waiting = assert.rejects(page.eval('new Promise(() => {})'), /Chrome has ended/);
    await sleep(200);
    browser.proc.kill('SIGKILL');
    await within(10000, () => waiting);
    await assert.rejects(page.eval('1'), /Chrome has ended/);
    await within(15000, () => browser.close());
    assert.equal(existsSync(browser.profile), false);
  });
});
