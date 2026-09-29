const { defineConfig, devices } = require('@playwright/test');

const baseURL = process.env.PG_BASE_URL || 'http://127.0.0.1:8001';
if (!['localhost', '127.0.0.1'].includes(new URL(baseURL).hostname)) {
  throw new Error('UI tests create demo data. PG_BASE_URL must be localhost.');
}

module.exports = defineConfig({
  testDir: './scripts/browser',
  fullyParallel: false,
  workers: 1,
  webServer: process.env.PG_BASE_URL ? undefined : {
    command: 'npm run build:css && uv run python scripts/browser/serve.py',
    url: baseURL,
    reuseExistingServer: false,
    timeout: 60000,
  },
  use: { baseURL, trace: 'retain-on-failure', screenshot: 'only-on-failure' },
  projects: [
    { name: 'desktop', use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 1000 } } },
    { name: 'mobile', use: { ...devices['iPhone 13'] } },
  ],
});
