import { rmSync } from 'node:fs';
import { killDemo } from './demo';

/** Kill the demo and delete its config dir if this run created it, unless PARLARR_E2E_KEEP=1. */
export default async function globalTeardown(): Promise<void> {
  const configDir = process.env.PARLARR_E2E_CONFIG_DIR;
  if (!configDir || !process.env.PARLARR_E2E_BASE_URL) return;
  await killDemo(configDir);
  if (process.env.PARLARR_E2E_CREATED !== '1') console.log(`left the demo config dir in place (this run did not create it): ${configDir}`);
  else if (process.env.PARLARR_E2E_KEEP === '1') console.log(`kept the demo config dir: ${configDir}`);
  else rmSync(configDir, { recursive: true, force: true });
}
