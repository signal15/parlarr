import { execFileSync } from 'node:child_process';
import { defineConfig } from '@playwright/test';
import type { HarnessOptions } from './mocks/api';

// A free port, picked once by the runner (port 0 → whatever the OS hands out); worker processes
// load this file again and inherit the value through the environment.
process.env.PARLARR_E2E_PORT ??= execFileSync(process.execPath, [
  '-e',
  "const s=require('node:net').createServer();s.listen(0,'127.0.0.1',()=>{process.stdout.write(String(s.address().port));s.close()})",
]).toString();
const port = Number(process.env.PARLARR_E2E_PORT);
const baseURL = `http://127.0.0.1:${port}`;

const desktop = { viewport: { width: 1440, height: 900 } };
const mobile = { viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true };

/**
 * Screen specs (03-ui.md §13): the production build served by `vite preview`, every API call
 * mocked, four projects (desktop/mobile × dark/light). Screenshots land in e2e/output/screenshots.
 */
export default defineConfig<HarnessOptions>({
  testDir: './screens',
  outputDir: './output/test-results',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  failOnFlakyTests: !!process.env.CI,
  reporter: process.env.CI ? [['github'], ['list']] : [['list']],
  use: {
    baseURL,
    browserName: 'chromium',
    locale: 'en-US',
    timezoneId: 'UTC',
    reducedMotion: 'reduce',
    deviceScaleFactor: 1,
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop-dark', use: { ...desktop, theme: 'dark', colorScheme: 'dark' } },
    { name: 'desktop-light', use: { ...desktop, theme: 'light', colorScheme: 'light' } },
    { name: 'mobile-dark', use: { ...mobile, theme: 'dark', colorScheme: 'dark' } },
    { name: 'mobile-light', use: { ...mobile, theme: 'light', colorScheme: 'light' } },
  ],
  webServer: {
    command: `pnpm exec vite preview --host 127.0.0.1 --port ${port} --strictPort`,
    cwd: '../frontend',
    url: baseURL,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
