import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { prepareConfigDir, startDemo } from './demo';

/**
 * One demo instance for the whole run (04-testing.md §12.2); workers inherit the variables.
 * PARLARR_E2E_CREATED marks a config dir this run created, the only kind teardown deletes.
 */
export default async function globalSetup(): Promise<void> {
  let configDir = process.env.PARLARR_E2E_CONFIG_DIR;
  let created = true;
  if (configDir) created = prepareConfigDir(configDir);
  else configDir = mkdtempSync(path.join(tmpdir(), 'parlarr-e2e-')); // mode 0700
  if (created) process.env.PARLARR_E2E_CREATED = '1';
  const demo = await startDemo(configDir);
  process.env.PARLARR_E2E_CONFIG_DIR = configDir;
  process.env.PARLARR_E2E_BASE_URL = demo.appUrl;
}
