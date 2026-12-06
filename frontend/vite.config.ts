import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  // Relative asset URLs: the backend rewrites <base href> in index.html to the URL base.
  base: './',
  plugins: [react()],
  // index.html and the shell import the logo and favicons straight from ../assets/brand.
  server: { fs: { allow: ['..'] } },
  test: {
    environment: 'jsdom',
    setupFiles: ['src/test/setup.ts'],
    restoreMocks: true,
    env: { TZ: 'UTC' },
    coverage: {
      provider: 'v8',
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/api/schema.d.ts', 'src/main.tsx', 'src/**/*.test.{ts,tsx}', 'src/test/**'],
      thresholds: { lines: 80, statements: 80, functions: 80, branches: 70 },
    },
  },
});
