// README and docs screenshots (docs/design/04-testing.md section 12.4):
//   node scripts/screenshots.ts [extra playwright args]
// Node 24 runs this file directly (type stripping); it imports only node: modules. It runs the
// `screenshots` project of e2e/flows.config.ts against a fresh `parlarr demo` in a fixed config
// dir (same paths in every run), after replacing docs/screenshots/*.png.
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, mkdirSync, readdirSync, rmSync } from 'node:fs';
import path from 'node:path';

const root = path.resolve(import.meta.dirname, '..');
const out = path.join(root, 'docs', 'screenshots');
const configDir = process.env.PARLARR_E2E_CONFIG_DIR || '/tmp/parlarr-demo';

// Start from a fresh demo. Only an earlier demo config dir of this user (or an empty dir) is
// deleted; globalSetup creates the new one with mode 0700 and refuses one that reappeared in between.
const stat = lstatSync(configDir, { throwIfNoEntry: false });
if (stat) {
  const earlierDemo = () => existsSync(path.join(configDir, 'demo', 'demo.json')) || readdirSync(configDir).length === 0;
  if (!stat.isDirectory() || stat.uid !== process.getuid?.() || !earlierDemo()) {
    console.error(`refusing to delete ${configDir}: not an earlier demo config dir of yours (set PARLARR_E2E_CONFIG_DIR to another path)`);
    process.exit(1);
  }
  rmSync(configDir, { recursive: true, force: true });
}
mkdirSync(out, { recursive: true });
for (const name of readdirSync(out)) if (name.endsWith('.png')) rmSync(path.join(out, name));

const result = spawnSync(
  'pnpm',
  ['--dir', 'e2e', 'exec', 'playwright', 'test', '-c', 'flows.config.ts', '--project=screenshots', ...process.argv.slice(2)],
  { cwd: root, stdio: 'inherit', env: { ...process.env, PARLARR_SCREENSHOTS: '1', PARLARR_E2E_CONFIG_DIR: configDir } },
);
process.exit(result.status ?? 1);
