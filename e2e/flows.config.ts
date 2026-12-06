import { defineConfig } from '@playwright/test';
import { AUTH_FILE } from './support/demo';
import { SCREENSHOTS } from './support/screenshots';

/** Screenshot settings (03-ui.md §13.3): 2x, no motion; also for the wizard steps 01-setup captures. */
const SHOT_USE = { deviceScaleFactor: 2, reducedMotion: 'reduce' as const };

/**
 * Demo flows (04-testing.md §12.2): end-to-end specs against one real `parlarr demo` instance
 * (started by globalSetup), so one worker and no parallelism. The `screenshots` project
 * (scripts/screenshots.ts, §12.4) exists only with PARLARR_SCREENSHOTS=1 and runs after the flows,
 * whose jobs, outputs and costs are what the README screenshots show.
 */
export default defineConfig({
  testDir: 'flows',
  outputDir: './output/flows-results',
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  failOnFlakyTests: !!process.env.CI,
  timeout: 60_000,
  expect: { timeout: 10_000 },
  reporter: [['list'], ['html', { open: 'never' }]],
  globalSetup: './support/global-setup.ts',
  globalTeardown: './support/global-teardown.ts',
  use: {
    browserName: 'chromium',
    locale: 'en-US',
    timezoneId: 'UTC',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    video: 'off',
    colorScheme: 'dark',
    viewport: { width: 1440, height: 900 },
  },
  projects: [
    { name: 'setup', testMatch: '01-setup.spec.ts', use: SCREENSHOTS ? SHOT_USE : {} },
    { name: 'flows', testMatch: /\/(0[2-9]|1[01])-[^/]*\.spec\.ts$/, dependencies: ['setup'], use: { storageState: AUTH_FILE } },
    {
      name: 'mobile',
      testMatch: '12-mobile.spec.ts',
      dependencies: ['setup'],
      use: { storageState: AUTH_FILE, viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true },
    },
    ...(SCREENSHOTS
      ? [
          {
            name: 'screenshots',
            testMatch: 'screenshots.spec.ts',
            dependencies: ['flows'],
            timeout: 180_000,
            use: { storageState: AUTH_FILE, ...SHOT_USE },
          },
        ]
      : []),
  ],
});
