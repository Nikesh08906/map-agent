import { defineConfig, devices } from '@playwright/test'

/**
 * Browser end-to-end tests against the real stack: the built web app (vite preview, which
 * proxies /api) and the backend from `backend/tests/e2e/serve.py` (real API, Postgres, file
 * processing and workflow engine, with a scripted model instead of a real AI provider).
 *
 * Needs Postgres with a `map` role (see docker-compose / CI). Run: `pnpm e2e`.
 */
const API_PORT = 8001
const WEB_PORT = 4173
const python = process.env.MAP_E2E_PYTHON ?? '.venv/bin/python'

export default defineConfig({
  testDir: './e2e',
  timeout: 60_000,
  expect: { timeout: 15_000 },
  fullyParallel: false,
  workers: 1,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: `http://localhost:${String(WEB_PORT)}`,
    trace: 'off',
    screenshot: 'only-on-failure',
  },
  projects: [{ name: 'chromium', use: { ...devices['Desktop Chrome'] } }],
  webServer: [
    {
      command: `${python} -m tests.e2e.serve`,
      cwd: '../backend',
      url: `http://127.0.0.1:${String(API_PORT)}/api/v1/health/ready`,
      env: { MAP_E2E_PORT: String(API_PORT) },
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
    {
      command: `pnpm build && pnpm preview --port ${String(WEB_PORT)} --strictPort`,
      url: `http://localhost:${String(WEB_PORT)}`,
      env: { MAP_API_PROXY_TARGET: `http://127.0.0.1:${String(API_PORT)}` },
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
    },
  ],
})
