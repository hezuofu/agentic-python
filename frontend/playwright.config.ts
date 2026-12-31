import { randomInt } from 'node:crypto';
import { defineConfig, devices } from '@playwright/test';

// Workers load this config again and must use the parent process's port.
const port = (process.env.AGENTIC_TEST_PORT ??= String(randomInt(20000, 45000)));
const baseURL = `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: './tests',
  // Tests share one stateful server and reset its config; run serially to avoid races.
  workers: 1,
  use: { baseURL, trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: devices['Desktop Chrome'] }],
  webServer: {
    command:
      'uv run --locked --no-dev --extra api --extra skills python frontend/tests/workspace_server.py',
    cwd: '..',
    url: baseURL,
    timeout: 60_000,
    reuseExistingServer: false,
  },
});
