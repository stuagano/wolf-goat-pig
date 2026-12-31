import { defineConfig, devices } from '@playwright/test';

const webBase = process.env.VERIFY_WEB_BASE || 'http://127.0.0.1:4173';

/**
 * Verify-gate Playwright config: assumes scripts/verify-e2e already started
 * the backend and the *built* frontend. No webServer / globalSetup.
 */
export default defineConfig({
  testDir: './tests',
  timeout: 90_000,
  retries: 0,
  workers: 1,
  fullyParallel: false,

  use: {
    baseURL: webBase,
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
    trace: 'retain-on-failure',
  },

  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],

  reporter: [['list']],
});
