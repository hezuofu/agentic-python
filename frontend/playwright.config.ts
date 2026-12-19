import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  use: { baseURL: 'http://127.0.0.1:8194', trace: 'retain-on-failure' },
  projects: [{ name: 'chromium', use: devices['Desktop Chrome'] }],
  webServer: {
    command: 'uv run --locked --no-dev --extra api python frontend/tests/workspace_server.py',
    cwd: '..',
    url: 'http://127.0.0.1:8194/workspace/',
    timeout: 60_000,
  },
});
