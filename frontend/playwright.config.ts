import { defineConfig, devices } from '@playwright/test'

import { STORAGE_STATE, loadGateEnv } from './e2e/gateEnv'

/**
 * Playwright config for the `browser` live GLM/Opper acceptance gate.
 *
 * This config drives a *running* EtchBI app (frontend + backend + GLM-5.3-Flash
 * through Opper + the seeded `gold.daily_conversion` dataset). It is NOT part
 * of the fast, hermetic test suite — see `make e2e-live` and ADR 0011
 * (ADR 0008 remains the historical Bedrock-era record). The spec files are
 * tagged with the `browser` gate convention; do not run them in CI on
 * `pull_request`.
 *
 * The app under test must already be serving at `ETCHBI_E2E_BASE_URL`
 * (default http://localhost:5173). Browsers are NOT auto-installed; run
 * `pnpm --dir frontend exec playwright install chromium` once on the runner.
 *
 * PRECONDITIONS the gate cannot create for itself (it fails loudly on each):
 *   1. `ETCHBI_E2E_EMAIL` / `ETCHBI_E2E_PASSWORD` — a workspace ADMIN it can sign
 *      in as. Every product surface is behind a session cookie; see
 *      `e2e/auth.setup.ts`.
 *   2. The seeded, Ready `gold.daily_conversion` dataset in that account's
 *      workspace — the same dataset `make test-live` drives.
 */
loadGateEnv()

const baseURL = process.env.ETCHBI_E2E_BASE_URL ?? 'http://localhost:5173'
const junitFile = process.env.ETCHBI_BROWSER_GATE_JUNIT

export default defineConfig({
  testDir: './e2e',
  // Patterns are relative to testDir. Keep both hermetic UX harnesses out of
  // the live GLM/Opper browser gate; each has a dedicated config and server contract.
  testIgnore: ['ux-remediation/**', 'ux-api-integration/**'],
  outputDir: './e2e/artifacts/test-results',
  // Live GLM/Opper answers are slow: a full multi-turn chat journey
  // can take minutes.
  timeout: 8 * 60 * 1000,
  expect: { timeout: 30 * 1000 },
  // The gate must surface a flaky tile build as a failure, not paper over it.
  retries: 0,
  // The journey is stateful and shares one seeded dataset; keep it serial.
  workers: 1,
  fullyParallel: false,
  // Playwright already fails an empty selection unless the CLI opts out.
  forbidOnly: !!process.env.CI,
  reporter: junitFile
    ? [
        ['list'],
        ['junit', { outputFile: junitFile }],
        ['html', { outputFolder: './e2e/artifacts/html-report', open: 'never' }],
      ]
    : [
        ['list'],
        ['html', { outputFolder: './e2e/artifacts/html-report', open: 'never' }],
      ],
  use: {
    baseURL,
    // Capture diagnostics on failure for the trace-debugger ethos.
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    video: 'retain-on-failure',
    actionTimeout: 30 * 1000,
    navigationTimeout: 60 * 1000,
  },
  projects: [
    // Signs in once through the real login form and caches the session. A
    // failure here fails the whole gate with ONE explicit message instead of
    // every spec independently timing out on the login page.
    {
      name: 'setup',
      testMatch: /auth\.setup\.ts$/,
      use: { ...devices['Desktop Chrome'], viewport: { width: 1440, height: 900 } },
    },
    {
      name: 'chromium',
      dependencies: ['setup'],
      // No project-level `testIgnore` here: a project's own value REPLACES the
      // top-level one rather than adding to it, so setting it silently pulled
      // the two hermetic UX harnesses (each with its own config and server
      // contract) into the live gate — 60 tests instead of 10. `auth.setup.ts`
      // needs no exclusion anyway; the default testMatch only collects
      // `*.spec.ts` / `*.test.ts`.
      use: {
        ...devices['Desktop Chrome'],
        // ADR 0012 defines one canonical viewport for all browser acceptance.
        viewport: { width: 1440, height: 900 },
        storageState: STORAGE_STATE,
      },
    },
  ],
})
