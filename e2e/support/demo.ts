import { spawn } from 'node:child_process';
import { closeSync, lstatSync, mkdirSync, openSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';

/**
 * Start, kill and restart `parlarr demo` (04-testing.md §12.2). The demo runs detached with its
 * output in `<config>/demo.log`, so it outlives the Playwright runner process that started it
 * and never blocks on a full pipe.
 */

export const REPO_ROOT = path.resolve(__dirname, '..', '..');

/** Session cookie saved by the `setup` project (01-setup.spec.ts) for every later project. */
export const AUTH_FILE = path.join(__dirname, '..', 'output', 'flows-auth.json');

export type MockName = 'sonarr' | 'radarr' | 'bazarr' | 'whisper' | 'anthropic' | 'openai' | 'jellyfin' | 'notify';

export interface DemoState {
  seedVersion: number;
  appUrl: string;
  port: number;
  pid: number;
  mediaRoot: string;
  mocks: Record<MockName, { url: string; apiKey?: string }>;
}

const START_TIMEOUT_MS = 120_000;

/**
 * Make `dir` the demo's config dir: create it with mode 0700 (returns true), or accept an existing
 * one only when it is a real directory (not a symlink) owned by this user with no group or other
 * access, since it holds the demo's API key, session secret and password hash.
 */
export function prepareConfigDir(dir: string): boolean {
  try {
    mkdirSync(dir, { mode: 0o700 });
    return true;
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code !== 'EEXIST') throw error;
  }
  const stat = lstatSync(dir);
  const uid = process.getuid?.();
  if (!stat.isDirectory() || (uid !== undefined && stat.uid !== uid) || (stat.mode & 0o077) !== 0) {
    throw new Error(`refusing to use ${dir} as the demo config dir: it must be a directory (not a symlink) owned by you with mode 0700`);
  }
  return false;
}

export function readDemo(configDir: string): DemoState {
  return JSON.parse(readFileSync(path.join(configDir, 'demo', 'demo.json'), 'utf8')) as DemoState;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

async function waitFor<T>(what: string, timeoutMs: number, probe: () => Promise<T | undefined> | T | undefined): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    const value = await probe();
    if (value !== undefined) return value;
    if (Date.now() > deadline) throw new Error(`timed out after ${timeoutMs} ms waiting for ${what}`);
    await sleep(200);
  }
}

/** Spawn `uv run parlarr demo --port <port>` on `configDir` and wait for its `PARLARR_DEMO_URL=` line. */
export async function startDemo(configDir: string, port = 0): Promise<DemoState> {
  const log = path.join(configDir, 'demo.log');
  const out = openSync(log, 'a');
  const offset = statSync(log).size;
  const child = spawn('uv', ['run', '--locked', 'parlarr', 'demo', '--port', String(port)], {
    cwd: REPO_ROOT,
    env: {
      ...process.env,
      PARLARR_CONFIG_DIR: configDir,
      PARLARR_DEMO_LATENCY_MS: process.env.PARLARR_DEMO_LATENCY_MS ?? '300',
      // The anonymous usage ping (brief D22) goes to a closed local port, never to the collector;
      // the setting itself stays on, so the screenshots show the default.
      PARLARR_USAGE_URL: 'http://127.0.0.1:9/v1/ping',
    },
    detached: true,
    stdio: ['ignore', out, out],
  });
  closeSync(out);
  let exited: number | null = null;
  child.on('exit', (code) => (exited = code ?? -1));
  child.unref();
  try {
    await waitFor(`PARLARR_DEMO_URL in ${log}`, START_TIMEOUT_MS, () => {
      if (exited !== null) throw new Error(`parlarr demo exited with ${exited}; see ${log}`);
      return readFileSync(log, 'utf8').slice(offset).includes('PARLARR_DEMO_URL=') || undefined;
    });
  } catch (error) {
    // Nothing tears a half-started demo down later: kill its whole process group (uv, the app
    // and the mock servers) so no orphan keeps the ports.
    try {
      process.kill(-child.pid!, 'SIGKILL');
    } catch (killError) {
      if ((killError as NodeJS.ErrnoException).code !== 'ESRCH') throw killError;
    }
    throw error;
  }
  return readDemo(configDir);
}

async function answers(url: string): Promise<boolean> {
  try {
    return (await fetch(url, { signal: AbortSignal.timeout(2_000) })).ok;
  } catch {
    return false;
  }
}

/** SIGKILL the demo (app and mocks; no shutdown sequence) and wait until its port is closed. */
export async function killDemo(configDir: string): Promise<void> {
  const demo = readDemo(configDir);
  try {
    process.kill(demo.pid, 'SIGKILL');
  } catch {
    // already gone
  }
  await waitFor('the demo to stop answering', 30_000, async () => ((await answers(`${demo.appUrl}/ping`)) ? undefined : true));
}

/** Start the demo again on the same config dir and port (the mocks reuse theirs, D-T16). */
export async function restartDemo(configDir: string): Promise<DemoState> {
  return startDemo(configDir, readDemo(configDir).port);
}

async function startTime(appUrl: string, apiKey: string): Promise<string | undefined> {
  try {
    const response = await fetch(`${appUrl}/api/v1/system/status`, { headers: { 'X-Api-Key': apiKey }, signal: AbortSignal.timeout(2_000) });
    return response.ok ? ((await response.json()) as { startTime: string }).startTime : undefined;
  } catch {
    return undefined;
  }
}

/** `POST /system/restart` and wait until a new process answers (its start time differs). */
export async function restartFromApi(appUrl: string, apiKey: string, timeoutMs = 60_000): Promise<void> {
  const before = await startTime(appUrl, apiKey);
  const response = await fetch(`${appUrl}/api/v1/system/restart`, { method: 'POST', headers: { 'X-Api-Key': apiKey } });
  if (response.status !== 202) throw new Error(`POST /system/restart answered ${response.status}`);
  await waitFor('the restarted app', timeoutMs, async () => {
    const now = await startTime(appUrl, apiKey);
    return now && now !== before ? true : undefined;
  });
}
