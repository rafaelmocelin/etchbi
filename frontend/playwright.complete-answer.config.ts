import { defineConfig, devices } from '@playwright/test'

import { loadGateEnv } from './e2e/gateEnv'

// Sign-in credentials (ETCHBI_E2E_EMAIL / ETCHBI_E2E_PASSWORD) come from the gitignored
// repo-root .env, the same place as the browser gate. Real process env still wins.
loadGateEnv()

const baseURL = process.env.ETCHBI_ACCEPTANCE_FRONTEND_URL
if (!baseURL) throw new Error('ETCHBI_ACCEPTANCE_FRONTEND_URL is required')

export default defineConfig({
  testDir: './e2e',
  testMatch: /complete-answer(?:-undo)?\.acceptance\.spec\.ts$/,
  outputDir: './e2e/artifacts/complete-answer-results',
  timeout: 8 * 60 * 1000,
  expect: { timeout: 30_000 },
  retries: 0,
  workers: 1,
  use: {
    ...devices['Desktop Chrome'],
    baseURL,
    viewport: { width: 1440, height: 1100 },
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
})
