import { defineConfig, devices } from '@playwright/test'

import { STORAGE_STATE, loadGateEnv } from './e2e/gateEnv'

/**
 * Proof-set capture (AV-1): screenshots each proof item as a reader sees it,
 * for the blind review against the direct model.
 *
 * EtchBI's answers are captured from the running app, signed in through the
 * real login form (`e2e/auth.setup.ts`). The direct model's answers are
 * rendered from the run directory's `sol/*.html` pages in a separate browser
 * context with no session. Run by `python -m backend.cli proof run` (or
 * `proof capture`), which sets `ETCHBI_PROOF_RUN_DIR` and
 * `ETCHBI_E2E_BASE_URL`. The app must already be serving and pointed at the API
 * the proof run used. Not part of any CI gate.
 */
loadGateEnv()

const baseURL = process.env.ETCHBI_E2E_BASE_URL ?? 'http://localhost:5175'
const viewport = { width: 1440, height: 900 }

export default defineConfig({
  testDir: './e2e',
  outputDir: './e2e/artifacts/proof-capture/test-results',
  // A report's views can take a while to fill in; one item never takes ten
  // minutes unless something is stuck.
  timeout: 10 * 60 * 1000,
  expect: { timeout: 60 * 1000 },
  retries: 0,
  workers: 1,
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  reporter: [['list']],
  use: {
    baseURL,
    trace: 'retain-on-failure',
    actionTimeout: 30 * 1000,
    navigationTimeout: 60 * 1000,
  },
  projects: [
    {
      name: 'setup',
      testMatch: /auth\.setup\.ts$/,
      use: { ...devices['Desktop Chrome'], viewport },
    },
    {
      name: 'capture',
      dependencies: ['setup'],
      // Set per project: a project's own testMatch replaces the top-level one.
      testMatch: /proof-capture\/.*\.spec\.ts$/,
      use: { ...devices['Desktop Chrome'], viewport, storageState: STORAGE_STATE },
    },
  ],
})
