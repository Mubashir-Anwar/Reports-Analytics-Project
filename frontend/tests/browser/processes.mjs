// Programs and temporary folders of a browser test: started, stopped and removed within a known time, whatever goes
// wrong. A test run must end: with a program left behind, Node waits for it until CI gives up.
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

export const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const running = new Set();
// The last line of defence: a run that ends by an error, or by the runner, takes its programs with it.
process.on('exit', () => { for (const proc of running) { try { proc.kill('SIGKILL'); } catch { /* gone */ } } });

/** Remembers a program that was started, so it never outlives this one. */
export function track(proc) {
  running.add(proc);
  proc.once('exit', () => running.delete(proc));
  proc.once('error', () => running.delete(proc));
  return proc;
}

const ended = (proc) => proc.pid === undefined || proc.exitCode !== null || proc.signalCode !== null;

/** Stops a program: asked first, then made to. Returns within about `ms` × 2; false when it would not go. */
export async function stopProcess(proc, ms = 3000) {
  for (const signal of ['SIGTERM', 'SIGKILL']) {
    if (ended(proc)) break;
    try { proc.kill(signal); } catch { /* gone */ }
    for (let end = Date.now() + ms; Date.now() < end && !ended(proc);) await sleep(50);
  }
  for (const stream of [proc.stdin, proc.stdout, proc.stderr]) stream?.destroy();
  proc.unref?.();                         // even one that stays does not keep Node waiting
  if (ended(proc)) running.delete(proc); else console.error(`A program of the test would not stop (process ${proc.pid})`);
  return ended(proc);
}

/** A new temporary folder, or an error that says what to do. */
export function makeFolder(prefix) {
  try {
    return mkdtempSync(join(tmpdir(), prefix));
  } catch (error) {
    throw new Error(`The temporary folder ${tmpdir()} cannot be written to (${error.code || error.message}). `
      + `Set ${process.platform === 'win32' ? 'TEMP and TMP' : 'TMPDIR'} to a folder this account may write to, and run the tests again.`);
  }
}

/** Removes a temporary folder; a program that just ended may hold it for a moment (Windows). Never throws, never hangs. */
export async function removeFolder(folder, { tries = 20, wait = 200, remove = rmSync } = {}) {
  let last;
  for (let i = 0; i < tries; i += 1) {
    try { remove(folder, { recursive: true, force: true }); return true; } catch (error) { last = error; await sleep(wait); }
  }
  console.error(`A temporary folder of the test could not be removed: ${folder} (${last?.code || last?.message})`);
  return false;
}
